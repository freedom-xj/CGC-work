from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import csv

from charset_normalizer import from_bytes

from .models import ImportOptions


TEXT_SUFFIXES = {".csv", ".txt", ".dat"}
EXCEL_SUFFIXES = {".xlsx", ".xls"}
SUPPORTED_SUFFIXES = TEXT_SUFFIXES | EXCEL_SUFFIXES


@dataclass(slots=True)
class ImportPreview:
    path: Path
    options: ImportOptions
    lines: list[str]


def detect_encoding(sample: bytes) -> str:
    if sample.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    try:
        sample.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    # The target data is commonly produced by Simplified-Chinese SCADA
    # exports. Short numeric samples are frequently misclassified as Big5 by
    # generic detectors, so prefer the GB18030 superset when it is valid.
    try:
        sample.decode("gb18030")
        return "gb18030"
    except UnicodeDecodeError:
        pass
    match = from_bytes(sample).best()
    encoding = (match.encoding if match else None) or "utf-8"
    normalized = encoding.lower().replace("_", "-")
    if normalized in {"gb2312", "gbk", "cp936", "big5", "big5-hkscs"}:
        return "gb18030"
    return encoding


def detect_delimiter(text: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(text, delimiters=",;\t| ")
        return dialect.delimiter
    except csv.Error:
        counts = {item: text.count(item) for item in [",", "\t", ";", "|"]}
        return max(counts, key=counts.get) if max(counts.values(), default=0) else ","


def preview_file(path: str | Path, sample_bytes: int = 256 * 1024) -> ImportPreview:
    path = Path(path)
    if path.suffix.lower() in EXCEL_SUFFIXES:
        return ImportPreview(path, ImportOptions(), ["Excel 文件：请在导入时选择工作表。"])
    raw = path.read_bytes()[:sample_bytes]
    encoding = detect_encoding(raw)
    text = raw.decode(encoding, errors="replace")
    delimiter = detect_delimiter(text)
    return ImportPreview(
        path,
        ImportOptions(encoding=encoding, delimiter=delimiter),
        text.splitlines()[:30],
    )


def transcode_to_utf8(source: Path, target: Path, encoding: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("r", encoding=encoding, errors="replace", newline="") as reader:
        with target.open("w", encoding="utf-8", newline="") as writer:
            while True:
                block = reader.read(4 * 1024 * 1024)
                if not block:
                    break
                writer.write(block)
    return target
