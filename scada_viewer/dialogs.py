from __future__ import annotations

from pathlib import Path

import pandas as pd
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .importer import EXCEL_SUFFIXES, ImportPreview
from .models import FilterCondition, ImportOptions


class ImportOptionsDialog(QDialog):
    def __init__(self, preview: ImportPreview, parent=None) -> None:
        super().__init__(parent)
        self.preview = preview
        self.setWindowTitle(f"导入设置 - {preview.path.name}")
        self.resize(760, 560)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.encoding = QComboBox()
        self.encoding.setEditable(True)
        self.encoding.addItems(["utf-8", "utf-8-sig", "gb18030", "gbk", "latin-1"])
        self.encoding.setCurrentText(preview.options.encoding)
        self.delimiter = QComboBox()
        self.delimiter.setEditable(True)
        for label, value in [("逗号 ,", ","), ("制表符 TAB", "\t"), ("分号 ;", ";"), ("竖线 |", "|")]:
            self.delimiter.addItem(label, value)
        match = self.delimiter.findData(preview.options.delimiter)
        if match >= 0:
            self.delimiter.setCurrentIndex(match)
        else:
            self.delimiter.setCurrentText(preview.options.delimiter)
        self.header = QCheckBox("第一条有效记录为表头")
        self.header.setChecked(True)
        self.skip_rows = QSpinBox()
        self.skip_rows.setRange(0, 1_000_000)
        self.sheet = QLineEdit("0")
        is_excel = preview.path.suffix.lower() in EXCEL_SUFFIXES
        self.encoding.setEnabled(not is_excel)
        self.delimiter.setEnabled(not is_excel)
        self.header.setEnabled(not is_excel)
        self.skip_rows.setEnabled(not is_excel)
        self.sheet.setEnabled(is_excel)
        form.addRow("编码", self.encoding)
        form.addRow("分隔符", self.delimiter)
        form.addRow("表头", self.header)
        form.addRow("跳过行数", self.skip_rows)
        form.addRow("Excel工作表（名称或序号）", self.sheet)
        root.addLayout(form)
        root.addWidget(QLabel("文件预览"))
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText("\n".join(preview.lines))
        root.addWidget(text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def options(self) -> ImportOptions:
        delimiter = self.delimiter.currentData()
        if delimiter is None:
            delimiter = self.delimiter.currentText()
        sheet_text = self.sheet.text().strip()
        sheet: str | int = int(sheet_text) if sheet_text.isdigit() else sheet_text
        return ImportOptions(
            encoding=self.encoding.currentText().strip() or "utf-8",
            delimiter=str(delimiter).replace("\\t", "\t"),
            header=self.header.isChecked(),
            skip_rows=self.skip_rows.value(),
            sheet_name=sheet,
        )


class FilterDialog(QDialog):
    """Edit all filter conditions in one dialog."""

    def __init__(
        self,
        columns: list[str],
        conditions: list[FilterCondition] | None = None,
        parent=None,
    ) -> None:
        # Keep compatibility with the previous FilterDialog(columns, parent)
        # constructor used by older callers.
        if conditions is not None and not isinstance(conditions, list):
            parent = conditions
            conditions = None
        super().__init__(parent)
        self.columns = list(columns)
        self.setWindowTitle("数据筛选（支持多个条件）")
        self.resize(720, 420)
        layout = QVBoxLayout(self)
        help_label = QLabel("每行是一条条件；AND 表示同时满足，OR 表示满足其中之一。")
        help_label.setWordWrap(True)
        layout.addWidget(help_label)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["关系", "变量", "操作符", "值", "操作"])
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        layout.addWidget(self.table, 1)

        row_buttons = QHBoxLayout()
        add = QPushButton("＋ 添加条件")
        add.clicked.connect(lambda _checked=False: self._add_condition())
        row_buttons.addWidget(add)
        remove = QPushButton("－ 删除选中条件")
        remove.clicked.connect(self._remove_selected_conditions)
        row_buttons.addWidget(remove)
        row_buttons.addStretch(1)
        layout.addLayout(row_buttons)

        initial = list(conditions or [])
        for condition in initial:
            self._add_condition(condition)
        if not initial:
            self._add_condition()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_condition(self, condition: FilterCondition | None = None) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        connector = QComboBox()
        connector.addItems(["AND", "OR"])
        connector.setCurrentText(condition.connector.upper() if condition else "AND")
        column = QComboBox()
        column.addItems(self.columns)
        if condition and condition.column in self.columns:
            column.setCurrentText(condition.column)
        operator = QComboBox()
        operator.addItems([">", "<", ">=", "<=", "=", "!=", "包含", "为空", "非空"])
        operator.setCurrentText(condition.operator if condition else ">=")
        value = QLineEdit("" if condition is None or condition.value is None else str(condition.value))
        operator.currentTextChanged.connect(
            lambda text, editor=value: editor.setEnabled(text not in {"为空", "非空"})
        )
        value.setEnabled(operator.currentText() not in {"为空", "非空"})
        self.table.setCellWidget(row, 0, connector)
        self.table.setCellWidget(row, 1, column)
        self.table.setCellWidget(row, 2, operator)
        self.table.setCellWidget(row, 3, value)
        delete = QPushButton("删除")
        delete.clicked.connect(lambda _checked=False, button=delete: self._remove_condition_button(button))
        self.table.setCellWidget(row, 4, delete)
        self._refresh_connectors()

    def _remove_condition_button(self, button: QPushButton) -> None:
        for row in range(self.table.rowCount()):
            if self.table.cellWidget(row, 4) is button:
                self.table.removeRow(row)
                break
        if self.table.rowCount() == 0:
            self._add_condition()
        self._refresh_connectors()

    def _remove_selected_conditions(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        for row in rows:
            self.table.removeRow(row)
        if self.table.rowCount() == 0:
            self._add_condition()
        self._refresh_connectors()

    def _refresh_connectors(self) -> None:
        for row in range(self.table.rowCount()):
            connector = self.table.cellWidget(row, 0)
            connector.setEnabled(row > 0)
            if row == 0:
                connector.setCurrentText("AND")

    def conditions(self) -> list[FilterCondition]:
        values: list[FilterCondition] = []
        for row in range(self.table.rowCount()):
            connector = self.table.cellWidget(row, 0)
            column = self.table.cellWidget(row, 1)
            operator = self.table.cellWidget(row, 2)
            editor = self.table.cellWidget(row, 3)
            values.append(
                FilterCondition(
                    column=column.currentText(),
                    operator=operator.currentText(),
                    value="" if operator.currentText() in {"为空", "非空"} else editor.text(),
                    connector="AND" if row == 0 else connector.currentText(),
                )
            )
        return values

    def condition(self) -> FilterCondition:
        """Backward-compatible access to the first condition."""
        return self.conditions()[0]


class StatisticsDialog(QDialog):
    def __init__(self, frame: pd.DataFrame, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("描述性统计")
        self.resize(980, 520)
        layout = QVBoxLayout(self)
        table = QTableWidget(len(frame), len(frame.columns))
        table.setHorizontalHeaderLabels([str(item) for item in frame.columns])
        for row in range(len(frame)):
            for column in range(len(frame.columns)):
                value = frame.iat[row, column]
                text = "" if pd.isna(value) else str(value)
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                table.setItem(row, column, item)
        table.resizeColumnsToContents()
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
