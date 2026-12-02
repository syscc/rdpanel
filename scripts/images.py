"""Decide from registry contents, stage tested OCI blobs, then promote exact index bytes."""

import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from .release import current_release, fingerprint, live_head, needs_sync, note, outputs, read_state, require, sha, version

BASE = "ghcr.io/bropines/rdpanel"
HUB = "docker.io/syscc/rdpanel"
INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
INDEX_TYPES = (INDEX, "application/vnd.docker.distribution.manifest.list.v2+json")
IMAGE_TYPES = (MANIFEST, "application/vnd.docker.distribution.manifest.v2+json")
ARCHES = ("amd64", "arm64")
PREFIX = "io.github.syscc.rdpanel."
VERIFIED = PREFIX + "verified"


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def checked(value):
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", value), "invalid sha256 digest")
    return value


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


@dataclass(frozen=True)
class Want:
    release: str
    source: str
    base: str
    tree: str

    def __post_init__(self):
        version(self.release)
        sha(self.source)
        checked(self.base)
        checked(self.tree)

    @property
    def tag(self):
        return self.release[1:] + "-zh-cn"

    @property
    def labels(self):
        return {PREFIX + k: v for k, v in vars(self).items()}

    @classmethod
    def from_env(cls):
        return cls(os.environ['RELEASE'], os.environ['TAG_SHA'], os.environ['BASE_DIGEST'], os.environ['TREE'])


def public_repo_absent():
    try:
        with urlopen("https://hub.docker.com/v2/namespaces/syscc/repositories/rdpanel", timeout=30) as response:
            details = json.load(response)
            require(details.get("name") == "rdpanel" and details.get("namespace") == "syscc"
                    and details.get("is_private") is False,
                    "Docker Hub syscc/rdpanel must be a public repository")
            return False
    except HTTPError as exc:
        if exc.code == 404:
            return True
        raise


def manifest(repo, tag, *, probe=False):
    ref = repo + ":" + tag
    p = subprocess.run(["regctl", "manifest", "get", ref, "--format", "raw-body"], capture_output=True)
    if p.returncode == 0:
        return p.stdout
    err = p.stderr.decode(errors="replace").strip()
    if "[http 404]" in err and any(s in err for s in ("MANIFEST_UNKNOWN", "NAME_UNKNOWN")):
        return None
    # Docker Hub returns 401, not MANIFEST_UNKNOWN, before a repository is
    # created. An anonymous + public-API 404 may schedule a build but NEVER
    # authorizes a tag write. After staging by digest require a real registry read.
    if repo == HUB and probe and err.endswith("unauthorized") and public_repo_absent():
        return None
    raise RuntimeError(f"cannot inspect {ref}: {err}")


def platforms(index, *, upstream=False):
    require(index.get("schemaVersion") == 2 and index.get("mediaType") in INDEX_TYPES, "not a multi-arch index")
    found = {}
    for entry in index["manifests"]:
        p = entry.get("platform", {})
        if upstream and p.get("os") == "unknown" and p.get("architecture") == "unknown":
            continue  # BuildKit attestations, not runnable architectures
        arch = p.get("architecture")
        if upstream and (p.get("os") != "linux" or arch not in ARCHES):
            continue
        require(p.get("os") == "linux" and arch in ARCHES and arch not in found
                and entry["mediaType"] in IMAGE_TYPES and entry["size"] > 0, "invalid platform descriptor")
        found[arch] = checked(entry["digest"])
    require(set(found) == set(ARCHES) and len(set(found.values())) == len(ARCHES), "both Linux architectures required")
    return found


def base_digest(tag, get=manifest):
    v = get(BASE, tag[1:])
    latest = get(BASE, "latest")
    if not v or v != latest:
        return None
    try:
        platforms(json.loads(v), upstream=True)
    except (KeyError, ValueError, TypeError):
        return None
    return digest(v)


def matches(raw, want):
    if raw is None:
        return False
    idx = json.loads(raw)
    marks = idx.get("annotations", {})
    if marks.get(VERIFIED) != "health-ui-v1" or any(marks.get(k) != v for k, v in want.labels.items()):
        return False
    try:
        platforms(idx)
    except (KeyError, ValueError, TypeError):
        return False
    return True


def verified_children(want, raw):
    for arch, d in platforms(json.loads(raw)).items():
        config = json.loads(subprocess.check_output(["regctl", "image", "inspect", HUB + "@" + d]))
        if ((config.get("os"), config.get("architecture")) != ("linux", arch)
                or not all(config["config"].get("Labels", {}).get(k) == v for k, v in want.labels.items())):
            return False
    return True


def decision(want, tagged, latest, verify=None):
    if latest is not None:
        # Unknown/manual content or a newer already-promoted release is not
        # ours to replace. Repository writers must coordinate outside Actions.
        tag = json.loads(latest).get("annotations", {}).get(PREFIX + "release", "")
        require(version(tag) <= version(want.release), "refusing to downgrade Docker Hub latest")
    if not matches(tagged, want) or (verify is not None and not verify(want, tagged)):
        return "build"
    return "skip" if tagged == latest else "repair"


def local_blob(layout, desc):
    d = checked(desc["digest"])
    raw = (layout / "blobs" / "sha256" / d[7:]).read_bytes()
    require(len(raw) == desc["size"] and digest(raw) == d, "OCI descriptor does not match artifact bytes")
    return json.loads(raw)


