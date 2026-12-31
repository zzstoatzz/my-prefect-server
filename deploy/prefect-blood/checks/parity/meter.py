"""Loopback-only HTTP and WebSocket meter for checks/parity.py."""

import asyncio
import contextlib
import json
import os
import re
import time

from aiohttp import ClientSession, WSMsgType, web

admitted = False
event_ids = set()


async def proxy(r):
    global admitted
    port = r.transport.get_extra_info("sockname")[1]
    url = "http://127.0.0.1:24848" + r.raw_path
    path = re.sub("[0-9a-f-]{36}", "ID", r.path)

    def record(kind, detail="", n=0):
        print(json.dumps([round(time.time(), 4), port, kind, path, detail, n]), flush=True)

    if r.headers.get("Upgrade", "").lower() == "websocket":
        proto = ["prefect"] if "prefect" in r.headers.get("Sec-WebSocket-Protocol", "") else []
        async with session.ws_connect(url, protocols=proto, autoping=False) as out:
            ws = web.WebSocketResponse(protocols=proto, autoping=False)
            await ws.prepare(r)
            record("upgrade")

            async def pipe(a, b):
                async for m in a:
                    if m.type == WSMsgType.TEXT:
                        if a is ws:
                            try:
                                j = json.loads(m.data)
                                # Count retransmissions separately. Always forward the frame.
                                key = (port, j["id"]) if j.get("event") else None
                                kind = "replay" if key in event_ids else "frame"
                                if key is not None:
                                    event_ids.add(key)
                                record(
                                    kind,
                                    j.get("event", j.get("type", "other")),
                                    len(m.data.encode()),
                                )
                            except Exception:
                                record("frame", "unparsed")
                        await b.send_str(m.data)
                    elif m.type == WSMsgType.BINARY:
                        await b.send_bytes(m.data)
                    elif m.type == WSMsgType.PING:
                        if a is ws:
                            record("ping")
                        await b.ping(m.data)
                    elif m.type == WSMsgType.PONG:
                        await b.pong(m.data)

            tasks = [asyncio.create_task(pipe(a, b)) for a, b in [(ws, out), (out, ws)]]
            _done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            return ws
    body = await r.read()
    case = os.environ["CASE"]
    if (
        path == "/api/deployments/ID"
        and r.method == "GET"
        and (case == "deleted" or (case == "late-delete" and admitted))
    ):
        record("GET", "404")
        return web.json_response({"detail": "Deployment not found"}, status=404)
    proposal = json.loads(body)["state"]["name"] if path.endswith("/set_state") else None
    if proposal == "Pending" and case == "transient" and not admitted:
        admitted = True
        return web.Response(status=503)
    if proposal == "Pending" and case in ("compete", "compete-cancel"):
        async with session.post(
            url,
            json={
                "state": {
                    "type": "PENDING",
                    "name": "Pending",
                    "state_details": {"transition_id": "bbd17dd4-bb96-4248-bec3-6fe2782370ee"},
                }
            },
        ) as other:
            assert (await other.json())["status"] == "ACCEPT"
    if proposal == "Pending" and case == "edit":
        async with session.patch(
            "http://127.0.0.1:24848/api/deployments/" + os.environ["TEST_DEP"],
            json={"job_variables": {"command": os.environ["LAUNCHER"], "env": {"REVISION": "new"}}},
        ) as update:
            assert update.status < 300
    headers = {
        k: v
        for k, v in r.headers.items()
        if k.lower()
        in ("content-type", "authorization", "x-prefect-api-version", "content-encoding")
    }
    async with session.request(
        r.method, url, data=body, headers=headers, allow_redirects=False
    ) as resp:
        data = await resp.read()
        detail = str(resp.status)
        if "get_scheduled_flow_runs" in path:
            detail += " count=" + str(len(json.loads(data)))
        if path.endswith("/logs/"):
            with contextlib.suppress(Exception):
                detail += " count=" + str(len(json.loads(body)))
        record(r.method, detail, len(body))
        if case == "labels-lost" and path.endswith("/labels") and r.method == "PATCH":
            return web.Response(status=503)
        if proposal == "Pending":
            admitted = True
        if proposal == "Pending" and case == "lost":
            return web.Response(status=503)
        if (proposal == "Submitting" and case == "cancel-before") or (
            proposal == "Pending" and case in ("lost-cancel", "compete-cancel")
        ):
            async with session.post(
                url, json={"state": {"type": "CANCELLING", "name": "Cancelling"}}
            ) as change:
                assert (await change.json())["status"] == "ACCEPT"
            if case in ("lost-cancel", "compete-cancel"):
                return web.Response(status=503)
        return web.Response(
            body=data,
            status=resp.status,
            headers={
                k: v for k, v in resp.headers.items() if k.lower() in ("content-type", "location")
            },
        )


async def main():
    global session
    async with ClientSession() as session:
        app = web.Application()
        app.router.add_route("*", "/{rest:.*}", proxy)
        runner = web.AppRunner(app)
        await runner.setup()
        for port in range(24850, 24854):
            await web.TCPSite(runner, "127.0.0.1", port).start()
        print("READY", flush=True)
        await asyncio.sleep(120)


if __name__ == "__main__":
    asyncio.run(main())
