"""Tests for the in-process plugin API and PluginManager hook chaining."""

from __future__ import annotations

import json

import pytest

from tieba_manager.models import Operation, ThreadInfo
from tieba_manager.plugins import (
    EXTRA_EVENTS,
    PluginBase,
    PluginContext,
    PluginInfo,
    PluginManager,
)


def write_plugin(plugin_dir, filename, source):
    plugin_dir.mkdir(parents=True, exist_ok=True)
    path = plugin_dir / filename
    path.write_text(source, encoding="utf-8")
    return path


BASE_PLUGIN_SOURCE = """
from tieba_manager.plugins import PluginBase


class MyPlugin(PluginBase):
    name = "{name}"
    version = "{version}"
    description = "{description}"
    author = "{author}"

    def on_load(self, ctx):
        self.ctx = ctx
        {extra}

    def on_unload(self):
        self.unloaded = True


PLUGIN = MyPlugin()
"""


def test_load_plugin_with_plugin_object(core):
    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    log_calls = []
    write_plugin(
        plugin_dir,
        "alpha.py",
        BASE_PLUGIN_SOURCE.format(
            name="alpha-plugin",
            version="1.2.3",
            description="第一个插件",
            author="tester",
            extra='ctx.hook("log", lambda html: ctx.core.__dict__.setdefault("seen_logs", []).append(html))',
        ),
    )

    mgr = PluginManager(core, plugin_dir)
    infos = mgr.load_all()
    assert len(infos) == 1
    info = infos[0]
    assert info.loaded is True
    assert info.error == ""
    assert (info.name, info.version, info.description, info.author) == (
        "alpha-plugin",
        "1.2.3",
        "第一个插件",
        "tester",
    )
    assert mgr.get("alpha.py") is info
    assert mgr.get("alpha-plugin") is info
    assert mgr.get(str(plugin_dir / "alpha.py")) is info
    assert mgr.loaded_plugins() == [info]

    core.events.log("hello")
    assert core.__dict__["seen_logs"] == ["hello"]

    # on_unload runs and hooks are removed
    assert mgr.unload("alpha.py") is True
    assert info.loaded is False
    core.events.log("after-unload")
    assert core.__dict__["seen_logs"] == ["hello"]
    assert mgr.unload("missing.py") is False


def test_load_plugin_with_register_function_and_subclass_fallback(core):
    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    write_plugin(
        plugin_dir,
        "reg.py",
        "from tieba_manager.plugins import PluginBase\n"
        "DESCRIPTION = 'register style'\n"
        "VERSION = '2.0'\n"
        "def register(ctx):\n"
        "    ctx.info.description = ctx.info.description or DESCRIPTION\n"
        "    ctx.hook('main_dialog_post_init', lambda: ctx.cfg.global_config.__dict__.setdefault('post_init_calls', 0))\n"
        "    ctx.hook('main_dialog_post_init', lambda: setattr(ctx.cfg.global_config, 'post_init_calls', 1))\n",
    )
    write_plugin(
        plugin_dir,
        "subclass_only.py",
        "from tieba_manager.plugins import PluginBase\n"
        "class Auto(PluginBase):\n"
        "    name = 'auto-plugin'\n"
        "    version = '3.0'\n",
    )
    mgr = PluginManager(core, plugin_dir)
    infos = {i.name: i for i in mgr.load_all()}
    assert infos["reg"].loaded is True
    assert infos["reg"].version == "2.0"
    assert infos["reg"].description == "register style"
    assert infos["auto-plugin"].loaded is True
    assert infos["auto-plugin"].version == "3.0"
    # signature: the PluginBase subclass was picked up automatically
    assert isinstance(infos["auto-plugin"].plugin, PluginBase)

    core.events.fire_extra("main_dialog_post_init")
    assert core.cfg.global_config.post_init_calls == 1

    # file without PLUGIN / register / subclass fails gracefully
    write_plugin(plugin_dir, "empty.py", "X = 1\n")
    info = mgr.load_file(plugin_dir / "empty.py")
    assert info.loaded is False
    assert "PLUGIN" in info.error and "register" in info.error

    # syntax error is captured
    write_plugin(plugin_dir, "broken.py", "def broken(:\n")
    info = mgr.load_file(plugin_dir / "broken.py")
    assert info.loaded is False and info.error


