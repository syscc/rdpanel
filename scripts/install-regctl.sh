#!/usr/bin/env bash
set -euo pipefail
case "$(uname -m)" in
  x86_64) arch=amd64; sum=3737fbbdd791e04e7a831640b681f3397a376498e80e2ad9b1b2d27296f239bc ;;
  aarch64) arch=arm64; sum=9f349bab5c407ac04f3dabf99c7c7a6b0f9e9723c23f2775380e804d02c6dbb9 ;;
  *) exit 1 ;;
esac
tool_dir="$RUNNER_TEMP/registry-client"
mkdir -p "$tool_dir"
curl --fail --silent --show-error --location --retry 2 \
  "https://github.com/regclient/regclient/releases/download/v0.11.7/regctl-linux-$arch" -o "$tool_dir/regctl"
printf '%s  %s\n' "$sum" "$tool_dir/regctl" | sha256sum --check --status
chmod 0755 "$tool_dir/regctl"
printf '%s\n' "$tool_dir" >> "$GITHUB_PATH"
