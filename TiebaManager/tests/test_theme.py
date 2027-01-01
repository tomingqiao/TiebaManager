"""Tests for the day / night UI theme switching."""

from __future__ import annotations

from tieba_manager.config.schema import GlobalConfig
from tieba_manager.ui.theme import (
    THEME_DARK,
    THEME_LIGHT,
    adapt_log_html,
    apply_theme,
    build_palette,
    build_stylesheet,
    current_theme,
    normalize_theme,
    other_theme,
    theme_label,
    theme_notifier,
    theme_tokens,
)


def test_global_config_theme_roundtrip(tmp_path):
    path = tmp_path / "options.xml"
    g = GlobalConfig(first_run=False, auto_update=False, theme=THEME_DARK)
    assert g.save(path)
    assert GlobalConfig.load(path).theme == THEME_DARK

    # Old options.xml without <Theme> defaults to the light theme.
    legacy = tmp_path / "legacy.xml"
    legacy.write_text('<?xml version="1.0"?><Global><FirstRun>0</FirstRun></Global>', encoding="utf-8")
    assert GlobalConfig.load(legacy).theme == THEME_LIGHT


def test_theme_helpers_palette_and_stylesheet(qapp):
    assert normalize_theme("dark") == THEME_DARK
    assert normalize_theme("黑夜") == THEME_DARK
    assert normalize_theme("夜间") == THEME_DARK
    assert normalize_theme("light") == THEME_LIGHT
    assert normalize_theme("anything-else") == THEME_LIGHT
    assert normalize_theme(None) == THEME_LIGHT
    assert other_theme(THEME_LIGHT) == THEME_DARK
    assert other_theme(THEME_DARK) == THEME_LIGHT
    assert theme_label(THEME_LIGHT) == "白天"
    assert theme_label(THEME_DARK) == "黑夜"

    from PySide6.QtGui import QColor, QPalette

    dark = theme_tokens(THEME_DARK)
    pal = build_palette(THEME_DARK)
    assert pal.color(QPalette.ColorRole.Window) == QColor(dark["window"])
    assert pal.color(QPalette.ColorRole.Base) == QColor(dark["base"])
    assert pal.color(QPalette.ColorRole.Text) == QColor(dark["text"])
    assert pal.color(QPalette.ColorRole.Link) == QColor(dark["link"])
    light_pal = build_palette(THEME_LIGHT)
    assert light_pal.color(QPalette.ColorRole.Base) == QColor(theme_tokens(THEME_LIGHT)["base"])
    assert light_pal.color(QPalette.ColorRole.Window) != pal.color(QPalette.ColorRole.Window)

    dark_qss = build_stylesheet(THEME_DARK)
    assert dark["base"] in dark_qss
    assert 'QTextBrowser[themeRole="log"]' in dark_qss
    assert 'QLabel[themeRole="link"]' in dark_qss
    assert build_stylesheet(THEME_LIGHT) != dark_qss


def test_apply_theme_switches_palette_stylesheet_and_notifies(qapp):
    seen: list[str] = []
    notifier = theme_notifier()
    notifier.theme_changed.connect(seen.append)
    try:
        assert apply_theme(THEME_DARK) == THEME_DARK
        assert current_theme() == THEME_DARK
        assert qapp.property("tbmFusionStyle") is True
        dark = theme_tokens(THEME_DARK)
        assert qapp.palette().color(qapp.palette().ColorRole.Window).name() == dark["window"]
        assert dark["base"] in qapp.styleSheet()
        assert seen[-1] == THEME_DARK

        assert apply_theme("light") == THEME_LIGHT
        assert current_theme() == THEME_LIGHT
        light = theme_tokens(THEME_LIGHT)
        assert qapp.palette().color(qapp.palette().ColorRole.Window).name() == light["window"]
        assert light["base"] in qapp.styleSheet()
        assert seen[-1] == THEME_LIGHT
    finally:
        notifier.theme_changed.disconnect(seen.append)
        apply_theme(THEME_LIGHT)


def test_adapt_log_html_for_dark_theme():
    light_html = '<font color=green>正常</font><font color=red>违规</font>'
    assert adapt_log_html(light_html, THEME_LIGHT) == light_html
    dark_html = adapt_log_html(light_html, THEME_DARK)
    assert "#5fd75f" in dark_html and "#ff6b6b" in dark_html
    # custom bright hex colours are preserved
    keep = '<font color="#32CD32">ok</font>'
    assert adapt_log_html(keep, THEME_DARK) == keep


