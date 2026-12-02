import unittest

from scripts.images import ARCHES, INDEX, Want, base_digest, decision, digest, encode, matches, platforms, promote

SHA = lambda c: c * 40
INDEX_DIGEST = lambda c: "sha256:" + c * 64


def image_index(want, revision="health-ui-v1", arches=ARCHES):
    return encode({"schemaVersion": 2, "mediaType": INDEX,
                   "manifests": [{"mediaType": "application/vnd.oci.image.manifest.v1+json",
                                  "digest": INDEX_DIGEST(c), "size": 100,
                                  "platform": {"os": "linux", "architecture": a}}
                                 for a, c in zip(arches, "abcdef")],
                   "annotations": {**want.labels, "io.github.syscc.rdpanel.verified": revision}})


class ImageDecisionTests(unittest.TestCase):
    def setUp(self):
        self.want = Want("v0.17.2", SHA("a"), INDEX_DIGEST("b"), INDEX_DIGEST("c"))
        self.good = image_index(self.want)

    def test_first_release_new_overlay_and_failed_health_rebuild(self):
        self.assertEqual(decision(self.want, None, None), "build")
        changed = Want(self.want.release, self.want.source, self.want.base, INDEX_DIGEST("d"))
        self.assertEqual(decision(changed, self.good, self.good), "build")
        bad_revision = image_index(self.want, "health-failed")
        self.assertEqual(decision(self.want, bad_revision, bad_revision), "build")

    def test_same_verified_version_and_latest_skips(self):
        self.assertTrue(matches(self.good, self.want))
        self.assertEqual(decision(self.want, self.good, self.good), "skip")

    def test_only_verified_version_with_stale_latest_repairs_latest(self):
        old = image_index(Want("v0.17.1", SHA("d"), INDEX_DIGEST("e"), INDEX_DIGEST("c")))
        self.assertEqual(decision(self.want, self.good, None), "repair")
        self.assertEqual(decision(self.want, self.good, old), "repair")

    def test_never_downgrades_or_replaces_unknown_latest(self):
        newer = image_index(Want("v0.17.3", SHA("d"), INDEX_DIGEST("e"), INDEX_DIGEST("c")))
        with self.assertRaises(ValueError):
            decision(self.want, self.good, newer)
        unknown = encode({"schemaVersion": 2, "mediaType": INDEX, "manifests": [], "annotations": {}})
        with self.assertRaises(ValueError):
            decision(self.want, self.good, unknown)

    def test_rejects_single_arch_duplicates_and_foreign_platforms(self):
        def descriptor(arch, suffix):
            return {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": INDEX_DIGEST(suffix),
                    "size": 1, "platform": {"os": "linux", "architecture": arch}}
        for descriptors in ([descriptor("amd64", "a")], [descriptor("amd64", "a"), descriptor("amd64", "b")],
                            [descriptor("amd64", "a"), descriptor("arm64", "a")],
                            [descriptor("amd64", "a"), descriptor("windows", "b")]):
            with self.subTest(descriptors=descriptors), self.assertRaises(ValueError):
                platforms({"schemaVersion": 2, "mediaType": INDEX, "manifests": descriptors})

    def test_publication_failure_never_moves_latest(self):
        old = image_index(Want("v0.17.1", SHA("d"), INDEX_DIGEST("e"), INDEX_DIGEST("c")))
        existing = {"version": None, "latest": old}
        writes = []
        def put(tag, raw):
            writes.append(tag)
            if tag == self.want.tag:
                raise RuntimeError("registry denied version tag")
            existing[tag] = raw
        with self.assertRaises(RuntimeError):
            promote(self.want, True, read=lambda _, tag, probe=False: existing.get(tag), guard=lambda _: None,
                    upload=lambda _: self.good, write=put)
        self.assertEqual(writes, [self.want.tag])
        self.assertIs(existing["latest"], old)

    def test_failed_or_missing_build_does_not_promote(self):
        old = image_index(Want("v0.17.1", SHA("d"), INDEX_DIGEST("e"), INDEX_DIGEST("c")))
        existing = {"version": None, "latest": old}
        writes = []
        def fail(_): raise RuntimeError("upload failed")
        with self.assertRaises(ValueError):
            promote(self.want, False, read=lambda _, tag, probe=False: existing.get(tag), guard=lambda _: None,
                    upload=fail, write=lambda *args: writes.append(args))
        with self.assertRaises(RuntimeError):
            promote(self.want, True, read=lambda _, tag, probe=False: existing.get(tag), guard=lambda _: None,
                    upload=fail, write=lambda *args: writes.append(args))
        self.assertEqual(writes, [])
        self.assertIs(existing["latest"], old)

    def test_rechecks_upstream_before_latest_repair(self):
        old = image_index(Want("v0.17.1", SHA("d"), INDEX_DIGEST("e"), INDEX_DIGEST("c")))
        existing = {self.want.tag: self.good, "latest": old}
        calls = []
        def guard(_):
            calls.append("guard")
            if len(calls) == 2:
                raise RuntimeError("new upstream stable release found")
        with self.assertRaises(RuntimeError):
            promote(self.want, False, read=lambda _, tag, probe=False: existing.get(tag), guard=guard,
                    upload=lambda _: self.good, write=lambda tag, raw: existing.__setitem__(tag, raw))
        self.assertIs(existing["latest"], old)

    def test_partial_release_retries_latest_without_building_or_overwriting_old_version(self):
        old = Want('v0.17.1', SHA('e'), INDEX_DIGEST('f'), INDEX_DIGEST('c'))
        previous = image_index(old)
        tags = {old.tag: previous, 'latest': previous}
        writes = []
        read = lambda _, tag, probe=False: tags.get(tag)
        def put(tag, raw):
            writes.append(tag)
            if tag == 'latest' and writes.count('latest') == 1:
                raise RuntimeError('interrupted after version push')
            tags[tag] = raw
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            promote(self.want, True, read, lambda _: None, lambda _: self.good, put)
        self.assertEqual(tags, {old.tag: previous, 'latest': previous, self.want.tag: self.good})
        promote(self.want, False, read, lambda _: None, lambda _: self.fail('repair rebuilt'), put)
        self.assertEqual(writes, [self.want.tag, 'latest', 'latest'])
        self.assertEqual(tags, {old.tag: previous, 'latest': self.good, self.want.tag: self.good})
        self.assertEqual(decision(self.want, tags[self.want.tag], tags['latest']), 'skip')
        self.assertEqual(decision(self.want, self.good, self.good, lambda *args: False), 'build')

    def test_no_tags_on_transient_hub_errors(self):
        import subprocess
        from unittest.mock import patch
        from scripts.images import HUB, manifest
        for error in (b'rate exceeded [http 429]', b'connection reset', b'forbidden [http 403]'):
            with self.subTest(error=error), patch('subprocess.run', return_value=subprocess.CompletedProcess([], 1, b'', error)):
                with self.assertRaises(RuntimeError):
                    manifest(HUB, 'latest', probe=True)

    def test_upstream_requires_release_and_latest_indexes_with_both_arches(self):
        calls = []
        result = base_digest("v0.17.2", lambda _repo, ref: calls.append(ref) or self.good)
        self.assertEqual(result, digest(self.good))
        self.assertEqual(calls, ["0.17.2", "latest"])
        self.assertIsNone(base_digest("v0.17.2", lambda _repo, ref: self.good if ref == "0.17.2" else None))
        amd64 = image_index(self.want, arches=("amd64",))
        self.assertIsNone(base_digest("v0.17.2", lambda _repo, ref: amd64))


if __name__ == "__main__":
    unittest.main()
