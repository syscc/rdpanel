"""Apply trusted locale data to an unpacked release, without running code from it."""

import hashlib
import html
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASELINE = "v0.17.1 (4d17c84a629b308a25a4b634d88b63889687ea2c)"
BASELINE_KEYS_SHA256 = "96a96bd136e1382f3afe3d80e55c35eac1deaa86f3f6f3bf6a6994e13ec43b13"
LOCALES = "web/src/i18n/locales/"
CODE = ("web/src/i18n/index.ts", "web/src/apidocs/page.ts")
TEST = "web/src/i18n/zh-overlay.test.tsx"
PLURAL = re.compile(r"_(zero|one|two|few|many|other)$")
VARIABLE = re.compile(r"\{\{([^{}]+)\}\}")
TAGS = re.compile(r"</?(?:\d+|[A-Za-z][\w:-]*)(?:\s[^<>]*)?\s*/?>")


def members(pairs):
    result = {}
    for key, val in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON member: {key!r}")
        result[key] = val
    return result


def leaves(tree, prefix=()):
    if not isinstance(tree, dict):
        raise ValueError(f"expected a locale object at {prefix!r}")
    for key, value in tree.items():
        path = (*prefix, key)
        if isinstance(value, dict):
            yield from leaves(value, path)
        elif isinstance(value, str) and value.strip():
            yield path, value
        else:
            raise ValueError(f"empty or invalid locale value at {path!r}")


def placeholders(text):
    # Keep variable names, formatting directives, component tags and printf examples intact.
    variables = VARIABLE.findall(text)
    rest = VARIABLE.sub("", text)
    if "{{" in rest or "}}" in rest:
        raise ValueError("malformed interpolation")
    return Counter(v.strip() for v in variables), TAGS.findall(text), text.count("%s")


def render(english, chinese):
    en, zh = dict(leaves(english)), dict(leaves(chinese))
    manifest = (HERE / "baseline-v0.17.1.keys").read_text(encoding="utf-8")
    if hashlib.sha256(manifest.encode()).hexdigest() != BASELINE_KEYS_SHA256:
        raise ValueError("invalid baseline key manifest")
    required = {tuple(key.split(".")) for key in manifest.splitlines()}
    absent = required - zh.keys()
    if absent:
        missing_names = sorted(".".join(key) for key in absent)
        raise ValueError(f"missing baseline Chinese translation: {missing_names!r}")
    if zh.get(("language", "zh")) != "简体中文":
        raise ValueError("language.zh must name 简体中文")

    result = {"language": {"zh": "简体中文"}}
    missing = []
    for key, english_text in en.items():
        if key == ("language", "zh"):
            continue  # Our own menu label on an already-applied release.
        name = ".".join(key)
        lookup = (*key[:-1], PLURAL.sub("_other", key[-1]))
        if lookup not in zh:
            if PLURAL.search(key[-1]) and any((*key[:-1], PLURAL.sub(suffix, key[-1])) in zh
                                               for suffix in ("", "_one", "_zero", "_two", "_few", "_many")):
                raise ValueError(f"missing required Chinese plural: {lookup!r}")
            missing.append(name)
            continue
        if placeholders(english_text) != placeholders(zh[lookup]):
            raise ValueError(f"interpolation or component mismatch: {name!r}")
        node = result
        for k in lookup[:-1]:
            node = node.setdefault(k, {})
        node[lookup[-1]] = zh[lookup]
    return result, sorted(missing), len(en) - int(("language", "zh") in en), len(required)


def source_file(root, name):
    path = root / name
    if path.resolve() != path or not path.parent.is_dir():
        raise ValueError(f"unsafe source path (symlink or missing directory): {name}")
    if path.exists() and not path.is_file():
        raise ValueError(f"expected regular file: {name}")
    return path


