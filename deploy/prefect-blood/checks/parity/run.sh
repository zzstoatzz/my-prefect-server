#!/usr/bin/env bash
# Linux, from deploy/prefect-blood. Use only the local image and cached uv tools.
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
export REFERENCE=${REFERENCE:-$HOME/.local/share/prefect-home/tools/prefect/bin/prefect}
driver=${DRIVER:-$HOME/.local/share/prefect-home/registration/source/.venv/bin/python}
image=${GATE_IMAGE:-atcr.io/zzstoatzz.io/prefect-server:cfa89035a35cbdd734a7d7b727229e3b721f193d}
test -x "$REFERENCE" && test -x "$driver"
test -d .blood/pkgs
dir=$(mktemp -d)
echo "Isolated evidence in $dir"
mkdir "$dir/.blood"
cp -R .blood/pkgs "$dir/.blood/"
cp -R pilot workspace.blood package.lock "$dir/"
cd "$dir"
sed -i 's/127.0.0.1:14200/127.0.0.1:24850/g' pilot/*.blood
if grep -q '14200' pilot/*.blood; then echo "Production address in test build" >&2; exit 1; fi
blood check
blood test pilot
blood build pilot -o worker
rm -rf -- "$dir/.blood"
container=$(docker run --pull=never --rm -d -p 127.0.0.1:24848:4200 --memory 512m --cpus 1 "$image")
trap 'docker stop -t 3 "$container" >/dev/null' EXIT
curl -fsS --noproxy '*' --retry-all-errors --retry 6 --retry-delay 1 http://127.0.0.1:24848/api/health >/dev/null
export NO_PROXY=127.0.0.1,localhost
export no_proxy=$NO_PROXY
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONOPTIMIZE
"$driver" "$root/checks/parity/parity.py" "$@"
