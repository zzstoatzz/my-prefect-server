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
blood build pilot -o fake
container=$(docker run --pull=never --rm -d -p 127.0.0.1:24970:4200 --memory 512m --cpus 1 "$image")
curl -fsS --noproxy '*' --retry-all-errors --retry 6 --retry-delay 1 http://127.0.0.1:24970/api/health >/dev/null
export NO_PROXY=127.0.0.1,localhost
uv run --offline --no-project python "$base/checks/phi/verify.py"
uv run --offline --no-project python "$base/checks/phi/home.py"
uv run --offline --no-project python "$base/checks/phi/pulls.py"
