"""Application entry point wiring Qt, the core engine and plugins."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from typing import Optional, Sequence

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import VERSION
from .core.engine import TiebaCore
from .paths import Paths
from .plugins.manager import PluginManager
from .ui.common import app_icon_path
from .ui.main_window import MainWindow

LOG = logging.getLogger(__name__)


def create_application(argv: Optional[Sequence[str]] = None) -> QApplication:
    """Return the existing ``QApplication`` or create a new one."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName("贴吧管理器")
    app.setApplicationDisplayName("贴吧管理器")
    app.setApplicationVersion(VERSION)
    icon_path = app_icon_path()
    if icon_path is not None:
        app.setWindowIcon(QIcon(str(icon_path)))
    return app


def load_plugins(core: TiebaCore) -> PluginManager:
    """Create the plugin manager, attach it to ``core`` and load all plugins."""
    manager = PluginManager(core, core.paths.plugin_dir)
    core.plugin_manager = manager  # type: ignore[attr-defined]
    manager.load_all()
    return manager


def _run_loop(app: QApplication) -> int:
    """Run the Qt event loop, integrated with asyncio when qasync exists."""
    try:
        from qasync import QEventLoop
    except Exception:
        return int(app.exec())

    try:
        loop = QEventLoop(app)
    except Exception:
        return int(app.exec())

    asyncio.set_event_loop(loop)
    try:
        app.aboutToQuit.connect(loop.stop)
    except Exception:
        pass
    try:
        with loop:
            loop.run_forever()
    except Exception:
        LOG.exception("event loop failed")
        try:
            loop.close()
        except Exception:
            pass
        return 1
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="tieba-manager", description="贴吧管理器")
    parser.add_argument("--version", action="store_true", help="显示版本号并退出")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认使用程序目录）")
    args, qt_args = parser.parse_known_args(list(argv) if argv is not None else sys.argv[1:])
    if args.version:
        print(VERSION)
        return 0

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    app_argv = [sys.argv[0], *qt_args] if argv is not None else sys.argv
    app = create_application(app_argv)

    paths = Paths(args.data_dir if args.data_dir else None)
    core = TiebaCore(paths)
    # Defer main_dialog_post_init until plugins are loaded so that plugins
    # observe the event (matches the C++ startup order where DLL plugins are
    # initialized before the main dialog fires g_mainDialogPostInitEvent).
    window = MainWindow(core, paths=paths, fire_post_init=False)
    manager = load_plugins(core)
    window._fire_main_dialog_post_init()
    window.show()

    try:
        return _run_loop(app)
    finally:
        try:
            if not getattr(window, "_disposed", False):
                window.close()
        except Exception:
            LOG.exception("error while closing main window")
        try:
            manager.shutdown()
        except Exception:
            LOG.exception("error while shutting down plugins")


if __name__ == "__main__":
    raise SystemExit(main())
