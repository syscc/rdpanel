"""Apply the Simplified Chinese locale to an unpacked upstream release."""

import hashlib
import html
import json
import os
import re
import stat
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASELINE = "v0.17.1 (4d17c84a629b308a25a4b634d88b63889687ea2c)"
BASELINE_KEYS_SHA256 = "96a96bd136e1382f3afe3d80e55c35eac1deaa86f3f6f3bf6a6994e13ec43b13"
LOCALES = "web/src/i18n/locales/"
EN = LOCALES + "en.json"
ZH = LOCALES + "zh.json"
PLURAL = re.compile(r"_(zero|one|two|few|many|other)$")
VARIABLE = re.compile(r"\{\{([^{}]+)\}\}")
TAGS = re.compile(r"</?(?:\d+|[A-Za-z][\w:-]*)(?:\s[^<>]*)?\s*/?>")


def members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON member: {key!r}")
        result[key] = value
    return result


def leaves(tree, prefix=()):
    if not isinstance(tree, dict):
        raise ValueError(f"expected a locale object at {prefix!r}")
    for key, value in tree.items():
        if not prefix and key == "meta":
            continue
        path = (*prefix, key)
        if isinstance(value, dict):
            yield from leaves(value, path)
        elif isinstance(value, str) and value.strip():
            yield path, value
        else:
            raise ValueError(f"empty or invalid locale value at {path!r}")


def placeholders(text):
    variables = VARIABLE.findall(text)
    rest = VARIABLE.sub("", text)
    if "{{" in rest or "}}" in rest:
        raise ValueError("malformed interpolation")
    return Counter(v.strip() for v in variables), TAGS.findall(text), text.count("%s")


def merge(base, overlay):
    result = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()


def source_file(root, name):
    path = root / name
    if path.resolve() != path or not path.parent.is_dir():
        raise ValueError(f"unsafe source path (symlink or missing directory): {name}")
    if path.exists() and not path.is_file():
        raise ValueError(f"expected regular file: {name}")
    return path


def prune_to_english(tree, english_keys, prefix=()):
    result = {}
    for key, value in tree.items():
        if not prefix and key == "meta":
            continue
        path = (*prefix, key)
        if isinstance(value, dict):
            child = prune_to_english(value, english_keys, path)
            if child:
                result[key] = child
        elif path in english_keys:
            result[key] = value
    return result


def set_leaf(tree, path, value):
    node = tree
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value


def render(english, upstream_zh, overlay_zh):
    en = dict(leaves(english))
    overlay = dict(leaves(overlay_zh))
    manifest = (HERE / "baseline-v0.17.1.keys").read_text(encoding="utf-8")
    if hashlib.sha256(manifest.encode()).hexdigest() != BASELINE_KEYS_SHA256:
        raise ValueError("invalid baseline key manifest")
    required = {tuple(key.split(".")) for key in manifest.splitlines()}
    absent = required - overlay.keys()
    if absent:
        names = sorted(".".join(key) for key in absent)
        raise ValueError(f"missing baseline Chinese translation: {names!r}")
    if overlay.get(("language", "zh")) != "简体中文":
        raise ValueError("language.zh must name 简体中文")

    result = prune_to_english(merge(upstream_zh, overlay_zh), set(en))
    meta = dict(upstream_zh.get("meta", {})) if isinstance(upstream_zh.get("meta"), dict) else {}
    meta.update({"name": "简体中文", "htmlLang": "zh-Hans"})
    result = {"meta": meta, **result}

    missing = []
    combined = dict(leaves(result))
    for key, english_text in en.items():
        lookup = (*key[:-1], PLURAL.sub("_other", key[-1]))
        if lookup not in combined:
            if PLURAL.search(key[-1]) and any(
                (*key[:-1], PLURAL.sub(suffix, key[-1])) in combined
                for suffix in ("", "_one", "_zero", "_two", "_few", "_many")
            ):
                raise ValueError(f"missing required Chinese plural: {lookup!r}")
            missing.append(".".join(key))
            set_leaf(result, lookup, english_text)
            combined[lookup] = english_text
            continue
        if placeholders(english_text) != placeholders(combined[lookup]):
            raise ValueError(f"interpolation or component mismatch: {'.'.join(key)!r}")

    return result, sorted(missing), len(en)


def write_atomic(path, data):
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def apply(source):
    if len(sys.argv) != 2:
        raise ValueError("Usage: bash overlay/apply.sh SOURCE_DIR")
    root = Path(source).resolve(strict=True)
    if root == HERE.parent or root in HERE.parents or HERE in root.parents:
        raise ValueError("source must be a separate upstream checkout")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        summary_path = Path(summary)
        if (
            summary_path.is_symlink()
            or root in summary_path.resolve().parents
            or HERE.parent in summary_path.resolve().parents
            or (
                summary_path.exists()
                and (not summary_path.is_file() or summary_path.stat().st_nlink != 1)
            )
        ):
            raise ValueError("step summary must be a regular file outside the checkouts")

    en_path = source_file(root, EN)
    zh_path = source_file(root, ZH)
    if not en_path.exists():
        raise ValueError(f"missing upstream file: {EN}")
    english = json.loads(en_path.read_bytes(), object_pairs_hook=members)
    overlay_zh = json.loads((HERE / "zh.json").read_bytes(), object_pairs_hook=members)
    upstream_zh = json.loads(zh_path.read_bytes(), object_pairs_hook=members) if zh_path.exists() else {}
    desired_obj, missing, total = render(english, upstream_zh, overlay_zh)
    desired = encode(desired_obj)
    already = zh_path.exists() and zh_path.read_bytes() == desired
    if not already:
        write_atomic(zh_path, desired)

    report = "\n".join(
        [
            f"Baseline: {BASELINE}; required Chinese keys: {len((HERE / 'baseline-v0.17.1.keys').read_text(encoding='utf-8').splitlines())}",
            f"Upstream English leaves: {total}; translated: {total - len(missing)}; missing: {len(missing)}",
            "Overlay: already applied" if already else "Overlay: applied",
            *["English fallback: " + json.dumps(key, ensure_ascii=True) for key in missing],
        ]
    ) + "\n"
    print(report, end="")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write("\n<pre>" + html.escape(report) + "</pre>\n")


if __name__ == "__main__":
    try:
        apply(sys.argv[1])
    except (OSError, ValueError) as exc:
        sys.exit(f"overlay: {exc}")
