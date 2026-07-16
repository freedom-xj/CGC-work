from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtWidgets import QApplication, QTreeWidgetItem  # noqa: E402

from scada_viewer.charts import InteractiveChartWidget  # noqa: E402
from scada_viewer.engine import DatasetEngine  # noqa: E402
from scada_viewer.main_window import MainWindow  # noqa: E402
from scada_viewer.models import ImportOptions  # noqa: E402


def _add_engine_to_tree(window: MainWindow, engine: DatasetEngine) -> dict[str, QTreeWidgetItem]:
    key = id(engine)
    window.engines[key] = engine
    root = QTreeWidgetItem([engine.name, f"{len(engine.columns)} 列"])
    root.setData(0, Qt.UserRole, key)
    children: dict[str, QTreeWidgetItem] = {}
    for column in engine.columns:
        child = QTreeWidgetItem([column, engine.types[column]])
        child.setData(0, Qt.UserRole, key)
        child.setFlags(child.flags() | Qt.ItemIsUserCheckable)
        child.setCheckState(0, Qt.Unchecked)
        root.addChild(child)
        children[column] = child
    window.tree.addTopLevelItem(root)
    return children


def _make_engines(tmp_path) -> list[DatasetEngine]:
    paths = [tmp_path / "a.csv", tmp_path / "b.csv"]
    for offset, path in enumerate(paths):
        path.write_text(
            "时间,风速,功率\n"
            f"2026-01-01 00:00:00,{3 + offset},{10 + offset}\n"
            f"2026-01-01 00:10:00,{4 + offset},{20 + offset}\n",
            encoding="utf-8",
        )
    return [DatasetEngine(path, ImportOptions()) for path in paths]


def _plotted_lines(canvas: InteractiveChartWidget):
    return [
        line for line in canvas.figure.axes[0].lines
        if not line.get_label().startswith("_")
    ]


def test_chart_canvas_can_be_created_first_and_closed() -> None:
    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        assert window.analysis_tabs.count() == 1
        window._close_analysis_tab(0)
        assert window.analysis_tabs.count() == 1

        window.create_chart_canvas("scatter")
        canvas = window.active_chart_canvas()
        assert isinstance(canvas, InteractiveChartWidget)
        assert canvas.chart_type == "scatter"
        assert window.analysis_tabs.tabText(1) == "散点图 1"
        assert not hasattr(window, "drawing_target_label")

        window._close_analysis_tab(1)
        assert window.analysis_tabs.count() == 1
        assert window.active_chart_canvas() is None
    finally:
        window.close()
        application.processEvents()


