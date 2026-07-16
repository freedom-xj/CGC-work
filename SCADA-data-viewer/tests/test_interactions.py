from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication  # noqa: E402

from scada_viewer.charts import InteractiveChartWidget  # noqa: E402
from scada_viewer.dialogs import FilterDialog  # noqa: E402
from scada_viewer.engine import DatasetEngine  # noqa: E402
from scada_viewer.models import FilterCondition, ImportOptions  # noqa: E402


def test_filter_dialog_edits_multiple_conditions() -> None:
    application = QApplication.instance() or QApplication([])
    dialog = FilterDialog(
        ["风速", "功率", "状态"],
        [FilterCondition("风速", ">=", "3")],
    )
    try:
        dialog._add_condition(FilterCondition("功率", "<", "100", "AND"))
        dialog._add_condition(FilterCondition("状态", "=", "运行", "OR"))
        conditions = dialog.conditions()
        assert len(conditions) == 3
        assert conditions[0] == FilterCondition("风速", ">=", "3", "AND")
        assert conditions[1] == FilterCondition("功率", "<", "100", "AND")
        assert conditions[2] == FilterCondition("状态", "=", "运行", "OR")
    finally:
        dialog.close()
        application.processEvents()


def test_chart_scroll_zoom_and_crosshair_inspects_nearest_point(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    source = tmp_path / "points.csv"
    source.write_text("时间,风速\n2026-01-01 00:00:00,3\n2026-01-01 00:10:00,4\n", encoding="utf-8")
    engine = DatasetEngine(source, ImportOptions())
    canvas = InteractiveChartWidget("line")
    try:
        success, _message = canvas.add_variable(engine, "风速")
        assert success
        canvas.canvas.draw()
        axis = canvas.figure.axes[0]
        data_line = next(line for line in axis.lines if not line.get_label().startswith("_"))
        x_value, y_value = data_line.get_xydata()[0]
        x_pixel, y_pixel = data_line.get_transform().transform([[x_value, y_value]])[0]

        canvas.crosshair_button.setChecked(True)
        move_event = SimpleNamespace(
            inaxes=axis,
            xdata=float(x_value),
            ydata=float(y_value),
            x=float(x_pixel),
            y=float(y_pixel),
            button=1,
        )
        canvas._on_mouse_move(move_event)
        assert canvas._crosshair_vertical.get_visible()
        assert canvas._crosshair_horizontal.get_visible()
        assert canvas._point_annotation.get_visible()
        assert "风速" in canvas.point_info.text()

        old_width = axis.get_xlim()[1] - axis.get_xlim()[0]
        original_xlim = axis.get_xlim()
        original_ylim = axis.get_ylim()
        canvas._on_scroll_zoom(SimpleNamespace(
            inaxes=axis,
            xdata=float(x_value),
            ydata=float(y_value),
            button="up",
        ))
        new_width = axis.get_xlim()[1] - axis.get_xlim()[0]
        assert new_width < old_width
        canvas.navigation_toolbar.home()
        assert abs(axis.get_xlim()[0] - original_xlim[0]) < 1e-9
        assert abs(axis.get_xlim()[1] - original_xlim[1]) < 1e-9
        assert abs(axis.get_ylim()[0] - original_ylim[0]) < 1e-9
        assert abs(axis.get_ylim()[1] - original_ylim[1]) < 1e-9

        canvas._on_canvas_click(move_event)
        assert len(canvas._coordinate_markers) == 1
        marker, annotation = canvas._coordinate_markers[0]
        assert marker.get_visible()
        assert "X:" in annotation.get_text()
        assert "Y:" in annotation.get_text()
        canvas.clear_coordinate_markers()
        assert not canvas._coordinate_markers
        assert not canvas.clear_markers_button.isEnabled()
    finally:
        canvas.close()
        engine.close()
        application.processEvents()
