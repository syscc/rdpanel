import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import images
from scripts.build import verify_runtime


def blob(layout, media_type, obj):
    raw = images.encode(obj)
    d = images.digest(raw)
    path = layout / 'blobs' / 'sha256' / d[7:]
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(raw)
    return dict(mediaType=media_type, digest=d, size=len(raw))


def entry(layout, desc):
    (layout / 'oci-layout').write_text('{"imageLayoutVersion":"1.0.0"}')
    (layout / 'index.json').write_bytes(images.encode(dict(schemaVersion=2, mediaType=images.INDEX, manifests=[desc])))


def fixture(layout, arch, want):
    config = dict(os='linux', architecture=arch, config={'Labels': want.labels}, rootfs=dict(type='layers', diff_ids=[]))
    config_desc = blob(layout, 'application/vnd.oci.image.config.v1+json', config)
    descriptor = blob(layout, images.MANIFEST, dict(schemaVersion=2, mediaType=images.MANIFEST, config=config_desc, layers=[]))
    entry(layout, descriptor)
    return descriptor


class Artifacts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.base = self.root / 'base'
        idx = dict(schemaVersion=2, mediaType=images.INDEX, annotations={'org.opencontainers.image.title': 'fixture'}, manifests=[])
        desc = blob(self.base, images.INDEX, idx)
        entry(self.base, desc)
        self.want = images.Want('v0.17.2', '1' * 40, desc['digest'], images.digest(b'fixture overlay'))
        self.artifacts = self.root / 'artifacts'
        for arch in images.ARCHES:
            fixture(self.artifacts / ('panel-' + arch), arch, self.want)

    def test_wrong_arch_identity_or_manifest_digest_is_not_eligible(self):
        layout = self.artifacts / 'panel-amd64'
        with self.assertRaisesRegex(ValueError, 'architecture'):
            images.artifact(layout, 'arm64', self.want)
        wrong = images.Want(self.want.release, self.want.source, self.want.base, images.digest(b'new overlay'))
        with self.assertRaisesRegex(ValueError, 'inputs'):
            images.artifact(layout, 'amd64', wrong)
        d = images.artifact(layout, 'amd64', self.want)['digest']
        (layout / 'blobs' / 'sha256' / d[7:]).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'bytes'):
            images.artifact(layout, 'amd64', self.want)

    def test_runtime_metadata_and_all_base_layers_are_preserved(self):
        cfg = {'Entrypoint': ['/init'], 'Healthcheck': {'Test': ['CMD', '/usr/libexec/rdpanel/healthcheck']},
               'Labels': {'org.opencontainers.image.licenses': 'MIT AND AGPL-3.0-only'}}
        base = {'config': cfg, 'rootfs': {'diff_ids': ['base']}}
        built = {'config': {**cfg, 'Labels': {**cfg['Labels'], **self.want.labels}}, 'rootfs': {'diff_ids': ['base','panel']},
                 'os':'linux', 'architecture':'amd64'}
        verify_runtime(base, built, self.want, 'amd64')
        built['rootfs'] = {'diff_ids': ['different', 'panel']}
        with self.assertRaisesRegex(ValueError, 'layer'):
            verify_runtime(base, built, self.want, 'amd64')

    @unittest.skipUnless(shutil.which('regctl'), 'install regctl to exercise the real offline OCI registry transport')
    def test_real_registry_client_copies_both_images_and_promotes_byte_identical_index(self):
        hub = self.root / 'hub'
        def get(repo, tag, probe=False):
            idx = hub / 'index.json'
            if not idx.exists() or not any(x.get('annotations', {}).get('org.opencontainers.image.ref.name') == tag
                    for x in json.loads(idx.read_text())['manifests']):
                return None
            return subprocess.check_output(['regctl', 'manifest', 'get', repo+':'+tag, '--format', 'raw-body'])
        # All registry references are OCI directories. No daemon, account or network is used.
        with patch.object(images, 'HUB', 'ocidir://'+str(hub)), patch.object(images, 'BASE', 'ocidir://'+str(self.base)), \
                patch.dict(os.environ, ARTIFACTS=str(self.artifacts), DOCKER_CONFIG=str(self.root/'empty'),
                           REGCTL_CONFIG=str(self.root/'anonymous.json')):
            images.promote(self.want, True, get, lambda _: None, images.stage, images.put, images.verified_children)
            version = get(images.HUB, self.want.tag)
            self.assertEqual(version, get(images.HUB, 'latest'))
            self.assertTrue(images.verified_children(self.want, version))
            self.assertIsNone(get(images.HUB, 'zh-cn'))
            self.assertEqual(json.loads(version)['annotations']['org.opencontainers.image.title'], 'fixture')
