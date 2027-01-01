"""Shared pytest fixtures for the TiebaManager Python port.

GUI tests run with Qt's ``offscreen`` platform plugin so they work on
headless CI machines as well as on a normal desktop session.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# Must be set before PySide6 creates a QApplication.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def wait_until(predicate, timeout: float = 3.0, interval: float = 0.01) -> bool:
    """Poll ``predicate`` until it is truthy or ``timeout`` expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["tieba-manager-tests"])
    yield app
    try:
        app.processEvents()
    except Exception:
        pass


@pytest.fixture
def paths(tmp_path):
    """Isolated data root with first-run / auto-update disabled."""
    from tieba_manager.config.schema import GlobalConfig
    from tieba_manager.paths import Paths

    p = Paths(tmp_path / "data")
    p.ensure_dirs()
    g = GlobalConfig(first_run=False, auto_update=False)
    g.save(p.global_config)
    return p


@pytest.fixture
def core(paths):
    from tieba_manager.core.engine import TiebaCore

    c = TiebaCore(paths)
    c.load_config()
    yield c
    try:
        c.shutdown()
    except Exception:
        pass
