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
PATCH_CODE = CODE + (
    "api/openapi.yaml",
    "internal/adminapi/auth_email.go",
    "internal/adminapi/auth_email_test.go",
    "internal/adminapi/auth_security.go",
    "internal/adminapi/auth_test.go",
    "internal/db/db_test.go",
    "internal/db/migrations/00024_locale_zh.sql",
    "internal/db/migrations_pg/00024_locale_zh.sql",
    "internal/mail/mail_test.go",
    "internal/mail/templates.go",
    "web/src/api/schema.d.ts",
    LOCALES + "en.json",
    LOCALES + "ru.json",
    "web/src/mocks/data.ts",
    "web/src/pages/EmailSettingsCard.tsx",
    "web/src/pages/my/EmailSection.tsx",
    "web/src/pages/server/Strategies.tsx",
    "web/src/pages/webclient/WebClientPage.tsx",
)
NEW_PATCH_FILES = {
    "internal/db/migrations/00024_locale_zh.sql",
    "internal/db/migrations_pg/00024_locale_zh.sql",
}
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
    # Preserve overlay-only keys used by dependency UI overrides and explicit
    # fallback strings. They are absent from the upstream English catalog.
    for key, text in zh.items():
        if key in en:
            continue
        node = result
        for k in key[:-1]:
            node = node.setdefault(k, {})
        node[key[-1]] = text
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
        for name in PATCH_CODE:
            p = stage / name
            p.parent.mkdir(parents=True, exist_ok=True)
            if original.get(name) is not None:
                p.write_bytes(original[name])
        env = {"PATH": os.environ["PATH"], "HOME": str(stage), "LC_ALL": "C",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CEILING_DIRECTORIES": str(stage.parent)}

        def git_patch(patch, *flags):
            return subprocess.run(["git", "apply", "--no-index", *flags, str(HERE / "patches" / patch)],
                                  cwd=stage, env=env, capture_output=True).returncode

        i18n_forward = git_patch("i18n.patch", "--check") == 0
        i18n_reverse = git_patch("i18n.patch", "--check", "--reverse") == 0
        if i18n_forward == i18n_reverse:
            raise ValueError("incompatible or partially applied i18n patch")
        if i18n_forward and git_patch("i18n.patch"):
            raise ValueError("cannot apply i18n patch")

        source_names = tuple(name for name in PATCH_CODE if name not in NEW_PATCH_FILES and name not in CODE)
        source_present = any(original.get(name) is not None for name in source_names)
        source_ready = all((stage / name).exists() for name in source_names)
        if source_present and not source_ready:
            raise ValueError("incompatible or partially applied source patch")
        source_forward = source_reverse = False
        if source_ready:
            source_forward = git_patch("source.patch", "--check") == 0
            source_reverse = git_patch("source.patch", "--check", "--reverse") == 0
            if source_forward == source_reverse:
                raise ValueError("incompatible or partially applied source patch")
            if source_forward and git_patch("source.patch"):
                raise ValueError("cannot apply source patch")
        return ({name: (stage / name).read_bytes() for name in PATCH_CODE if (stage / name).exists()},
                {"i18n_already": i18n_reverse, "source_available": source_ready,
                 "source_already": source_reverse})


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
    for n in PATCH_CODE:
        if n not in paths and (root / n).parent.is_dir():
            paths[n] = source_file(root, n)
    for n in NEW_PATCH_FILES:
        if n not in paths:
            paths[n] = root / n
    original = {n: p.read_bytes() if p.exists() else None for n, p in paths.items()}
    for n in (*CODE, LOCALES + "en.json", LOCALES + "ru.json"):
        if original[n] is None:
            raise ValueError(f"missing upstream file: {n}")
    source_available = all(original.get(n) is not None for n in PATCH_CODE if n not in NEW_PATCH_FILES)
    patch_original = original if source_available else {n: original[n] for n in CODE}
    desired, patch_state = patched(patch_original)
    i18n_already = patch_state["i18n_already"]
    complete = i18n_already and (patch_state["source_already"] if patch_state["source_available"] else True)
    en_source = desired.get(LOCALES + "en.json", original[LOCALES + "en.json"])
    en = json.loads(en_source, object_pairs_hook=members)
    ru = json.loads(desired.get(LOCALES + "ru.json", original[LOCALES + "ru.json"]), object_pairs_hook=members)
    new_zh = json.loads((HERE / "zh.json").read_bytes(), object_pairs_hook=members)
    zh, missing, total, baseline = render(en, new_zh)
    desired[LOCALES + "zh.json"], desired[TEST] = encode(zh), (HERE / "tests/zh-overlay.test.tsx").read_bytes()
    for n in (LOCALES + "zh.json", TEST):
        if (complete and original[n] != desired[n]) or (not complete and original[n] is not None):
            raise ValueError(f"upstream conflict or partial overlay: {n}")
    for lang, catalog in (("en", en), ("ru", ru)):
        labels = catalog.get("language")
        original_catalog = json.loads(original[LOCALES + lang + ".json"], object_pairs_hook=members)
        original_labels = original_catalog.get("language")
        if not isinstance(labels, dict) or not {"en", "ru"}.issubset(labels):
            raise ValueError(f"incompatible {lang} language menu")
        if not complete and isinstance(original_labels, dict) and "zh" in original_labels:
            raise ValueError(f"upstream conflict or partial overlay: {lang}:language.zh")
        if complete and labels.get("zh") != "简体中文":
            raise ValueError(f"upstream conflict or partial overlay: {lang}:language.zh")
        if not complete and "zh" not in labels:
            labels["zh"] = "简体中文"
            desired[LOCALES + lang + ".json"] = encode(catalog)

    # Preflight is complete. Replace files rather than following hard links on writes.
    if not complete:
        for n, data in desired.items():
            target = paths[n]
            target.parent.mkdir(parents=True, exist_ok=True)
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
             "Overlay: already applied" if complete else "Overlay: applied"]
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
