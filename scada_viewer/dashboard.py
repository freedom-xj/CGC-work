from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib import rcParams
from matplotlib.figure import Figure
import numpy as np
import pandas as pd
from PyQt5.QtCore import pyqtSignal, Qt
from PyQt5.QtGui import QImage, QPainter
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QComboBox,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from scipy.signal import welch

from .charts import InteractiveChartWidget
from .engine import DatasetEngine, find_time_column
from .models import AnalysisRecipe, FilterCondition, PanelConfig


rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "SimSun", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False


CHART_TYPES = {
    "时序图": "line",
    "散点图": "scatter",
    "直方图": "histogram",
    "频谱图": "spectrum",
}
CHART_LABELS = {value: label for label, value in CHART_TYPES.items()}


@dataclass(frozen=True)
class VariableRef:
    engine: DatasetEngine
    column: str

    @property
    def key(self) -> tuple[str, str]:
        return str(self.engine.path.resolve()), self.column

    @property
    def label(self) -> str:
        return f"{self.engine.path.stem} / {self.column}"

    def source_dict(self) -> dict[str, str]:
        return {"path": str(self.engine.path.resolve()), "column": self.column}


class SpectrumSettingsDialog(QDialog):
    def __init__(self, frequency: float, method: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("频谱参数")
        form = QFormLayout(self)
        self.frequency = QDoubleSpinBox()
        self.frequency.setDecimals(8)
        self.frequency.setRange(0.00000001, 1_000_000.0)
        self.frequency.setValue(max(frequency, self.frequency.minimum()))
        self.method = QComboBox()
        self.method.addItem("Welch 功率谱密度", "welch")
        self.method.addItem("FFT 幅值谱", "fft")
        self.method.setCurrentIndex(max(0, self.method.findData(method)))
        form.addRow("采样频率（Hz）", self.frequency)
        form.addRow("分析方法", self.method)
        note = QLabel("10分钟一个数据点时，采样频率约为 0.00166667 Hz。")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)


class BatchOptionsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("批处理输出选项")
        layout = QVBoxLayout(self)
        note = QLabel("多面板组合图始终生成。大文件建议先只生成图片。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.individual = QCheckBox("同时保存每个独立面板图片")
        self.individual.setChecked(True)
        self.group_by_file = QCheckBox("每个处理文件单独建立结果文件夹")
        self.group_by_file.setChecked(True)
        self.statistics = QCheckBox("生成描述性统计 Excel（较慢）")
        self.statistics.setChecked(False)
        self.filtered_data = QCheckBox("导出筛选后完整数据（大文件可能非常慢）")
        self.filtered_data.setChecked(False)
        layout.addWidget(self.individual)
        layout.addWidget(self.group_by_file)
        layout.addWidget(self.statistics)
        layout.addWidget(self.filtered_data)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class PlotPanel(QFrame):
    activated = pyqtSignal(int)
    detail_requested = pyqtSignal(int)

    def __init__(
        self,
        engines: list[DatasetEngine],
        number: int,
        filters: list[FilterCondition],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("plotPanel")
        self.engines = engines
        self.number = number
        self.filters = list(filters)
        self.chart_type = "line"
        self.variables: list[VariableRef] = []
        self.scatter_pairs: list[tuple[VariableRef, VariableRef]] = []
        self.pending_x: VariableRef | None = None
        self.sampling_frequency = 1.0
        self.spectrum_method = "welch"
        self._selected = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 7, 7, 7)
        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(self.title_label)
        self.figure = Figure(figsize=(6, 4), dpi=90)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumSize(380, 270)
        self.canvas.mpl_connect("button_press_event", self._canvas_clicked)
        layout.addWidget(self.canvas, 1)
        self.series_label = QLabel()
        self.series_label.setWordWrap(True)
        self.series_label.setStyleSheet("color: #5f6368;")
        layout.addWidget(self.series_label)
        self._update_labels()
        self._draw_message("先选择面板，再点击左侧变量")
        self.set_selected(False)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.activated.emit(self.number - 1)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.detail_requested.emit(self.number - 1)
        super().mouseDoubleClickEvent(event)

    def _canvas_clicked(self, event) -> None:
        self.activated.emit(self.number - 1)
        if getattr(event, "dblclick", False):
            self.detail_requested.emit(self.number - 1)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        border = "#2878d0" if selected else "#c7cbd1"
        width = 2 if selected else 1
        self.setStyleSheet(
            f"QFrame#plotPanel {{ background: white; border: {width}px solid {border}; border-radius: 4px; }}"
            "QFrame#plotPanel QLabel { border: none; }"
        )

    def has_content(self) -> bool:
        return bool(self.variables or self.scatter_pairs or self.pending_x)

    def set_chart_type(self, chart_type: str, clear: bool = False) -> None:
        if clear:
            self.clear()
        self.chart_type = chart_type
        self._update_labels()
        if not self.has_content():
            message = "依次点击左侧的 X、Y 变量" if chart_type == "scatter" else "点击左侧变量即可绘图"
            self._draw_message(message)

    def add_variable(self, engine: DatasetEngine, column: str) -> str:
        reference = VariableRef(engine, column)
        if self.chart_type == "scatter":
            return self._add_scatter_variable(reference)
        if reference.key in {item.key for item in self.variables}:
            return "该变量已在当前面板中"
        self.variables.append(reference)
        self._update_labels()
        self.refresh()
        return f"已添加：{reference.label}"

    def _add_scatter_variable(self, reference: VariableRef) -> str:
        if self.pending_x is None:
            self.pending_x = reference
            self._update_labels()
            self._draw_message(f"X = {reference.label}\n请再点击同一文件中的 Y 变量")
            return f"已选择 X：{reference.label}"
        if self.pending_x.engine is not reference.engine:
            return "一组散点图的 X、Y 必须来自同一个文件；请重新选择 Y"
        pair_key = (self.pending_x.key, reference.key)
        existing = {(x.key, y.key) for x, y in self.scatter_pairs}
        if pair_key not in existing:
            self.scatter_pairs.append((self.pending_x, reference))
        self.pending_x = None
        self._update_labels()
        self.refresh()
        return "已添加一组散点数据；可继续点击下一组 X、Y"

    def undo_last(self) -> None:
        if self.pending_x is not None:
            self.pending_x = None
        elif self.chart_type == "scatter" and self.scatter_pairs:
            self.scatter_pairs.pop()
        elif self.variables:
            self.variables.pop()
        self._update_labels()
        self.refresh()

    def clear(self) -> None:
        self.variables.clear()
        self.scatter_pairs.clear()
        self.pending_x = None
        self._update_labels()
        self._draw_message("点击左侧变量即可绘图")

    def edit_spectrum_settings(self) -> None:
        dialog = SpectrumSettingsDialog(self.sampling_frequency, self.spectrum_method, self)
        if dialog.exec_() == dialog.Accepted:
            self.sampling_frequency = dialog.frequency.value()
            self.spectrum_method = dialog.method.currentData()
            if self.chart_type == "spectrum" and self.variables:
                self.refresh()

    def _valid_filters(self, engine: DatasetEngine) -> list[FilterCondition]:
        return [condition for condition in self.filters if condition.column in engine.columns]

    def refresh(self, row_counts: dict[str, int] | None = None) -> None:
        if not self.has_content():
            self._draw_message("点击左侧变量即可绘图")
            return
        self.figure.clear()
        axis = self.figure.add_subplot(111)
        errors: list[str] = []
        if self.chart_type == "scatter":
            for x_ref, y_ref in self.scatter_pairs:
                try:
                    frame = x_ref.engine.plot_data(
                        [x_ref.column, y_ref.column],
                        self._valid_filters(x_ref.engine),
                        total_rows=self._known_count(x_ref.engine, row_counts),
                    )
                    axis.scatter(
                        frame[x_ref.column],
                        frame[y_ref.column],
                        s=8,
                        alpha=0.55,
                        label=f"{x_ref.engine.path.stem}: {y_ref.column}/{x_ref.column}",
                    )
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc))
            if self.scatter_pairs:
                axis.set_xlabel(self.scatter_pairs[0][0].column)
                axis.set_ylabel(self.scatter_pairs[0][1].column)
        elif self.chart_type == "histogram":
            for reference in self.variables:
                try:
                    frame = reference.engine.plot_data(
                        [reference.column],
                        self._valid_filters(reference.engine),
                        total_rows=self._known_count(reference.engine, row_counts),
                    )
                    values = pd.to_numeric(frame[reference.column], errors="coerce").dropna()
                    axis.hist(values, bins="auto", alpha=0.45, label=reference.label)
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc))
            axis.set_ylabel("频数")
            axis.set_xlabel(" / ".join(dict.fromkeys(item.column for item in self.variables)))
        elif self.chart_type == "spectrum":
            for reference in self.variables:
                try:
                    frame = reference.engine.plot_data(
                        [reference.column],
                        self._valid_filters(reference.engine),
                        total_rows=self._known_count(reference.engine, row_counts),
                    )
                    values = pd.to_numeric(frame[reference.column], errors="coerce").dropna().to_numpy(dtype=float)
                    if len(values) < 4:
                        continue
                    if self.spectrum_method == "fft":
                        centered = values - np.mean(values)
                        x = np.fft.rfftfreq(len(centered), d=1.0 / self.sampling_frequency)
                        y = np.abs(np.fft.rfft(centered)) * 2.0 / len(centered)
                        axis.set_ylabel("幅值")
                    else:
                        x, y = welch(
                            values,
                            fs=self.sampling_frequency,
                            nperseg=min(256, len(values)),
                        )
                        axis.set_ylabel("功率谱密度")
                    axis.plot(x, y, linewidth=0.9, label=reference.label)
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc))
            axis.set_xlabel("频率 (Hz)")
        else:
            x_names: list[str] = []
            for reference in self.variables:
                try:
                    time_column = find_time_column(reference.engine)
                    columns = [reference.column]
                    if time_column and time_column != reference.column:
                        columns.insert(0, time_column)
                    frame = reference.engine.plot_data(
                        columns,
                        self._valid_filters(reference.engine),
                        total_rows=self._known_count(reference.engine, row_counts),
                    )
                    x = frame[time_column] if time_column and time_column in frame else range(len(frame))
                    axis.plot(x, frame[reference.column], linewidth=0.85, label=reference.label)
                    x_names.append(time_column or "样本序号")
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc))
            axis.set_xlabel(" / ".join(dict.fromkeys(x_names)) if x_names else "时间 / 样本序号")
            y_names = list(dict.fromkeys(reference.column for reference in self.variables))
            axis.set_ylabel(" / ".join(y_names) if y_names else "数值")
        series_count = len(self.scatter_pairs) if self.chart_type == "scatter" else len(self.variables)
        if series_count > 0:
            axis.legend(fontsize=8)
        axis.set_title(self._plot_title())
        axis.grid(True, alpha=0.2)
        if errors and series_count == 0:
            axis.text(0.5, 0.5, errors[0], ha="center", va="center", transform=axis.transAxes)
        self.figure.set_layout_engine("tight")
        self.canvas.draw_idle()

    @staticmethod
    def _known_count(engine: DatasetEngine, row_counts: dict[str, int] | None) -> int | None:
        if not row_counts:
            return None
        return row_counts.get(str(engine.path.resolve()))

    def config(self) -> PanelConfig:
        if self.chart_type == "scatter":
            ref_groups = [[x_ref, y_ref] for x_ref, y_ref in self.scatter_pairs]
        else:
            ref_groups = [[reference] for reference in self.variables]
        series_groups: list[list[str]] = []
        source_groups: list[list[dict[str, str]]] = []
        for group in ref_groups:
            if self.chart_type == "line":
                reference = group[0]
                time_column = find_time_column(reference.engine)
                columns = [reference.column]
                if time_column and time_column != reference.column:
                    columns.insert(0, time_column)
                series_groups.append(columns)
            else:
                series_groups.append([reference.column for reference in group])
            source_groups.append([reference.source_dict() for reference in group])
        columns = list(dict.fromkeys(column for group in series_groups for column in group))
        return PanelConfig(
            title=self._plot_title(),
            chart_type=self.chart_type,
            columns=columns,
            sampling_frequency=self.sampling_frequency,
            spectrum_method=self.spectrum_method,
            series_groups=series_groups,
            source_groups=source_groups,
        )

    def _plot_title(self) -> str:
        if self.chart_type == "scatter" and self.scatter_pairs:
            pairs = [f"{y.column}-{x.column}" for x, y in self.scatter_pairs]
            name = "、".join(dict.fromkeys(pairs))
        else:
            names = list(dict.fromkeys(reference.column for reference in self.variables))
            name = "、".join(names)
        return f"{name} {CHART_LABELS[self.chart_type]}".strip()

    def set_config(self, config: PanelConfig, default_engine: DatasetEngine) -> None:
        self.clear()
        self.chart_type = config.chart_type
        self.sampling_frequency = config.sampling_frequency
        self.spectrum_method = config.spectrum_method
        by_path = {str(engine.path.resolve()): engine for engine in self.engines}
        restored: list[list[VariableRef]] = []
        for group_index, columns in enumerate(config.series_groups):
            source_group = config.source_groups[group_index] if group_index < len(config.source_groups) else []
            if self.chart_type != "scatter":
                source = source_group[-1] if source_group else {}
                engine = by_path.get(source.get("path", ""), default_engine)
                source_column = source.get("column", columns[-1] if columns else "")
                if source_column in engine.columns:
                    restored.append([VariableRef(engine, source_column)])
                continue
            refs: list[VariableRef] = []
            for column_index, column in enumerate(columns):
                source = source_group[column_index] if column_index < len(source_group) else {}
                engine = by_path.get(source.get("path", ""), default_engine)
                source_column = source.get("column", column)
                if source_column in engine.columns:
                    refs.append(VariableRef(engine, source_column))
            if refs:
                restored.append(refs)
        if self.chart_type == "scatter":
            self.scatter_pairs = [(group[0], group[1]) for group in restored if len(group) >= 2]
        else:
            self.variables = [group[-1] for group in restored]
        self._update_labels()

    def _update_labels(self) -> None:
        active = "（当前）" if self._selected else ""
        self.title_label.setText(f"面板 {self.number} · {CHART_LABELS[self.chart_type]} {active}")
        if self.chart_type == "scatter":
            labels = [f"{x.label} → {y.column}" for x, y in self.scatter_pairs]
            if self.pending_x:
                labels.append(f"等待Y：{self.pending_x.label}")
        else:
            labels = [reference.label for reference in self.variables]
        self.series_label.setText("已添加：" + "；".join(labels) if labels else "尚未添加变量")

    def _draw_message(self, message: str) -> None:
        self.figure.clear()
        axis = self.figure.add_subplot(111)
        axis.text(0.5, 0.5, message, ha="center", va="center", wrap=True)
        axis.set_axis_off()
        self.figure.set_layout_engine("tight")
        self.canvas.draw_idle()