def patched(original):
    # Never let Git discover the release checkout, its config, hooks or worktree path.
    with tempfile.TemporaryDirectory(prefix="rdpanel-patch-") as tmp:
        stage = Path(tmp).resolve()
        for name in CODE:
            p = stage / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(original[name])
        env = {"PATH": os.environ["PATH"], "HOME": str(stage), "LC_ALL": "C",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CEILING_DIRECTORIES": str(stage.parent)}

        def git(*flags):
            return subprocess.run(["git", "apply", "--no-index", *flags, str(HERE / "patches/i18n.patch")],
                                  cwd=stage, env=env, capture_output=True).returncode

        forward, reverse = git("--check") == 0, git("--check", "--reverse") == 0
        if forward == reverse:
            raise ValueError("incompatible or partially applied i18n patch")
        if forward and git():
            raise ValueError("cannot apply i18n patch")
        return {name: (stage / name).read_bytes() for name in CODE}, reverse


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()


def apply(source):
    root = Path(source).resolve(strict=True)
    if root == HERE.parent or root in HERE.parents or HERE in root.parents:
        raise ValueError("source must be a separate upstream checkout")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        p = Path(summary)
        if (p.is_symlink() or root in p.resolve().parents or HERE.parent in p.resolve().parents
                or (p.exists() and (not p.is_file() or p.stat().st_nlink != 1))):
            raise ValueError("step summary must be a regular file outside the checkouts")
    names = (*CODE, LOCALES + "en.json", LOCALES + "ru.json", LOCALES + "zh.json", TEST)
    paths = {n: source_file(root, n) for n in names}
    original = {n: p.read_bytes() if p.exists() else None for n, p in paths.items()}
    for n in names[:4]:
        if original[n] is None:
            raise ValueError(f"missing upstream file: {n}")
    desired, already = patched(original)
    en, ru = (json.loads(original[LOCALES + loc + ".json"], object_pairs_hook=members) for loc in ("en", "ru"))
    new_zh = json.loads((HERE / "zh.json").read_bytes(), object_pairs_hook=members)
    zh, missing, total, baseline = render(en, new_zh)
    desired[LOCALES + "zh.json"], desired[TEST] = encode(zh), (HERE / "tests/zh-overlay.test.tsx").read_bytes()
    for n in (LOCALES + "zh.json", TEST):
        if (already and original[n] != desired[n]) or (not already and original[n] is not None):
            raise ValueError(f"upstream conflict or partial overlay: {n}")
    for lang, catalog in (("en", en), ("ru", ru)):
        labels = catalog.get("language")
        if not isinstance(labels, dict) or not {"en", "ru"}.issubset(labels):
            raise ValueError(f"incompatible {lang} language menu")
        if (already and labels.get("zh") != "简体中文") or (not already and "zh" in labels):
            raise ValueError(f"upstream conflict or partial overlay: {lang}:language.zh")
        if not already:
            labels["zh"] = "简体中文"
            desired[LOCALES + lang + ".json"] = encode(catalog)

    # Preflight is complete. Replace files rather than following hard links on writes.
    if not already:
        for n, data in desired.items():
            target = paths[n]
            fd, tmp = tempfile.mkstemp(dir=target.parent)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                os.chmod(tmp, stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644)
                os.replace(tmp, target)
            finally:
                Path(tmp).unlink(missing_ok=True)
    # JSON string quoting prevents a key from injecting a new log line or workflow command.
    lines = [f"Baseline: {BASELINE}; required Chinese keys: {baseline}",
             f"Upstream English leaves: {total}; translated: {total - len(missing)}; missing: {len(missing)}",
             "Overlay: already applied" if already else "Overlay: applied"]
    lines += ["English fallback: " + json.dumps(k, ensure_ascii=True) for k in missing]
    report = "\n".join(lines) + "\n"
    print(report, end="")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as f:
            f.write("\n<pre>" + html.escape(report) + "</pre>\n")


if __name__ == "__main__":
    try:
        apply(sys.argv[1])
    except (OSError, ValueError) as exc:
        sys.exit(f"overlay: {exc}")
