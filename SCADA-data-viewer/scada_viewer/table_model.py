from __future__ import annotations

from typing import Any

import pandas as pd
from PyQt5.QtCore import QAbstractTableModel, QModelIndex, Qt

from .engine import DatasetEngine
from .models import FilterCondition


class PagedTableModel(QAbstractTableModel):
    def __init__(self, page_size: int = 2000) -> None:
        super().__init__()
        self.page_size = page_size
        self.page_index = 0
        self.engine: DatasetEngine | None = None
        self.filters: list[FilterCondition] = []
        self.frame = pd.DataFrame()

    def set_dataset(self, engine: DatasetEngine, filters: list[FilterCondition] | None = None) -> None:
        self.engine = engine
        self.filters = list(filters or [])
        self.page_index = 0
        self.reload()

    def set_filters(self, filters: list[FilterCondition]) -> None:
        self.filters = list(filters)
        self.page_index = 0
        self.reload()

    def reload(self) -> None:
        self.beginResetModel()
        try:
            if self.engine is None:
                self.frame = pd.DataFrame()
            else:
                self.frame = self.engine.fetch_page(
                    self.page_index * self.page_size,
                    self.page_size,
                    self.filters,
                )
        finally:
            self.endResetModel()

    def next_page(self) -> bool:
        if self.engine is None or len(self.frame) < self.page_size:
            return False
        old_index = self.page_index
        self.page_index += 1
        self.reload()
        if self.frame.empty:
            self.page_index = old_index
            self.reload()
            return False
        return True

    def previous_page(self) -> bool:
        if self.page_index <= 0:
            return False
        self.page_index -= 1
        self.reload()
        return True

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.frame)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.frame.columns)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or role not in {Qt.DisplayRole, Qt.ToolTipRole}:
            return None
        value = self.frame.iat[index.row(), index.column()]
        if pd.isna(value):
            return ""
        text = str(value)
        return text if role == Qt.DisplayRole else text

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole) -> Any:  # noqa: N802
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal and section < len(self.frame.columns):
            return str(self.frame.columns[section])
        if orientation == Qt.Vertical:
            return self.page_index * self.page_size + section + 1
        return None
