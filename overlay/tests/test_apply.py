"""Contract tests for the locale-only overlay."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
EN = Path("web/src/i18n/locales/en.json")
ZH = Path("web/src/i18n/locales/zh.json")


def leaves(tree, prefix=()):
    for key, value in tree.items():
        if not prefix and key == "meta":
            continue
        path = (*prefix, key)
        if isinstance(value, dict):
            yield from leaves(value, path)
        else:
            yield path, value


def report(log):
    match = re.search(r"Upstream English leaves: (\d+); translated: (\d+); missing: (\d+)", log)
    if match is None:
        raise AssertionError(f"missing overlay report: {log}")
    return tuple(map(int, match.groups()))


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.src = self.root / "upstream"
        self.overlay = self.root / "overlay"
        self.summary = Path(tempfile.mkstemp(prefix="rdpanel-overlay-summary.")[1])
        self.src.joinpath(EN).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(UPSTREAM / EN, self.src / EN)
        if (UPSTREAM / ZH).exists():
            self.src.joinpath(ZH).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(UPSTREAM / ZH, self.src / ZH)
        shutil.copytree(HERE, self.overlay)

    def apply(self):
        return subprocess.run(
            ["bash", self.overlay / "apply.sh", self.src],
            env=dict(os.environ),
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def test_first_and_second_application_are_idempotent(self):
        english_before = (self.src / EN).read_bytes()
        first = self.apply()
        self.assertIn("Overlay: applied", first)
        self.assertEqual(report(first)[0], len(list(leaves(json.loads((self.src / EN).read_bytes())))))
        first_zh = (self.src / ZH).read_bytes()
        catalog = json.loads(first_zh)
        self.assertEqual(catalog["meta"]["name"], "简体中文")
        self.assertEqual(catalog["meta"]["htmlLang"], "zh-Hans")
        self.assertEqual(catalog["meta"]["name"], "简体中文")
        self.assertEqual(english_before, (self.src / EN).read_bytes())

        second = self.apply()
        self.assertIn("Overlay: already applied", second)
        self.assertEqual(first_zh, (self.src / ZH).read_bytes())

    def test_upstream_locale_is_merged_without_source_code_changes(self):
        before = (self.src / EN).read_bytes()
        self.apply()
        after = json.loads((self.src / ZH).read_bytes())
        overlay = json.loads((self.overlay / "zh.json").read_bytes())
        self.assertEqual(after["app"]["title"], overlay["app"]["title"])
        self.assertEqual(before, (self.src / EN).read_bytes())
        self.assertFalse((self.src / "web/src/i18n/index.ts").exists())


if __name__ == "__main__":
    if len(os.sys.argv) not in (2, 3) or (len(os.sys.argv) == 3 and os.sys.argv[2] != "-v"):
        raise SystemExit("Usage: python3 -I overlay/tests/test_apply.py UPSTREAM_DIR")
    UPSTREAM = Path(os.sys.argv[1]).resolve(strict=True)
    unittest.main(argv=[os.sys.argv[0]] + (["-v"] if len(os.sys.argv) == 3 else []))
