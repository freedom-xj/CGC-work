from __future__ import annotations

from pathlib import Path

import pandas as pd

from scada_viewer.batch import process_folder
from scada_viewer.engine import DatasetEngine
from scada_viewer.importer import preview_file
from scada_viewer.models import AnalysisRecipe, FilterCondition, ImportOptions, PanelConfig


def write_sample(path: Path, offset: int = 0, encoding: str = "utf-8") -> None:
    rows = ["时间,风速,功率,状态"]
    for index in range(30):
        rows.append(
            f"2026-01-01 00:{index:02d}:00,{index + offset},{(index + offset) * 10},{'运行' if index % 2 == 0 else '停机'}"
        )
    path.write_text("\n".join(rows), encoding=encoding)


def test_preview_engine_filter_statistics_and_export(tmp_path: Path) -> None:
    source = tmp_path / "sample.csv"
    write_sample(source)
    preview = preview_file(source)
    assert preview.options.delimiter == ","

    engine = DatasetEngine(source, preview.options, tmp_path / "cache")
    try:
        assert engine.columns == ["时间", "风速", "功率", "状态"]
        filters = [FilterCondition("风速", ">=", 10)]
        assert engine.row_count(filters) == 20
        page = engine.fetch_page(0, 5, filters)
        assert len(page) == 5
        assert page.iloc[0]["风速"] == 10
        stats = engine.statistics(["风速", "功率"], filters)
        assert list(stats["变量"]) == ["风速", "功率"]
        assert stats.iloc[0]["最小值"] == 10
        plot = engine.plot_data(["风速", "功率"], filters, max_points=8)
        assert 1 <= len(plot) <= 8
        target = tmp_path / "filtered.csv"
        engine.export_csv(target, filters)
        exported = pd.read_csv(target)
        assert len(exported) == 20
    finally:
        engine.close()


def test_gb18030_file_is_transcoded_without_changing_source(tmp_path: Path) -> None:
    source = tmp_path / "gbk.csv"
    write_sample(source, encoding="gb18030")
    original = source.read_bytes()
    preview = preview_file(source)
    engine = DatasetEngine(source, preview.options, tmp_path / "cache")
    try:
        assert "风速" in engine.columns
        assert engine.row_count() == 30
        assert engine.source_path != source
        assert source.read_bytes() == original
    finally:
        engine.close()


def test_recipe_round_trip_and_batch_isolates_missing_columns(tmp_path: Path) -> None:
    input_dir = tmp_path / "input"
    output_dir = tmp_path / "output"
    input_dir.mkdir()
    write_sample(input_dir / "a.csv")
    write_sample(input_dir / "b.csv", offset=2)
    (input_dir / "bad.csv").write_text("时间,其他\n2026-01-01,1", encoding="utf-8")

    recipe = AnalysisRecipe(
        name="测试方案",
        filters=[FilterCondition("风速", ">=", 5)],
        selected_columns=["风速", "功率"],
        include_statistics=True,
        chart_type="scatter",
        export_filtered_data=True,
        import_options=ImportOptions(),
    )
    recipe_path = tmp_path / "recipe.json"
    recipe.save(recipe_path)
    loaded = AnalysisRecipe.load(recipe_path)
    assert loaded.required_columns == ["风速", "功率"]

    results = process_folder(input_dir, output_dir, loaded)
    assert [item.status for item in results].count("成功") == 2
    assert [item.status for item in results].count("失败") == 1
    assert (output_dir / "批处理汇总.csv").exists()
    assert (output_dir / "a" / "a_处理后数据.csv").exists()
    assert (output_dir / "a" / "a_统计结果.xlsx").exists()
    assert (output_dir / "a" / "a_scatter.png").exists()
    assert (output_dir / "bad" / "错误日志.txt").exists()


def test_dashboard_batch_skips_only_the_panel_with_missing_columns(tmp_path: Path) -> None:
    input_dir = tmp_path / "dashboard-input"
    output_dir = tmp_path / "dashboard-output"
    input_dir.mkdir()
    write_sample(input_dir / "unit01.csv")
    recipe = AnalysisRecipe(
        name="四面板",
        filters=[FilterCondition("风速", ">=", 1)],
        import_options=ImportOptions(),
        grid_rows=2,
        grid_columns=2,
        panels=[
            PanelConfig("风速功率时序", "line", ["时间", "风速", "功率"]),
            PanelConfig("风速功率散点", "scatter", ["风速", "功率"]),
            PanelConfig("风速频谱", "spectrum", ["风速"], sampling_frequency=1.0, spectrum_method="welch"),
            PanelConfig("缺列面板", "histogram", ["不存在的列"]),
        ],
    )
    results = process_folder(input_dir, output_dir, recipe)
    assert len(results) == 1
    assert results[0].status == "部分成功"
    assert "缺少列" in results[0].message
    unit_dir = output_dir / "unit01"
    assert (unit_dir / "unit01_多面板.png").exists()
    assert (unit_dir / "unit01_面板1_风速功率时序.png").exists()
    assert (unit_dir / "unit01_面板2_风速功率散点.png").exists()
    assert (unit_dir / "unit01_面板3_风速频谱.png").exists()


def test_batch_can_save_all_images_in_one_flat_output_folder(tmp_path: Path) -> None:
    input_dir = tmp_path / "flat-input"
    output_dir = tmp_path / "flat-output"
    input_dir.mkdir()
    write_sample(input_dir / "unit01.csv")
    recipe = AnalysisRecipe(
        name="平铺图片",
        include_statistics=False,
        export_filtered_data=False,
        export_individual_panels=False,
        group_outputs_by_file=False,
        import_options=ImportOptions(),
        panels=[PanelConfig("风速直方图", "histogram", ["风速"], series_groups=[["风速"]])],
    )
    results = process_folder(input_dir, output_dir, recipe)
    assert results[0].status == "成功"
    assert (output_dir / "unit01_多面板.png").exists()
    assert not (output_dir / "unit01").exists()