def test_tree_checkboxes_control_active_canvas_and_sync_between_tabs(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    engines = _make_engines(tmp_path)
    window = MainWindow()
    try:
        # Canvas-first: a chart may exist before any data is imported.
        window.create_chart_canvas("line")
        line_canvas = window.active_chart_canvas()
        children = [_add_engine_to_tree(window, engine) for engine in engines]
        window._activate_engine(engines[0], show_table=False)

        children[0]["风速"].setCheckState(0, Qt.Checked)
        children[1]["风速"].setCheckState(0, Qt.Checked)
        assert len(line_canvas.variable_keys()) == 2
        assert len(_plotted_lines(line_canvas)) == 2

        line_index = window.analysis_tabs.indexOf(line_canvas)
        window._tree_item_clicked(children[1]["风速"])
        assert window.analysis_tabs.currentIndex() == line_index

        window.create_chart_canvas("histogram")
        histogram_canvas = window.active_chart_canvas()
        assert children[0]["风速"].checkState(0) == Qt.Unchecked
        assert children[1]["风速"].checkState(0) == Qt.Unchecked
        children[0]["功率"].setCheckState(0, Qt.Checked)
        assert len(histogram_canvas.variable_keys()) == 1

        window.analysis_tabs.setCurrentIndex(line_index)
        assert children[0]["风速"].checkState(0) == Qt.Checked
        assert children[1]["风速"].checkState(0) == Qt.Checked
        assert children[0]["功率"].checkState(0) == Qt.Unchecked

        children[1]["风速"].setCheckState(0, Qt.Unchecked)
        assert len(line_canvas.variable_keys()) == 1
        assert len(_plotted_lines(line_canvas)) == 1
    finally:
        window.close()
        application.processEvents()


def test_scatter_checkbox_order_pairs_x_y_and_rejects_cross_file_pair(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    engines = _make_engines(tmp_path)
    window = MainWindow()
    try:
        children = [_add_engine_to_tree(window, engine) for engine in engines]
        window.create_chart_canvas("scatter")
        canvas = window.active_chart_canvas()

        children[0]["风速"].setCheckState(0, Qt.Checked)
        assert canvas.pending_x is not None
        children[1]["功率"].setCheckState(0, Qt.Checked)
        assert children[1]["功率"].checkState(0) == Qt.Unchecked
        assert canvas.pending_x is not None

        children[0]["功率"].setCheckState(0, Qt.Checked)
        assert canvas.pending_x is None
        assert len(canvas.scatter_pairs) == 1
        assert len(canvas.figure.axes[0].collections) == 1
        assert canvas.figure.axes[0].get_xlabel() == "风速"
        assert canvas.figure.axes[0].get_ylabel() == "功率"

        children[0]["风速"].setCheckState(0, Qt.Unchecked)
        assert not canvas.scatter_pairs
        assert canvas.pending_x is not None
        assert canvas.pending_x.column == "功率"
        assert children[0]["功率"].checkState(0) == Qt.Checked
    finally:
        window.close()
        application.processEvents()


def test_clicking_tree_variable_or_table_header_updates_left_statistics(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    engine = _make_engines(tmp_path)[0]
    window = MainWindow()
    try:
        children = _add_engine_to_tree(window, engine)
        window._activate_engine(engine)
        window._tree_item_clicked(children["风速"])
        assert "风速" in window.column_statistics_title.text()
        assert window.column_statistics_labels["最小值"].text() == "3"
        assert window.column_statistics_labels["最大值"].text() == "4"
        assert window.column_statistics_labels["均值"].text() == "3.5"

        power_index = list(window.table_model.frame.columns).index("功率")
        window._table_column_clicked(power_index)
        assert "功率" in window.column_statistics_title.text()
        assert window.column_statistics_labels["均值"].text() == "15"
    finally:
        window.close()
        application.processEvents()


def test_multiple_datasets_have_independent_table_tabs_and_excel_selection(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    engines = _make_engines(tmp_path)
    window = MainWindow()
    try:
        roots = []
        for engine in engines:
            _add_engine_to_tree(window, engine)
            window._activate_engine(engine)
            roots.append(window.tree.topLevelItem(window.tree.topLevelItemCount() - 1))

        assert window.dataset_tabs.count() == 2
        assert window.dataset_tabs.tabText(0) == "a.csv"
        assert window.dataset_tabs.tabText(1) == "b.csv"
        assert window._dataset_models[id(engines[0])] is not window._dataset_models[id(engines[1])]

        window._tree_item_clicked(roots[0])
        assert window.current_engine is engines[0]
        assert window.dataset_tabs.currentIndex() == 0
        table = window.table
        assert table.selectionBehavior() == table.SelectItems

        table.clearSelection()
        table.setCurrentIndex(table.model().index(0, 0))
        assert len(table.selectionModel().selectedIndexes()) == 1
        table.selectRow(0)
        assert len(table.selectionModel().selectedIndexes()) == table.model().columnCount()
        table.selectColumn(1)
        assert len(table.selectionModel().selectedIndexes()) == table.model().rowCount()

        window.dataset_tabs.setCurrentIndex(1)
        assert window.current_engine is engines[1]
        assert window.table_model is window._dataset_models[id(engines[1])]
    finally:
        window.close()
        application.processEvents()


def test_variable_search_and_collapsible_statistics(tmp_path) -> None:
    application = QApplication.instance() or QApplication([])
    engine = _make_engines(tmp_path)[0]
    window = MainWindow()
    try:
        children = _add_engine_to_tree(window, engine)
        window._activate_engine(engine)
        window.variable_search.setText("功率")
        assert not children["功率"].isHidden()
        assert children["风速"].isHidden()
        window.variable_search.clear()
        assert not children["风速"].isHidden()

        assert not window.column_statistics_content.isHidden()
        window.column_statistics_box.setChecked(False)
        assert window.column_statistics_content.isHidden()
        window.column_statistics_box.setChecked(True)
        assert not window.column_statistics_content.isHidden()
    finally:
        window.close()
        application.processEvents()
