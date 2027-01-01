"""No bridge client or Hue credential loading in this substitute."""

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

from mps.home_lighting import LightChange


@dataclass
class Result:
    verified: int = 1
    unreachable: tuple = ()
    accepted: tuple = ("lamp",)
    unconfirmed: tuple = ()


def record(action):
    with urlopen("http://127.0.0.1:24970/api/v2/concurrency_limits/home-presence-writer") as r:
        assert json.load(r)["active_slots"] == 1
    with Path("calls").open("a") as f:
        print(action, file=f)
    mode = Path("mode").read_text()
    if mode == "error" or (mode == "retry" and len(Path("calls").read_text().splitlines()) == 1):
        raise OSError("ambiguous")
    return Result(unreachable=("lamp (office)",) if mode == "unreachable" else ())


async def apply_changes(changes):
    assert changes == [LightChange(state={"on": False})]
    return record("changes")


async def apply_wind_down(end, brightness):
    assert brightness == 5
    return record(f"fade {end.timestamp()}")


def unreachable_notice(names):
    return names[0]


async def apply_lighting(state):
    assert Path("lighting-state").read_text().strip() == "applying"
    return record(state)
