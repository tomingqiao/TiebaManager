"""Plugin discovery, loading and hook management."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
import types
from pathlib import Path
from typing import Any, Callable, Optional

from .api import EXTRA_EVENTS, PluginBase, PluginContext, PluginInfo

LOG = logging.getLogger(__name__)

# Primary CoreEvents hooks that return False to veto an action.
_BOOL_AND_HOOKS = {
    "on_pre_operate",
    "on_pre_ban",
    "on_pre_defriend",
    "on_pre_delete",
    "on_scan_thread_start",
    "on_scan_once_start",
    "on_pre_scan_all_threads",
    "on_pre_scan_thread",
    "on_scan_post_page",
}

# Primary hooks whose return value is ignored.
_VOID_HOOKS = {
    "on_scan_thread_end",
    "on_scan_once_end",
    "on_scan_thread_state_clear",
    "on_post_ban",
    "on_post_defriend",
    "on_post_delete",
    "on_post_d2y",
    "on_play_sound",
    "on_state",
    "on_log",
}

# Primary hooks taking structured arguments that are simply fan-out.
_FANOUT_HOOKS = _VOID_HOOKS | {"on_reset_thread_states", "on_confirm_queue_change", "on_operate_queue_change"}

_KNOWN_PRIMARY = (
    _BOOL_AND_HOOKS
    | _FANOUT_HOOKS
    | {"on_confirm", "on_check_d2f"}
)

# Short event names accepted by PluginContext.hook() in addition to the
# ``on_*`` attribute names of CoreEvents.  Names already listed in
# EXTRA_EVENTS (pre_operate, scan_thread_start, ...) keep their extra-event
# semantics because _add_hook checks EXTRA_EVENTS first.
_PRIMARY_SHORT_ALIASES = {
    "state": "on_state",
    "confirm": "on_confirm",
    "check_d2f": "on_check_d2f",
    "pre_ban": "on_pre_ban",
    "pre_defriend": "on_pre_defriend",
    "pre_delete": "on_pre_delete",
    "post_ban": "on_post_ban",
    "post_defriend": "on_post_defriend",
    "post_delete": "on_post_delete",
    "pre_scan_all_threads": "on_pre_scan_all_threads",
    "pre_scan_thread": "on_pre_scan_thread",
    "reset_thread_states": "on_reset_thread_states",
    "thread_state": "on_thread_state",
    "scan_thread_state_clear": "on_scan_thread_state_clear",
    "play_sound": "on_play_sound",
}


class PluginManager:
    """Owns the discovered plugins and their event subscriptions."""

    def __init__(self, core, plugin_dir: Optional[str | Path] = None) -> None:
        self.core = core
        self.plugin_dir = Path(plugin_dir) if plugin_dir is not None else core.paths.plugin_dir
        self._infos: dict[str, PluginInfo] = {}
        # primary hook name -> list of (info_key, callback)
        self._primary_chains: dict[str, list[tuple[str, Callable[..., Any]]]] = {}
        self._primary_wrappers: dict[str, Callable[..., Any]] = {}
        self._state_file = self.plugin_dir / "plugins.json"
        self._enabled_state: dict[str, bool] = self._read_state()
        self._counter = 0

    # ------------------------------------------------------------------
    # persistence of enabled flags
    # ------------------------------------------------------------------
    def _read_state(self) -> dict[str, bool]:
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): bool(v) for k, v in raw.items()}
        except FileNotFoundError:
            pass
        except Exception:
            LOG.exception("failed to read plugin state file")
        return {}

    def _save_state(self) -> None:
        try:
            self.plugin_dir.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(
                json.dumps(self._enabled_state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            LOG.exception("failed to save plugin state file")

    # ------------------------------------------------------------------
    # discovery
    # ------------------------------------------------------------------
    def discover(self) -> list[Path]:
        if not self.plugin_dir.is_dir():
            return []
        return sorted(
            p for p in self.plugin_dir.glob("*.py")
            if p.is_file() and not p.name.startswith("_")
        )

    def _key_for(self, path: Path) -> str:
        return path.name

    def is_enabled(self, key: str) -> bool:
        return self._enabled_state.get(key, True)

    # ------------------------------------------------------------------
    # loading
    # ------------------------------------------------------------------
    def _load_module(self, path: Path) -> types.ModuleType:
        self._counter += 1
        mod_name = f"tieba_manager_plugin_{path.stem}_{self._counter}"
        spec = importlib.util.spec_from_file_location(mod_name, str(path))
        if spec is None or spec.loader is None:
            raise ImportError(f"无法加载插件模块：{path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(mod_name, None)
            raise
        return module

    def load_file(self, path: str | Path, *, enabled: Optional[bool] = None) -> Optional[PluginInfo]:
        p = Path(path).resolve()
        key = self._key_for(p)
        if key in self._infos and self._infos[key].loaded:
            return self._infos[key]
        if enabled is None:
            enabled = self.is_enabled(key)
        info = PluginInfo(name=p.stem, path=str(p), enabled=enabled)
        self._infos[key] = info
        if not enabled:
            return info
        try:
            module = self._load_module(p)
            info.module = module
            plugin_obj = getattr(module, "PLUGIN", None)
            register_fn = getattr(module, "register", None)
            if plugin_obj is None and register_fn is None:
                # fall back: look for a PluginBase subclass defined in module
                for value in vars(module).values():
                    if (
                        isinstance(value, type)
                        and issubclass(value, PluginBase)
                        and value is not PluginBase
                        and value.__module__ == module.__name__
                    ):
                        plugin_obj = value()
                        break
            if plugin_obj is None and register_fn is None:
                raise RuntimeError("插件未提供 PLUGIN 对象或 register() 函数")

            info.plugin = plugin_obj
            if plugin_obj is not None:
                info.name = str(getattr(plugin_obj, "name", "") or getattr(module, "NAME", "") or p.stem)
                info.version = str(getattr(plugin_obj, "version", "") or getattr(module, "VERSION", "") or "")
                info.description = str(
                    getattr(plugin_obj, "description", "") or getattr(module, "DESCRIPTION", "") or ""
                )
                info.author = str(getattr(plugin_obj, "author", "") or getattr(module, "AUTHOR", "") or "")
            else:
                # register(ctx) style plugin: metadata comes from module globals.
                info.name = str(getattr(module, "NAME", "") or p.stem)
                info.version = str(getattr(module, "VERSION", "") or "")
                info.description = str(getattr(module, "DESCRIPTION", "") or "")
                info.author = str(getattr(module, "AUTHOR", "") or "")

            ctx = PluginContext(self, info)
            if plugin_obj is not None and hasattr(plugin_obj, "on_load"):
                plugin_obj.on_load(ctx)
            elif callable(register_fn):
                register_fn(ctx)
            info.loaded = True
            info.error = ""
        except Exception as exc:
            LOG.exception("failed to load plugin %s", p)
            info.loaded = False
            info.error = str(exc)
            self._remove_hooks_of(key)
        return info

    def load_all(self) -> list[PluginInfo]:
        result: list[PluginInfo] = []
        for path in self.discover():
            key = self._key_for(path)
            if not self.is_enabled(key):
                # keep visible as disabled in UI
                info = PluginInfo(name=path.stem, path=str(path.resolve()), enabled=False)
                info.description = self._peek_description(path)
                self._infos[key] = info
                result.append(info)
                continue
            info = self.load_file(path, enabled=True)
            if info is not None:
                result.append(info)
        return result

    @staticmethod
    def _peek_description(path: Path) -> str:
        """Read a docstring / DESCRIPTION without executing a disabled plugin."""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        import ast

        try:
            tree = ast.parse(text)
        except SyntaxError:
            return ""
        doc = ast.get_docstring(tree)
        value = ""
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in ("DESCRIPTION", "description"):
                        value = str(node.value.value)
        return value or (doc or "").strip()

    def reload(self, key_or_path: str) -> Optional[PluginInfo]:
        p = Path(key_or_path)
        if not p.is_file():
            # resolve by stored key
            existing = self._find_info(key_or_path)
            if existing is None:
                return None
            p = Path(existing.path)
        key = self._key_for(p)
        self.unload(key)
        return self.load_file(p)

    def unload(self, key_or_path: str) -> bool:
        key = key_or_path
        if key not in self._infos:
            p = Path(key_or_path)
            key = self._key_for(p)
        info = self._infos.get(key)
        if info is None:
            return False
        self._remove_hooks_of(key)
        if info.plugin is not None and hasattr(info.plugin, "on_unload"):
            try:
                info.plugin.on_unload()
            except Exception:
                LOG.exception("plugin %s on_unload failed", info.name)
        mod = info.module
        if mod is not None:
            sys.modules.pop(getattr(mod, "__name__", ""), None)
        info.loaded = False
        info.module = None
        info.plugin = None
        return True

    def set_enabled(self, key_or_path: str, enabled: bool) -> Optional[PluginInfo]:
        info = self._find_info(key_or_path)
        if info is None:
            p = Path(key_or_path)
            if not p.is_file():
                return None
            key = self._key_for(p)
            self._infos[key] = PluginInfo(name=p.stem, path=str(p.resolve()), enabled=False)
            info = self._infos[key]
        key = self._key_for(Path(info.path))
        self._enabled_state[key] = bool(enabled)
        self._save_state()
        info.enabled = bool(enabled)
        if enabled:
            return self.load_file(info.path, enabled=True)
        self.unload(key)
        return info

    def shutdown(self) -> None:
        for key in list(self._infos.keys()):
            if self._infos[key].loaded:
                self.unload(key)

    # ------------------------------------------------------------------
    # query
    # ------------------------------------------------------------------
    def _find_info(self, key_or_name: str) -> Optional[PluginInfo]:
        if key_or_name in self._infos:
            return self._infos[key_or_name]
        for info in self._infos.values():
            if info.name == key_or_name or info.path == str(key_or_name):
                return info
        p = Path(key_or_name)
        if str(p.resolve()) in self._infos:
            return self._infos[str(p.resolve())]
        return None

    def get(self, key_or_name: str) -> Optional[PluginInfo]:
        return self._find_info(key_or_name)

    def plugins(self) -> list[PluginInfo]:
        return sorted(self._infos.values(), key=lambda i: (i.name.lower(), i.path))

    def loaded_plugins(self) -> list[PluginInfo]:
        return [i for i in self.plugins() if i.loaded]

    # ------------------------------------------------------------------
    # hooks
    # ------------------------------------------------------------------
    def _add_hook(
        self,
        info: PluginInfo,
        name: str,
        callback: Callable[..., Any],
        primary: bool = False,
    ) -> None:
        uid = info.path
        events = self.core.events
        if name in EXTRA_EVENTS:
            events.add_listener(name, callback)
            info.hooks.append((name, callback))
            return
        name = _PRIMARY_SHORT_ALIASES.get(name, name)
        if name in _KNOWN_PRIMARY or (name.startswith("on_") and hasattr(events, name)):
            chain = self._primary_chains.setdefault(name, [])
            chain.append((uid, callback))
            info.hooks.append((name, callback))
            self._install_primary(name)
            return
        if primary:
            raise ValueError(f"unknown primary hook: {name}")
        # Unknown extra events are still allowed: fire_extra accepts any name.
        events.add_listener(name, callback)
        info.hooks.append((name, callback))

    def _remove_hooks_of(self, key: str) -> None:
        info = self._infos.get(key)
        if info is None:
            return
        events = self.core.events
        uid = info.path
        touched_primary: set[str] = set()
        for name, callback in list(info.hooks):
            if name in self._primary_chains:
                chain = self._primary_chains.get(name, [])
                chain[:] = [(u, cb) for u, cb in chain if not (u == uid and cb is callback)]
                touched_primary.add(name)
            else:
                events.remove_listener(name, callback)
        info.hooks.clear()
        for name in touched_primary:
            self._install_primary(name)

    def _remove_hook(self, info: PluginInfo, name: str, callback: Callable[..., Any]) -> None:
        if name not in EXTRA_EVENTS:
            name = _PRIMARY_SHORT_ALIASES.get(name, name)
        info.hooks[:] = [(n, cb) for n, cb in info.hooks if not (n == name and cb == callback)]
        if name in self._primary_chains:
            uid = info.path
            chain = self._primary_chains[name]
            chain[:] = [(u, cb) for u, cb in chain if not (u == uid and cb == callback)]
            self._install_primary(name)
            return
        self.core.events.remove_listener(name, callback)

    def _install_primary(self, name: str) -> None:
        events = self.core.events
        chain = self._primary_chains.get(name, [])
        # Restore original when last plugin hook is gone
        if not chain:
            if name in self._primary_wrappers:
                # the wrapper delegates to the original at call time, so just
                # leave it installed via the saved original; remove lazily.
                pass
            return
        wrapper = self._primary_wrappers.get(name)
        if wrapper is None:
            wrapper = self._make_wrapper(name)
            self._primary_wrappers[name] = wrapper
            setattr(events, name, wrapper)

    def _make_wrapper(self, name: str) -> Callable[..., Any]:
        events = self.core.events
        # Capture the original callback that was installed before the first plugin.
        original = getattr(events, name)
        manager = self

        if name == "on_confirm":
            def wrapper(op, rule_type):
                current_accepted, current_type = original(op, rule_type)
                for _uid, cb in list(manager._primary_chains.get(name, [])):
                    try:
                        result = cb(op, current_type)
                    except Exception:
                        LOG.exception("plugin hook on_confirm failed")
                        continue
                    if isinstance(result, tuple) and len(result) == 2:
                        current_accepted, current_type = result
                return current_accepted, current_type
            return wrapper

        if name == "on_check_d2f":
            def wrapper(portrait):
                result = original(portrait)
                for _uid, cb in list(manager._primary_chains.get(name, [])):
                    try:
                        r = cb(portrait)
                    except Exception:
                        LOG.exception("plugin hook on_check_d2f failed")
                        continue
                    if isinstance(r, tuple) and len(r) == 3:
                        result = r
                return result
            return wrapper

        if name in _BOOL_AND_HOOKS:
            def wrapper(*args, **kwargs):
                passed = bool(original(*args, **kwargs))
                for _uid, cb in list(manager._primary_chains.get(name, [])):
                    try:
                        r = cb(*args, **kwargs)
                    except Exception:
                        LOG.exception("plugin hook %s failed", name)
                        continue
                    if r is False:
                        passed = False
                return passed
            return wrapper

        # fan-out / void hooks
        def wrapper(*args, **kwargs):
            result = original(*args, **kwargs)
            for _uid, cb in list(manager._primary_chains.get(name, [])):
                try:
                    cb(*args, **kwargs)
                except Exception:
                    LOG.exception("plugin hook %s failed", name)
            return result
        return wrapper
