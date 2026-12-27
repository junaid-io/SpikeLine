"""The demo site: the pipeline on the real sample, then every view of the dashboard."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from vct_pipeline.config import PROJECT_ROOT

pytest.importorskip("streamlit")
pytest.importorskip("vl_convert")
pytestmark = pytest.mark.integration
SAMPLE = PROJECT_ROOT / "data" / "sample"


def _kinds(nodes: list[dict]) -> list[str]:
    return [kind for node in nodes for kind in [node["type"], *_kinds(node.get("children", []))]]


def test_demo_shows_every_view(tmp_path) -> None:
    env = {
        **os.environ,
        "VCT_RAW_DIR": str(SAMPLE),
        "VCT_LAKE_DIR": str(tmp_path / "lake"),
        "VCT_REPORTS_DIR": str(tmp_path / "reports"),
    }
    site = tmp_path / "site"
    for command in (["-m", "vct_pipeline", "run"], ["demo/build.py", str(site)]):
        subprocess.run([sys.executable, *command], cwd=PROJECT_ROOT, env=env, check=True)

    html = (site / "index.html").read_text(encoding="utf-8")
    data = json.loads(html.split('id="data">', 1)[1].split("</script>", 1)[0])
    assert [event["label"] for event in data["seasons"]] == ["Champions 2026", "Champions 2022"]
    view = data["dark"]["2026"]
    assert list(view["tabs"]) == ["Overview", "Map balance", "Agent meta", "Economy", "Players", "Data health", "Live"]
    charts = {name: _kinds(nodes).count("chart") for name, nodes in view["tabs"].items()}
    assert charts == {
        "Overview": 1,
        "Map balance": 2,
        "Agent meta": 2,
        "Economy": 1,
        "Players": 0,
        "Data health": 0,
        "Live": 0,
    }
    assert len(view["maps"]) == 8  # "All maps" and the seven that were played
    assert data["light"]["2026"] != view
    assert (site / "vega.js").stat().st_size > 100_000
