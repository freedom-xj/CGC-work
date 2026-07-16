from __future__ import annotations

from dataclasses import dataclass

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
import numpy as np
from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QDoubleSpinBox,
    QVBoxLayout,
    QWidget,
)
from scipy.signal import welch

import pandas as pd

from .charting import draw_chart
from .engine import DatasetEngine, find_time_column
from .models import FilterCondition


CHART_NAMES = {
    "line": "时序图",
    "scatter": "散点图",
    "histogram": "直方图",
    "spectrum": "频谱图",
}


@dataclass(frozen=True)
class CanvasVariable:
    engine: DatasetEngine
    column: str

    @property
    def key(self) -> tuple[str, str]:
        return str(self.engine.path.resolve()), self.column

    @property
    def label(self) -> str:
        return f"{self.engine.path.stem} / {self.column}"


class InteractiveChartWidget(QWidget):
    """Canvas-first chart whose variables are controlled by tree checkboxes."""

    variables_changed = pyqtSignal()

    def __init__(
        self,
        chart_type: str,
        filters: list[FilterCondition] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.chart_type = chart_type
        self.filters = list(filters or [])
        self.variables: list[CanvasVariable] = []
        self.scatter_pairs: list[tuple[CanvasVariable, CanvasVariable]] = []
        self.pending_x: CanvasVariable | None = None
        self._row_counts: dict[str, int] = {}
        self._inspection_axis = None
        self._crosshair_vertical = None
        self._crosshair_horizontal = None
        self._point_annotation = None
        self._coordinate_markers: list[tuple[object, object]] = []

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        controls.addWidget(self.summary, 1)
        self.method = QComboBox()
        self.method.addItem("Welch PSD", "welch")
        self.method.addItem("FFT", "fft")
        self.method.setVisible(chart_type == "spectrum")
        self.method.currentIndexChanged.connect(self.refresh)
        controls.addWidget(self.method)
        self.frequency = QDoubleSpinBox()
        self.frequency.setDecimals(8)
        self.frequency.setRange(0.00000001, 1_000_000.0)
        self.frequency.setValue(1.0)
        self.frequency.setPrefix("采样频率 ")
        self.frequency.setSuffix(" Hz")
        self.frequency.setVisible(chart_type == "spectrum")
        self.frequency.valueChanged.connect(self.refresh)
        controls.addWidget(self.frequency)
        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(self.refresh)
        controls.addWidget(refresh_button)
        save = QPushButton("保存图片")
        save.clicked.connect(self.save_image)
        controls.addWidget(save)
        clear = QPushButton("清空变量")
        clear.clicked.connect(self.clear_variables)
        controls.addWidget(clear)
        layout.addLayout(controls)

        self.figure = Figure(figsize=(10, 6), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.figure)
        tool_row = QHBoxLayout()
        self.navigation_toolbar = NavigationToolbar2QT(self.canvas, self)
        toolbar_text = {
            "Home": "复位视图",
            "Back": "后退",
            "Forward": "前进",
            "Pan": "平移",
            "Zoom": "框选缩放",
            "Subplots": "调整边距",
            "Customize": "图形设置",
            "Save": "保存图片",
        }
        for action in self.navigation_toolbar.actions():
            if action.text() in toolbar_text:
                action.setToolTip(toolbar_text[action.text()])
        tool_row.addWidget(self.navigation_toolbar)
        self.crosshair_button = QPushButton("十字光标")
        self.crosshair_button.setCheckable(True)
        self.crosshair_button.setToolTip("开启后将十字线吸附到鼠标附近的数据点")
        self.crosshair_button.toggled.connect(self._toggle_crosshair)
        tool_row.addWidget(self.crosshair_button)
        self.clear_markers_button = QPushButton("清除标记")
        self.clear_markers_button.setEnabled(False)
        self.clear_markers_button.clicked.connect(self.clear_coordinate_markers)
        tool_row.addWidget(self.clear_markers_button)
        self.point_info = QLabel("鼠标滚轮缩放；工具栏可复位、平移和框选缩放")
        self.point_info.setWordWrap(True)
        tool_row.addWidget(self.point_info, 1)
        layout.addLayout(tool_row)
        layout.addWidget(self.canvas, 1)
        self.canvas.mpl_connect("motion_notify_event", self._on_mouse_move)
        self.canvas.mpl_connect("axes_leave_event", self._on_axes_leave)
        self.canvas.mpl_connect("scroll_event", self._on_scroll_zoom)
        self.canvas.mpl_connect("button_press_event", self._on_canvas_click)
        self._draw_message(self._empty_hint())
        self._update_summary()

    def variable_keys(self) -> set[tuple[str, str]]:
        if self.chart_type == "scatter":
            keys = {ref.key for pair in self.scatter_pairs for ref in pair}
            if self.pending_x:
                keys.add(self.pending_x.key)
            return keys
        return {reference.key for reference in self.variables}

    def add_variable(self, engine: DatasetEngine, column: str) -> tuple[bool, str]:
        reference = CanvasVariable(engine, column)
        if reference.key in self.variable_keys():
            return True, "变量已在当前画布中"
        if self.chart_type == "scatter":
            if self.pending_x is None:
                self.pending_x = reference
                self._update_summary()
                self._draw_message(f"X = {reference.label}\n请勾选同一文件中的 Y 变量")
                self.variables_changed.emit()
                return True, "已选择散点图X变量，请继续勾选Y变量"
            if self.pending_x.engine is not engine:
                return False, "一组散点图的X、Y必须来自同一个文件"
            self.scatter_pairs.append((self.pending_x, reference))
            self.pending_x = None
        else:
            self.variables.append(reference)
        self.refresh()
        self._update_summary()
        self.variables_changed.emit()
        return True, "变量已加入当前画布"

    def remove_variable(self, engine: DatasetEngine, column: str) -> None:
        key = (str(engine.path.resolve()), column)
        if self.pending_x and self.pending_x.key == key:
            self.pending_x = None
        self.variables = [reference for reference in self.variables if reference.key != key]
        remaining_reference: CanvasVariable | None = None
        kept_pairs: list[tuple[CanvasVariable, CanvasVariable]] = []
        for x_reference, y_reference in self.scatter_pairs:
            if x_reference.key == key:
                remaining_reference = y_reference
            elif y_reference.key == key:
                remaining_reference = x_reference
            else:
                kept_pairs.append((x_reference, y_reference))
        self.scatter_pairs = kept_pairs
        # Unchecking one member removes only that variable.  Keep its partner
        # checked as the pending X so the user can immediately choose a new Y.
        if remaining_reference is not None and self.pending_x is None:
            self.pending_x = remaining_reference
        self.refresh()
        self._update_summary()
        self.variables_changed.emit()

    def clear_variables(self) -> None:
        self.variables.clear()
        self.scatter_pairs.clear()
        self.pending_x = None
        self._draw_message(self._empty_hint())
        self._update_summary()
        self.variables_changed.emit()

    def refresh(self, *_args) -> None:
        if not self.variable_keys():
            self._draw_message(self._empty_hint())
            self._update_summary()
            return
        if self.chart_type == "scatter" and self.pending_x and not self.scatter_pairs:
            self._draw_message(f"X = {self.pending_x.label}\n请勾选同一文件中的 Y 变量")
            self._update_summary()
            return
        self.figure.clear()
        self._coordinate_markers.clear()
        self.clear_markers_button.setEnabled(False)
        axis = self.figure.add_subplot(111)
        errors: list[str] = []
        counts: dict[str, int] = {}

        def valid_filters(engine: DatasetEngine) -> list[FilterCondition]:
            return [item for item in self.filters if item.column in engine.columns]

        def row_count(engine: DatasetEngine) -> int:
            key = str(engine.path.resolve())
            if key in self._row_counts:
                return self._row_counts[key]
            if key not in counts:
                counts[key] = engine.row_count(valid_filters(engine))
                self._row_counts[key] = counts[key]
            return counts[key]

        if self.chart_type == "scatter":
            for x_ref, y_ref in self.scatter_pairs:
                try:
                    frame = x_ref.engine.plot_data(
                        [x_ref.column, y_ref.column],
                        valid_filters(x_ref.engine),
                        total_rows=row_count(x_ref.engine),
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
        else:
            grouped: dict[DatasetEngine, list[CanvasVariable]] = {}
            for reference in self.variables:
                grouped.setdefault(reference.engine, []).append(reference)
            for engine, references in grouped.items():
                try:
                    columns = list(dict.fromkeys(reference.column for reference in references))
                    time_column = find_time_column(engine) if self.chart_type == "line" else None
                    query_columns = list(columns)
                    if time_column and time_column not in query_columns:
                        query_columns.insert(0, time_column)
                    frame = engine.plot_data(
                        query_columns,
                        valid_filters(engine),
                        total_rows=row_count(engine),
                    )
                    for reference in references:
                        if self.chart_type == "line":
                            x = frame[time_column] if time_column and time_column in frame else range(len(frame))
                            axis.plot(x, frame[reference.column], linewidth=0.85, label=reference.label)
                        elif self.chart_type == "histogram":
                            values = pd.to_numeric(frame[reference.column], errors="coerce").dropna()
                            axis.hist(values, bins="auto", alpha=0.45, label=reference.label)
                        else:
                            values = pd.to_numeric(frame[reference.column], errors="coerce").dropna().to_numpy(dtype=float)
                            if len(values) < 4:
                                continue
                            if self.method.currentData() == "fft":
                                centered = values - np.mean(values)
                                x = np.fft.rfftfreq(len(centered), d=1.0 / self.frequency.value())
                                y = np.abs(np.fft.rfft(centered)) * 2.0 / len(centered)
                                axis.set_ylabel("幅值")
                            else:
                                x, y = welch(
                                    values,
                                    fs=self.frequency.value(),
                                    nperseg=min(256, len(values)),
                                )
                                axis.set_ylabel("功率谱密度")
                            axis.plot(x, y, linewidth=0.9, label=reference.label)
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc))

            names = list(dict.fromkeys(reference.column for reference in self.variables))
            if self.chart_type == "line":
                time_names = [find_time_column(engine) or "样本序号" for engine in grouped]
                axis.set_xlabel(" / ".join(dict.fromkeys(time_names)))
                axis.set_ylabel(" / ".join(names))
            elif self.chart_type == "histogram":
                axis.set_xlabel(" / ".join(names))
                axis.set_ylabel("频数")
            else:
                axis.set_xlabel("频率 (Hz)")

        if self.variable_keys():
            handles, labels = axis.get_legend_handles_labels()
            if handles:
                axis.legend(fontsize=8)
        axis.set_title(self._chart_title())
        axis.grid(True, alpha=0.2)
        if errors and not axis.has_data():
            axis.text(0.5, 0.5, errors[0], ha="center", va="center", transform=axis.transAxes)
        self._prepare_inspection(axis)
        self.figure.set_layout_engine("tight")
        self._reset_navigation_history()
        self.canvas.draw_idle()

    def _chart_title(self) -> str:
        if self.chart_type == "scatter":
            names = [f"{y.column}-{x.column}" for x, y in self.scatter_pairs]
        else:
            names = [reference.column for reference in self.variables]
        prefix = "、".join(dict.fromkeys(names))
        return f"{prefix} {CHART_NAMES[self.chart_type]}".strip()

    def _empty_hint(self) -> str:
        if self.chart_type == "scatter":
            return "在左侧依次勾选同一文件中的 X、Y 变量"
        return "在左侧变量树中勾选变量即可绘图"

    def _update_summary(self) -> None:
        if self.chart_type == "scatter":
            complete = len(self.scatter_pairs)
            pending = f"；等待Y：{self.pending_x.label}" if self.pending_x else "；下一项为X"
            self.summary.setText(f"当前散点组：{complete}{pending}")
        else:
            self.summary.setText(f"当前画布：{len(self.variables)} 个变量")

    def _draw_message(self, message: str) -> None:
        self.figure.clear()
        self._coordinate_markers.clear()
        self.clear_markers_button.setEnabled(False)
        self._inspection_axis = None
        self._crosshair_vertical = None
        self._crosshair_horizontal = None
        self._point_annotation = None
        axis = self.figure.add_subplot(111)
        axis.text(0.5, 0.5, message, ha="center", va="center", wrap=True)
        axis.set_axis_off()
        self.figure.set_layout_engine("tight")
        self.navigation_toolbar.update()
        self.canvas.draw_idle()

    def _reset_navigation_history(self) -> None:
        """Make Home restore the latest freshly-rendered full-data view."""
        self.navigation_toolbar.update()
        if self._inspection_axis is not None:
            self.navigation_toolbar.push_current()

    def _prepare_inspection(self, axis) -> None:
        self._inspection_axis = axis
        x_start = axis.get_xlim()[0]
        y_start = axis.get_ylim()[0]
        self._crosshair_vertical = axis.axvline(
            x_start,
            color="#d9534f",
            linewidth=0.8,
            linestyle="--",
            visible=False,
            zorder=20,
        )
        self._crosshair_horizontal = axis.axhline(
            y_start,
            color="#d9534f",
            linewidth=0.8,
            linestyle="--",
            visible=False,
            zorder=20,
        )
        self._point_annotation = axis.annotate(
            "",
            xy=(x_start, y_start),
            xytext=(12, 12),
            textcoords="offset points",
            bbox={"boxstyle": "round,pad=0.3", "fc": "white", "ec": "#777", "alpha": 0.92},
            arrowprops={"arrowstyle": "->", "color": "#777"},
            visible=False,
            zorder=21,
        )

    def _toggle_crosshair(self, enabled: bool) -> None:
        if enabled:
            self.point_info.setText("十字光标已开启：移动到数据点附近可查看数值")
        else:
            self.point_info.setText("鼠标滚轮缩放；工具栏可复位、平移和框选缩放")
            self._hide_crosshair()

    def _hide_crosshair(self, redraw: bool = True) -> None:
        changed = False
        for artist in (self._crosshair_vertical, self._crosshair_horizontal, self._point_annotation):
            if artist is not None and artist.get_visible():
                artist.set_visible(False)
                changed = True
        if redraw and changed:
            self.canvas.draw_idle()

    def _on_axes_leave(self, _event) -> None:
        if self.crosshair_button.isChecked():
            self._hide_crosshair()

    def _nearest_data_point(self, event) -> tuple[float, float, str] | None:
        axis = event.inaxes
        best: tuple[float, float, str] | None = None
        best_distance = 14.0 ** 2

        def consider(points, transform, label: str) -> None:
            nonlocal best, best_distance
            try:
                values = np.asarray(points, dtype=float)
                if values.ndim != 2 or values.shape[1] != 2 or not len(values):
                    return
                display = np.asarray(transform.transform(values), dtype=float)
                valid = np.isfinite(values).all(axis=1) & np.isfinite(display).all(axis=1)
                if not valid.any():
                    return
                valid_indices = np.flatnonzero(valid)
                distances = (
                    (display[valid, 0] - event.x) ** 2
                    + (display[valid, 1] - event.y) ** 2
                )
                nearest = int(np.argmin(distances))
                distance = float(distances[nearest])
                if distance <= best_distance:
                    index = int(valid_indices[nearest])
                    best_distance = distance
                    best = (float(values[index, 0]), float(values[index, 1]), label)
            except (TypeError, ValueError, OverflowError):
                return

        for line in axis.lines:
            if line in {self._crosshair_vertical, self._crosshair_horizontal}:
                continue
            label = line.get_label()
            if label.startswith("_"):
                continue
            consider(line.get_xydata(), line.get_transform(), label)
        for collection in axis.collections:
            label = collection.get_label()
            if label.startswith("_"):
                continue
            offsets = np.ma.asarray(collection.get_offsets()).filled(np.nan)
            consider(offsets, collection.get_offset_transform(), label)
        return best

    def _on_mouse_move(self, event) -> None:
        if (
            not self.crosshair_button.isChecked()
            or event.inaxes is None
            or event.inaxes is not self._inspection_axis
            or event.xdata is None
            or event.ydata is None
        ):
            return
        point = self._nearest_data_point(event)
        if point is None:
            x_value, y_value = float(event.xdata), float(event.ydata)
            label = ""
            self._point_annotation.set_visible(False)
        else:
            x_value, y_value, label = point
            x_text = event.inaxes.format_xdata(x_value)
            y_text = event.inaxes.format_ydata(y_value)
            self._point_annotation.xy = (x_value, y_value)
            self._point_annotation.set_text(f"{label}\nX: {x_text}\nY: {y_text}")
            self._point_annotation.set_visible(True)
        self._crosshair_vertical.set_xdata([x_value, x_value])
        self._crosshair_horizontal.set_ydata([y_value, y_value])
        self._crosshair_vertical.set_visible(True)
        self._crosshair_horizontal.set_visible(True)
        x_text = event.inaxes.format_xdata(x_value)
        y_text = event.inaxes.format_ydata(y_value)
        prefix = f"{label}｜" if label else ""
        self.point_info.setText(f"{prefix}X: {x_text}　Y: {y_text}")
        self.canvas.draw_idle()

    def _on_scroll_zoom(self, event) -> None:
        if event.inaxes is None or event.xdata is None or event.ydata is None:
            return
        scale = 0.8 if event.button == "up" else 1.25
        axis = event.inaxes
        x_min, x_max = axis.get_xlim()
        y_min, y_max = axis.get_ylim()
        if x_max == x_min or y_max == y_min:
            return
        x_fraction = (event.xdata - x_min) / (x_max - x_min)
        y_fraction = (event.ydata - y_min) / (y_max - y_min)
        x_width = (x_max - x_min) * scale
        y_height = (y_max - y_min) * scale
        axis.set_xlim(event.xdata - x_width * x_fraction, event.xdata + x_width * (1 - x_fraction))
        axis.set_ylim(event.ydata - y_height * y_fraction, event.ydata + y_height * (1 - y_fraction))
        self._hide_crosshair(redraw=False)
        self.navigation_toolbar.push_current()
        self.canvas.draw_idle()

    def _on_canvas_click(self, event) -> None:
        if (
            event.button != 1
            or not self.crosshair_button.isChecked()
            or self.navigation_toolbar.mode
            or event.inaxes is None
            or event.inaxes is not self._inspection_axis
            or event.xdata is None
            or event.ydata is None
        ):
            return
        point = self._nearest_data_point(event)
        if point is None:
            x_value, y_value = float(event.xdata), float(event.ydata)
            series_label = "坐标标记"
        else:
            x_value, y_value, series_label = point
        axis = event.inaxes
        x_text = axis.format_xdata(x_value)
        y_text = axis.format_ydata(y_value)
        marker = axis.plot(
            [x_value],
            [y_value],
            marker="o",
            markersize=6,
            markerfacecolor="#ffb000",
            markeredgecolor="#9b5b00",
            linestyle="None",
            label="_coordinate_marker",
            zorder=25,
        )[0]
        annotation = axis.annotate(
            f"{series_label}\nX: {x_text}\nY: {y_text}",
            xy=(x_value, y_value),
            xytext=(10, -28),
            textcoords="offset points",
            bbox={"boxstyle": "round,pad=0.3", "fc": "#fff8d8", "ec": "#b78200", "alpha": 0.95},
            arrowprops={"arrowstyle": "->", "color": "#b78200"},
            zorder=26,
        )
        self._coordinate_markers.append((marker, annotation))
        self.clear_markers_button.setEnabled(True)
        self.point_info.setText(f"已标记｜X: {x_text}　Y: {y_text}")
        self.canvas.draw_idle()

    def clear_coordinate_markers(self) -> None:
        for marker, annotation in self._coordinate_markers:
            try:
                marker.remove()
                annotation.remove()
            except ValueError:
                pass
        self._coordinate_markers.clear()
        self.clear_markers_button.setEnabled(False)
        self.canvas.draw_idle()

    def save_image(self) -> None:
        if not self.variable_keys():
            QMessageBox.information(self, "保存图片", "当前画布还没有变量。")
            return
        _save_figure(self, self.figure, f"{CHART_NAMES[self.chart_type]}.png")


