from __future__ import annotations

import logging
import os
from pathlib import Path
import sys

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from . import __version__
from .main_window import MainWindow


def configure_logging() -> None:
    log_dir = Path(os.environ.get("SCADA_VIEWER_LOG_DIR", Path.home() / ".scada-viewer"))
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(log_dir / "application.log", encoding="utf-8"),
    ]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def run() -> int:
    configure_logging()
    application = QApplication(sys.argv)
    application.setStyle("Fusion")
    application.setApplicationName("SCADA 本地数据查看器")
    application.setApplicationVersion(__version__)
    application.setOrganizationName("LocalSCADA")
    window = MainWindow()
    window.show()
    if os.environ.get("SCADA_VIEWER_SMOKE_TEST") == "1":
        QTimer.singleShot(1200, application.quit)
    return application.exec_()
