"""Build one Linux architecture from a frozen checkout, using the tag's own stages."""

import json
import os
import subprocess
import sys
from pathlib import Path

from .images import ARCHES, BASE, Want, artifact
from .release import fingerprint, note, require, sha


def reg(*args):
    return json.loads(subprocess.check_output(["regctl", *args]))


def verify_runtime(base, result, want, arch):
    require((result["os"], result["architecture"]) == ("linux", arch), "wrong image platform")
    old, new = base["config"], result["config"]
    require(old.get("Healthcheck", {}).get("Test") == ["CMD", "/usr/libexec/rdpanel/healthcheck"],
            "unexpected upstream healthcheck")
    for key in ("User", "Entrypoint", "Cmd", "Env", "Healthcheck", "ExposedPorts", "Volumes", "WorkingDir", "StopSignal"):
        require(new.get(key) == old.get(key), f"official runtime config changed: {key}")
    require(all(new["Labels"].get(k) == v for k, v in {**old["Labels"], **want.labels}.items()),
            "official OCI labels or build identity changed")
    require(result["rootfs"]["diff_ids"][:-1] == base["rootfs"]["diff_ids"],
            "expected every original runtime layer plus exactly one rdpanel layer")


def main():
    source, layout = map(Path, sys.argv[1:])
    arch = os.environ["ARCH"]
    want = Want.from_env()
    require(arch in ARCHES, "unsupported architecture")
    require(fingerprint("HEAD") == want.tree, "wrong localization checkout")
    rev = subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip()
    require(rev == want.source, "wrong upstream release checkout")
    subprocess.run(["bash", "overlay/apply.sh", source], check=True)

    platform = "linux/" + arch
    base_ref = BASE + "@" + want.base
    config = reg("image", "inspect", "--platform", platform, base_ref)
    base_manifest = reg("manifest", "get", "--platform", platform, base_ref, "--format", "raw-body")
    labels = config["config"]["Labels"]
    require(labels["org.opencontainers.image.revision"] == rev and
            labels["org.opencontainers.image.version"] == want.release[1:], "base image provenance differs from Git release")
    hbb = sha(labels["io.github.bropines.rustdesk-server.ref"])
    date = labels["org.opencontainers.image.created"]
    hbb_repo = "https://github.com/bropines/rustdesk-server"
    # A changed or removed upstream `web`/`panel` stage or binary path fails the build.
    recipe = (source / "deploy/Dockerfile").read_bytes() + b"\n" + Path("Dockerfile").read_bytes()
    common = ["docker", "buildx", "build", "--file", "-", "--platform", platform, "--provenance=false", "--sbom=false",
              "--build-context", "rdpanel-official=docker-image://" + base_ref,
              "--build-arg", "VERSION=" + want.release[1:], "--build-arg", "COMMIT=" + rev,
              "--build-arg", "DATE=" + date, "--build-arg", "HBB_REPO=" + hbb_repo, "--build-arg", "HBB_REF=" + hbb]
    subprocess.run([*common, "--target", "localized-ui-tests", "--output", "type=cacheonly", source], input=recipe, check=True)
    flags = []
    for k, v in want.labels.items():
        flags.extend(["--label", f"{k}={v}"])
    for k, v in base_manifest.get("annotations", {}).items():
        flags.extend(["--annotation", f"manifest:{k}={v}"])
    subprocess.run([*common, *flags, "--target", "localized", "--output", f"type=oci,tar=false,dest={layout}", source],
                   input=recipe, check=True)
    child = artifact(layout, arch, want)["digest"]
    image = f"ocidir://{layout}@{child}"
    verify_runtime(config, reg("image", "inspect", image), want, arch)
    new_manifest = reg("manifest", "get", image, "--format", "raw-body")
    for k, v in base_manifest.get("annotations", {}).items():
        require(new_manifest.get("annotations", {}).get(k) == v, f"lost official manifest annotation {k}")
    name = "localhost/rdpanel-zh:smoke"
    # Boot the same manifest we will upload, not another Buildx/Docker rebuild.
    with subprocess.Popen(["regctl", "image", "export", image, "--name", name], stdout=subprocess.PIPE) as exporter:
        subprocess.run(["docker", "load"], stdin=exporter.stdout, check=True)
        require(exporter.wait() == 0, "cannot export OCI image")
    image_id = subprocess.check_output(["docker", "image", "inspect", name, "--format", "{{.Id}}"], text=True).strip()
    require(image_id == new_manifest["config"]["digest"], "loaded image differs from OCI artifact")
    note(f"{platform}: `{child}`, release `{want.release}`, bundled hbbs/hbbr `{hbb}`.")


if __name__ == "__main__":
    main()
