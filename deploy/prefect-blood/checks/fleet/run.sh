#!/usr/bin/env bash
# Run in a prepared Linux build directory with cached packages.
set -euo pipefail
cd "$(dirname "$0")/../.."
base=$PWD
image=${GATE_IMAGE:-atcr.io/zzstoatzz.io/prefect-server@sha256:dea339040029f79c5a00112ed198b2701ed062a514afcb807735772b4de89c67}
dir=$(mktemp -d)
trap 'if [[ -n ${container:-} ]]; then docker stop -t 3 "$container" >/dev/null; fi; rm -rf -- "$dir"' EXIT
bash ops/prepare-fleet.sh "$dir/fleet"
mkdir "$dir/.blood"
cp -R .blood/pkgs "$dir/.blood/"
cp -R pilot workspace.blood package.lock "$dir/"
cd "$dir"
mv fleet/flows/{fleet_probe,real_probe}.py
cp "$base/checks/fleet/fixture.py" fleet/flows/fleet_probe.py
sed -i 's/127.0.0.1:14200/127.0.0.1:24848/g' pilot/*.blood
sed -i 's|let block = Api.get("/block_types/.*|let block = parse(r#"{"data":{"value":"fixture"}}"#)?|' pilot/fleet.blood
if grep -E '14200|/block_types/' pilot/*.blood; then exit 1; fi
blood build pilot -o worker
container=$(docker run --pull=never --rm -d -p 127.0.0.1:24848:4200 --memory 512m --cpus 1 "$image")
curl -fsS --noproxy '*' --retry-all-errors --retry 6 --retry-delay 1 http://127.0.0.1:24848/api/health >/dev/null
export NO_PROXY=127.0.0.1,localhost
fleet/.venv/bin/python "$base/checks/fleet/verify.py"
