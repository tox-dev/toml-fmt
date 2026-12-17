from __future__ import annotations

import runpy
from typing import TYPE_CHECKING

import pytest

from tasks import workspace_cutoffs

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("packages", "manual", "expected"),
    [
        pytest.param("", "", [], id="no-exceptions"),
        pytest.param(
            "packages.python-sbom-backend.uploaded-prior-to = 2026-12-15T00:20:00Z\n"
            "packages.release-creator.uploaded-prior-to = 2026-12-08T03:33:00Z",
            "",
            ["python-sbom-backend=2026-12-15T00:20:00+00:00"],
            id="only-newer-than-cutoff",
        ),
        pytest.param(
            "packages.example.uploaded-prior-to = 2026-12-10T00:00:00Z",
            "example=2026-12-11\nother=2026-12-12",
            ["example=2026-12-10T00:00:00+00:00", "example=2026-12-11", "other=2026-12-12"],
            id="manual-overrides-last",
        ),
    ],
)
def test_workspace_cutoffs(
    packages: str,
    manual: str,
    expected: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("UV_EXCLUDE_NEWER", "2026-12-09T03:26:51Z")
    monkeypatch.setenv("EXPEDITE", manual)
    (tmp_path / "pyproject.toml").write_text(f"[tool.nab]\n{packages}\n")

    runpy.run_path(workspace_cutoffs.__file__, run_name="__main__")

    assert capsys.readouterr().out.strip().splitlines() == expected
