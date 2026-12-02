#!/usr/bin/env bash
set -eu
[[ $# == 1 ]] || { printf 'Usage: bash overlay/apply.sh SOURCE_DIR\n' >&2; exit 2; }
exec python3 -I "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)/apply.py" "$1"
