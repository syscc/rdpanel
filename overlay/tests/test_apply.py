"""Offline overlay contract tests: pass a clean, unpacked v0.17.1 source tree."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parents[1]
BASELINE_SHA256 = "96a96bd136e1382f3afe3d80e55c35eac1deaa86f3f6f3bf6a6994e13ec43b13"
BASELINE_COMMIT = "4d17c84a629b308a25a4b634d88b63889687ea2c"
BASELINE_KEYS = 1670
BASELINE_ENGLISH_LEAVES = 1707
PLURAL = re.compile(r"_(zero|one|two|few|many|other)$")


def leaves(tree, prefix=()):
    result = {}
    for key, value in tree.items():
        path = (*prefix, key)
        if isinstance(value, dict):
            result.update(leaves(value, path))
        else:
            result[path] = value
    return result


def baseline_keys(overlay):
    manifest = (overlay / "baseline-v0.17.1.keys").read_text(encoding="utf-8")
    if hashlib.sha256(manifest.encode()).hexdigest() != BASELINE_SHA256:
        raise AssertionError("frozen baseline key manifest changed")
    required = set(manifest.splitlines())
    if len(required) != BASELINE_KEYS:
        raise AssertionError(f"frozen baseline key count changed: {len(required)} != {BASELINE_KEYS}")
    chinese = {".".join(key) for key in leaves(json.loads((overlay / "zh.json").read_bytes()))}
    if required - chinese:
        raise AssertionError(f"missing frozen baseline Chinese keys: {sorted(required - chinese)!r}")
    return required


def report(log, source, overlay):
    match = re.search(r"Upstream English leaves: (\d+); translated: (\d+); missing: (\d+)", log)
    if match is None:
        raise AssertionError(f"missing overlay report: {log}")
    total, actual_translated, actual_missing = map(int, match.groups())
    english = leaves(json.loads((source / EN).read_bytes()))
    english.pop(("language", "zh"), None)
    chinese = leaves(json.loads((overlay / "zh.json").read_bytes()))
    expected_fallback = set()
    for key in english:
        lookup = (*key[:-1], PLURAL.sub("_other", key[-1]))
        if lookup not in chinese:
            expected_fallback.add(".".join(key))
    fallback = {json.loads(value) for value in re.findall(r"^English fallback: (.+)$", log, re.MULTILINE)}
    if total != len(english):
        raise AssertionError(f"English leaf count changed in report: {total} != {len(english)}")
    if actual_translated != total - actual_missing:
        raise AssertionError("translated count does not equal current catalog minus fallbacks")
    if actual_missing != len(expected_fallback) or fallback != expected_fallback:
        raise AssertionError(f"fallback accounting mismatch: report={fallback}, expected={expected_fallback}")
    if actual_translated + actual_missing != total:
        raise AssertionError("translated plus fallback leaves does not cover the current English catalog")
    return total, actual_translated, actual_missing


UPSTREAM = Path(sys.argv.pop(1)).resolve()
LOC = "web/src/i18n/locales/"


def upstream_commit():
    try:
        return subprocess.check_output(["git", "-C", str(UPSTREAM), "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None
EN, RU, ZH = (LOC + name + ".json" for name in ("en", "ru", "zh"))
INDEX, DOCS = "web/src/i18n/index.ts", "web/src/apidocs/page.ts"


class ApplyTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.tmp = Path(work.name)
        self.src = self.tmp / "unpacked source"
        self.overlay = self.tmp / "fork" / "overlay"
        self.summary = self.tmp / "summary"
        shutil.copytree(HERE, self.overlay)
        for name in (EN, RU, INDEX, DOCS):
            (self.src / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(UPSTREAM / name, self.src / name)

    def apply(self, error=None):
        proc = subprocess.run(["bash", self.overlay / "apply.sh", self.src],
                              env={**os.environ, "GITHUB_STEP_SUMMARY": str(self.summary)},
                              capture_output=True, text=True)
        if error is None:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        else:
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(error, proc.stderr)
        return proc.stdout

    def edit_json(self, path, fn):
        obj = json.loads(path.read_bytes())
        fn(obj)
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def test_baseline_and_reapplication(self):
        self.assertEqual(len(baseline_keys(self.overlay)), BASELINE_KEYS)
        stats = report(self.apply(), self.src, self.overlay)
        self.assertGreaterEqual(stats[1], BASELINE_ENGLISH_LEAVES)
        if upstream_commit() == BASELINE_COMMIT:
            self.assertEqual(stats, (BASELINE_ENGLISH_LEAVES, BASELINE_ENGLISH_LEAVES, 0))
        first = (self.src / ZH).read_bytes()
        second_log = self.apply()
        self.assertIn("already applied", second_log)
        self.assertEqual(report(second_log, self.src, self.overlay), stats)
        self.assertEqual(first, (self.src / ZH).read_bytes())
        zh = json.loads(first)
        self.assertEqual(zh["table"]["selected_other"], "已选择 {{count}} 项")
        self.assertNotIn("selected_one", zh["table"])

    def test_new_keys_fall_back_and_are_reported_individually(self):
        future = {"label": "New option", "rows_one": "{{count}} row", "rows_other": "{{count}} rows"}
        self.edit_json(self.src / EN, lambda en: en.update(future=future))
        log = self.apply()
        report(log, self.src, self.overlay)
        self.assertNotIn("future", json.loads((self.src / ZH).read_bytes()))
        self.assertEqual(json.loads((self.src / EN).read_bytes())["future"], future)
        for key in future:
            self.assertIn(f"future.{key}", log)
            self.assertIn(f"future.{key}", self.summary.read_text(encoding="utf-8"))

    def test_future_translation_can_be_added(self):
        self.edit_json(self.src / EN, lambda en: en["app"].update(future="New option"))
        self.edit_json(self.overlay / "zh.json", lambda zh: zh["app"].update(future="新选项"))
        report(self.apply(), self.src, self.overlay)
        self.assertEqual(json.loads((self.src / ZH).read_bytes())["app"]["future"], "新选项")

    def test_baseline_translation_cannot_be_removed(self):
        self.edit_json(self.overlay / "zh.json", lambda zh: zh["app"].pop("skipToContent"))
        self.apply("app.skipToContent")

    def test_truncated_baseline_manifest_is_rejected(self):
        (self.overlay / "baseline-v0.17.1.keys").write_text("app.title\n", encoding="utf-8")
        self.apply("invalid baseline key manifest")

    def test_chinese_plural_other_is_required(self):
        def wrong_plural(zh):
            zh["table"]["selected_one"] = zh["table"].pop("selected_other")
        self.edit_json(self.overlay / "zh.json", wrong_plural)
        self.apply("table.selected_other")

    def test_placeholder_and_component_changes_fail(self):
        self.edit_json(self.src / EN, lambda en: en["common"].update(typeToConfirm="Confirm {{changed}}"))
        self.apply("common.typeToConfirm")
        self.edit_json(self.src / EN, lambda en: en["common"].update(typeToConfirm="Confirm <0>{{text}}</0>"))
        self.apply("common.typeToConfirm")
        self.assertEqual((UPSTREAM / INDEX).read_bytes(), (self.src / INDEX).read_bytes())

    def test_existing_chinese_language_keys_are_not_overwritten(self):
        for lang in (EN, RU):
            with self.subTest(lang=lang):
                self.edit_json(self.src / lang, lambda catalog: catalog["language"].update(zh="已有中文"))
                self.apply("language.zh")
                self.assertEqual("已有中文", json.loads((self.src / lang).read_bytes())["language"]["zh"])
                shutil.copyfile(UPSTREAM / lang, self.src / lang)
        (self.src / ZH).write_text("{}", encoding="utf-8")
        self.apply("conflict")
        self.assertEqual("{}", (self.src / ZH).read_text(encoding="utf-8"))

    def test_incompatible_patch_leaves_checkout_untouched(self):
        (self.src / DOCS).write_text("export {};\n", encoding="utf-8")
        self.apply("incompatible")
        self.assertFalse((self.src / ZH).exists())
        self.assertEqual((UPSTREAM / INDEX).read_bytes(), (self.src / INDEX).read_bytes())

    def test_summary_escapes_keys_as_text(self):
        self.edit_json(self.src / EN, lambda en: en.update({"<new>": "New label"}))
        self.assertIn("<new>", self.apply())
        self.assertIn("&lt;new&gt;", self.summary.read_text(encoding="utf-8"))

    def test_source_symlinks_are_rejected_before_writing(self):
        before = (self.overlay / "zh.json").read_bytes()
        (self.src / ZH).symlink_to(self.overlay / "zh.json")
        self.apply("unsafe source path")
        self.assertEqual(before, (self.overlay / "zh.json").read_bytes())

    def test_invalid_summary_target_cannot_modify_checkout(self):
        self.summary.symlink_to(self.overlay / "zh.json")
        self.apply("step summary must be a regular file")
        self.assertFalse((self.src / ZH).exists())


if __name__ == "__main__":
    unittest.main()
