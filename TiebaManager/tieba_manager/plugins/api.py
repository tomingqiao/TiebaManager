"""In-process plugin API for the Python port of TiebaManager.

The C++ application loads DLL plugins implementing a small C ABI
(``Plugin.h``).  Python cannot reuse those DLLs, so this module provides an
equivalent in-process extension API:

* A plugin is a normal Python module (``*.py``) placed in the ``plugins/``
  directory below the data root.
* A plugin may expose a module level ``PLUGIN`` object (an instance of
  :class:`PluginBase`, or any object with the same optional methods) or a
  module level :func:`register` function accepting a :class:`PluginContext`.
* Plugins register callbacks through :class:`PluginContext`.  Extra event
  hooks are fired from ``CoreEvents.fire_extra`` and the primary core hooks
  (``on_confirm``, ``on_pre_operate`` ...) can be chained.

Example plugin::

    from tieba_manager.plugins import PluginBase

    class MyPlugin(PluginBase):
        name = "example"
        version = "1.0"
        description = "example plugin"

        def on_load(self, ctx):
            ctx.hook("log", self.on_log)
            ctx.hook("pre_operate", self.pre_operate)

        def on_log(self, html):
            ...

        def pre_operate(self, op):
            return True

    PLUGIN = MyPlugin()
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

LOG = logging.getLogger(__name__)

# Event names accepted by PluginContext.hook().
#
# Extra events are fired by CoreEvents.fire_extra(name, *args); primary hooks
# wrap the corresponding CoreEvents attribute.
EXTRA_EVENTS = (
    "log",
    "scan_thread_start",
    "scan_once_start",
    "scan_once_end",
    "scan_post_page",
    "scan_post_thread_end",
    "confirm_result",
    "operation_queued",
    "pre_operate",
    "post_d2y",
    "confirm_queue_change",
    "operate_queue_change",
    "scan_thread_end",
    "pre_set_tieba",
    "post_set_tieba",
    "main_dialog_post_init",
    "main_dialog_close",
    "main_dialog_destroy",
)

PRIMARY_HOOKS = {
    "on_log": "log",  # alias only; log itself is handled below
    "on_state": "state",
    "on_confirm": "confirm",
    "on_pre_operate": "pre_operate",
    "on_pre_ban": "pre_ban",
    "on_pre_defriend": "pre_defriend",
    "on_pre_delete": "pre_delete",
    "on_post_ban": "post_ban",
    "on_post_defriend": "post_defriend",
    "on_post_delete": "post_delete",
    "on_scan_thread_start": "scan_thread_start",
    "on_scan_thread_end": "scan_thread_end",
    "on_scan_once_start": "scan_once_start",
    "on_scan_once_end": "scan_once_end",
    "on_pre_scan_all_threads": "pre_scan_all_threads",
    "on_pre_scan_thread": "pre_scan_thread",
    "on_scan_post_page": "scan_post_page",
    "on_check_d2f": "check_d2f",
    "on_play_sound": "play_sound",
}


class PluginBase:
    """Base class for TiebaManager plugins.

    Subclasses override the callbacks they are interested in.  All callbacks
    are optional and have safe defaults.
    """

    name: str = ""
    version: str = ""
    description: str = ""
    author: str = ""

    # -- lifecycle ---------------------------------------------------------
    def on_load(self, ctx: "PluginContext") -> None:
        """Called once when the plugin is loaded."""

    def on_unload(self) -> None:
        """Called once when the plugin is unloaded/unregistered."""

    def on_config(self, parent: Any = None) -> None:
        """Open the plugin's configuration UI (if any).

        ``parent`` is the Qt parent widget when invoked from the GUI, or
        ``None`` when called elsewhere.
        """


@dataclass
class PluginInfo:
    name: str
    path: str
    version: str = ""
    description: str = ""
    author: str = ""
    enabled: bool = True
    loaded: bool = False
    error: str = ""
    plugin: Any = None
    module: Any = None
    hooks: list[tuple[str, Callable[..., Any]]] = field(default_factory=list)


class PluginContext:
    """Facade handed to plugins in ``on_load(ctx)``."""

    def __init__(self, manager: "PluginManager", info: PluginInfo) -> None:
        self._manager = manager
        self.info = info

    # -- core objects ------------------------------------------------------
    @property
    def core(self):
        return self._manager.core

    @property
    def cfg(self):
        return self._manager.core.cfg

    @property
    def events(self):
        return self._manager.core.events

    @property
    def api(self):
        return self._manager.core.api

    @property
    def operator(self):
        return self._manager.core.operator

    @property
    def paths(self):
        return self._manager.core.paths

    @property
    def data_dir(self):
        plugin_dir = self.paths.plugin_dir
        plugin_dir.mkdir(parents=True, exist_ok=True)
        return plugin_dir

    # -- convenience -------------------------------------------------------
    def log(self, html: str) -> None:
        self.events.log(html)

    def add_confirm(self, op) -> None:
        self.operator.add_confirm(op)

    def add_operation(self, op) -> None:
        self.operator.add_operation(op)

    def fire(self, name: str, *args: Any) -> list[Any]:
        return self.events.fire_extra(name, *args)

    # -- hooks -------------------------------------------------------------
    def hook(self, name: str, callback: Callable[..., Any]) -> None:
        """Register a callback for an event.

        ``name`` may be any extra event name from :data:`EXTRA_EVENTS` or a
        primary hook attribute of ``CoreEvents`` (e.g. ``on_confirm``).
        """
        if not callable(callback):
            raise TypeError("hook callback must be callable")
        self._manager._add_hook(self.info, name, callback)

    def unhook(self, name: str, callback: Callable[..., Any]) -> None:
        self._manager._remove_hook(self.info, name, callback)

    def chain(self, hook_name: str, callback: Callable[..., Any]) -> None:
        """Explicit alias for chaining a primary ``CoreEvents`` hook."""
        self._manager._add_hook(self.info, hook_name, callback, primary=True)
