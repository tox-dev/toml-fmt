from __future__ import annotations

import os
import tomllib
from datetime import datetime
from pathlib import Path


def _main() -> None:
    with Path("pyproject.toml").open("rb") as project:
        packages = tomllib.load(project)["tool"]["nab"].get("packages", {})
    cutoff = datetime.fromisoformat(os.environ["UV_EXCLUDE_NEWER"])
    for name, settings in packages.items():
        if isinstance(until := settings.get("uploaded-prior-to"), datetime) and until > cutoff:
            print(f"{name}={until.isoformat()}")
    # uv takes the last cutoff for a package, so manual overrides go last.
    if manual := os.environ["EXPEDITE"]:
        print(manual)


if __name__ == "__main__":
    _main()


__all__ = []
