"""Keep Phi's large vectors and SDK clients out of the orchestration pipe."""

import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mps import spend
from mps.observability import configure_logfire
from result_store import save_json

for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"):
    os.environ[key] = "1"
root = Path("/home/stoat/prefect-analytics")
storage = root / "storage"
os.environ["PREFECT_LOCAL_STORAGE_PATH"] = str(storage)
os.environ["LLM_SPEND_LOG_PATH"] = str(root / "llm-spend.jsonl")


class Notices(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        text = record.getMessage() if record.levelno < 30 else "Phi operation warning"
        self.messages.append({"level": record.levelno, "message": text})


async def decision(name, tags, generate):
    # Keep the previous Prefect task key and four-hour JSON result contract.
    suffix = {
        "merges": "identify_tag_merges-f9834dc4",
        "relationships": "discover_tag_relationships-fce4c8cb",
    }[name]
    key = hashlib.md5(tags.encode()).hexdigest()[:12]
    path = storage / f"morning-{suffix}" / key
    if path.exists():
        entry = json.loads(path.read_bytes())
        meta = entry["metadata"]
        if dt.datetime.fromisoformat(meta["expiration"]) > dt.datetime.now(dt.UTC):
            return json.loads(entry["result"]), {"cached": True, "metadata": meta}
    rows = await generate()
    return rows, {"cached": False, "metadata": save_json(path, rows, dt.timedelta(hours=4))}


class Tags:
    def __init__(self, cmd):
        from mps import morning

        self.lib = morning
        self.keys = cmd

    async def call(self, cmd):
        op = cmd["op"]
        lib, keys = self.lib, self.keys
        if op == "collect":
            self.data = lib.collect_all_tags(keys["memory"])
            self.info = self.data["tag_info"]
            self.tags = sorted(self.info)
            self.text = "\n".join(self.tags)
            return {"count": len(self.tags)}
        if op == "embed":
            self.vectors = lib.embed_tags(keys["embed"], self.tags)
            return {}
        if op == "merges":
            self.merges, meta = await decision(
                op,
                self.text,
                lambda: lib.identify_tag_merges(
                    self.text, self.info, self.vectors, keys["label"], model_name=keys["model"]
                ),
            )
            return dict(meta, count=len(self.merges))
        if op == "apply":
            return {"count": lib.apply_tag_merges(keys["memory"], self.merges)}
        if op == "relationships":
            aliases = {alias for merge in self.merges for alias in merge["aliases"]}
            self.edges, meta = await decision(
                op,
                self.text,
                lambda: lib.discover_tag_relationships(
                    self.text,
                    self.info,
                    self.vectors,
                    self.data["cooccurrences"],
                    self.data["user_tag_sets"],
                    aliases,
                    keys["label"],
                    model_name=keys["model"],
                ),
            )
            return dict(meta, count=len(self.edges))
        if op == "store":
            return {"count": lib.store_tag_relationships(keys["memory"], keys["embed"], self.edges)}
        raise ValueError(op)


class Projection:
    def __init__(self, cmd):
        from mps import phi_atlas

        self.lib = phi_atlas
        self.keys = cmd
        configure_logfire("prefect-flow-phi-atlas")

    async def call(self, cmd):
        lib = self.lib
        match cmd["op"]:
            case "memory":
                self.points = lib.fetch_tpuf_points(self.keys["memory"])
            case "pds":
                self.points.extend(lib.fetch_pds_points())
                self.connections = lib.fetch_cosmik_connections()
            case "embed":
                self.points = lib.compute_handle_centroids(
                    lib.embed_points(self.points, self.keys["embed"])
                )
            case "reduce":
                self.points = lib.reduce_to_2d(self.points)
            case "cluster":
                self.points = lib.cluster_points(self.points)
            case "label":
                self.coarse, self.fine = await lib.label_clusters(self.points, self.keys["label"])
            case "assemble":
                points = lib.compute_neighbor_ids(
                    lib.compute_lifecycle_metadata(self.points, self.connections)
                )
                self.count = lib._embedded_point_count(points)
                lib._drop_intermediate_payloads(points)
                atlas = lib._assemble_atlas(points, self.coarse, self.fine, self.count)
                self.payload = lib._atlas_to_json(atlas)
                self.generated = atlas.generated_at
                del self.points, self.connections
                return {
                    "count": self.count,
                    "status": Counter(p.promotion_status for p in atlas.points),
                }
            case "upload":
                lib.upload_atlas_to_pds(
                    self.payload.encode(), self.count, cmd["handle"], cmd["password"]
                )
            case "archive":
                lib.archive_atlas_json(self.payload, self.generated, self.count)
            case _:
                raise ValueError("unknown operation")
        return {}


async def serve():
    output = sys.stdout
    sys.stdout = sys.stderr
    notices = Notices()
    for name in ("mps.spend", "mps.phi_atlas"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        logger.addHandler(notices)
        logger.propagate = False
    session = None
    for line in sys.stdin:
        notices.messages.clear()
        try:
            cmd = json.loads(line)
            if session is None:
                spend.adapter_run.set((cmd["flow"], cmd["run"]))
                session = {"phi-atlas": Projection, "phi-tag-maintenance": Tags}[cmd["flow"]](cmd)
                value = {}
            else:
                value = await session.call(cmd)
            value["messages"] = notices.messages
            reply = {"ok": True, "value": value}
        except Exception as error:
            reply = {"ok": False, "error": type(error).__name__}
        print(json.dumps(reply), file=output, flush=True)


if __name__ == "__main__":
    asyncio.run(serve())
