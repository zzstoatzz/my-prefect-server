#!/usr/bin/env bash
# Prepared Linux workspace, cached packages. Never configure a production endpoint.
set -euo pipefail
cd "$(dirname "$0")/../.."
base=$PWD
sha256sum -c ops/presence.sha256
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
sed -i 's|https://stream.waow.tech/metrics|http://127.0.0.1:24974/metrics|;s/block_token("atproto-zzstoatzz-io-energy-app-password")?/"local-test"/;s/let at = epoch()/let at = 1796014980.0f64/;s/http.ClientFetchConfig {}/http.ClientFetchConfig { allow_http: true, allow_private_ips: true }/' pilot/energy.blood
grep -Fq "$dir/energy-report.json" pilot/energy.blood
! grep -Eq 'https://plc.directory|https://stream.waow.tech/metrics|block_token' pilot/energy.blood || exit 1
sed -i 's|https://plc.directory/|http://127.0.0.1:24974/doc/|;s|base.starts_with("https://")|base.starts_with("http://127.0.0.1:24974")|' pilot/pds.blood
! grep -Fq 'https://plc.directory/' pilot/pds.blood || exit 1
sed -i 's|https://logfire-us.pydantic.dev/v2/query|http://127.0.0.1:24974/query|;s/http.ClientFetchConfig {}/http.ClientFetchConfig { allow_http: true, allow_private_ips: true }/;s/traffic(config,prefect.now())/traffic(config,"2026-09-01T00:30:00Z")/;s/network_retry()/prefect.Retry { delays:[0,0,0] }/g' pilot/traffic.blood
sed -i '/^    let doc=prefect.Api.get.*operator-atproto-creds/c\    let doc=prefect.parse(r#"{"data":{"value":{"handle":"zzstoatzz.io","password":"fixture"}}}"#)?' pilot/pds.blood
! grep -Eq 'logfire-us.pydantic.dev|operator-atproto-creds' pilot/{traffic,pds}.blood || exit 1
uv run --offline --no-project python "$base/checks/native/prepare_costs.py"
uv run --offline --no-project python "$base/checks/native/prepare_bisk.py"
sed -i 's/block_token(name)?/name.clone()/;s/delays:\[60,60\]/delays:[0,0]/;s/delays:\[30\]/delays:[0]/;s/delays:\[10,20\]/delays:[0,0]/;s|https://tangled.org/zzstoatzz.io/pub-search.git|/nonexistent/primary|;s|https://github.com/zzstoatzz/pub-search.git|/nonexistent/fallback|' pilot/snapshot.blood
! grep -Eq 'https://|block_token' pilot/snapshot.blood || exit 1
sed -i 's|https://github.com/zzstoatzz/pub-search.git|/nonexistent/atlas|;s|https://pub-search.waow.tech|http://127.0.0.1:24976|;s/block_token("\([^"]*\)")?/"\1"/g;s/delays:\[[0-9,]*\]/delays:[0,0]/g' pilot/pub_atlas.blood
! grep -Eq 'https://github|pub-search.waow.tech|block_token' pilot/pub_atlas.blood || exit 1
sed -i 's/block_token("turbopuffer-api-key")?/"fixture"/;s/delays:\[5,5\]/delays:[0,0]/g;s/delays:\[2,5\]/delays:[0,0]/g;s|git+https://tangled.org/zzstoatzz.io/atproto-docs-mcp.git|file:///not-a-real-package|' pilot/docs.blood
! grep -Eq 'block_token|git\+https' pilot/docs.blood || exit 1
cp -R "$base/adapters" .
mkdir adapters/mps
cp "$base"/../../packages/mps/src/mps/{analytics,lock,lighting,home_lighting,wind_down,atproto,atproto_oauth,presence,db,email,email_triage,likes,spend,github,tangled,ingest,email_sweep,strata,strata_snapshot,docket,observability,phi,morning,phi_atlas}.py adapters/mps/
sed -i "s|/home/stoat/prefect-analytics/analytics.duckdb|$dir/analytics.duckdb|g" pilot/maintenance.blood
grep -Fq "$dir/analytics.duckdb" pilot/maintenance.blood
! grep -Fq '/home/stoat/' pilot/maintenance.blood || exit 1
cp "$base/checks/native/hue_fixture.py" adapters/mps/lighting.py
sed -i "s|/home/stoat/.config/presence/hue-env.json|$dir/absent|g" adapters/hue.py
! grep -E 'smart_home|/home/stoat/' adapters/{hue,mps/lighting}.py || exit 1
sed -i "s|/home/stoat/.config/presence|$dir|g" pilot/presence.blood adapters/phone.py
sed -i 's/network_retry()/prefect.Retry { delays: [0,0,0] }/g' pilot/presence.blood
sed -n '/^def proposed_action(/,/^$/p' adapters/mps/presence.py >proposed.py
sed -i '/^def presence_client()/,$d' adapters/mps/presence.py
cat proposed.py >>adapters/mps/presence.py
# Keep the validation models but make the production transport unavailable.
echo 'REAUTHORIZE = "just presence-authorize"' >>adapters/mps/presence.py
cat "$base/checks/native/phone_fixture.py" >>adapters/mps/presence.py
! grep -E '/home/stoat/|session.request|return httpx.Client' pilot/presence.blood adapters/{phone,mps/presence}.py || exit 1
sed -i 's|https://plc.directory/|http://127.0.0.1:24974/doc/|;s|https://nate.tngl.io/|http://127.0.0.1:24974/|g;s/network_retry()/prefect.Retry { delays: [0,0,0] }/g;s/delays:\[10,30\]/delays:[0,0]/' pilot/timeline.blood
! grep -E 'https://' pilot/timeline.blood || exit 1
sed -i "s|/home/stoat/prefect-analytics|$dir/mail|g" adapters/{mail_store,jev}.py
sed -i 's/block_token("typesafe-api-key")?/"fake-key"/;s/network_retry()/prefect.Retry { delays: [0,0,0] }/g' pilot/classify.blood
sed -i 's|TypeSafeClient(api_key=|TypeSafeClient(base_url="http://127.0.0.1:24991",api_key=|' adapters/jev.py
grep -q "127.0.0.1:24991" adapters/jev.py
! grep -E "/home/stoat/|block_token" adapters/{jev,mail_store}.py pilot/classify.blood || exit 1
sed -i "s|/home/stoat/prefect-analytics|$dir/intake|g" adapters/intake.py
sed -i 's/try block_token("github-token")/.Ok("fixture")/;s/network_retry()/prefect.Retry { delays: [0,0,0] }/g' pilot/ingest.blood
sed -i '/^fn bridge(/,/^}/c\fn bridge() -> Fetched needs { Adapter,std.sys.Clock } fails { prefect.Problem } { retrieve("email")? }' pilot/ingest.blood
! grep -E '/home/stoat/|block_token|block_documents' pilot/ingest.blood adapters/intake.py || exit 1
sed -i '/^def fetch(name, cmd):/,/^def request(pool, cmd):/{ /^def request(pool, cmd):/!d; }' adapters/intake.py
sed -i '/^with ThreadPoolExecutor/,$d' adapters/intake.py
cat "$base/checks/native/intake_fixture.py.inc" >>adapters/intake.py
sed -n '/^with ThreadPoolExecutor/,$p' "$base/adapters/intake.py" >>adapters/intake.py
! grep -E 'ingest.fetch_' adapters/intake.py || exit 1
sed -i "s|/home/stoat/prefect-analytics|$dir/sweep|g;s/1143,/int(Path('sweep-port').read_text()),/" adapters/sweep.py
sed -i '/^fn proton_credentials(/,/^}/c\fn proton_credentials() -> std.json.Value needs { prefect.Api } fails { prefect.Problem } { prefect.parse(r#"{"username":"u","password":"p"}"#)? }' pilot/mail.blood
sed -i 's/network_retry()/prefect.Retry { delays: [0,0,0] }/g' pilot/mail.blood
grep -q 'sweep-port' adapters/sweep.py
! grep -E '1143|/home/stoat/|block_documents' adapters/sweep.py pilot/mail.blood || exit 1
sed -i "s|/home/stoat/prefect-analytics/strata|$dir/strata|g;s|https://strata.zat.dev|http://127.0.0.1:24992|g" adapters/strata_io.py
sed -i 's|https://stream.waow.tech|http://127.0.0.1:24992|g' adapters/mps/strata.py
sed -i 's/block_token("stream-archive-key-strata")?/"read"/;s/block_token("strata-ingest-token")?/"write"/;s/network_retry()/prefect.Retry { delays: [0,0,0] }/g' pilot/strata.blood
! grep -E '/home/stoat/|block_token|https://strata.zat.dev|https://stream.waow.tech' adapters/{strata_io,mps/strata}.py pilot/strata.blood || exit 1
sed -i "s|/home/stoat/prefect-analytics|$dir/docket|g" adapters/promotion.py
sed -i 's/block_token("[^"]*")?/"fixture"/g' pilot/docket.blood
sed -i '/^if __name__ ==/i\from promotion_fixture import install; install(model,root)' adapters/promotion.py
cp "$base/checks/native/promotion_fixture.py" adapters/
grep -q 'install(model,root)' adapters/promotion.py
! grep -E '/home/stoat/|block_token' adapters/promotion.py pilot/docket.blood || exit 1
sed -i "s|/home/stoat/prefect-analytics|$dir/memory|g" adapters/phi_memory.py
sed -i 's/block_token("[^"]*")?/"fixture"/g;s/network_retry()/prefect.Retry { delays: [0,0,0] }/g' pilot/memory.blood
sed -i '/^if __name__ ==/i\from memory_fixture import install; install(root)' adapters/phi_memory.py
cp "$base/checks/native/memory_fixture.py" adapters/
grep -q 'install(root)' adapters/phi_memory.py
! grep -E '/home/stoat/|block_token' adapters/phi_memory.py pilot/memory.blood || exit 1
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
uv run --offline --no-project python "$base/checks/native/traffic.py"
uv run --offline --no-project python "$base/checks/native/costs.py"
uv run --offline --no-project python "$base/checks/native/bisk.py"
uv run --offline --no-project python "$base/checks/native/snapshot.py"
uv run --offline --no-project python "$base/checks/native/pub_atlas.py"
uv run --offline --no-project python "$base/checks/native/docs.py"
uv run --offline --no-project --with duckdb==2.0.1 python "$base/checks/native/maintenance.py"
uv run --offline --no-project python "$base/checks/native/hue.py"
uv run --offline --no-project python "$base/checks/native/phone.py"
uv run --offline --no-project python "$base/checks/native/timeline.py"
uv run --offline --no-project --with duckdb==2.0.1 python "$base/checks/native/classify.py"
uv run --offline --no-project --with duckdb==2.0.1 python "$base/checks/native/intake.py"
uv run --offline --no-project --with duckdb==2.0.1 python "$base/checks/native/sweep.py"
uv run --offline --no-project --with zstandard==0.25.0 python "$base/checks/native/strata_local.py"
uv run --offline --no-project --with duckdb==2.0.1 python "$base/checks/native/promotion.py"
uv run --offline --no-project python "$base/checks/native/memory_local.py"
