from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
import json


@dataclass(slots=True)
class ImportOptions:
    encoding: str = "utf-8"
    delimiter: str = ","
    header: bool = True
    skip_rows: int = 0
    sheet_name: str | int = 0


@dataclass(slots=True)
class FilterCondition:
    column: str
    operator: str
    value: Any = None
    connector: str = "AND"


@dataclass(slots=True)
class PanelConfig:
    title: str = ""
    chart_type: str = "line"
    columns: list[str] = field(default_factory=list)
    sampling_frequency: float = 1.0
    spectrum_method: str = "welch"
    series_groups: list[list[str]] = field(default_factory=list)
    source_groups: list[list[dict[str, str]]] = field(default_factory=list)


@dataclass(slots=True)
class AnalysisRecipe:
    name: str
    filters: list[FilterCondition] = field(default_factory=list)
    selected_columns: list[str] = field(default_factory=list)
    include_statistics: bool = True
    chart_type: str = "none"
    export_filtered_data: bool = True
    import_options: ImportOptions = field(default_factory=ImportOptions)
    grid_rows: int = 1
    grid_columns: int = 1
    panels: list[PanelConfig] = field(default_factory=list)
    export_individual_panels: bool = True
    group_outputs_by_file: bool = True

    @property
    def required_columns(self) -> list[str]:
        values = list(self.selected_columns)
        values.extend(item.column for item in self.filters)
        for panel in self.panels:
            values.extend(panel.columns)
        return list(dict.fromkeys(values))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: str | Path) -> "AnalysisRecipe":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        payload["filters"] = [FilterCondition(**item) for item in payload.get("filters", [])]
        payload["import_options"] = ImportOptions(**payload.get("import_options", {}))
        payload["panels"] = [PanelConfig(**item) for item in payload.get("panels", [])]
        return cls(**payload)


@dataclass(slots=True)
class BatchResult:
    file: str
    status: str
    rows: int = 0
    message: str = ""
