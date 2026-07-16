from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable
import hashlib
import math
import tempfile

import duckdb
import pandas as pd

from .importer import EXCEL_SUFFIXES, transcode_to_utf8
from .models import FilterCondition, ImportOptions


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("筛选值不能是无穷值或 NaN")
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def parse_filter_value(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    stripped = text.strip()
    if stripped == "":
        return ""
    try:
        return int(stripped)
    except ValueError:
        try:
            return float(stripped)
        except ValueError:
            return stripped


def build_where(filters: Iterable[FilterCondition]) -> str:
    pieces: list[str] = []
    allowed = {">", "<", ">=", "<=", "=", "!=", "包含", "为空", "非空"}
    for index, condition in enumerate(filters):
        if condition.operator not in allowed:
            raise ValueError(f"不支持的筛选操作符：{condition.operator}")
        column = quote_identifier(condition.column)
        if condition.operator == "包含":
            expression = f"CAST({column} AS VARCHAR) LIKE {sql_literal('%' + str(condition.value) + '%')}"
        elif condition.operator == "为空":
            expression = f"{column} IS NULL"
        elif condition.operator == "非空":
            expression = f"{column} IS NOT NULL"
        else:
            expression = f"{column} {condition.operator} {sql_literal(parse_filter_value(condition.value))}"
        if index:
            connector = "OR" if condition.connector.upper() == "OR" else "AND"
            pieces.append(connector)
        pieces.append(f"({expression})")
    return " WHERE " + " ".join(pieces) if pieces else ""


def find_time_column(engine: "DatasetEngine") -> str | None:
    for name in engine.columns:
        type_name = engine.types[name].upper()
        if "TIMESTAMP" in type_name or type_name == "DATE":
            return name
    candidates = {"time", "timestamp", "datetime", "date", "时间", "日期", "时刻"}
    for name in engine.columns:
        normalized = name.strip().lower()
        if normalized in candidates or any(
            token in normalized for token in ["time", "date", "时间", "日期"]
        ):
            return name
    return None


class DatasetEngine:
    """DuckDB-backed view over one local dataset."""

    def __init__(
        self,
        path: str | Path,
        options: ImportOptions | None = None,
        cache_dir: str | Path | None = None,
    ) -> None:
        self.path = Path(path)
        self.options = options or ImportOptions()
        self.cache_dir = Path(cache_dir or Path(tempfile.gettempdir()) / "scada-viewer-cache")
        self.connection = duckdb.connect(database=":memory:")
        self.source_path = self.path
        self._excel_df: pd.DataFrame | None = None
        self._create_source()
        schema = self.connection.execute(f"DESCRIBE SELECT * FROM {self.source_sql}").fetchall()
        self.columns = [row[0] for row in schema]
        self.types = {row[0]: row[1] for row in schema}

    def _create_source(self) -> None:
        suffix = self.path.suffix.lower()
        if suffix in EXCEL_SUFFIXES:
            self._excel_df = pd.read_excel(self.path, sheet_name=self.options.sheet_name)
            self.connection.register("excel_source", self._excel_df)
            self.source_sql = "excel_source"
            return

        encoding = self.options.encoding.lower().replace("_", "-")
        source = self.path
        if encoding not in {"utf-8", "utf8", "utf-8-sig", "ascii"}:
            digest = hashlib.sha256(
                f"{self.path.resolve()}|{self.path.stat().st_size}|{self.path.stat().st_mtime_ns}|{encoding}".encode()
            ).hexdigest()[:20]
            source = self.cache_dir / f"{self.path.stem}-{digest}.utf8{self.path.suffix}"
            if not source.exists():
                transcode_to_utf8(self.path, source, self.options.encoding)
            self.source_path = source

        args = [sql_literal(str(source)), "header=" + ("true" if self.options.header else "false")]
        args.append("delim=" + sql_literal(self.options.delimiter))
        args.append("auto_detect=true")
        args.append("sample_size=200000")
        args.append("ignore_errors=false")
        if self.options.skip_rows:
            args.append(f"skip={int(self.options.skip_rows)}")
        self.source_sql = f"read_csv({', '.join(args)})"

    @property
    def name(self) -> str:
        return self.path.name

    def close(self) -> None:
        self.connection.close()

    def row_count(self, filters: Iterable[FilterCondition] = ()) -> int:
        where = build_where(filters)
        return int(self.connection.execute(f"SELECT count(*) FROM {self.source_sql}{where}").fetchone()[0])

    def fetch_page(
        self,
        offset: int,
        limit: int,
        filters: Iterable[FilterCondition] = (),
    ) -> pd.DataFrame:
        where = build_where(filters)
        query = f"SELECT * FROM {self.source_sql}{where} LIMIT {int(limit)} OFFSET {int(offset)}"
        return self.connection.execute(query).fetch_df()

    def statistics(
        self,
        columns: Iterable[str],
        filters: Iterable[FilterCondition] = (),
    ) -> pd.DataFrame:
        where = build_where(filters)
        rows: list[dict[str, Any]] = []
        for column_name in columns:
            if column_name not in self.columns:
                continue
            column = quote_identifier(column_name)
            type_name = self.types[column_name].upper()
            numeric = any(token in type_name for token in ["INT", "DECIMAL", "FLOAT", "DOUBLE", "REAL", "HUGEINT"])
            base = self.connection.execute(
                f"SELECT count(*) AS total, count({column}) AS valid FROM {self.source_sql}{where}"
            ).fetchone()
            row: dict[str, Any] = {
                "变量": column_name,
                "总数": base[0],
                "有效数": base[1],
                "缺失数": base[0] - base[1],
                "最小值": None,
                "最大值": None,
                "均值": None,
                "中位数": None,
                "标准差": None,
            }
            if numeric:
                values = self.connection.execute(
                    f"SELECT min({column}), max({column}), avg({column}), median({column}), stddev_samp({column}) "
                    f"FROM {self.source_sql}{where}"
                ).fetchone()
                row.update(dict(zip(["最小值", "最大值", "均值", "中位数", "标准差"], values)))
            rows.append(row)
        return pd.DataFrame(rows)

    def plot_data(
        self,
        columns: list[str],
        filters: Iterable[FilterCondition] = (),
        max_points: int = 20_000,
        total_rows: int | None = None,
    ) -> pd.DataFrame:
        if not columns:
            return pd.DataFrame()
        missing = [column for column in columns if column not in self.columns]
        if missing:
            raise ValueError("缺少列：" + ", ".join(missing))
        where = build_where(filters)
        total = self.row_count(filters) if total_rows is None else int(total_rows)
        selection = ", ".join(quote_identifier(item) for item in columns)
        if total <= max_points:
            query = f"SELECT {selection} FROM {self.source_sql}{where}"
        else:
            stride = max(1, math.ceil(total / max_points))
            query = (
                f"WITH numbered AS (SELECT {selection}, row_number() OVER () AS __rn FROM {self.source_sql}{where}) "
                f"SELECT {selection} FROM numbered WHERE ((__rn - 1) % {stride}) = 0 LIMIT {max_points}"
            )
        return self.connection.execute(query).fetch_df()

    def export_csv(
        self,
        target: str | Path,
        filters: Iterable[FilterCondition] = (),
        columns: Iterable[str] | None = None,
    ) -> None:
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        selection = "*" if not columns else ", ".join(quote_identifier(item) for item in columns)
        where = build_where(filters)
        query = f"SELECT {selection} FROM {self.source_sql}{where}"
        self.connection.execute(
            f"COPY ({query}) TO {sql_literal(str(target))} (HEADER, DELIMITER ',')"
        )
