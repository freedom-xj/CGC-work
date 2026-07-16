from __future__ import annotations

from pathlib import Path
from typing import Callable
import csv
import re
import traceback

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import numpy as np
import pandas as pd

from .charting import draw_chart, draw_on_axis
from .engine import DatasetEngine
from .importer import SUPPORTED_SUFFIXES
from .models import AnalysisRecipe, BatchResult


ProgressCallback = Callable[[int, int, str], None]
CHART_LABELS_FOR_BATCH = {
    "line": "时序图",
    "scatter": "散点图",
    "histogram": "直方图",
    "spectrum": "频谱图",
}


def process_folder(
    input_dir: str | Path,
    output_dir: str | Path,
    recipe: AnalysisRecipe,
    progress: ProgressCallback | None = None,
) -> list[BatchResult]:
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(
        path for path in input_dir.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
    )
    results: list[BatchResult] = []
    for index, path in enumerate(files, start=1):
        if progress:
            progress(index - 1, len(files), f"正在处理：{path.name}")
        engine: DatasetEngine | None = None
        try:
            if progress:
                progress(index - 1, len(files), f"{path.name}：正在读取文件")
            engine = DatasetEngine(path, recipe.import_options, output_dir / ".cache")
            filter_columns = list(dict.fromkeys(item.column for item in recipe.filters))
            missing_filters = [name for name in filter_columns if name not in engine.columns]
            if missing_filters:
                raise ValueError("缺少全局筛选列：" + ", ".join(missing_filters))
            item_dir = output_dir / path.stem if recipe.group_outputs_by_file else output_dir
            item_dir.mkdir(parents=True, exist_ok=True)
            if progress:
                progress(index - 1, len(files), f"{path.name}：正在计算数据范围")
            rows = engine.row_count(recipe.filters)
            analysis_columns = list(recipe.selected_columns)
            for panel in recipe.panels:
                analysis_columns.extend(panel.columns)
            analysis_columns = [
                name for name in dict.fromkeys(analysis_columns)
                if name in engine.columns
            ]
            panel_warnings: list[str] = []
            if progress:
                progress(index - 1, len(files), f"{path.name}：正在生成图片")
            if recipe.panels:
                panel_warnings = _render_dashboard(engine, recipe, item_dir, path.stem, rows)
            elif recipe.chart_type != "none" and recipe.selected_columns:
                frame = engine.plot_data(recipe.selected_columns, recipe.filters)
                figure = Figure(figsize=(12, 7), dpi=120)
                FigureCanvasAgg(figure)
                draw_chart(figure, frame, recipe.chart_type, path.name)
                figure.savefig(item_dir / f"{path.stem}_{recipe.chart_type}.png", dpi=300)
            if recipe.include_statistics and analysis_columns:
                if progress:
                    progress(index - 1, len(files), f"{path.name}：正在生成统计结果")
                stats = engine.statistics(analysis_columns, recipe.filters)
                stats.to_excel(item_dir / f"{path.stem}_统计结果.xlsx", index=False)
            if recipe.export_filtered_data:
                if progress:
                    progress(index - 1, len(files), f"{path.name}：正在导出筛选数据")
                engine.export_csv(item_dir / f"{path.stem}_处理后数据.csv", recipe.filters)
            status = "部分成功" if panel_warnings else "成功"
            results.append(BatchResult(str(path), status, rows, "；".join(panel_warnings)))
        except Exception as exc:  # noqa: BLE001 - batch must isolate per-file errors
            results.append(BatchResult(str(path), "失败", 0, str(exc)))
            error_dir = output_dir / path.stem if recipe.group_outputs_by_file else output_dir
            error_dir.mkdir(parents=True, exist_ok=True)
            error_name = "错误日志.txt" if recipe.group_outputs_by_file else f"{path.stem}_错误日志.txt"
            (error_dir / error_name).write_text(traceback.format_exc(), encoding="utf-8")
        finally:
            if engine is not None:
                engine.close()
    if progress:
        progress(len(files), len(files), "批处理完成")
    _write_summary(output_dir / "批处理汇总.csv", results)
    return results


def _render_dashboard(
    engine: DatasetEngine,
    recipe: AnalysisRecipe,
    item_dir: Path,
    stem: str,
    total_rows: int,
) -> list[str]:
    rows = max(1, recipe.grid_rows)
    columns = max(1, recipe.grid_columns)
    figure = Figure(figsize=(6.5 * columns, 4.3 * rows), dpi=120)
    FigureCanvasAgg(figure)
    axes = np.asarray(figure.subplots(rows, columns, squeeze=False)).reshape(-1)
    warnings: list[str] = []
    for index, axis in enumerate(axes):
        if index >= len(recipe.panels):
            axis.axis("off")
            continue
        panel = recipe.panels[index]
        raw_title = panel.title or CHART_LABELS_FOR_BATCH.get(panel.chart_type, panel.chart_type)
        title = re.sub(r"^面板\s*\d+\s*[·:：\-]?\s*", "", raw_title)
        missing = [name for name in panel.columns if name not in engine.columns]
        if missing:
            message = "缺少列：" + ", ".join(missing)
            axis.text(0.5, 0.5, message, ha="center", va="center")
            axis.set_title(title)
            warnings.append(f"{title}{message}")
            continue
        if not panel.columns:
            axis.text(0.5, 0.5, "未配置变量", ha="center", va="center")
            axis.set_title(title)
            continue
        try:
            frame = engine.plot_data(panel.columns, recipe.filters, total_rows=total_rows)
            draw_on_axis(
                axis,
                frame,
                panel.chart_type,
                title,
                panel.sampling_frequency,
                panel.spectrum_method,
                panel.series_groups,
            )
            if recipe.export_individual_panels:
                panel_figure = Figure(figsize=(10, 6), dpi=120)
                FigureCanvasAgg(panel_figure)
                draw_chart(
                    panel_figure,
                    frame,
                    panel.chart_type,
                    title,
                    panel.sampling_frequency,
                    panel.spectrum_method,
                    panel.series_groups,
                )
                safe_title = re.sub(r'[<>:"/\\|?*]+', "_", title)
                panel_figure.savefig(item_dir / f"{stem}_面板{index + 1}_{safe_title}.png", dpi=300)
        except Exception as exc:  # noqa: BLE001 - isolate individual panels
            axis.clear()
            axis.text(0.5, 0.5, str(exc), ha="center", va="center")
            axis.set_title(title)
            warnings.append(f"{title}失败：{exc}")
    figure.tight_layout()
    figure.savefig(item_dir / f"{stem}_多面板.png", dpi=300)
    return warnings


def _write_summary(path: Path, results: list[BatchResult]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["文件", "状态", "筛选后行数", "说明"])
        for item in results:
            writer.writerow([item.file, item.status, item.rows, item.message])