def test_plugin_enable_disable_persistence_and_reload(core):
    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    marker = core.paths.root / "loaded_marker.txt"
    write_plugin(
        plugin_dir,
        "toggle.py",
        "from pathlib import Path\n"
        "from tieba_manager.plugins import PluginBase\n"
        f"Path(r'{marker}').write_text('loaded', encoding='utf-8')\n"
        "class Toggle(PluginBase):\n"
        "    name = 'toggle'\n"
        "PLUGIN = Toggle()\n"
        "DESCRIPTION = 'toggle me'\n",
    )
    mgr = PluginManager(core, plugin_dir)
    infos = mgr.load_all()
    assert len(infos) == 1 and infos[0].loaded is True
    assert marker.read_text(encoding="utf-8") == "loaded"
    marker.unlink()

    # disable: unloaded, state persisted, module is not executed on next load
    info = mgr.set_enabled("toggle.py", False)
    assert info.enabled is False and info.loaded is False
    assert not marker.exists()
    state = json.loads((plugin_dir / "plugins.json").read_text(encoding="utf-8"))
    assert state == {"toggle.py": False}

    mgr2 = PluginManager(core, plugin_dir)
    infos2 = mgr2.load_all()
    assert len(infos2) == 1
    assert infos2[0].enabled is False
    assert infos2[0].loaded is False
    assert infos2[0].description == "toggle me"  # peeked without executing
    assert not marker.exists()

    # enable again executes and loads
    info2 = mgr2.set_enabled("toggle.py", True)
    assert info2.enabled is True and info2.loaded is True
    assert marker.exists()

    # reload creates a fresh instance and keeps it loaded
    info3 = mgr2.reload("toggle.py")
    assert info3 is not None and info3.loaded is True
    assert info3 is not info2

    # shutdown unloads all
    mgr2.shutdown()
    assert mgr2.loaded_plugins() == []


def test_unknown_plugin_dir_and_underscore_files(core, tmp_path):
    plugin_dir = tmp_path / "no_such_dir"
    mgr = PluginManager(core, plugin_dir)
    assert mgr.discover() == []
    assert mgr.load_all() == []
    plugin_dir.mkdir()
    (plugin_dir / "_private.py").write_text("raise RuntimeError('must not load')", encoding="utf-8")
    (plugin_dir / "notes.txt").write_text("ignore", encoding="utf-8")
    assert mgr.discover() == []


def test_primary_on_confirm_chaining(core):
    events = core.events
    original_calls = []

    def original(op, rule_type):
        original_calls.append((op, rule_type))
        return False, rule_type

    events.on_confirm = original

    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    write_plugin(
        plugin_dir,
        "confirm_plugins.py",
        "from tieba_manager.plugins import PluginBase\n"
        "class ConfirmPlugin(PluginBase):\n"
        "    def on_load(self, ctx):\n"
        "        self.ctx = ctx\n"
        "        ctx.hook('confirm', self.first)\n"
        "        ctx.hook('on_confirm', self.second)\n"
        "    def first(self, op, rule_type):\n"
        "        self.ctx.core.seen = getattr(self.ctx.core, 'seen', [])\n"
        "        self.ctx.core.seen.append(('first', rule_type))\n"
        "        return True, 77\n"
        "    def second(self, op, rule_type):\n"
        "        self.ctx.core.seen.append(('second', rule_type))\n"
        "        return False, rule_type + 1\n"
        "PLUGIN = ConfirmPlugin()\n",
    )
    mgr = PluginManager(core, plugin_dir)
    infos = mgr.load_all()
    assert infos[0].loaded

    op = Operation(obj=ThreadInfo(tid="1"), rule_name="r")
    result = events.on_confirm(op, 5)
    assert original_calls == [(op, 5)]
    assert core.seen == [("first", 5), ("second", 77)]
    assert result == (False, 78)

    # unload restores delegation to original only
    mgr.unload("confirm_plugins.py")
    assert events.on_confirm(op, 5) == (False, 5)


