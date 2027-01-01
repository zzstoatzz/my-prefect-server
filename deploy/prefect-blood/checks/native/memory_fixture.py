"""Synthetic private data, deterministic SDK replies and scratch publications."""

import socket


def install(root):
    def offline(*_):
        raise AssertionError("network in fixture")

    socket.socket.connect = offline
    from mps import morning

    def mode():
        return (root / "mode").read_text()

    def record(op):
        with (root / "calls").open("a") as out:
            print(op, file=out)

    def memory(_):
        record("read")
        if (root / "calls").read_text().count("read") == 1:
            raise TimeoutError()
        points = []
        rng = np.random.default_rng(42)
        for i in range(32):
            p = atlas.AtlasPoint(id=str(i), kind="episodic", label="test")
            p._vector = rng.normal(size=16).tolist()
            p._content = "redacted evidence"
            points.append(p)
        return points

    async def labels(*args):
        return {}, {}

    def upload(raw, *args):
        if mode() == "fail":
            raise PermissionError()
        (root / "published").write_bytes(raw)

    if mode() in {"dry", "fail", "publish"}:
        import numpy as np
        from mps import phi_atlas as atlas

        atlas.fetch_tpuf_points = memory
        atlas.fetch_pds_points = list
        atlas.fetch_cosmik_connections = list
        atlas.embed_points = lambda pts, key: pts
        atlas.label_clusters = labels
        atlas.upload_atlas_to_pds = upload

    async def merges(*args, **kwargs):
        record("merges")
        return [{"canonical": "abc", "aliases": ["a"]}]

    async def edges(*args, **kwargs):
        assert args[5] == {"a"}
        record("edges")
        return [{"tag_a": "abc", "tag_b": "b"}]

    morning.collect_all_tags = lambda key: {
        "tag_info": {} if mode() == "empty" else {"a": {}, "b": {}},
        "cooccurrences": {},
        "user_tag_sets": {},
    }
    morning.embed_tags = lambda key, tags: {}
    morning.identify_tag_merges = merges
    morning.apply_tag_merges = lambda *args: record("apply") or 1
    morning.discover_tag_relationships = edges
    morning.store_tag_relationships = lambda *args: record("store") or 1
