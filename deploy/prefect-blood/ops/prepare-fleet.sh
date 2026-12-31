#!/usr/bin/env bash
# Run from deploy/prefect-blood in an immutable archive of the repository.
set -euo pipefail
target=$1
mkdir -p "$target"
tar -C ../.. -cf - -T "$PWD/ops/fleet-sources.txt" | tar -C "$target" -xf -
uv venv --offline --python 3.14 "$target/.venv"
uv pip sync --offline --python "$target/.venv/bin/python" ops/fleet-requirements.txt
uv pip check --python "$target/.venv/bin/python"
(
    cd "$target"
    PYTHONPATH=packages/mps/src .venv/bin/python -B -c '
import sys
from flows import fleet_probe, zds_follow, recovery_events
assert "prefect" not in sys.modules'
)
