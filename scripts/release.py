"""Trusted release discovery and FF-only fork synchronization. No upstream checkout."""

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

FORK = "https://github.com/syscc/rdpanel.git"
UPSTREAM = "https://github.com/bropines/rdpanel.git"
API = "https://api.github.com/repos/bropines/rdpanel/releases"
STATE = ".sync/release.json"
INPUTS = (".github/workflows", "Dockerfile", "overlay", "scripts", "tests")
STABLE = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(*args, cwd=None):
    return subprocess.check_output(["git", *args], cwd=cwd).decode().strip()


def sha(value):
    require(re.fullmatch("[0-9a-f]{40}", value), "expected a full Git object ID")
    return value


def version(tag):
    m = STABLE.fullmatch(tag)
    require(m, "not a stable vMAJOR.MINOR.PATCH tag")
    return tuple(map(int, m.groups()))


def note(message):
    print(message, flush=True)
    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(path, "a") as out:
            print(message + "\n", file=out)


def outputs(**values):
    if path := os.getenv("GITHUB_OUTPUT"):
        with open(path, "a") as out:
            for name, value in values.items():
                require("\n" not in value and "\r" not in value, "multiline job output")
                print(f"{name}={value}", file=out)
    else:
        print(json.dumps(values, sort_keys=True))


