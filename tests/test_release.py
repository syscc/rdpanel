import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import release


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, "-c", "user.name=Fixture", "-c",
                                    "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                                    "-c", "tag.gpgSign=false", *args], text=True).strip()


def commit(repo, name, text):
    p = repo / name
    p.parent.mkdir(exist_ok=True, parents=True)
    p.write_text(text)
    git(repo, "add", "--", name)
    git(repo, "commit", "-qm", name)
    return git(repo, "rev-parse", "HEAD")


class Channel(unittest.TestCase):
    def test_published_stable_only(self):
        def item(tag, date, **kw):
            return dict(dict(tag_name=tag, published_at=date, draft=False, prerelease=False), **kw)
        stable = item('v1.2.0', '2026-03-03')
        edge = item('edge', '2026-04-01')
        items = [edge, item('v9.0.0', '2026-03-30', draft=True), item('v3.0.0', '2026-03-04', prerelease=True),
                 item('v7.0.0-rc.1', '2026-03-31'), item('v1.1.0', '2026-03-01'), stable]
        self.assertEqual(release.latest_release(lambda path: edge if path == '/latest' else items), 'v1.2.0')
        self.assertEqual(release.latest_release(lambda _: stable), 'v1.2.0')
        self.assertIsNone(release.latest_release(lambda path: edge if path == '/latest' else [edge]))

    def test_downgrade_and_retag_are_not_updates(self):
        state = dict(release='v1.2.1', tag_sha='a' * 40, main_sha='b' * 40)
        for changed in (dict(state, tag_sha='c' * 40), dict(state, release='v1.2.0')):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                release.needs_sync(state, changed)


class Sync(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.up, self.cn, self.fork = (root / n for n in ('upstream', 'localization', 'fork.git'))
        git(root, 'init', '-q', '-b', 'main', str(self.up))
        git(root, 'init', '-q', '-b', 'zh-cn', str(self.cn))
        git(root, 'init', '-q', '--bare', '-b', 'main', str(self.fork))
        self.tag_sha = commit(self.up, 'README', 'release')
        git(self.up, 'tag', '-a', 'v1.0.0', '-m', 'annotated stable release')
        git(self.up, 'push', '-q', str(self.fork), 'HEAD:refs/heads/main')
        self.main_sha = commit(self.up, 'README', 'post-release main')
        commit(self.cn, 'overlay/input', 'fixture, not a product translation')
        self.root = commit(self.cn, release.STATE, 'null\n')
        git(self.cn, 'push', '-q', str(self.fork), 'HEAD:refs/heads/zh-cn')
        self.first = release.snapshot('v1.0.0', self.up)

    def sync(self, snap):
        release.synchronize(snap, str(self.fork), str(self.up), cwd=self.cn)

    def remote(self, branch):
        return git(self.fork, 'rev-parse', 'refs/heads/' + branch)

    def test_captured_main_not_release_or_later_tip(self):
        self.assertEqual(self.first, dict(release='v1.0.0', tag_sha=self.tag_sha, main_sha=self.main_sha))
        self.assertNotEqual(self.tag_sha, self.main_sha)
        commit(self.up, 'README', 'advanced after snapshot')
        self.sync(self.first)
        self.assertEqual(self.remote('main'), self.main_sha)
        self.assertEqual(json.loads(git(self.fork, 'show', 'zh-cn:' + release.STATE)), self.first)
        self.assertEqual(release.fingerprint(self.root, self.cn), release.fingerprint('HEAD', self.cn))
        marker = self.remote('zh-cn')
        self.sync(release.snapshot('v1.0.0', self.up))
        self.assertEqual((self.remote('main'), self.remote('zh-cn')), (self.main_sha, marker))
        git(self.up, 'tag', 'v1.0.1')  # lightweight tag also peels to a commit
        new = release.snapshot('v1.0.1', self.up)
        self.sync(new)
        self.assertEqual(self.remote('main'), new['main_sha'])
        self.assertEqual(json.loads(git(self.fork, 'show', 'zh-cn:' + release.STATE)), new)

    def test_already_at_target_is_a_success(self):
        git(self.up, 'push', '-q', str(self.fork), 'HEAD:refs/heads/main')
        self.sync(self.first)
        self.assertEqual(self.remote('main'), self.main_sha)
        self.assertNotEqual(self.remote('zh-cn'), self.root)

    def test_main_divergence_does_not_write_either_ref(self):
        side = self.cn.parent / 'fork-main'
        git(self.cn.parent, 'clone', '-q', str(self.fork), str(side))
        own = commit(side, 'fork-only', 'keep this')
        git(side, 'push', '-q', 'origin', 'HEAD:refs/heads/main')
        with self.assertRaisesRegex(ValueError, 'diverged'):
            self.sync(self.first)
        self.assertEqual((self.remote('main'), self.remote('zh-cn')), (own, self.root))

    def test_remote_protection_rejects_atomic_state_commit(self):
        hook = self.fork / 'hooks/update'
        hook.write_text('#!/bin/sh\n[ "$1" != refs/heads/main ]\n')
        hook.chmod(0o755)
        with self.assertRaises(subprocess.CalledProcessError):
            self.sync(self.first)
        self.assertEqual((self.remote('main'), self.remote('zh-cn')), (self.tag_sha, self.root))

    def test_stale_build_code_rejected_but_documentation_and_state_not_hashed(self):
        docs = commit(self.cn, 'README.md', 'docs only')
        git(self.cn, 'push', '-q', str(self.fork), 'HEAD:refs/heads/zh-cn')
        git(self.cn, 'switch', '-q', '--detach', self.root)
        self.assertEqual(release.live_head(str(self.fork), self.cn), docs)
        git(self.cn, 'switch', '-q', '--detach', docs)
        new = commit(self.cn, 'overlay/input', 'different localization')
        git(self.cn, 'push', '-q', str(self.fork), 'HEAD:refs/heads/zh-cn')
        git(self.cn, 'switch', '-q', '--detach', self.root)
        self.assertNotEqual(release.fingerprint(self.root, self.cn), release.fingerprint(new, self.cn))
        with self.assertRaisesRegex(ValueError, 'inputs changed'):
            self.sync(self.first)