class PanelDetailWindow(QMainWindow):
    """Interactive drill-down for one dashboard panel."""

    def __init__(self, panel: PlotPanel, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"面板 {panel.number} 交互详情 - {panel._plot_title()}")
        self.resize(1120, 760)
        self.chart_widget = InteractiveChartWidget(panel.chart_type, panel.filters, self)
        self.setCentralWidget(self.chart_widget)

        if panel.chart_type == "spectrum":
            self.chart_widget.frequency.blockSignals(True)
            self.chart_widget.frequency.setValue(panel.sampling_frequency)
            self.chart_widget.frequency.blockSignals(False)
            self.chart_widget.method.blockSignals(True)
            method_index = self.chart_widget.method.findData(panel.spectrum_method)
            self.chart_widget.method.setCurrentIndex(max(0, method_index))
            self.chart_widget.method.blockSignals(False)
        if panel.chart_type == "scatter":
            for x_reference, y_reference in panel.scatter_pairs:
                self.chart_widget.add_variable(x_reference.engine, x_reference.column)
                self.chart_widget.add_variable(y_reference.engine, y_reference.column)
            if panel.pending_x is not None:
                self.chart_widget.add_variable(panel.pending_x.engine, panel.pending_x.column)
        else:
            for reference in panel.variables:
                self.chart_widget.add_variable(reference.engine, reference.column)