def artifact(layout, arch, want):
    require(arch in ARCHES, "unsupported architecture")
    index = json.loads((layout / "index.json").read_bytes())
    # OCI import may retain the same manifest once without a reference name and
    # once with one. Deduplicate exact descriptor digests before selecting the
    # only runnable image/index; never infer an architecture from the host.
    unique = {checked(d["digest"]): d for d in index["manifests"]}
    require(len(unique) == 1, "build artifact must contain a single tagged release image")
    desc, = unique.values()
    image = local_blob(layout, desc)
    if desc["mediaType"] in INDEX_TYPES:
        children = [x for x in image["manifests"]
                    if x.get("platform", {}).get("os") == "linux" and x["platform"].get("architecture") == arch
                    and x.get("mediaType") in IMAGE_TYPES]
        require(len(children) == 1, "OCI artifact does not contain one requested runnable architecture")
        desc = children[0]
        image = local_blob(layout, desc)
    require(desc["mediaType"] in IMAGE_TYPES, "expected a runnable OCI image manifest")
    config = local_blob(layout, image["config"])
    require((config["os"], config["architecture"]) == ("linux", arch), "artifact architecture differs")
    require(all(config["config"]["Labels"].get(k) == v for k, v in want.labels.items()),
            "artifact does not match release/source/base/localization inputs")
    return {"mediaType": desc["mediaType"], "digest": desc["digest"], "size": desc["size"],
            "platform": {"os": "linux", "architecture": arch}}


def stage(want):
    root = Path(os.environ["ARTIFACTS"])
    descriptors = [artifact(root / ("panel-" + arch), arch, want) for arch in ARCHES]
    for desc in descriptors:
        layout = root / ("panel-" + desc['platform']['architecture'])
        subprocess.run(["regctl", "image", "copy", f"ocidir://{layout}@{desc['digest']}",
                        f"{HUB}@{desc['digest']}"], check=True)
    upstream = json.loads(subprocess.check_output(["regctl", "manifest", "get", BASE + "@" + want.base,
                                                   "--format", "raw-body"]))
    return encode({"schemaVersion": 2, "mediaType": INDEX, "manifests": descriptors,
                   "annotations": {**upstream.get("annotations", {}), **want.labels, VERIFIED: "health-ui-v1"}})


def fence(want):
    release = current_release({"release": want.release, "tag_sha": want.source})
    require(base_digest(want.release) == want.base, "official version/latest base changed or not ready")
    live = live_head()
    require(fingerprint(live) == want.tree, "zh-cn build inputs changed")
    needs_sync(read_state(live), release)  # rejects a downgrade/retag, independent of image availability


def put(tag, raw):
    subprocess.run(["regctl", "manifest", "put", "--content-type", INDEX, HUB + ":" + tag], input=raw, check=True)


def promote(want, built, read=manifest, guard=fence, upload=stage, write=put, verify=None):
    def refs(probe=False):
        return (read(HUB, want.tag, probe=probe), read(HUB, "latest", probe=probe))

    guard(want)
    old_version, old_latest = refs(probe=True)
    note("Before promotion: version `{}`, latest `{}`.".format(
        digest(old_version) if old_version else "absent", digest(old_latest) if old_latest else "absent"))
    if decision(want, old_version, old_latest, verify) == "build":
        require(built, "version disappeared or changed; require two fresh successful builds")
        candidate = upload(want)  # only by-digest writes, no public tag
        require(matches(candidate, want), "invalid staged index")
        guard(want)
        if decision(want, *refs(), verify=verify) == "build":
            note(f"Verified candidate `{digest(candidate)}`; writing `{want.tag}`.")
            write(want.tag, candidate)
            require(read(HUB, want.tag) == candidate, "registry did not preserve tested version index")

    guard(want)  # version may have been published during a previous, interrupted run
    tagged, latest = refs()
    action = decision(want, tagged, latest, verify)
    require(action != "build", "not promoting a missing or unverified version")
    if action == "repair":
        guard(want)  # remote child verification may have taken time
        require(refs() == (tagged, latest), "version/latest changed during verification; retry")
        note(f"Promoting verified `{want.tag}` to `latest`: `{digest(tagged)}`.")
        write("latest", tagged)  # same bytes, no manifest reconstruction or rebuild
    require(refs() == (tagged, tagged), "final version/latest digests differ")
    note(f"`{HUB}:{want.tag}` and `:latest` = `{digest(tagged)}`.")


def main():
    cmd = sys.argv[1]
    tag = os.environ["RELEASE"]
    version(tag)
    if cmd == "inspect":
        base = base_digest(tag)
        if base is None:
            note("Official version/latest are missing, differ, or lack both Linux architectures; retry next check.")
            outputs(action="wait", base="")
            return
    else:
        base = os.environ["BASE_DIGEST"]
    want = Want(tag, os.environ["TAG_SHA"], base, os.environ["TREE"])
    if cmd == "inspect":
        act = decision(want, manifest(HUB, want.tag, probe=True), manifest(HUB, "latest", probe=True), verified_children)
        note(f"Registry decision: **{act}**; official index `{base}`, build inputs `{want.tree}`.")
        outputs(action=act, base=base)
    elif cmd == "artifact":
        print(artifact(Path(sys.argv[2]), sys.argv[3], want)["digest"])
    elif cmd == "publish":
        promote(want, os.environ["ACTION"] == "build", verify=verified_children)
    else:
        raise ValueError("expected inspect, artifact or publish")


if __name__ == "__main__":
    main()
