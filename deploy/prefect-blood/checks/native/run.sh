#!/usr/bin/env bash
# Prepared Linux workspace, cached packages. Never configure a production endpoint.
set -euo pipefail
cd "$(dirname "$0")/../.."
base=$PWD
image=atcr.io/zzstoatzz.io/prefect-server@sha256:dea339040029f79c5a00112ed198b2701ed062a514afcb807735772b4de89c67
dir=$(mktemp -d)
trap 'if [[ -n ${container:-} ]]; then docker stop -t 3 "$container" >/dev/null; fi; rm -rf -- "$dir"' EXIT
mkdir "$dir/.blood"
cp -R .blood/pkgs "$dir/.blood/"
cp -R pilot workspace.blood package.lock "$dir/"
cd "$dir"
sed -i 's|https://phi.zzstoatzz.io|http://127.0.0.1:24971|;s/block_token("phi-control-token")?/"test-token"/' pilot/phi.blood
grep -q 'http://127.0.0.1:24971' pilot/phi.blood
grep -q '"test-token"' pilot/phi.blood
! grep -q 'phi.zzstoatzz.io' pilot/phi.blood || exit 1
sed -i 's|https://plc.directory/|http://127.0.0.1:24972/|;s|base.starts_with("https://")|base.starts_with("http://127.0.0.1:24972")|' pilot/pulls.blood
sed -i 's/http.ClientFetchConfig {}/http.ClientFetchConfig { allow_http: true, allow_private_ips: true }/' pilot/pulls.blood
grep -q '127.0.0.1:24972/' pilot/pulls.blood
! grep -q 'plc.directory' pilot/pulls.blood || exit 1
sed -i 's|https://plc.directory/|http://127.0.0.1:24973/doc/|;s|https://relay.waow.tech|http://127.0.0.1:24973/first|;s|https://relay1.us-east.bsky.network|http://127.0.0.1:24973/second|' pilot/atlas_discovery.blood
sed -i 's|https://mcp.waow.tech/api/atlas.json|http://127.0.0.1:24973/ingest|;s/allow_http: true }/allow_http: true, allow_private_ips: true }/;s/delays: \[10,20\]/delays: [0,0]/g;s/delays: \[15\]/delays: [0]/' pilot/atlas.blood
grep -q '127.0.0.1:24973/ingest' pilot/atlas.blood
! grep -Eq 'https://(plc.directory|relay[.1]|mcp.waow.tech/api)' pilot/atlas*.blood || exit 1
sed -i "s|/home/stoat/dagster-hub/current|$dir/fixture|g" pilot/transform.blood
grep -Fq "$dir/fixture" pilot/transform.blood
! grep -Fq "/home/stoat/dagster-hub/current" pilot/transform.blood || exit 1
sed -i "s|/home/stoat/.local/state/prefect-home|$dir|g" pilot/energy.blood
sed -i 's|https://plc.directory/|http://127.0.0.1:24974/doc/|;s|https://stream.waow.tech/metrics|http://127.0.0.1:24974/metrics|;s|base.starts_with("https://")|base.starts_with("http://127.0.0.1:24974")|;s/block_token("atproto-zzstoatzz-io-energy-app-password")?/"local-test"/;s/let at = epoch()/let at = 1796014980.0f64/;s/http.ClientFetchConfig {}/http.ClientFetchConfig { allow_http: true, allow_private_ips: true }/' pilot/energy.blood
grep -Fq "$dir/energy-report.json" pilot/energy.blood
! grep -Eq 'https://plc.directory|https://stream.waow.tech/metrics|block_token' pilot/energy.blood || exit 1
blood build pilot -o fake
container=$(docker run --pull=never --rm -d -p 127.0.0.1:24970:4200 --memory 512m --cpus 1 "$image")
curl -fsS --noproxy '*' --retry-all-errors --retry 6 --retry-delay 1 http://127.0.0.1:24970/api/health >/dev/null
export NO_PROXY=127.0.0.1,localhost
uv run --offline --no-project python "$base/checks/native/verify.py"
uv run --offline --no-project python "$base/checks/native/home.py"
uv run --offline --no-project python "$base/checks/native/pulls.py"
uv run --offline --no-project python "$base/checks/native/atlas.py"
uv run --offline --no-project python "$base/checks/native/transform.py"
uv run --offline --no-project python "$base/checks/native/energy.py"
