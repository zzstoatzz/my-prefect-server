#!/usr/bin/env bash
# Run in a prepared Linux build directory with cached packages.
set -euo pipefail
cd "$(dirname "$0")/../.."
base=$PWD
image=${GATE_IMAGE:-atcr.io/zzstoatzz.io/prefect-server@sha256:dea339040029f79c5a00112ed198b2701ed062a514afcb807735772b4de89c67}
dir=$(mktemp -d)
trap 'if [[ -n ${container:-} ]]; then docker stop -t 3 "$container" >/dev/null; fi; rm -rf -- "$dir"' EXIT
mkdir "$dir/.blood"
cp -R .blood/pkgs "$dir/.blood/"
cp -R pilot workspace.blood package.lock "$dir/"
cd "$dir"
cp "$base/checks/fleet/fixture.txt" pilot/fixture.blood
sed -i 's/try probe(name)/try fixture_probe(name)/' pilot/fleet.blood
sed -i 's/try metrics_text()/try fixture_metrics()/' pilot/watch.blood
sed -i '/let _ = prefect.Api.post("\/events",/i\    if variable("block-events")?.is_null() { fail prefect.problem("fixture delivery blocked") }' pilot/watch.blood
grep -q 'try fixture_probe(name)' pilot/fleet.blood
grep -q 'try fixture_metrics()' pilot/watch.blood
grep -q 'fixture delivery blocked' pilot/watch.blood
sed -i "/^fn mcp_health/s/needs { /needs { std.sys.Stdio,/" pilot/mcp.blood
sed -i 's/, RemoteFleet }/, FixtureFleet }/' pilot/mcp.blood
grep -q ', FixtureFleet }' pilot/mcp.blood
blood build pilot -o worker
container=$(docker run --pull=never --rm -d -p 127.0.0.1:24848:4200 --memory 512m --cpus 1 "$image")
curl -fsS --noproxy '*' --retry-all-errors --retry 6 --retry-delay 1 http://127.0.0.1:24848/api/health >/dev/null
export NO_PROXY=127.0.0.1,localhost
uv run --offline --no-project python "$base/checks/fleet/verify.py"
