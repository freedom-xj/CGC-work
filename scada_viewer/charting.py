from __future__ import annotations

import pandas as pd
from matplotlib import rcParams
from matplotlib.axes import Axes
from matplotlib.figure import Figure
import numpy as np
from scipy.signal import welch


rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "SimSun", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False


def draw_on_axis(
    axis: Axes,
    frame: pd.DataFrame,
    chart_type: str,
    title: str = "",
    sampling_frequency: float = 1.0,
    spectrum_method: str = "welch",
    series_groups: list[list[str]] | None = None,
) -> None:
    axis.clear()
    columns = list(frame.columns)
    if series_groups:
        seen_groups: set[tuple[str, ...]] = set()
        unique_groups: list[list[str]] = []
        for group in series_groups:
            key = tuple(group)
            if key not in seen_groups:
                seen_groups.add(key)
                unique_groups.append(group)
        series_groups = unique_groups
    if frame.empty or not columns:
        axis.text(0.5, 0.5, "没有可绘制的数据", ha="center", va="center")
    elif chart_type == "spectrum":
        signal_columns = [group[-1] for group in (series_groups or []) if group]
        if not signal_columns:
            signal_columns = columns
        plotted = False
        for column in signal_columns:
            values = pd.to_numeric(frame[column], errors="coerce").dropna().to_numpy(dtype=float)
            if len(values) < 4:
                continue
            frequency = max(float(sampling_frequency), 1e-12)
            if spectrum_method == "fft":
                centered = values - np.mean(values)
                x = np.fft.rfftfreq(len(centered), d=1.0 / frequency)
                y = np.abs(np.fft.rfft(centered)) * 2.0 / len(centered)
                axis.set_ylabel("幅值")
            else:
                segment = min(256, len(values))
                x, y = welch(values, fs=frequency, nperseg=segment)
                axis.set_ylabel("功率谱密度")
            axis.plot(x, y, linewidth=0.9, label=str(column))
            plotted = True
        if not plotted:
            axis.text(0.5, 0.5, "频谱分析至少需要4个有效数据点", ha="center", va="center")
        elif len(signal_columns) > 1:
            axis.legend()
        axis.set_xlabel("频率 (Hz)")
    elif chart_type == "histogram":
        for column in columns:
            values = pd.to_numeric(frame[column], errors="coerce").dropna()
            if not values.empty:
                axis.hist(values, bins="auto", alpha=0.55, label=str(column))
        axis.set_ylabel("频数")
        axis.set_xlabel(" / ".join(str(column) for column in columns[:4]))
        if len(columns) > 1:
            axis.legend()
    elif chart_type == "scatter":
        groups = [group for group in (series_groups or []) if len(group) >= 2]
        if not groups and len(columns) >= 2:
            groups = [columns[:2]]
        if not groups:
            axis.text(0.5, 0.5, "散点图至少需要选择两列", ha="center", va="center")
        else:
            for group in groups:
                x_column, y_column = group[0], group[1]
                axis.scatter(
                    frame[x_column],
                    frame[y_column],
                    s=8,
                    alpha=0.55,
                    label=f"{y_column} / {x_column}",
                )
            axis.set_xlabel(str(groups[0][0]))
            axis.set_ylabel(str(groups[0][1]))
            if len(groups) > 1:
                axis.legend()
    else:
        groups = [group for group in (series_groups or []) if group]
        if not groups:
            x_column = columns[0]
            groups = [[x_column, column] for column in columns[1:]] or [[x_column]]
        y_names: list[str] = []
        for group in groups:
            if len(group) >= 2:
                x_column, y_column = group[0], group[1]
                axis.plot(frame[x_column], frame[y_column], linewidth=0.8, label=str(y_column))
                y_names.append(str(y_column))
            else:
                y_column = group[0]
                axis.plot(range(len(frame)), frame[y_column], linewidth=0.8, label=str(y_column))
                y_names.append(str(y_column))
        if len(groups) > 1:
            axis.legend()
        if len(groups[0]) >= 2:
            axis.set_xlabel(str(groups[0][0]))
        axis.set_ylabel(" / ".join(dict.fromkeys(y_names)) if y_names else "数值")
    axis.set_title(title)
    axis.grid(True, alpha=0.2)


def draw_chart(
    figure: Figure,
    frame: pd.DataFrame,
    chart_type: str,
    title: str = "",
    sampling_frequency: float = 1.0,
    spectrum_method: str = "welch",
    series_groups: list[list[str]] | None = None,
) -> None:
    figure.clear()
    axis = figure.add_subplot(111)
    draw_on_axis(
        axis,
        frame,
        chart_type,
        title,
        sampling_frequency,
        spectrum_method,
        series_groups,
    )
    figure.set_layout_engine("tight")
