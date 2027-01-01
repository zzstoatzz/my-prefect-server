#!/usr/bin/env bash
# Verify the unmodified Linux worker with fake tools and an isolated home.
set -euo pipefail
cd "$(dirname "$0")/../.."
base=$PWD
test -x worker
test -z "$(ss -Htlpn 'sport = :7777')"
image=$(sed -n 's/^image=//p' checks/native/run.sh)
dir=$(mktemp -d)
trap 'if [[ -n ${container:-} ]]; then docker stop -t 3 "$container" >/dev/null; fi; rm -rf -- "$dir"' EXIT
cp worker "$dir/worker"
cd "$dir"
cat >fake <<'WRAP'
#!/bin/bash
set -eu
exec bwrap --ro-bind /nix/store /nix/store --ro-bind /usr /usr --ro-bind /etc /etc \
  --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --proc /proc --dev /dev --tmpfs /tmp --ro-bind "$PWD/worker" /worker \
  --bind "$PWD/sandbox" "$PWD/sandbox" --chdir "$PWD/sandbox" -- /worker "$@"
WRAP
chmod 700 fake
container=$(docker run --pull=never --rm -d -p 127.0.0.1:24970:4200 --memory 512m --cpus 1 "$image")
curl -fsS --noproxy '*' --retry-all-errors --retry 6 --retry-delay 1 http://127.0.0.1:24970/api/health >/dev/null
export NO_PROXY=127.0.0.1,localhost
uv run --offline --no-project python "$base/checks/native/admission.py"
sha256sum worker