def github(suffix):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "syscc-rdpanel-zh"}
    if token := os.getenv("GH_API_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    with urlopen(Request(API + suffix, headers=headers), timeout=30) as response:
        return json.load(response)


def latest_release(get=github):
    def stable(r):
        return (r.get("draft") is False and r.get("prerelease") is False
                and r.get("published_at") and STABLE.fullmatch(r["tag_name"]))

    try:
        latest = get("/latest")
        if stable(latest):
            return latest["tag_name"]
    except HTTPError as exc:
        if exc.code != 404:
            raise
    # A publisher can designate an `edge` release as latest. Ignore it, not the
    # entire stable channel. Use publication time, not the ordering of Git tags.
    best = None
    page = 1
    while True:
        items = get(f"?per_page=100&page={page}")
        for item in items:
            if stable(item) and (best is None or item["published_at"] > best["published_at"]):
                best = item
        if len(items) < 100:
            return best["tag_name"] if best else None
        page += 1


def snapshot(tag, upstream=UPSTREAM):
    version(tag)
    ref = "refs/tags/" + tag
    refs = {name: sha(oid) for oid, name in (line.split("\t") for line in
            git("ls-remote", upstream, "refs/heads/main", ref, ref + "^{}").splitlines())}
    tag_sha = refs.get(ref + "^{}") or refs.get(ref)
    require(tag_sha and refs.get("refs/heads/main"), "upstream release tag or main is missing")
    return {"release": tag, "tag_sha": tag_sha, "main_sha": refs["refs/heads/main"]}


def fingerprint(ref, cwd=None):
    data = subprocess.check_output(["git", "ls-tree", "-rz", ref, "--", *INPUTS], cwd=cwd)
    return "sha256:" + hashlib.sha256(data).hexdigest()


def live_head(fork=FORK, cwd=None):
    git("fetch", "--quiet", "--no-tags", fork, "refs/heads/zh-cn", cwd=cwd)
    live = sha(git("rev-parse", "FETCH_HEAD", cwd=cwd))
    git("merge-base", "--is-ancestor", "HEAD", live, cwd=cwd)
    require(fingerprint(live, cwd=cwd) == fingerprint("HEAD", cwd=cwd), "zh-cn build inputs changed; run the current revision")
    return live


def needs_sync(previous, current):
    if previous is None:
        return True
    sha(previous["tag_sha"])
    sha(previous["main_sha"])
    old, new = version(previous["release"]), version(current["release"])
    require(new >= old, "refusing a release older than the successful main sync")
    if new == old:
        require(previous["tag_sha"] == current["tag_sha"], "published Git tag moved")
        return False
    return True


def read_state(ref, cwd=None):
    return json.loads(git("show", f"{ref}:{STATE}", cwd=cwd))


def current_release(expected):
    tag = latest_release()
    require(tag == expected["release"], "latest upstream stable release changed")
    current = snapshot(tag)
    require(current["tag_sha"] == expected["tag_sha"], "release tag commit changed")
    return current


def synchronize(current, fork=FORK, upstream=UPSTREAM, cwd=None):
    live = live_head(fork, cwd=cwd)
    if not needs_sync(read_state(live, cwd=cwd), current):
        note("Release already synchronized; not following subsequent upstream/main changes.")
        return
    target = sha(current["main_sha"])
    tag_ref = "refs/tags/" + current["release"]
    git("fetch", "--quiet", "--no-tags", upstream,
        "refs/heads/main:refs/remotes/upstream/main",
        f"{tag_ref}:refs/tags/upstream-release-{current['release']}", cwd=cwd)
    for commit in (target, current["tag_sha"]):
        require(git("cat-file", "-t", commit, cwd=cwd) == "commit", "expected a Git commit")
    upstream_main = sha(git("rev-parse", "refs/remotes/upstream/main", cwd=cwd))
    require(subprocess.run(["git", "merge-base", "--is-ancestor", target, upstream_main], cwd=cwd).returncode == 0
            and sha(git("rev-parse", f"refs/tags/upstream-release-{current['release']}^{{commit}}", cwd=cwd)) == current["tag_sha"],
            "captured main SHA or release tag is no longer upstream history")
    git("fetch", "--quiet", "--no-tags", fork, "refs/heads/main", cwd=cwd)
    old_main = sha(git("rev-parse", "FETCH_HEAD", cwd=cwd))
    require(subprocess.run(["git", "merge-base", "--is-ancestor", old_main, target], cwd=cwd).returncode == 0,
            "fork/main is ahead or diverged; no merge, force, or state update")

    # Build the state commit on the live localization branch (which can contain
    # documentation/state-only commits since the triggering SHA). No checkout of main.
    git("switch", "--quiet", "--detach", live, cwd=cwd)
    state = Path(cwd or ".") / STATE
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(current, indent=2) + "\n")
    git("add", "--", STATE, cwd=cwd)
    git("-c", "user.name=github-actions[bot]", "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com", "commit", "--quiet",
        "-m", "chore(sync): " + current["release"], cwd=cwd)
    auth = os.environ.copy()
    if "SYNC_TOKEN" in os.environ:
        require(fork == FORK, "sync credentials are only for syscc/rdpanel")
        import base64
        auth["GIT_CONFIG_COUNT"] = "1"
        auth["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
        auth["GIT_CONFIG_VALUE_0"] = "AUTHORIZATION: basic " + base64.b64encode(
            ("x-access-token:" + os.environ["SYNC_TOKEN"]).encode()).decode()
    # Both refspecs are non-force. Concurrent changes and branch/workflow
    # protection rejection leave BOTH refs alone, including the sync marker.
    subprocess.run(["git", "push", "--atomic", fork, target + ":refs/heads/main", "HEAD:refs/heads/zh-cn"],
                   cwd=cwd, env=auth, check=True)
    note(f"FF sync {current['release']}: fork/main `{old_main}` → `{target}`; release `{current['tag_sha']}`.")


def main():
    command, *args = sys.argv[1:]
    if command == "discover":
        live = live_head()
        tag = latest_release()
        if not tag:
            note("No published stable release. No refs or images changed.")
            outputs(release="")
            return
        current = snapshot(tag)
        sync = needs_sync(read_state(live), current)
        note(f"{tag}: tag `{current['tag_sha']}`, captured upstream/main `{current['main_sha']}`.")
        outputs(**current, tree=fingerprint(live), sync=str(sync).lower())
    elif command == "sync":
        release, tag_sha, main_sha = args
        expected = dict(release=release, tag_sha=tag_sha, main_sha=main_sha)
        current_release(expected)
        synchronize(expected)
    else:
        raise ValueError("expected discover or sync")


if __name__ == "__main__":
    main()