def test_hook_installed_before_plugin_is_preserved(core):
    events = core.events
    ui_calls = []

    def ui_confirm(op, rule_type):
        ui_calls.append(rule_type)
        return True, rule_type

    events.on_confirm = ui_confirm
    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    write_plugin(
        plugin_dir,
        "override.py",
        "from tieba_manager.plugins import PluginBase\n"
        "class P(PluginBase):\n"
        "    def on_load(self, ctx):\n"
        "        self.ctx = ctx\n"
        "        ctx.hook('on_confirm', self.cb)\n"
        "    def cb(self, op, rule_type):\n"
        "        return (not rule_type) if False else (False, 99)\n"
        "PLUGIN = P()\n",
    )
    mgr = PluginManager(core, plugin_dir)
    assert mgr.load_all()[0].loaded
    op = Operation(obj=ThreadInfo(tid="1"))
    # The pre-existing UI hook runs first; the plugin only replaces the result.
    assert events.on_confirm(op, 42) == (False, 99)
    assert ui_calls == [42]
    # after unload, UI hook still works
    mgr.unload("override.py")
    assert events.on_confirm(op, 42) == (True, 42)
    assert ui_calls == [42, 42]


def test_bool_hooks_are_anded_with_veto(core):
    events = core.events
    base_calls = []
    events.on_pre_operate = lambda op: base_calls.append("base") or True
    events.on_pre_ban = lambda op: base_calls.append("ban-base") or True
    events.on_pre_delete = lambda op: base_calls.append("del-base") or True

    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    write_plugin(
        plugin_dir,
        "veto.py",
        "from tieba_manager.plugins import PluginBase\n"
        "class Veto(PluginBase):\n"
        "    def on_load(self, ctx):\n"
        "        self.transcript = []\n"
        "        ctx.core.transcript = self.transcript\n"
        "        ctx.hook('on_pre_operate', self.allow)\n"
        "        ctx.hook('on_pre_operate', self.deny)\n"
        "        ctx.hook('pre_ban', self.ban)\n"
        "        ctx.hook('on_pre_delete', self.delete)\n"
        "    def allow(self, op):\n"
        "        self.transcript.append('allow')\n"
        "        return True\n"
        "    def deny(self, op):\n"
        "        self.transcript.append('deny')\n"
        "        return False\n"
        "    def ban(self, op):\n"
        "        self.transcript.append('ban')\n"
        "        return None\n"
        "    def delete(self, op):\n"
        "        self.transcript.append('delete')\n"
        "        return False\n"
        "PLUGIN = Veto()\n",
    )
    mgr = PluginManager(core, plugin_dir)
    assert mgr.load_all()[0].loaded
    op = Operation(obj=ThreadInfo(tid="1"))
    assert events.on_pre_operate(op) is False
    assert base_calls == ["base"]
    assert core.transcript == ["allow", "deny"]
    assert events.on_pre_ban(op) is True
    assert base_calls == ["base", "ban-base"]
    # returning None does not veto
    assert core.transcript == ["allow", "deny", "ban"]
    assert events.on_pre_delete(op) is False
    assert core.transcript[-1] == "delete"
    assert base_calls[-1] == "del-base"

    mgr.unload("veto.py")
    assert events.on_pre_operate(op) is True
    assert events.on_pre_delete(op) is True
    assert events.on_pre_ban(op) is True


def test_fanout_void_and_extra_hook_chaining(core):
    events = core.events
    calls = []
    events.on_scan_thread_end = lambda: calls.append("ui-thread-end")
    events.on_state = lambda state: calls.append(("ui-state", state))
    events.on_scan_once_start = lambda: calls.append("ui-once-start") or True

    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    write_plugin(
        plugin_dir,
        "fanout.py",
        "from tieba_manager.plugins import PluginBase\n"
        "class Fanout(PluginBase):\n"
        "    def on_load(self, ctx):\n"
        "        c = ctx.core\n"
        "        c.__dict__['extra_calls'] = []\n"
        "        ctx.hook('on_scan_thread_end', lambda: c.extra_calls.append('thread-end'))\n"
        "        ctx.hook('state', lambda s: c.extra_calls.append(('state', s)))\n"
        "        ctx.hook('scan_once_start', lambda page: c.extra_calls.append(('extra-once', page)))\n"
        "        ctx.hook('scan_once_end', lambda: c.extra_calls.append('extra-once-end'))\n"
        "        ctx.hook('pre_set_tieba', lambda name: c.extra_calls.append(('pre-set', name)))\n"
        "        ctx.hook('post_set_tieba', lambda name, ok: c.extra_calls.append(('post-set', name, ok)))\n"
        "        ctx.hook('main_dialog_close', lambda: c.extra_calls.append('close'))\n"
        "        ctx.hook('main_dialog_destroy', lambda: c.extra_calls.append('destroy'))\n"
        "        ctx.hook('custom_event', lambda *a: c.extra_calls.append(('custom', a)) or 'x')\n"
        "PLUGIN = Fanout()\n",
    )
    mgr = PluginManager(core, plugin_dir)
    assert mgr.load_all()[0].loaded

    events.on_scan_thread_end()
    events.emit_state("扫描中")
    # extra listener names do not wrap the primary bool hook
    assert events.on_scan_once_start() is True
    events.fire_extra("scan_once_start", 2)
    events.on_scan_once_end()
    events.fire_extra("scan_once_end")
    events.fire_extra("pre_set_tieba", "测试吧")
    events.fire_extra("post_set_tieba", "测试吧", True)
    events.fire_extra("main_dialog_close")
    events.fire_extra("main_dialog_destroy")
    results = events.fire_extra("custom_event", 1, 2)

    assert calls == ["ui-thread-end", ("ui-state", "扫描中"), "ui-once-start"]
    assert core.extra_calls == [
        "thread-end",
        ("state", "扫描中"),
        ("extra-once", 2),
        "extra-once-end",
        ("pre-set", "测试吧"),
        ("post-set", "测试吧", True),
        "close",
        "destroy",
        ("custom", (1, 2)),
    ]
    assert results == ["x"]


