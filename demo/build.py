"""Build the demo site: the real dashboard, saved as one static page.

GitHub Pages cannot run Streamlit. So this runs dashboard/app.py once for every season, map and
colour mode, records what it shows, and writes that next to a small page that draws it again.
The demo therefore never drifts from the app. Run the pipeline first:

    vct --raw-dir data/sample run
    python demo/build.py site
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import altair as alt
import duckdb
import pandas as pd
import streamlit as st
import vl_convert
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "dashboard" / "app.py"
LAKE = Path(os.environ.get("VCT_LAKE_DIR", ROOT / "lake"))
MAP_TAB = "Agent meta"
MARK = "@@chart:"
sys.path.insert(0, str(APP.parent))


class Recorder:
    """Runs the app in one colour mode and keeps its charts, which AppTest does not expose."""

    def __init__(self, dark: bool):
        import charts

        self._palette = charts.DARK if dark else charts.LIGHT
        self._charts: list[dict[str, Any]] = []

    def run(self, season: int | None = None, map_name: str | None = None) -> AppTest:
        import charts

        original = st.altair_chart, charts.palette
        st.altair_chart = self._record
        charts.palette = lambda _dark: self._palette
        try:
            app = AppTest.from_file(str(APP), default_timeout=120).run()
            if season is not None:
                app = app.selectbox[0].set_value(season).run()
            if map_name is not None:
                app = app.selectbox[1].set_value(map_name).run()
        finally:
            st.altair_chart, charts.palette = original
        if app.exception:
            raise RuntimeError(f"the dashboard failed for {season} {map_name}: {app.exception[0].value}")
        return app

    def _record(self, chart: alt.TopLevelMixin, **_: Any) -> None:
        self._charts.append(chart.to_dict())
        st.text(f"{MARK}{len(self._charts) - 1}")

    def chart(self, mark: str) -> dict[str, Any]:
        spec = dict(self._charts[int(mark.removeprefix(MARK))])
        spec["width"] = "container"
        return spec


def _text(value: Any, column: str, fmt: str | None) -> str:
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if fmt == "percent" or (fmt is None and re.search(r"(^|_)(rate|share|reported)$", column)):
        return f"{value:.1%}"
    if fmt:
        return fmt % value
    if isinstance(value, float):
        return f"{value:,.0f}" if value.is_integer() else f"{value:,.2f}"
    text = str(value)
    if re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d", text):
        return datetime.fromisoformat(text).strftime("%b %d, %H:%M UTC")
    return text


def _table(frame: pd.DataFrame, columns: str) -> dict[str, Any]:
    config = json.loads(columns or "{}")
    names = [str(name) for name in frame.columns]
    formats = [(config.get(name) or {}).get("type_config", {}).get("format") for name in names]
    return {
        "type": "table",
        "head": [(config.get(name) or {}).get("label") or name.replace("_", " ") for name in names],
        "numeric": [pd.api.types.is_numeric_dtype(frame[name]) for name in frame.columns],
        "rows": [
            [_text(value, name, fmt) for value, name, fmt in zip(row, names, formats, strict=True)]
            for row in frame.astype(object).itertuples(index=False, name=None)
        ],
    }


def _nodes(block: Any, recorder: Recorder) -> list[dict[str, Any]]:
    """The app's elements in order, as plain data."""
    found: list[dict[str, Any]] = []
    for node in block.children.values():
        kind = getattr(node, "type", "")
        if hasattr(node, "children"):
            inner = _nodes(node, recorder)
            if kind == "expander":
                found.append({"type": "expander", "label": node.label, "children": inner})
            elif kind == "column":
                found.append({"type": "column", "children": inner})
            elif inner and all(child["type"] == "column" for child in inner):
                found.append({"type": "row", "children": inner})
            else:
                found.extend(inner)
        elif kind == "metric":
            found.append({"type": "metric", "label": node.label, "value": node.value, "note": node.delta or ""})
        elif kind == "text" and node.value.startswith(MARK):
            found.append({"type": "chart", "spec": recorder.chart(node.value)})
        elif kind in ("dataframe", "arrow_data_frame"):
            found.append(_table(node.value, node.proto.columns))
        elif kind in ("subheader", "caption", "info", "success"):
            found.append({"type": kind, "text": node.value})
        elif kind != "selectbox":
            raise RuntimeError(f"the demo page cannot show a {kind!r} element yet")
    return found


def _tabs(app: AppTest, recorder: Recorder) -> dict[str, list[dict[str, Any]]]:
    return {tab.label: _nodes(tab, recorder) for tab in app.tabs}


def collect() -> dict[str, Any]:
    games, tournaments = (
        (LAKE / "gold" / "core" / f"{name}.parquet").as_posix() for name in ("fct_games", "dim_tournaments")
    )
    events = duckdb.sql(
        f"""select g.season, string_agg(distinct t.tournament_name, ', ')
            from read_parquet('{games}') g join read_parquet('{tournaments}') t using (tournament_id)
            group by 1 order by 1 desc"""
    ).fetchall()
    data: dict[str, Any] = {
        "seasons": [{"season": season, "label": label.replace("Valorant ", "")} for season, label in events]
    }
    for mode in ("light", "dark"):
        recorder = Recorder(dark=mode == "dark")
        views: dict[str, Any] = {}
        for season, _ in events:
            app = recorder.run(season)
            view: dict[str, Any] = {"tabs": _tabs(app, recorder), "maps": {}}
            if len(app.selectbox) > 1:
                for name in app.selectbox[1].options:
                    view["maps"][name] = _tabs(recorder.run(season, name), recorder)[MAP_TAB]
            views[str(season)] = view
            data.setdefault("title", app.title[0].value)
            data.setdefault("caption", app.caption[0].value)
        data[mode] = views
    return data


def build(out: Path) -> None:
    data = json.dumps(collect(), default=str, separators=(",", ":")).replace("<", "\\u003c")
    out.mkdir(parents=True, exist_ok=True)
    page = (ROOT / "demo" / "page.html").read_text(encoding="utf-8")
    (out / "index.html").write_text(page.replace("__DEMO_DATA__", data, 1), encoding="utf-8")
    # Vega, Vega-Lite and Vega-Embed in one file, so the page loads nothing from other sites.
    (out / "vega.js").write_text(vl_convert.javascript_bundle(), encoding="utf-8")
    for image in ("logo.png", "social-preview.png"):
        shutil.copy(ROOT / "docs" / "images" / image, out)


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    build(target)
    size = sum(path.stat().st_size for path in target.iterdir()) / 1e6
    print(f"demo: {target}/index.html ({size:.1f} MB in all)")
