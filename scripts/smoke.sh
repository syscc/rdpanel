#!/usr/bin/env bash
set -euo pipefail
root=$PWD
export SMOKE_URL=http://127.0.0.1:32114
cid=$(docker run -d --platform "linux/$ARCH" --publish 127.0.0.1:32114:21114 \
  --env "RDPANEL_PUBLIC_URL=$SMOKE_URL" --env RDPANEL_UPDATE_CHECK=false localhost/rdpanel-zh:smoke)
# Every run owns its container and its disposable anonymous /data volume.
trap 'docker rm -fv "$cid" >/dev/null' EXIT
for ((i=0; i<90; i++)); do
  state=$(docker inspect --format '{{.State.Health.Status}}' "$cid")
  [[ "$state" != healthy ]] || break
  if [[ "$state" == unhealthy ]]; then break; fi
  sleep 2
done
[[ "$state" == healthy ]] || { printf 'Container health: %s\n' "$state" >&2; exit 1; }
curl -fsS "$SMOKE_URL/healthz" | jq -e '.status == "ok" and .db == "ok"' >/dev/null
docker exec "$cid" sh -ec 'test -x /usr/local/bin/rdpanel && test -x /usr/bin/hbbs && test -x /usr/bin/hbbr && test -s /usr/share/doc/rustdesk-server/SOURCE && test "$(stat -c %a /usr/bin/rdpanel)" = 755'
ver=$(docker exec "$cid" rdpanel version)
[[ "$ver" == "rdpanel ${RELEASE#v} (${TAG_SHA:0:12})"* && "$ver" == *"hbbs/hbbr "* ]] || exit 1
SMOKE_PASSWORD=$(openssl rand -hex 16)
export SMOKE_PASSWORD
printf '%s\n' "$SMOKE_PASSWORD" | docker exec -i "$cid" rdpanel user create --admin --password-stdin ci-smoke
cd "$RUNNER_TEMP/browser"
node --input-type=module < "$root/scripts/smoke-ui.mjs"
