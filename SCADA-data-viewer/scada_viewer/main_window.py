from __future__ import annotations

from numbers import Integral, Real
from pathlib import Path
import pandas as pd
from PyQt5.QtCore import QObject, QThread, pyqtSignal, Qt
from PyQt5.QtGui import QCloseEvent, QKeySequence
from PyQt5.QtWidgets import (
    QAction,
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSplitter,
    QTabBar,
    QTabWidget,
    QTableView,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .batch import process_folder
from .charts import CHART_NAMES, InteractiveChartWidget
from .dashboard import DashboardWindow
from .dialogs import FilterDialog, ImportOptionsDialog, StatisticsDialog
from .engine import DatasetEngine
from .importer import preview_file
from .models import AnalysisRecipe, BatchResult, FilterCondition
from .table_model import PagedTableModel
from . import __version__


class BatchWorker(QObject):
    progress = pyqtSignal(int, int, str)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, input_dir: str, output_dir: str, recipe: AnalysisRecipe) -> None:
        super().__init__()
        self.input_dir = input_dir
        self.output_dir = output_dir
        self.recipe = recipe

    def run(self) -> None:
        try:
            results = process_folder(
                self.input_dir,
                self.output_dir,
                self.recipe,
                lambda current, total, message: self.progress.emit(current, total, message),
            )
            self.completed.emit(results)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"SCADA 本地数据查看器 v{__version__}")
        self.resize(1420, 860)
        self.engines: dict[int, DatasetEngine] = {}
        self.current_engine: DatasetEngine | None = None
        self.filters: list[FilterCondition] = []
        self.last_chart_type = "none"
        self.batch_thread: QThread | None = None
        self.batch_worker: BatchWorker | None = None
        self.batch_output_dir: str | None = None
        self.dashboard_window: DashboardWindow | None = None
        self._syncing_variable_checks = False
        self._chart_canvas_counts = {chart_type: 0 for chart_type in CHART_NAMES}
        self._statistics_cache: dict[tuple, dict] = {}
        self._statistics_target: tuple[DatasetEngine, str] | None = None
        self._dataset_models: dict[int, PagedTableModel] = {}
        self._dataset_tables: dict[int, QTableView] = {}
        self._dataset_page_labels: dict[int, QLabel] = {}
        self._dataset_tab_pages: dict[int, QWidget] = {}
        self._changing_dataset_tab = False
        self.table_model = PagedTableModel(page_size=2000)
        self._build_ui()
        self._build_actions()
        self._update_status()

    def _build_ui(self) -> None:
        splitter = QSplitter()
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(6, 6, 6, 6)
        self.variable_search = QLineEdit()
        self.variable_search.setPlaceholderText("搜索文件或变量…")
        self.variable_search.setClearButtonEnabled(True)
        self.variable_search.textChanged.connect(self._filter_variable_tree)
        left_layout.addWidget(self.variable_search)
        drawing_hint = QLabel("勾选变量：加入当前画布    取消勾选：从当前画布移除")
        drawing_hint.setWordWrap(True)
        drawing_hint.setStyleSheet("color: #666; padding: 0 2px 4px 2px;")
        left_layout.addWidget(drawing_hint)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["数据集 / 变量", "类型"])
        self.tree.setMinimumWidth(270)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.itemClicked.connect(self._tree_item_clicked)
        self.tree.itemChanged.connect(self._variable_check_changed)
        left_layout.addWidget(self.tree, 1)

        self.column_statistics_box = QGroupBox("▼ 当前列统计")
        self.column_statistics_box.setCheckable(True)
        self.column_statistics_box.setChecked(True)
        statistics_box_layout = QVBoxLayout(self.column_statistics_box)
        self.column_statistics_content = QWidget()
        statistics_layout = QGridLayout(self.column_statistics_content)
        statistics_layout.setContentsMargins(0, 0, 0, 0)
        self.column_statistics_title = QLabel("点击左侧变量或数据表表头")
        self.column_statistics_title.setWordWrap(True)
        self.column_statistics_title.setStyleSheet("font-weight: 600;")
        statistics_layout.addWidget(self.column_statistics_title, 0, 0, 1, 2)
        self.column_statistics_labels: dict[str, QLabel] = {}
        statistic_names = [
            ("总数", "总行数"),
            ("有效数", "有效数"),
            ("缺失数", "缺失数"),
            ("最小值", "最小值"),
            ("最大值", "最大值"),
            ("均值", "均值"),
            ("中位数", "中位数"),
            ("标准差", "标准差"),
        ]
        for row, (field, label_text) in enumerate(statistic_names, start=1):
            statistics_layout.addWidget(QLabel(label_text), row, 0)
            value = QLabel("—")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            statistics_layout.addWidget(value, row, 1)
            self.column_statistics_labels[field] = value
        statistics_box_layout.addWidget(self.column_statistics_content)
        self.column_statistics_box.toggled.connect(self._toggle_statistics_panel)
        left_layout.addWidget(self.column_statistics_box)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.analysis_tabs = QTabWidget()
        self.analysis_tabs.setTabsClosable(True)
        self.analysis_tabs.setMovable(True)
        self.analysis_tabs.tabCloseRequested.connect(self._close_analysis_tab)
        self.analysis_tabs.currentChanged.connect(self._analysis_tab_changed)

        table_page = QWidget()
        table_layout = QVBoxLayout(table_page)
        table_layout.setContentsMargins(0, 0, 0, 0)
        self.dataset_tabs = QTabWidget()
        self.dataset_tabs.setMovable(True)
        self.dataset_tabs.currentChanged.connect(self._dataset_table_tab_changed)

        initial_table_page = QWidget()
        initial_table_layout = QVBoxLayout(initial_table_page)
        self.page_label = QLabel("尚未加载数据")
        initial_table_layout.addWidget(self.page_label)
        table_hint = QLabel("单击单元格；单击行号选择整行；单击列名选择整列；按住 Ctrl 可多选")
        table_hint.setStyleSheet("color: #666;")
        initial_table_layout.addWidget(table_hint)
        self.table = QTableView()
        self.table.setModel(self.table_model)
        self._configure_data_table(self.table)
        initial_table_layout.addWidget(self.table, 1)
        self.dataset_tabs.addTab(initial_table_page, "尚未加载")
        table_layout.addWidget(self.dataset_tabs, 1)
        self.analysis_tabs.addTab(table_page, "数据表")
        self.analysis_tabs.tabBar().setTabButton(0, QTabBar.RightSide, None)
        self.analysis_tabs.tabBar().setTabButton(0, QTabBar.LeftSide, None)
        right_layout.addWidget(self.analysis_tabs, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        self.setCentralWidget(splitter)

        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)

    def _build_actions(self) -> None:
        toolbar = QToolBar("主要操作")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        self.open_action = QAction("导入文件", self)
        self.open_action.setShortcut(QKeySequence.Open)
        self.open_action.setStatusTip("导入一个或多个文件；可在文件选择窗口中多选")
        self.open_action.triggered.connect(self.open_file)
        toolbar.addAction(self.open_action)

        previous = QAction("上一页", self)
        previous.triggered.connect(self.previous_page)
        toolbar.addAction(previous)
        next_action = QAction("下一页", self)
        next_action.triggered.connect(self.next_page)
        toolbar.addAction(next_action)
        toolbar.addSeparator()

        add_filter = QAction("筛选条件", self)
        add_filter.triggered.connect(self.add_filter)
        toolbar.addAction(add_filter)
        clear_filter = QAction("清除筛选", self)
        clear_filter.triggered.connect(self.clear_filters)
        toolbar.addAction(clear_filter)

        statistics = QAction("统计", self)
        statistics.triggered.connect(self.show_statistics)
        toolbar.addAction(statistics)
        toolbar.addSeparator()

        time_chart = QAction("新建时序图", self)
        time_chart.setStatusTip("创建空白时序画布，再从左侧勾选变量")
        time_chart.triggered.connect(lambda _checked=False: self.create_chart_canvas("line"))
        toolbar.addAction(time_chart)
        scatter = QAction("新建散点图", self)
        scatter.setStatusTip("创建空白散点画布，再依次勾选 X、Y 变量")
        scatter.triggered.connect(lambda _checked=False: self.create_chart_canvas("scatter"))
        toolbar.addAction(scatter)
        histogram = QAction("新建直方图", self)
        histogram.setStatusTip("创建空白直方图画布，再从左侧勾选变量")
        histogram.triggered.connect(lambda _checked=False: self.create_chart_canvas("histogram"))
        toolbar.addAction(histogram)
        spectrum = QAction("新建频谱图", self)
        spectrum.setStatusTip("创建空白频谱画布，再从左侧勾选变量")
        spectrum.triggered.connect(lambda _checked=False: self.create_chart_canvas("spectrum"))
        toolbar.addAction(spectrum)
        toolbar.addSeparator()

        export = QAction("导出筛选结果", self)
        export.triggered.connect(self.export_current)
        toolbar.addAction(export)
        dashboard = QAction("多面板分析", self)
        dashboard.triggered.connect(self.open_dashboard)
        toolbar.addAction(dashboard)

        file_menu = self.menuBar().addMenu("文件")
        file_menu.addAction(self.open_action)
        file_menu.addAction(export)
        file_menu.addSeparator()
        file_menu.addAction("退出", QApplication.instance().quit)
        data_menu = self.menuBar().addMenu("数据")
        data_menu.addAction(add_filter)
        data_menu.addAction(clear_filter)
        analysis_menu = self.menuBar().addMenu("分析")
        analysis_menu.addAction(statistics)
        analysis_menu.addAction(time_chart)
        analysis_menu.addAction(scatter)
        analysis_menu.addAction(histogram)
        analysis_menu.addAction(spectrum)
        dashboard_menu = self.menuBar().addMenu("多面板")
        dashboard_menu.addAction(dashboard)

    def open_file(self) -> None:
        filters = "数据文件 (*.csv *.txt *.dat *.xlsx *.xls);;所有文件 (*.*)"
        paths, _ = QFileDialog.getOpenFileNames(self, "导入一个或多个数据文件", "", filters)
        if not paths:
            return
        errors: list[str] = []
        for path in paths:
            cursor_set = False
            try:
                preview = preview_file(path)
                dialog = ImportOptionsDialog(preview, self)
                if dialog.exec_() != dialog.Accepted:
                    continue
                QApplication.setOverrideCursor(Qt.WaitCursor)
                cursor_set = True
                engine = DatasetEngine(path, dialog.options())
                key = id(engine)
                self.engines[key] = engine
                root = QTreeWidgetItem([engine.name, f"{len(engine.columns)} 列"])
                root.setData(0, Qt.UserRole, key)
                for column in engine.columns:
                    child = QTreeWidgetItem([column, engine.types[column]])
                    child.setData(0, Qt.UserRole, key)
                    child.setFlags(child.flags() | Qt.ItemIsUserCheckable)
                    child.setCheckState(0, Qt.Unchecked)
                    root.addChild(child)
                self.tree.addTopLevelItem(root)
                root.setExpanded(True)
                self._activate_engine(engine)
                self._filter_variable_tree(self.variable_search.text())
                if self.dashboard_window is not None:
                    self.dashboard_window.update_engines(list(self.engines.values()), engine)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{Path(path).name}：{exc}")
            finally:
                if cursor_set:
                    QApplication.restoreOverrideCursor()
        if errors:
            QMessageBox.warning(self, "部分文件导入失败", "\n".join(errors))

    def _configure_data_table(self, table: QTableView) -> None:
        table.setSelectionBehavior(QTableView.SelectItems)
        table.setSelectionMode(QTableView.ExtendedSelection)
        table.setAlternatingRowColors(True)
        table.setSortingEnabled(False)
        table.horizontalHeader().setSectionsClickable(True)
        table.horizontalHeader().setHighlightSections(True)
        table.verticalHeader().setSectionsClickable(True)
        table.verticalHeader().setHighlightSections(True)
        table.horizontalHeader().sectionClicked.connect(self._table_column_clicked)
        table.setStyleSheet(
            "QTableView::item:selected { background: #9ecbff; color: #111; }"
            "QHeaderView::section:checked { background: #7fb8f3; }"
        )

    def _create_dataset_table_page(
        self,
        engine: DatasetEngine,
    ) -> tuple[QWidget, PagedTableModel, QTableView, QLabel]:
        page = QWidget()
        layout = QVBoxLayout(page)
        page_label = QLabel()
        layout.addWidget(page_label)
        hint = QLabel("单击单元格；单击行号选择整行；单击列名选择整列；按住 Ctrl 可多选")
        hint.setStyleSheet("color: #666;")
        layout.addWidget(hint)
        model = PagedTableModel(page_size=2000)
        model.set_dataset(engine)
        table = QTableView()
        table.setModel(model)
        self._configure_data_table(table)
        layout.addWidget(table, 1)
        return page, model, table, page_label

    def _ensure_dataset_table(self, engine: DatasetEngine) -> int:
        key = id(engine)
        if key in self._dataset_models:
            return self.dataset_tabs.indexOf(self._dataset_tab_pages[key])
        if not self._dataset_models:
            page = self.dataset_tabs.widget(0)
            model = self.table_model
            table = self.table
            page_label = self.page_label
            model.set_dataset(engine)
            self.dataset_tabs.setTabText(0, engine.name)
            index = 0
        else:
            page, model, table, page_label = self._create_dataset_table_page(engine)
            index = self.dataset_tabs.addTab(page, engine.name)
        self._dataset_models[key] = model
        self._dataset_tables[key] = table
        self._dataset_page_labels[key] = page_label
        self._dataset_tab_pages[key] = page
        self.dataset_tabs.tabBar().setTabData(index, key)
        return index

    def _dataset_table_tab_changed(self, index: int) -> None:
        if self._changing_dataset_tab or index < 0:
            return
        key = self.dataset_tabs.tabBar().tabData(index)
        engine = self.engines.get(key)
        if engine is not None:
            self._activate_engine(engine, show_table=False, select_dataset_tab=False)

    def _filter_variable_tree(self, text: str) -> None:
        query = text.strip().casefold()
        for root_index in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(root_index)
            root_match = not query or query in root.text(0).casefold()
            visible_children = 0
            for child_index in range(root.childCount()):
                child = root.child(child_index)
                child_match = (
                    root_match
                    or query in child.text(0).casefold()
                    or query in child.text(1).casefold()
                )
                child.setHidden(not child_match)
                visible_children += int(child_match)
            root.setHidden(not root_match and visible_children == 0)
            if query and visible_children:
                root.setExpanded(True)

    def _toggle_statistics_panel(self, expanded: bool) -> None:
        self.column_statistics_content.setVisible(expanded)
        self.column_statistics_box.setTitle("▼ 当前列统计" if expanded else "▶ 当前列统计")

    def _tree_item_clicked(self, item: QTreeWidgetItem) -> None:
        # A variable click belongs to the active chart canvas.  Only clicking a
        # dataset root changes the table page/current dataset.
        if item.parent() is not None:
            engine = self.engines.get(item.data(0, Qt.UserRole))
            if engine is not None:
                self._show_column_statistics(engine, item.text(0))
            return
        key = item.data(0, Qt.UserRole)
        engine = self.engines.get(key)
        if engine is not None:
            self._activate_engine(engine)

    def _activate_engine(
        self,
        engine: DatasetEngine,
        show_table: bool = True,
        select_dataset_tab: bool = True,
    ) -> None:
        previous_engine = self.current_engine
        key = id(engine)
        table_index = self._ensure_dataset_table(engine)
        self.current_engine = engine
        self.table_model = self._dataset_models[key]
        self.table = self._dataset_tables[key]
        self.page_label = self._dataset_page_labels[key]
        self.filters = list(self.table_model.filters)
        if self.dashboard_window is not None:
            self.dashboard_window.current_engine = engine
        if previous_engine is not engine:
            self._reset_column_statistics()
        if select_dataset_tab and self.dataset_tabs.currentIndex() != table_index:
            self._changing_dataset_tab = True
            try:
                self.dataset_tabs.setCurrentIndex(table_index)
            finally:
                self._changing_dataset_tab = False
        if show_table:
            self.analysis_tabs.setCurrentIndex(0)
        self._update_status()

    def _close_analysis_tab(self, index: int) -> None:
        if index <= 0:
            return
        widget = self.analysis_tabs.widget(index)
        self.analysis_tabs.removeTab(index)
        if widget is not None:
            widget.deleteLater()
        self._sync_variable_checks()

    def create_chart_canvas(self, chart_type: str) -> None:
        """Create an empty chart; tree checkboxes populate the active chart."""
        if chart_type not in CHART_NAMES:
            raise ValueError(f"不支持的图形类型：{chart_type}")
        self._chart_canvas_counts[chart_type] += 1
        canvas_number = self._chart_canvas_counts[chart_type]
        tab_name = f"{CHART_NAMES[chart_type]} {canvas_number}"
        widget = InteractiveChartWidget(chart_type, list(self.filters), self.analysis_tabs)
        widget.variables_changed.connect(self._sync_variable_checks)
        index = self.analysis_tabs.addTab(widget, tab_name)
        self.analysis_tabs.setCurrentIndex(index)
        self.last_chart_type = chart_type
        self._sync_variable_checks()
        self.statusBar().showMessage(f"已创建{tab_name}，请在左侧勾选变量", 4000)

    def active_chart_canvas(self) -> InteractiveChartWidget | None:
        widget = self.analysis_tabs.currentWidget()
        return widget if isinstance(widget, InteractiveChartWidget) else None

    def _analysis_tab_changed(self, _index: int) -> None:
        self._sync_variable_checks()

    def _sync_variable_checks(self) -> None:
        canvas = self.active_chart_canvas()
        selected_keys = canvas.variable_keys() if canvas is not None else set()
        self._syncing_variable_checks = True
        try:
            for root_index in range(self.tree.topLevelItemCount()):
                root = self.tree.topLevelItem(root_index)
                engine = self.engines.get(root.data(0, Qt.UserRole))
                if engine is None:
                    continue
                source_path = str(engine.path.resolve())
                for child_index in range(root.childCount()):
                    child = root.child(child_index)
                    checked = (source_path, child.text(0)) in selected_keys
                    state = Qt.Checked if checked else Qt.Unchecked
                    if child.checkState(0) != state:
                        child.setCheckState(0, state)
        finally:
            self._syncing_variable_checks = False

    def _set_variable_checked(self, item: QTreeWidgetItem, checked: bool) -> None:
        self._syncing_variable_checks = True
        try:
            item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        finally:
            self._syncing_variable_checks = False

    def _variable_check_changed(self, item: QTreeWidgetItem, column_index: int) -> None:
        if self._syncing_variable_checks or column_index != 0 or item.parent() is None:
            return
        engine = self.engines.get(item.data(0, Qt.UserRole))
        if engine is None:
            self._set_variable_checked(item, False)
            return
        canvas = self.active_chart_canvas()
        checked = item.checkState(0) == Qt.Checked
        if canvas is None:
            if checked:
                self._set_variable_checked(item, False)
                self.statusBar().showMessage("请先点击工具栏创建图形画布", 4000)
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if checked:
                success, message = canvas.add_variable(engine, item.text(0))
                if not success:
                    self._set_variable_checked(item, False)
                self.statusBar().showMessage(message, 5000)
            else:
                canvas.remove_variable(engine, item.text(0))
                self.statusBar().showMessage(f"已从当前画布移除：{item.text(0)}", 3000)
        except Exception as exc:  # noqa: BLE001
            self._sync_variable_checks()
            QMessageBox.critical(self, "绘图失败", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def previous_page(self) -> None:
        self.table_model.previous_page()
        self._update_status()

    def next_page(self) -> None:
        if not self.table_model.next_page():
            self.statusBar().showMessage("已经到达最后一页", 3000)
        self._update_status()

    def add_filter(self) -> None:
        if not self._require_dataset():
            return
        dialog = FilterDialog(self.current_engine.columns, list(self.filters), self)
        if dialog.exec_() != dialog.Accepted:
            return
        previous_filters = list(self.filters)
        self.filters = dialog.conditions()
        try:
            self.table_model.set_filters(self.filters)
            self._update_status()
            if self._statistics_target and self._statistics_target[0] is self.current_engine:
                self._show_column_statistics(*self._statistics_target)
        except Exception as exc:  # noqa: BLE001
            self.filters = previous_filters
            self.table_model.set_filters(previous_filters)
            QMessageBox.warning(self, "筛选失败", str(exc))

    def clear_filters(self) -> None:
        self.filters.clear()
        if self.current_engine:
            self.table_model.set_filters([])
        self._update_status()
        if self._statistics_target and self._statistics_target[0] is self.current_engine:
            self._show_column_statistics(*self._statistics_target)

    def _table_column_clicked(self, section: int) -> None:
        if self.current_engine is None or not 0 <= section < len(self.table_model.frame.columns):
            return
        self._show_column_statistics(self.current_engine, str(self.table_model.frame.columns[section]))

    def _reset_column_statistics(self) -> None:
        self._statistics_target = None
        self.column_statistics_title.setText("点击左侧变量或数据表表头")
        for label in self.column_statistics_labels.values():
            label.setText("—")

    @staticmethod
    def _format_statistic(value) -> str:
        if value is None or pd.isna(value):
            return "—"
        if isinstance(value, Integral):
            return f"{int(value):,}"
        if isinstance(value, Real):
            return f"{float(value):,.6g}"
        return str(value)

    def _show_column_statistics(self, engine: DatasetEngine, column: str) -> None:
        valid_filters = [condition for condition in self.filters if condition.column in engine.columns]
        filter_key = tuple(
            (item.column, item.operator, str(item.value), item.connector)
            for item in valid_filters
        )
        cache_key = (str(engine.path.resolve()), column, filter_key)
        self._statistics_target = (engine, column)
        self.column_statistics_title.setText(f"{engine.name} / {column}")
        cached = self._statistics_cache.get(cache_key)
        if cached is not None:
            for field, label in self.column_statistics_labels.items():
                label.setText(self._format_statistic(cached.get(field)))
            return

        for label in self.column_statistics_labels.values():
            label.setText("计算中…")
        self.statusBar().showMessage(f"正在统计：{engine.name} / {column}")
        self.column_statistics_box.repaint()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            frame = engine.statistics([column], valid_filters)
            result = {} if frame.empty else frame.iloc[0].to_dict()
            self._statistics_cache[cache_key] = result
            for field, label in self.column_statistics_labels.items():
                label.setText(self._format_statistic(result.get(field)))
            self.statusBar().showMessage(f"统计完成：{engine.name} / {column}", 3000)
        except Exception as exc:  # noqa: BLE001
            for label in self.column_statistics_labels.values():
                label.setText("—")
            self.column_statistics_title.setText(f"{engine.name} / {column}（统计失败）")
            self.statusBar().showMessage(str(exc), 5000)
        finally:
            QApplication.restoreOverrideCursor()

    def selected_columns(self) -> list[str]:
        indexes = self.table.selectionModel().selectedColumns() if self.table.selectionModel() else []
        return [str(self.table_model.frame.columns[index.column()]) for index in sorted(indexes, key=lambda x: x.column())]

    def _analysis_columns(self) -> list[str]:
        selected = self.selected_columns()
        if selected:
            return selected
        if not self.current_engine:
            return []
        numeric_tokens = ["INT", "DECIMAL", "FLOAT", "DOUBLE", "REAL", "HUGEINT"]
        return [
            name for name in self.current_engine.columns
            if any(token in self.current_engine.types[name].upper() for token in numeric_tokens)
        ][:20]

    def show_statistics(self) -> None:
        if not self._require_dataset():
            return
        columns = self._analysis_columns()
        if not columns:
            QMessageBox.information(self, "统计", "请选择至少一个变量。")
            return
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            frame = self.current_engine.statistics(columns, self.filters)
            StatisticsDialog(frame, self).exec_()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "统计失败", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def export_current(self) -> None:
        if not self._require_dataset():
            return
        default = str(self.current_engine.path.with_name(self.current_engine.path.stem + "_筛选结果.csv"))
        path, _ = QFileDialog.getSaveFileName(self, "导出筛选结果", default, "CSV 文件 (*.csv)")
        if not path:
            return
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            self.current_engine.export_csv(path, self.filters)
            self.statusBar().showMessage(f"已导出：{path}", 5000)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "导出失败", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def current_recipe(self, name: str = "当前分析方案") -> AnalysisRecipe:
        if not self.current_engine:
            raise RuntimeError("尚未加载数据")
        return AnalysisRecipe(
            name=name,
            filters=list(self.filters),
            selected_columns=self.selected_columns() or self._analysis_columns(),
            include_statistics=True,
            chart_type=self.last_chart_type,
            export_filtered_data=True,
            import_options=self.current_engine.options,
        )

    def save_recipe(self) -> None:
        if not self._require_dataset():
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存分析方案", "分析方案.json", "JSON 文件 (*.json)")
        if not path:
            return
        try:
            self.current_recipe(Path(path).stem).save(path)
            self.statusBar().showMessage(f"方案已保存：{path}", 5000)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "保存失败", str(exc))

    def open_dashboard(self) -> None:
        if not self._require_dataset():
            return
        if self.dashboard_window is not None:
            self.dashboard_window.raise_()
            self.dashboard_window.activateWindow()
            return
        self.dashboard_window = DashboardWindow(
            list(self.engines.values()),
            self.current_engine,
            self.filters,
            self,
        )
        self.dashboard_window.batch_requested.connect(self.run_dashboard_batch)
        self.dashboard_window.destroyed.connect(lambda: setattr(self, "dashboard_window", None))
        self.dashboard_window.show()

    def run_dashboard_batch(self, recipe: AnalysisRecipe) -> None:
        if self.batch_thread is not None:
            QMessageBox.information(self, "批处理", "已有批处理任务正在运行。")
            return
        input_dir = QFileDialog.getExistingDirectory(self, "选择待处理文件夹")
        if not input_dir:
            return
        output_dir = QFileDialog.getExistingDirectory(self, "选择结果输出文件夹")
        if not output_dir:
            return
        self.batch_output_dir = output_dir
        self.batch_thread = QThread(self)
        worker = BatchWorker(input_dir, output_dir, recipe)
        # Keep a Python reference for the full lifetime of the QThread.
        # Without this, PyQt may collect the worker after this method returns,
        # leaving a running thread that never performs the batch job.
        self.batch_worker = worker
        worker.moveToThread(self.batch_thread)
        self.batch_thread.started.connect(worker.run)
        worker.progress.connect(self._batch_progress)
        worker.completed.connect(self._batch_completed)
        worker.failed.connect(self._batch_failed)
        worker.completed.connect(self.batch_thread.quit)
        worker.failed.connect(self.batch_thread.quit)
        self.batch_thread.finished.connect(worker.deleteLater)
        self.batch_thread.finished.connect(self._batch_thread_finished)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.show()
        self.batch_thread.start()

    def _batch_progress(self, current: int, total: int, message: str) -> None:
        self.progress.setValue(0 if not total else int(current / total * 100))
        self.statusBar().showMessage(message)

    def _batch_completed(self, results: list[BatchResult]) -> None:
        successes = sum(item.status == "成功" for item in results)
        partial = sum(item.status == "部分成功" for item in results)
        failures = sum(item.status == "失败" for item in results)
        QMessageBox.information(
            self,
            "批处理完成",
            f"成功：{successes}\n部分成功：{partial}\n失败：{failures}"
            f"\n\n结果目录：{self.batch_output_dir or ''}",
        )

    def _batch_failed(self, message: str) -> None:
        QMessageBox.critical(self, "批处理失败", message)

    def _batch_thread_finished(self) -> None:
        self.batch_thread = None
        self.batch_worker = None
        self.progress.hide()
        self.statusBar().showMessage("就绪", 3000)

    def _require_dataset(self) -> bool:
        if self.current_engine is None:
            QMessageBox.information(self, "提示", "请先导入一个数据文件。")
            return False
        return True

    def _update_status(self) -> None:
        if self.current_engine is None:
            self.page_label.setText("尚未加载数据")
            self.statusBar().showMessage("就绪")
            return
        first = self.table_model.page_index * self.table_model.page_size + 1
        last = first + max(0, len(self.table_model.frame) - 1)
        filter_text = "；".join(
            f"{item.connector if i else ''} {item.column} {item.operator} {item.value or ''}".strip()
            for i, item in enumerate(self.filters)
        )
        self.page_label.setText(
            f"{self.current_engine.name}｜显示第 {first:,}–{last:,} 行｜筛选条件：{filter_text or '无'}"
        )
        self.statusBar().showMessage(f"已加载 {len(self.engines)} 个数据集")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self.batch_thread is not None:
            QMessageBox.warning(self, "任务运行中", "请等待批处理完成后再退出。")
            event.ignore()
            return
        for engine in self.engines.values():
            engine.close()
        event.accept()
