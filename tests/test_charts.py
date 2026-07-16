from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pandas as pd  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

from scada_viewer.charts import TimeSeriesWindow  # noqa: E402


def test_time_series_window_overlays_multiple_sources(tmp_path: Path) -> None:
    application = QApplication.instance() or QApplication([])
    window = TimeSeriesWindow()
    first = pd.DataFrame({"时间": pd.date_range("2026-01-01", periods=3, freq="10min"), "功率": [1, 2, 3]})
    second = pd.DataFrame({"时间": pd.date_range("2026-01-01", periods=3, freq="10min"), "功率": [2, 3, 4]})
    try:
        assert window.add_frame(first, "时间", ["功率"], "a.csv", "机组A") == 1
        assert window.add_frame(second, "时间", ["功率"], "b.csv", "机组B") == 1
        assert len(window.axis.lines) == 2
        assert "功率" in window.axis.get_ylabel()
        target = tmp_path / "timeseries.png"
        window.figure.savefig(target, dpi=150)
        assert target.exists() and target.stat().st_size > 0
    finally:
        window.close()
        application.processEvents()

