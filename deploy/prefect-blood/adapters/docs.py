"""Process-local bindings for the pinned document extractors and Turbopuffer SDK.

Blood owns the task graph. Keep page bodies and embedding inputs on this side
of the pipe. Acknowledgements are small and contain no credentials.
"""

import asyncio
import json
import os
import sys
from dataclasses import replace
from pathlib import PurePosixPath

from atproto_docs_ingest.chunking import chunk_page
from atproto_docs_ingest.manifest import write_manifest
from atproto_docs_ingest.sources import SOURCES as PINNED_SOURCES
from turbopuffer import AsyncTurbopuffer, NotFoundError


# The pinned source predates the move out of did-method-plc/website.
def plc_url(path: PurePosixPath) -> str | None:
    if path == PurePosixPath("plc.md"):
        return "https://github.com/did-method-plc/plc-spec/blob/main/plc.md"
    return None


SOURCES = tuple(
    replace(source, repo="https://github.com/did-method-plc/plc-spec.git", url_for=plc_url)
    if source.name == "did:plc"
    else source
    for source in PINNED_SOURCES
)


def schema():
    fields = {
        key: {"type": "string"}
        for key in (
            "url",
            "page_url",
            "route",
            "kind",
            "source",
            "source_path",
            "commit",
            "published",
            "updated",
            "run_id",
        )
    }
    for key in ("title", "section", "text"):
        fields[key] = {"type": "string", "full_text_search": True}
    fields["text"]["embed"] = {"model": "voyage/voyage-4", "attribute": "vector"}
    fields["chunk_index"] = {"type": "uint"}
    return fields


async def current(index):
    heads = [(source.name, source.head()) for source in SOURCES]
    try:
        for name, commit in heads:
            for comparison in ("Eq", "NotEq"):
                response = await index.query(
                    filters=("And", [("source", "Eq", name), ("commit", comparison, commit)]),
                    rank_by=("chunk_index", "asc"),
                    top_k=1,
                )
                if bool(response.rows) != (comparison == "Eq"):
                    return 0
    except NotFoundError:
        return 0
    return 1


class Documents:
    def __init__(self, client, namespace, run):
        self.client = client
        self.namespace = namespace
        self.index = client.namespace(namespace)
        self.run = run
        self.rows = []
        self.loaded = None
        self.sources = set()
        self.ack = 0

    async def call(self, op, offset):
        if op == "check":
            return await current(self.index)
        if op == "load":
            pages, commit = SOURCES[offset].load()
            if not pages:
                raise ValueError("empty source")
            self.loaded = (offset, pages, commit)
            return len(pages)
        if op == "chunk":
            source, pages, commit = self.loaded
            if source != offset or source in self.sources:
                raise ValueError("source mismatch")
            batch = [
                {**chunk, "run_id": self.run}
                for page in pages
                for chunk in chunk_page(page, commit=commit, source=SOURCES[source])
            ]
            if not batch:
                raise ValueError("empty source")
            self.rows.extend(batch)
            self.sources.add(source)
            self.loaded = None
            return len(batch)
        if op == "write":
            if offset != self.ack or len(self.sources) != len(SOURCES):
                raise ValueError("incomplete source set")
            batch = self.rows[offset : offset + 200]
            response = await self.index.write(
                upsert_rows=batch, distance_metric="cosine_distance", schema=schema()
            )
            if response.rows_affected not in (None, len(batch)):
                raise ValueError("partial write")
            self.ack += len(batch)
            return len(batch)
        if op == "prune":
            if not (offset == self.ack == len(self.rows) > 0) or len(self.sources) != len(SOURCES):
                raise ValueError("incomplete index")
            response = await self.index.write(delete_by_filter=("run_id", "NotEq", self.run))
            return response.rows_affected or 0
        if op == "manifest":
            return len(await write_manifest(self.client, self.namespace, SOURCES))
        raise ValueError("unknown operation")


async def serve():
    # Reserve the original stdout exclusively for the response protocol.
    with os.fdopen(os.dup(1), "w", buffering=1) as output:
        os.dup2(2, 1)
        init = json.loads(sys.stdin.readline())
        if init["op"] != "init" or not init["key"] or not init["namespace"]:
            raise ValueError("missing docs settings")
        async with AsyncTurbopuffer(api_key=init.pop("key"), region="api") as client:
            docs = Documents(client, init["namespace"], init["run"])
            print(json.dumps({"ok": True, "value": len(SOURCES)}), file=output)
            for line in sys.stdin:
                request = json.loads(line)
                try:
                    value = await docs.call(request["op"], request["offset"])
                    reply = {"ok": True, "value": value}
                except Exception as exc:
                    offset = request.get("offset")
                    label = (
                        SOURCES[offset].name
                        if request.get("op") in ("load", "chunk")
                        and isinstance(offset, int)
                        and 0 <= offset < len(SOURCES)
                        else request.get("op")
                    )
                    reply = {"ok": False, "error": f"{label}: {type(exc).__name__}"}
                print(json.dumps(reply), file=output)


if __name__ == "__main__":
    asyncio.run(serve())