class ChartDialog(QDialog):
    def __init__(self, frame: pd.DataFrame, chart_type: str, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1000, 680)
        layout = QVBoxLayout(self)
        self.figure = Figure(figsize=(10, 6), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout.addWidget(self.canvas)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        draw_chart(self.figure, frame, chart_type, title)
        self.canvas.draw_idle()


class ChartWidget(QWidget):
    """Embeddable chart used by the main window's closable tabs."""

    def __init__(
        self,
        frame: pd.DataFrame,
        chart_type: str,
        title: str,
        parent=None,
        series_groups: list[list[str]] | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        controls.addWidget(QLabel(title), 1)
        save = QPushButton("保存图片")
        save.clicked.connect(self.save_image)
        controls.addWidget(save)
        layout.addLayout(controls)
        self.figure = Figure(figsize=(10, 6), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout.addWidget(self.canvas, 1)
        draw_chart(self.figure, frame, chart_type, title, series_groups=series_groups)
        self.canvas.draw_idle()

    def save_image(self) -> None:
        _save_figure(self, self.figure, "图表.png")


class TimeSeriesWidget(QWidget):
    """Persistent embedded canvas accepting series from multiple datasets."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.series_keys: set[tuple[str, str]] = set()
        self.y_names: list[str] = []
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.summary = QLabel("选择变量后点击主界面的“时序图”，可继续叠加到此画布。")
        controls.addWidget(self.summary, 1)
        save = QPushButton("保存图片")
        save.clicked.connect(self.save_image)
        controls.addWidget(save)
        clear = QPushButton("清空画布")
        clear.clicked.connect(self.clear)
        controls.addWidget(clear)
        layout.addLayout(controls)
        self.figure = Figure(figsize=(10, 6), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout.addWidget(self.canvas, 1)
        self.axis = self.figure.add_subplot(111)
        self._format_axis()

    def add_frame(
        self,
        frame: pd.DataFrame,
        x_column: str,
        y_columns: list[str],
        source_path: str,
        source_name: str,
    ) -> int:
        added = 0
        for column in y_columns:
            key = (source_path, column)
            if key in self.series_keys or column not in frame.columns:
                continue
            self.axis.plot(
                frame[x_column],
                frame[column],
                linewidth=0.85,
                label=f"{source_name} / {column}",
            )
            self.series_keys.add(key)
            self.y_names.append(column)
            added += 1
        self._format_axis(x_column)
        self.summary.setText(f"当前画布：{len(self.series_keys)} 条时序")
        self.canvas.draw_idle()
        return added

    def _format_axis(self, x_label: str = "时间 / 样本序号") -> None:
        self.axis.set_title("时序对比")
        self.axis.set_xlabel(x_label)
        unique_y = list(dict.fromkeys(self.y_names))
        self.axis.set_ylabel(" / ".join(unique_y) if unique_y else "数值")
        self.axis.grid(True, alpha=0.2)
        if self.series_keys:
            self.axis.legend(fontsize=8)
        self.figure.set_layout_engine("tight")

    def clear(self) -> None:
        self.figure.clear()
        self.axis = self.figure.add_subplot(111)
        self.series_keys.clear()
        self.y_names.clear()
        self.summary.setText("画布已清空，可继续添加时序。")
        self._format_axis()
        self.canvas.draw_idle()

    def save_image(self) -> None:
        if not self.series_keys:
            QMessageBox.information(self, "保存图片", "当前画布还没有时序数据。")
            return
        _save_figure(self, self.figure, "时序对比.png")


def _save_figure(parent: QWidget, figure: Figure, default_name: str) -> None:
    path, selected_filter = QFileDialog.getSaveFileName(
        parent,
        "保存图片",
        default_name,
        "PNG 图片 (*.png);;SVG 矢量图 (*.svg);;TIFF 图片 (*.tiff)",
    )
    if not path:
        return
    if "." not in path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]:
        path += ".svg" if "SVG" in selected_filter else ".tiff" if "TIFF" in selected_filter else ".png"
    try:
        figure.savefig(path, dpi=300, bbox_inches="tight")
    except Exception as exc:  # noqa: BLE001
        QMessageBox.critical(parent, "保存失败", str(exc))


# Backward-compatible name for code/tests created before charts became tabs.
TimeSeriesWindow = TimeSeriesWidget