class DashboardWindow(QMainWindow):
    batch_requested = pyqtSignal(object)

    def __init__(
        self,
        engines: list[DatasetEngine],
        current_engine: DatasetEngine,
        filters: list[FilterCondition],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.engines = list(engines)
        self.current_engine = current_engine
        self.filters = list(filters)
        self.panels: list[PlotPanel] = []
        self.detail_windows: dict[int, PanelDetailWindow] = {}
        self.active_index = 0
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("多面板分析工作台")
        self.resize(1450, 900)
        self._build_toolbar()
        self._build_workspace()
        self.rebuild_grid()
        self._populate_tree()

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("多面板工具")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        toolbar.addWidget(QLabel("布局："))
        self.rows = QSpinBox()
        self.rows.setRange(1, 4)
        self.rows.setValue(2)
        toolbar.addWidget(self.rows)
        toolbar.addWidget(QLabel("×"))
        self.columns = QSpinBox()
        self.columns.setRange(1, 4)
        self.columns.setValue(2)
        toolbar.addWidget(self.columns)
        apply_layout = QAction("生成面板", self)
        apply_layout.triggered.connect(lambda _checked=False: self.rebuild_grid())
        toolbar.addAction(apply_layout)
        toolbar.addSeparator()
        self.active_label = QLabel("当前：面板 1")
        toolbar.addWidget(self.active_label)
        toolbar.addWidget(QLabel(" 图形："))
        self.chart_combo = QComboBox()
        for label, value in CHART_TYPES.items():
            self.chart_combo.addItem(label, value)
        self.chart_combo.currentIndexChanged.connect(self.change_active_chart)
        toolbar.addWidget(self.chart_combo)
        spectrum_settings = QAction("频谱参数", self)
        spectrum_settings.triggered.connect(lambda _checked=False: self.active_panel().edit_spectrum_settings())
        toolbar.addAction(spectrum_settings)
        undo = QAction("撤销一条", self)
        undo.triggered.connect(lambda _checked=False: self.active_panel().undo_last())
        toolbar.addAction(undo)
        clear = QAction("清空面板", self)
        clear.triggered.connect(lambda _checked=False: self.active_panel().clear())
        toolbar.addAction(clear)
        refresh = QAction("刷新全部", self)
        refresh.triggered.connect(lambda _checked=False: self.refresh_all())
        toolbar.addAction(refresh)
        save_panel = QAction("保存当前面板", self)
        save_panel.triggered.connect(lambda _checked=False: self.save_active_panel_image())
        toolbar.addAction(save_panel)
        save_dashboard = QAction("保存多面板", self)
        save_dashboard.triggered.connect(lambda _checked=False: self.save_dashboard_image())
        toolbar.addAction(save_dashboard)
        toolbar.addSeparator()
        save = QAction("保存方案", self)
        save.triggered.connect(lambda _checked=False: self.save_recipe())
        toolbar.addAction(save)
        load = QAction("打开方案", self)
        load.triggered.connect(lambda _checked=False: self.load_recipe())
        toolbar.addAction(load)
        batch = QAction("批处理", self)
        batch.triggered.connect(lambda _checked=False: self.request_batch())
        toolbar.addAction(batch)

    def _build_workspace(self) -> None:
        splitter = QSplitter()
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("数据文件与变量（点击变量即可绘图）"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索变量")
        self.search.textChanged.connect(self.filter_tree)
        left_layout.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["文件 / 变量", "类型"])
        self.tree.itemClicked.connect(self.variable_clicked)
        left_layout.addWidget(self.tree, 1)
        splitter.addWidget(left)
        left.setMinimumWidth(285)
        left.setMaximumWidth(430)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.grid = QGridLayout(self.container)
        self.scroll.setWidget(self.container)
        splitter.addWidget(self.scroll)
        splitter.setStretchFactor(1, 1)
        self.setCentralWidget(splitter)

    def _populate_tree(self) -> None:
        self.tree.clear()
        for engine_index, engine in enumerate(self.engines):
            root = QTreeWidgetItem([engine.name, f"{len(engine.columns)} 列"])
            root.setToolTip(0, str(engine.path))
            root.setData(0, Qt.UserRole, engine_index)
            for column in engine.columns:
                child = QTreeWidgetItem([column, engine.types[column]])
                child.setData(0, Qt.UserRole, engine_index)
                child.setData(1, Qt.UserRole, column)
                root.addChild(child)
            self.tree.addTopLevelItem(root)
            root.setExpanded(True)

    def update_engines(
        self,
        engines: list[DatasetEngine],
        current_engine: DatasetEngine,
    ) -> None:
        configs = [panel.config() for panel in self.panels]
        self.engines = list(engines)
        self.current_engine = current_engine
        self.rebuild_grid(configs)
        self._populate_tree()
        self.statusBar().showMessage("数据文件列表已更新", 4000)

    def filter_tree(self, text: str) -> None:
        needle = text.strip().lower()
        for root_index in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(root_index)
            visible_children = 0
            for child_index in range(root.childCount()):
                child = root.child(child_index)
                visible = not needle or needle in child.text(0).lower()
                child.setHidden(not visible)
                visible_children += int(visible)
            root.setHidden(bool(needle) and visible_children == 0)

    def variable_clicked(self, item: QTreeWidgetItem) -> None:
        if item.parent() is None:
            return
        engine_index = item.data(0, Qt.UserRole)
        column = item.data(1, Qt.UserRole)
        if engine_index is None or not column:
            return
        message = self.active_panel().add_variable(self.engines[int(engine_index)], str(column))
        self.statusBar().showMessage(message, 5000)

    def active_panel(self) -> PlotPanel:
        return self.panels[self.active_index]

    def select_panel(self, index: int) -> None:
        if not 0 <= index < len(self.panels):
            return
        self.active_index = index
        for panel_index, panel in enumerate(self.panels):
            panel.set_selected(panel_index == index)
            panel._update_labels()
        self.active_label.setText(f"当前：面板 {index + 1}")
        self.chart_combo.blockSignals(True)
        self.chart_combo.setCurrentIndex(max(0, self.chart_combo.findData(self.active_panel().chart_type)))
        self.chart_combo.blockSignals(False)

    def change_active_chart(self) -> None:
        if not self.panels:
            return
        panel = self.active_panel()
        chart_type = self.chart_combo.currentData()
        if chart_type == panel.chart_type:
            return
        if panel.has_content():
            answer = QMessageBox.question(
                self,
                "切换图形类型",
                "切换图形类型会清空当前面板，是否继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                self.chart_combo.blockSignals(True)
                self.chart_combo.setCurrentIndex(self.chart_combo.findData(panel.chart_type))
                self.chart_combo.blockSignals(False)
                return
        panel.set_chart_type(chart_type, clear=True)

    def rebuild_grid(self, configs: list[PanelConfig] | None = None) -> None:
        for detail in list(self.detail_windows.values()):
            detail.close()
        self.detail_windows.clear()
        existing = [panel.config() for panel in self.panels] if configs is None else list(configs)
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.panels.clear()
        count = self.rows.value() * self.columns.value()
        for index in range(count):
            panel = PlotPanel(self.engines, index + 1, self.filters, self.container)
            panel.activated.connect(self.select_panel)
            panel.detail_requested.connect(self.open_panel_detail)
            if index < len(existing):
                panel.set_config(existing[index], self.current_engine)
            self.panels.append(panel)
            self.grid.addWidget(panel, index // self.columns.value(), index % self.columns.value())
        self.active_index = 0
        self.select_panel(0)

    def open_panel_detail(self, index: int) -> None:
        if not 0 <= index < len(self.panels):
            return
        panel = self.panels[index]
        if not panel.has_content():
            self.statusBar().showMessage("当前子面板还没有可查看的数据", 4000)
            return
        existing = self.detail_windows.get(index)
        if existing is not None:
            existing.raise_()
            existing.activateWindow()
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            detail = PanelDetailWindow(panel, self)
            self.detail_windows[index] = detail
            detail.destroyed.connect(
                lambda _object=None, panel_index=index: self.detail_windows.pop(panel_index, None)
            )
            detail.show()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "打开子面板失败", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def closeEvent(self, event) -> None:  # noqa: N802
        for detail in list(self.detail_windows.values()):
            detail.close()
        self.detail_windows.clear()
        super().closeEvent(event)

    def refresh_all(self) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            used_engines = {
                reference.engine
                for panel in self.panels
                for reference in panel.variables
            }
            used_engines.update(
                reference.engine
                for panel in self.panels
                for pair in panel.scatter_pairs
                for reference in pair
            )
            row_counts: dict[str, int] = {}
            for engine in used_engines:
                valid_filters = [item for item in self.filters if item.column in engine.columns]
                row_counts[str(engine.path.resolve())] = engine.row_count(valid_filters)
            for panel in self.panels:
                panel.refresh(row_counts)
            self.statusBar().showMessage("所有面板已刷新", 4000)
        finally:
            QApplication.restoreOverrideCursor()

    def recipe(self, name: str = "当前多面板方案") -> AnalysisRecipe:
        return AnalysisRecipe(
            name=name,
            filters=list(self.filters),
            include_statistics=False,
            export_filtered_data=False,
            import_options=self.current_engine.options,
            grid_rows=self.rows.value(),
            grid_columns=self.columns.value(),
            panels=[panel.config() for panel in self.panels],
            export_individual_panels=True,
            group_outputs_by_file=True,
        )

    def request_batch(self) -> None:
        recipe = self.recipe()
        if not any(panel.columns for panel in recipe.panels):
            QMessageBox.information(self, "批处理", "请至少向一个面板添加变量。")
            return
        dialog = BatchOptionsDialog(self)
        if dialog.exec_() != dialog.Accepted:
            return
        recipe.export_individual_panels = dialog.individual.isChecked()
        recipe.group_outputs_by_file = dialog.group_by_file.isChecked()
        recipe.include_statistics = dialog.statistics.isChecked()
        recipe.export_filtered_data = dialog.filtered_data.isChecked()
        self.batch_requested.emit(recipe)

    def save_active_panel_image(self) -> None:
        panel = self.active_panel()
        if not panel.has_content():
            QMessageBox.information(self, "保存图片", "当前面板还没有绘图内容。")
            return
        default = f"面板{panel.number}_{CHART_LABELS[panel.chart_type]}.png"
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "保存当前面板",
            default,
            "PNG 图片 (*.png);;SVG 矢量图 (*.svg);;TIFF 图片 (*.tiff)",
        )
        if not path:
            return
        suffix = Path(path).suffix.lower()
        if not suffix:
            suffix = ".svg" if "SVG" in selected_filter else ".tiff" if "TIFF" in selected_filter else ".png"
            path += suffix
        try:
            panel.figure.savefig(path, dpi=300, bbox_inches="tight")
            self.statusBar().showMessage(f"当前面板已保存：{path}", 6000)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "保存失败", str(exc))

    def save_dashboard_image(self) -> None:
        if not any(panel.has_content() for panel in self.panels):
            QMessageBox.information(self, "保存图片", "多面板中还没有绘图内容。")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "保存整个多面板",
            "多面板分析.png",
            "PNG 图片 (*.png)",
        )
        if not path:
            return
        if not Path(path).suffix:
            path += ".png"
        try:
            self.export_dashboard_image(path)
            self.statusBar().showMessage(f"多面板图片已保存：{path}", 6000)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "保存失败", str(exc))

    def export_dashboard_image(self, path: str | Path, scale: int = 2) -> None:
        size = self.container.size()
        image = QImage(size.width() * scale, size.height() * scale, QImage.Format_ARGB32)
        image.fill(Qt.white)
        painter = QPainter(image)
        try:
            painter.scale(scale, scale)
            self.container.render(painter)
        finally:
            painter.end()
        if not image.save(str(path), "PNG"):
            raise RuntimeError("图片编码失败")

    def save_recipe(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "保存多面板方案", "多面板方案.json", "JSON 文件 (*.json)")
        if not path:
            return
        self.recipe(Path(path).stem).save(path)
        self.statusBar().showMessage(f"方案已保存：{path}", 5000)

    def load_recipe(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "打开多面板方案", "", "JSON 文件 (*.json)")
        if not path:
            return
        try:
            recipe = AnalysisRecipe.load(path)
            if not recipe.panels:
                raise ValueError("该文件不是多面板方案")
            self.rows.setValue(recipe.grid_rows)
            self.columns.setValue(recipe.grid_columns)
            self.filters = list(recipe.filters)
            self.rebuild_grid(recipe.panels)
            self.refresh_all()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "打开失败", str(exc))
