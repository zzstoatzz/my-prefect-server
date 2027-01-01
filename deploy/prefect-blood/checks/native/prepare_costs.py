"""Redirect the disposable worker's cost providers and billing archive to fixtures."""

import re
from pathlib import Path

root = Path.cwd()
assert (root / "pilot").is_dir() and not (root / "ops").exists()
for folder in ("fly-compute/v1/personal", "voyage/bufo/v1"):
    (root / "archive/billing" / folder).mkdir(parents=True)
(root / "test.env").write_text("PREFECT_HOME_R2_BUCKET=local\n")
for path in (root / "pilot").glob("cost*.blood"):
    body = path.read_text()
    body = re.sub(r"https://[a-z0-9.-]+/", "http://127.0.0.1:24974/", body)
    body = body.replace("/home/stoat/.config/prefect-home/r2.env", str(root / "test.env"))
    body = body.replace("r2:$bucket/", str(root / "archive") + "/")
    body = body.replace(
        "http.ClientFetchConfig {}",
        "http.ClientFetchConfig { allow_http: true, allow_private_ips: true }",
    )
    body = body.replace("delays:[2,10,30]", "delays:[0,0,0]")
    body = body.replace("stamp(prefect.now())?", 'stamp("2027-01-01T12:00:00Z")?')
    body = body.replace("let at=prefect.now()", 'let at="2027-01-01T12:01:00Z"')
    body = body.replace("coral_cost(stats,epoch())", "coral_cost(stats,now)")
    body = re.sub(r'block_token\("[^"]+"\)\?', '"test-token"', body)
    assert not any(
        s in body for s in ("https://", "block_token(", "/home/stoat/.config", "r2:$bucket")
    )
    path.write_text(body)