def test_check_d2f_chaining_and_exception_safety(core):
    events = core.events
    events.on_check_d2f = lambda portrait: (1, "[正常]", "base")

    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    write_plugin(
        plugin_dir,
        "d2f.py",
        "from tieba_manager.plugins import PluginBase\n"
        "class D2F(PluginBase):\n"
        "    def on_load(self, ctx):\n"
        "        self.ctx = ctx\n"
        "        c = ctx.core\n"
        "        c.__dict__['d2f_events'] = []\n"
        "        ctx.hook('check_d2f', self.bad)\n"
        "        ctx.hook('on_check_d2f', self.good)\n"
        "        ctx.hook('on_pre_operate', self.boom)\n"
        "    def bad(self, portrait):\n"
        "        raise RuntimeError('plugin failure')\n"
        "    def good(self, portrait):\n"
        "        self.ctx.core.d2f_events.append(portrait)\n"
        "        return 9, '[全吧封禁]', 'user'\n"
        "    def boom(self, op):\n"
        "        raise RuntimeError('boom')\n"
        "PLUGIN = D2F()\n",
    )
    mgr = PluginManager(core, plugin_dir)
    assert mgr.load_all()[0].loaded
    assert events.on_check_d2f("p1") == (9, "[全吧封禁]", "user")
    assert core.d2f_events == ["p1"]
    # a throwing plugin hook is skipped, other plugins / original result survive
    assert events.on_pre_operate(Operation(obj=ThreadInfo())) is True


def test_extra_events_list_contains_main_and_dialog_hooks():
    for name in (
        "pre_set_tieba",
        "post_set_tieba",
        "main_dialog_post_init",
        "main_dialog_close",
        "main_dialog_destroy",
        "pre_operate",
        "post_d2y",
    ):
        assert name in EXTRA_EVENTS


def test_unhook_removes_single_callback(core):
    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    write_plugin(
        plugin_dir,
        "unhook.py",
        "from tieba_manager.plugins import PluginBase\n"
        "class U(PluginBase):\n"
        "    def on_load(self, ctx):\n"
        "        self.ctx = ctx\n"
        "        ctx.core.__dict__['hits'] = []\n"
        "        self.a = lambda html: ctx.core.hits.append('a')\n"
        "        self.b = lambda html: ctx.core.hits.append('b')\n"
        "        ctx.hook('log', self.a)\n"
        "        ctx.hook('log', self.b)\n"
        "        ctx.unhook('log', self.a)\n"
        "        self.cb = lambda op: False\n"
        "        ctx.hook('on_pre_operate', self.cb)\n"
        "        ctx.unhook('on_pre_operate', self.cb)\n"
        "PLUGIN = U()\n",
    )
    mgr = PluginManager(core, plugin_dir)
    assert mgr.load_all()[0].loaded
    core.events.log("x")
    # the primary unhook should not leave the veto active
    assert core.events.on_pre_operate(Operation(obj=ThreadInfo())) is True
    # log is an extra listener; the primary log hook went to "log" extra list.
    # For plugin "log" hooks both fire as extra listeners; ensure only b remains.
    assert core.hits == ["b"]
