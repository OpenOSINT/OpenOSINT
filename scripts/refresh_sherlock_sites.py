"""Rewrite openosint/tools/sherlock_sites.json from the sherlock installed in this environment.

    pip install -U sherlock-project && python scripts/refresh_sherlock_sites.py

The list is only used where sherlock's own Python, and so its own list, cannot be found.
"""

import json
from importlib.metadata import distribution
from pathlib import Path

import sherlock_project

from openosint.tools.sherlock_exclusions import FALSE_POSITIVE_SITES, NEVER_QUERIED

TARGET = Path(__file__).resolve().parent.parent / "openosint" / "tools" / "sherlock_sites.json"
UNUSED_FIELDS = {"__comment__", "errorUrl", "isNSFW"}

source = json.loads((Path(sherlock_project.__file__).parent / "resources" / "data.json").read_text(encoding="utf-8"))
skip = {"$schema"} | FALSE_POSITIVE_SITES | NEVER_QUERIED
sites = {
    name: {key: value for key, value in info.items() if key not in UNUSED_FIELDS}
    for name, info in source.items()
    if name not in skip and not info.get("isNSFW")
}
rows = ",\n".join(f"{json.dumps(name)}: {json.dumps(info)}" for name, info in sites.items())
TARGET.write_text("{\n" + rows + "\n}\n", encoding="utf-8")
print(f"{len(sites)} sites from sherlock {distribution('sherlock-project').version}")
