"""Keep all Bisk traffic and R2 publication on the local fixture server."""

from pathlib import Path

assert not Path("ops").exists()
p = Path("pilot/bisk.blood")
s = p.read_text()
for base in ("constellation.microcosm.blue", "slingshot.microcosm.blue", "public.api.bsky.app"):
    s = s.replace("https://" + base, "http://127.0.0.1:24976")
s = s.replace('starts_with("https://")', 'starts_with("http://127.0.0.1:24976")')
s = s.replace(
    "http.ClientReactorConfig {",
    "http.ClientReactorConfig { allow_http: true, allow_private_ips: true,",
)
s = s.replace('block_token("bisk-r2-endpoint")?', '"http://127.0.0.1:24976"')
s = s.replace('block_token("bisk-r2-access-key-id")?', '"test"')
s = s.replace('block_token("bisk-r2-secret-access-key")?', '"test-secret"')
s = s.replace("bisk_window(pool.value,epoch())", "bisk_window(pool.value,1798804800.0)")
s = s.replace("[5,10,20],jitter:true", "[0,0,0]").replace("[5,10],jitter:true", "[0,0]")
assert "https://" not in s and "block_token" not in s
p.write_text(s)
