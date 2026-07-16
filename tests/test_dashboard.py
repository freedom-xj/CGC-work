from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QAction, QApplication  # noqa: E402

from scada_viewer.charts import InteractiveChartWidget  # noqa: E402
from scada_viewer.dashboard import DashboardWindow  # noqa: E402
from scada_viewer.engine import DatasetEngine  # noqa: E402
from scada_viewer.models import ImportOptions  # noqa: E402


def write_sample(path: Path, offset: int = 0) -> None:
    path.write_text(
        "时间,风速,功率\n"
        f"2026-01-01 00:00:00,{3 + offset},{10 + offset}\n"
        f"2026-01-01 00:10:00,{4 + offset},{20 + offset}\n",
        encoding="utf-8",
    )


def test_free_grid_and_click_to_plot_across_datasets(tmp_path: Path) -> None:
    first_path = tmp_path / "unit01.csv"
    second_path = tmp_path / "unit02.csv"
    write_sample(first_path)
    write_sample(second_path, 2)
    application = QApplication.instance() or QApplication([])
    first = DatasetEngine(first_path, ImportOptions())
    second = DatasetEngine(second_path, ImportOptions())
    window = DashboardWindow([first, second], first, [])
    try:
        window.rows.setValue(1)
        window.columns.setValue(2)
        generate = next(
            action for action in window.findChildren(QAction)
            if action.text() == "生成面板"
        )
        generate.trigger()
        application.processEvents()
        assert len(window.panels) == 2

        window.select_panel(0)
        window.variable_clicked(window.tree.topLevelItem(0).child(1))
        window.variable_clicked(window.tree.topLevelItem(1).child(1))
        line_config = window.panels[0].config()
        assert len(line_config.source_groups) == 2
        assert {group[0]["path"] for group in line_config.source_groups} == {
            str(first_path.resolve()),
            str(second_path.resolve()),
        }
        window.panels[0]._canvas_clicked(SimpleNamespace(dblclick=True))
        application.processEvents()
        assert 0 in window.detail_windows
        detail = window.detail_windows[0]
        assert isinstance(detail.chart_widget, InteractiveChartWidget)
        assert len(detail.chart_widget.variable_keys()) == 2

        window.select_panel(1)
        window.chart_combo.setCurrentIndex(window.chart_combo.findData("scatter"))
        window.variable_clicked(window.tree.topLevelItem(0).child(1))
        window.variable_clicked(window.tree.topLevelItem(0).child(2))
        scatter_config = window.panels[1].config()
        assert scatter_config.series_groups == [["风速", "功率"]]
        recipe = window.recipe()
        assert recipe.include_statistics is False
        assert recipe.export_filtered_data is False
        image_path = tmp_path / "dashboard.png"
        window.export_dashboard_image(image_path, scale=1)
        assert image_path.exists()
        assert image_path.stat().st_size > 0
    finally:
        window.close()
        application.processEvents()
        first.close()
        second.close()
