import json


def install(model, root):
    def atlas():
        return {
            "_record_cid": "fixture",
            "points": [
                {
                    "id": f"{i}-{j}",
                    "label": "example",
                    "cluster_fine": i,
                    "cluster_coarse": 0,
                    "promotion_status": "raw",
                    "kind": "observation",
                    "tags": [],
                }
                for i in range(26)
                for j in range(3)
            ],
        }

    async def synth(ctx, key, report):
        assert key == "fixture"
        with (root / "calls").open("a") as f:
            print(ctx.cluster_fine, file=f)
        if ctx.cluster_fine == 0:
            return None
        return model.DocketCandidate(
            id=model._candidate_id(ctx),
            title="title",
            rationale="fixture",
            suggested_shape="note",
            private_evidence=ctx.evidence,
        )

    def upload(docket, handle, password):
        assert handle == password == "fixture"
        if (root / "mode").read_text() == "fail":
            raise OSError
        (root / "written").write_text(json.dumps(docket.model_dump()))

    model.fetch_atlas = atlas
    model.synthesize_cluster = synth
    model.upload_docket_to_pds = upload