def test_log_browser_rerenders_on_theme_change(qapp):
    from tieba_manager.ui.common import LogBrowser

    apply_theme(THEME_LIGHT)
    browser = LogBrowser()
    try:
        browser.append_html('<font color=green>第一行</font> <a href="https://tieba.baidu.com/">链接</a>')
        browser.append_html('<font color=red>第二行</font>')
        assert "第一行" in browser.toPlainText() and "第二行" in browser.toPlainText()
        assert browser.property("themeRole") == "log"

        apply_theme(THEME_DARK)
        text = browser.toPlainText()
        assert "第一行" in text and "第二行" in text
        assert "#5fd75f" in browser.toHtml().lower()
        assert len(browser._raw_entries) == 2

        browser.clear()
        assert browser._raw_entries == []
        assert browser.toPlainText() == ""
    finally:
        browser.deleteLater()
        apply_theme(THEME_LIGHT)


def test_main_window_has_no_theme_button_and_applies_saved_theme(core, qapp, monkeypatch):
    from tieba_manager.ui.main_window import MainWindow
    from tieba_manager.ui import main_window as mw

    monkeypatch.setattr(mw, "info", lambda *a, **k: None)
    monkeypatch.setattr(mw, "error", lambda *a, **k: None)
    monkeypatch.setattr(mw, "warn", lambda *a, **k: None)
    monkeypatch.setattr(mw, "ask_yes_no", lambda *a, **k: False)

    # The theme switch button was removed from the main window; the theme
    # saved in options.xml is still applied on startup.
    core.cfg.global_config.theme = THEME_DARK
    core.cfg.save_global()
    apply_theme(THEME_LIGHT)
    win = MainWindow(core, update_check=lambda silent=False: (mw.UPDATE_NO_UPDATE, []))
    try:
        assert not hasattr(win, "theme_button")
        assert not hasattr(win, "on_toggle_theme")
        assert not hasattr(win, "m_themeButton")
        assert current_theme() == THEME_DARK
        assert theme_tokens(THEME_DARK)["window"] in qapp.styleSheet()
        assert GlobalConfig.load(core.paths.global_config).theme == THEME_DARK
    finally:
        win.close()
        apply_theme(THEME_LIGHT)


def test_settings_dialog_follows_external_theme_change(core, qapp):
    from tieba_manager.ui.settings_dialog import SettingsDialog

    try:
        apply_theme(THEME_LIGHT)
        core.cfg.global_config.theme = THEME_LIGHT
        sd = SettingsDialog(core)
        # Simulate the main window theme button while settings stays open.
        apply_theme(THEME_DARK)
        assert sd.about_page.current_theme() == THEME_DARK
        sd.on_cancel()
        # Cancel must not revert the externally committed theme.
        assert current_theme() == THEME_DARK
    finally:
        apply_theme(THEME_LIGHT)


def test_settings_dialog_theme_preview_cancel_and_apply(core, qapp):
    from tieba_manager.ui.settings_dialog import SettingsDialog

    try:
        apply_theme(THEME_LIGHT)
        core.cfg.global_config.theme = THEME_LIGHT
        sd = SettingsDialog(core)
        dialog = sd.about_page
        assert dialog.theme_combo.count() == 2
        assert dialog.current_theme() == THEME_LIGHT

        # Selecting dark previews immediately but does not persist yet.
        dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData(THEME_DARK))
        assert current_theme() == THEME_DARK
        assert core.cfg.global_config.theme == THEME_LIGHT
        assert GlobalConfig.load(core.paths.global_config).theme == THEME_LIGHT

        # Cancel restores the theme that was active when the dialog opened.
        sd.on_cancel()
        assert current_theme() == THEME_LIGHT
        assert dialog.current_theme() == THEME_LIGHT

        # OK applies and persists the theme.
        sd2 = SettingsDialog(core)
        sd2.about_page.theme_combo.setCurrentIndex(
            sd2.about_page.theme_combo.findData(THEME_DARK)
        )
        assert current_theme() == THEME_DARK
        sd2.on_ok()
        assert current_theme() == THEME_DARK
        assert core.cfg.global_config.theme == THEME_DARK
        assert GlobalConfig.load(core.paths.global_config).theme == THEME_DARK
        assert core.cfg.global_config.theme == THEME_DARK
    finally:
        try:
            core.cfg.global_config.theme = THEME_LIGHT
            core.cfg.save_global()
        except Exception:
            pass
        apply_theme(THEME_LIGHT)
