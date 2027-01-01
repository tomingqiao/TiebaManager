"""Offscreen tests for the standalone dialogs.

Covers the confirmation dialog, condition dialogs, settings dialog, rule
editing pages, the explorer and the blacklist user-info input dialog.  These
tests complement ``test_gui.py`` (which drives the main window).
"""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

from tieba_manager.config.schema import PlanConfig, UserCache
from tieba_manager.core.rules import (
    FloorParam,
    IllegalRule,
    ImageParam,
    ImgContentParam,
    KeywordParam,
    LevelParam,
    RegexText,
    Rule,
    TimeParam,
)
from tieba_manager.models import (
    RULE_TYPE_BAN_DIRECTLY,
    RULE_TYPE_DELETE_ONLY,
    RULE_TYPE_IGNORE_POR,
    RULE_TYPE_IGNORE_TID,
    RULE_TYPE_ILLEGA_RULE,
    RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ,
    LzlInfo,
    Operation,
    PostInfo,
    ThreadInfo,
    UserInfo,
)


# ---------------------------------------------------------------------------
# condition dialogs
# ---------------------------------------------------------------------------
def test_keyword_and_img_content_dialogs_roundtrip(qapp):
    from tieba_manager.ui import condition_dialogs as cd

    kw = KeywordParam(keyword=RegexText("bad", True, True))
    dlg = cd.InputKeywordDialog(kw)
    # Regression: RegexText uses snake_case attributes (is_regex / ignore_case).
    assert dlg.regex_check.isChecked() is True
    assert dlg.ignore_case_check.isChecked() is True
    assert dlg.content_edit.text() == "bad"

    dlg.content_edit.setText("bad*")
    dlg.range_combo.setCurrentIndex(KeywordParam.RANGE_TITLE)
    dlg.not_check.setChecked(True)
    dlg.include_combo.setCurrentIndex(1)
    dlg.regex_check.setChecked(True)
    dlg.on_ok()
    assert kw.range == KeywordParam.RANGE_TITLE
    assert kw.not_ is True
    assert kw.include is False
    assert kw.keyword.text == "bad*"
    assert kw.keyword.is_regex is True
    assert kw.keyword.ignore_case is True

    ic = ImgContentParam(keyword=RegexText("png", True, True), ignore_portrait=False)
    dc = cd.InputImgContentDialog(ic)
    assert dc.regex_check.isChecked() is True
    assert dc.ignore_case_check.isChecked() is True
    assert dc.ignore_portrait_check.isChecked() is False
    dc.content_edit.setText("jpeg")
    dc.regex_check.setChecked(False)
    dc.on_ok()
    assert ic.keyword.text == "jpeg"
    assert ic.keyword.is_regex is False
    assert ic.keyword.ignore_case is True


def test_level_time_floor_and_image_dialogs(qapp, tmp_path):
    from PIL import Image

    from tieba_manager.ui import condition_dialogs as cd

    lv = cd.InputLevelDialog(LevelParam(level=5))
    lv.level_edit.setText("9")
    lv.g_level_radio.setChecked(True)
    lv.on_ok()
    assert (lv.param.level, lv.param.level_type) == (9, LevelParam.G_LEVEL)

    tm = cd.InputTimeDialog(TimeParam(time=1700000000, time_type=TimeParam.TIME))
    tm.on_ok()
    assert tm.param.time > 0

    fl = cd.InputFloorDialog(FloorParam(floor=3))
    fl.floor_edit.setText("4")
    fl.on_ok()
    assert fl.param.floor == 4

    img_path = tmp_path / "red.png"
    Image.new("RGB", (32, 32), (255, 0, 0)).save(img_path)
    im = cd.InputImageDialog(ImageParam(path=str(img_path)))
    im.on_ok()
    assert im.param.path == str(img_path)
    assert getattr(im.param, "_image", None) is not None


# ---------------------------------------------------------------------------
# confirmation dialog
# ---------------------------------------------------------------------------
def _make_thread_operation() -> Operation:
    thread = ThreadInfo(
        tid="123",
        title="测试主题",
        preview="preview",
        author="alice",
        author_show_name="Alice",
        author_portrait_url="tb.1.abc",
        author_level="5",
        author_g_level="8",
        timestamp=1700000000,
    )
    return Operation(
        obj=thread,
        rule_name="rule1",
        rule_type=RULE_TYPE_ILLEGA_RULE,
        title="rule1",
        pos=0,
        length=2,
        is_delete_thread=True,
        rule_break_count=2,
        confirm_queue_left=4,
    )


def test_confirm_dialog_buttons_callbacks_and_content(qapp):
    from tieba_manager.ui.confirm_dialog import ConfirmDialog

    plan = PlanConfig(window_pro=True, hidden_function=True)
    cache = UserCache()
    op = _make_thread_operation()
    opened_rule: list[tuple[str, int]] = []
    added_bl: list[tuple[str, str]] = []

    ConfirmDialog.last_time_ms = 0
    dlg = ConfirmDialog(
        op,
        plan,
        cache,
        open_rule_callback=lambda name, rt: opened_rule.append((name, rt)),
        add_blacklist_callback=lambda nick, por: added_bl.append((nick, por)),
    )
    # First dialog in >10s locks the yes/no buttons, pro/hidden buttons shown.
    assert dlg.yes_button.isEnabled() is False
    assert dlg.no_button.isEnabled() is False
    assert dlg.no_del_lz_button.isHidden() is False
    assert dlg.is_bl_label.isHidden() is True
    assert dlg.break_count_label.isHidden() is False
    assert dlg.confirm_count_label.text() == " 确认线程：4"

    text = dlg.content_edit.toPlainText()
    assert "测试主题" in text
    assert "作者显示名：Alice" in text
    assert "楼层" not in text

    dlg._on_unlock_timer()
    assert dlg.yes_button.isEnabled() is True
    assert dlg.no_button.isEnabled() is True
    assert ConfirmDialog.last_time_ms > 0

    # rule link: single click by default, double click when enabled
    dlg._on_rule_clicked()
    assert opened_rule == [("rule1", RULE_TYPE_ILLEGA_RULE)]
    plan.rule_double_click = True
    dlg._on_rule_clicked()
    assert len(opened_rule) == 1
    dlg._on_rule_double_clicked()
    assert len(opened_rule) == 2

    dlg._on_add_blacklist()
    assert added_bl == [("Alice", "tb.1.abc")]

    # "只取消联动删除" accepts with the cancel-del-lz rule type
    dlg.no_del_lz_button.click()
    assert dlg.result_pair() == (True, RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ)

    # ignore buttons reject and store temporary ignore rules
    dlg2 = ConfirmDialog(op, plan, cache)
    dlg2._on_ignore_tid()
    assert dlg2.result_pair() == (False, RULE_TYPE_IGNORE_TID)
    assert cache.temp_ignore_rules[-1] == ("123", "")
    dlg3 = ConfirmDialog(op, plan, cache)
    dlg3._on_ignore_por()
    assert dlg3.result_pair() == (False, RULE_TYPE_IGNORE_POR)
    assert cache.temp_ignore_rules[-1] == ("", "tb.1.abc")

    dlg4 = ConfirmDialog(op, plan, cache)
    dlg4._on_delete_only()
    assert dlg4.result_pair() == (True, RULE_TYPE_DELETE_ONLY)
    dlg5 = ConfirmDialog(op, plan, cache)
    dlg5._on_ban_now()
    assert dlg5.result_pair() == (True, RULE_TYPE_BAN_DIRECTLY)

    # A second dialog within 10 seconds is not locked out.
    dlg6 = ConfirmDialog(op, plan, cache)
    assert dlg6.yes_button.isEnabled() is True
    assert dlg6.no_button.isEnabled() is True
    assert dlg6.no_del_lz_button.isHidden() is False

    # Post / lzl rendering includes floor and IP.
    post = PostInfo(
        tid="123",
        pid="456",
        floor="2",
        content="post content",
        author="bob",
        author_portrait_url="tb.1.def",
        author_level="3",
        author_g_level="4",
        ip_address="1.2.3.4",
        timestamp=1700000001,
    )
    dp = ConfirmDialog(
        Operation(obj=post, rule_name="r2", rule_type=RULE_TYPE_ILLEGA_RULE, title="r2"),
        PlanConfig(),
        cache,
    )
    post_text = dp.content_edit.toPlainText()
    assert "楼层：2" in post_text
    assert "IP：1.2.3.4" in post_text
    assert "post content" in post_text

    lzl = LzlInfo(
        tid="123",
        cid="789",
        floor="3",
        content="lzl content",
        author="carol",
        author_portrait_url="tb.1.ghi",
        author_level="1",
        author_g_level="2",
        ip_address="5.6.7.8",
    )
    dl = ConfirmDialog(
        Operation(obj=lzl, rule_name="r3", rule_type=RULE_TYPE_ILLEGA_RULE, title="r3"),
        PlanConfig(),
        cache,
    )
    lzl_text = dl.content_edit.toPlainText()
    assert "回复楼层：3" in lzl_text
    assert "IP：5.6.7.8" in lzl_text


# ---------------------------------------------------------------------------
# settings dialog
# ---------------------------------------------------------------------------
def _fill_plan(plan: PlanConfig) -> None:
    plan.scan_interval = 45
    plan.only_scan_title = True
    plan.brief_log = True
    plan.thread_count = 3
    plan.scan_page_count = 5
    plan.auto_verify = True
    plan.auto_scan = True
    plan.auto_save_log = True
    plan.delete = True
    plan.ban_id = True
    plan.defriend = True
    plan.delete_interval = 1.5
    plan.ban_duration = 3
    plan.ban_reason = "spam"
    plan.ban_trig_count = 2
    plan.defriend_trig_count = 4
    plan.confirm = False
    plan.window_pro = True
    plan.play_sound = False
    plan.show_name = False
    plan.rule_double_click = True
    plan.ban_client_interface = True
    plan.black_list_enable = True
    plan.black_list_confirm = True
    plan.black_list_delete = True
    plan.black_list_ban = True
    plan.black_list_recheck = True  # forced off by confirm below
    plan.aced_enhanced_lzl = True
    plan.aced_black_check_ban = True
    plan.info_no_ace_del = True
    plan.hidden_function = True
    plan.tools_debug = True
    plan.illegal_rules = [
        IllegalRule("r1", [KeywordParam(keyword=RegexText("bad")), LevelParam(level=3)]),
        IllegalRule(
            "r2",
            [FloorParam(floor=2)],
            force_to_confirm=True,
            delete_if_is_lz=True,
            trig_count=2,
        ),
    ]
    plan.trusted_rules = [Rule("trust1", [KeywordParam(keyword=RegexText("ok"))])]
    plan.trusted_threads = {"111", "222"}
    plan.black_list_rules = [
        UserInfo(uid="u1", portrait="tb.1.aaa", trig_count=2, note="bad guy", day2_free="[正常]"),
    ]


def test_settings_dialog_plan_roundtrip_and_persistence(core, qapp, monkeypatch, tmp_path):
    from tieba_manager.ui import settings_dialog as sdmod
    from tieba_manager.ui.settings_dialog import SettingsDialog

    plan = core.cfg.plan
    _fill_plan(plan)
    ask_calls: list[str] = []
    monkeypatch.setattr(
        sdmod, "ask_yes_no", lambda parent, text: ask_calls.append(text) or False
    )

    sd = SettingsDialog(core)
    # Regression: loading a plan with 进阶->楼中楼 enabled must not pop up the
    # warning (MFC SetCheck doesn't fire BN_CLICKED) and must keep the value.
    assert ask_calls == []
    assert sd.windowTitle().startswith("设置-")
    assert sd.stack.count() == 11
    assert sd.current_plan_name == "默认"
    assert sd.scan_page.scan_interval_edit.text() == "45"
    assert sd.scan_page.thread_count_edit.text() == "3"
    assert sd.scan_page.only_scan_title_check.isChecked() is True
    assert sd.operate_page.ban_reason_edit.text() == "spam"
    assert sd.operate_page.ban_duration_combo.currentIndex() == 1
    assert sd.operate_page.delete_interval_edit.text() == "1.5"
    assert sd.aced_page.hidden_function_check.isChecked() is True
    assert sd.aced_page.enhanced_lzl_check.isChecked() is True
    assert sd.tools_page.debug_check.isChecked() is True
    assert sd.about_page.auto_check_update_check.isChecked() is False
    assert sd.illegal_rules_page.table.rowCount() == 2
    assert sd.trusted_rules_page.table.rowCount() == 1
    assert sd.trusted_threads_page.table.rowCount() == 2
    assert sd.black_list_rules_page.table.rowCount() == 1
    assert sd.illegal_rules_page.table.item(0, 0).text() == "r1"

    # C++ OnBnClickedCheckBlForceEnable: confirm and recheck are exclusive.
    assert sd.operate_page.black_list_confirm_check.isChecked() is True
    assert sd.operate_page.black_list_recheck_check.isChecked() is False
    assert sd.operate_page.black_list_recheck_check.isEnabled() is False

    out = PlanConfig()
    sd.apply_plan_in_dlg(out)
    assert out.scan_interval == 45 and out.thread_count == 3
    assert out.only_scan_title and out.brief_log and out.auto_verify and out.auto_scan
    assert out.auto_save_log and out.scan_page_count == 5
    assert out.delete and out.ban_id and out.defriend
    assert out.ban_duration == 3 and out.ban_reason == "spam"
    assert out.ban_trig_count == 2 and out.defriend_trig_count == 4
    assert out.confirm is False and out.window_pro is True
    assert out.play_sound is False and out.show_name is False and out.rule_double_click is True
    assert out.ban_client_interface is True
    assert out.black_list_confirm and out.black_list_delete and out.black_list_ban
    assert out.black_list_recheck is False
    assert out.aced_enhanced_lzl and out.aced_black_check_ban
    assert out.info_no_ace_del and out.hidden_function and out.tools_debug
    assert len(out.illegal_rules) == 2 and len(out.trusted_rules) == 1
    assert out.illegal_rules[1].force_to_confirm is True
    assert out.illegal_rules[1].delete_if_is_lz is True
    assert out.illegal_rules[1].trig_count == 2
    assert out.trusted_threads == {"111", "222"}
    assert len(out.black_list_rules) == 1 and out.black_list_rules[0].note == "bad guy"

    # save_plan_in_dlg / show_plan_in_file roundtrip
    saved_path = tmp_path / "plan_saved.xml"
    sd.save_plan_in_dlg(str(saved_path))
    loaded = PlanConfig.load(str(saved_path))
    assert loaded.scan_interval == 45 and len(loaded.illegal_rules) == 2
    assert len(loaded.black_list_rules) == 1 and loaded.trusted_threads == {"111", "222"}
    assert loaded.illegal_rules[1].force_to_confirm is True
    assert loaded.black_list_rules[0].note == "bad guy"

    alt = PlanConfig()
    alt.scan_interval = 77
    alt.tools_debug = False
    alt.aced_enhanced_lzl = True
    alt.illegal_rules = [IllegalRule("alt", [])]
    alt_path = tmp_path / "plan_alt.xml"
    alt.save(str(alt_path))

    # Loading a plan file must not mutate the live plan (debug flag) or warn.
    core.cfg.plan.tools_debug = True
    loaded_alt = sd.show_plan_in_file(str(alt_path))
    assert loaded_alt.scan_interval == 77
    assert sd.scan_page.scan_interval_edit.text() == "77"
    assert sd.illegal_rules_page.table.rowCount() == 1
    assert sd.illegal_rules_page.table.item(0, 0).text() == "alt"
    assert core.cfg.plan.tools_debug is True
    assert ask_calls == []

    # on_ok applies, saves and emits signals in order.
    sd.show_plan(plan)
    signals: list[str] = []
    sd.saved.connect(lambda: signals.append("saved"))
    sd.settings_applied.connect(lambda: signals.append("applied"))
    sd.closed.connect(lambda: signals.append("closed"))
    sd.on_ok()
    assert signals == ["applied", "saved", "closed"]
    default_path = core.paths.plan_path("默认")
    assert os.path.isfile(default_path)
    saved_default = PlanConfig.load(str(default_path))
    assert saved_default.scan_interval == 45 and len(saved_default.illegal_rules) == 2
    assert core.cfg.plan.scan_interval == 45

    # Close prompt: Cancel keeps open, No closes without applying, Yes saves.
    from PySide6.QtWidgets import QMessageBox

    sd2 = SettingsDialog(core)
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.No]
    monkeypatch.setattr(sdmod, "ask_yes_no_cancel", lambda *a, **k: answers.pop(0))
    sd2.show()
    assert sd2.close() is False
    assert sd2._closed_emitted is False
    closed_events: list[str] = []
    sd2.closed.connect(lambda: closed_events.append("closed"))
    sd2.scan_page.scan_interval_edit.setText("99")
    assert sd2.close() is True
    assert closed_events == ["closed"]
    assert core.cfg.plan.scan_interval == 45  # No -> not applied

    sd3 = SettingsDialog(core)
    monkeypatch.setattr(
        sdmod, "ask_yes_no_cancel", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    sd3.show()
    sd3.scan_page.scan_interval_edit.setText("77")
    sd3.close()
    assert core.cfg.plan.scan_interval == 77


# ---------------------------------------------------------------------------
# rule dialogs / list pages
# ---------------------------------------------------------------------------
def test_rule_dialog_and_rule_list_pages(qapp, tmp_path):
    from tieba_manager.ui.rule_dialogs import (
        BlackListRulesPage,
        IllegalRulesPage,
        InputRuleDialog,
    )

    rule = IllegalRule("r1", [KeywordParam(keyword=RegexText("bad")), LevelParam(level=3)])
    dlg = InputRuleDialog(rule, is_illegal=True)
    assert dlg.name_edit.text() == "r1"
    assert dlg.row_count() == 2

    exported = tmp_path / "rule.xml"
    assert dlg.export(str(exported)) is True
    dlg2 = InputRuleDialog(IllegalRule("x"), is_illegal=True)
    assert dlg2.import_path(str(exported)) is True
    assert dlg2.name_edit.text() == "r1"
    assert dlg2.row_count() == 2

    dlg2.name_edit.setText("r1-new")
    dlg2.force_confirm_check.setChecked(True)
    dlg2.delete_if_lz_check.setChecked(True)
    dlg2.on_ok()
    assert dlg2.submitted is True
    assert dlg2.rule.name == "r1-new"
    assert dlg2.rule.force_to_confirm is True
    assert dlg2.rule.delete_if_is_lz is True
    assert len(dlg2.rule.conditions) == 2

    # Invalid (empty) rule name is rejected with a balloon.
    bad = InputRuleDialog(IllegalRule("", [LevelParam(level=1)]), is_illegal=True)
    bad.on_ok()
    assert bad.submitted is False
    assert "规则名不可为空" in bad.last_balloon

    plan = PlanConfig()
    plan.illegal_rules = [rule, IllegalRule("r2", [FloorParam(floor=2)])]
    page = IllegalRulesPage(plan_getter=lambda: plan)
    page.show_list(plan.illegal_rules)
    assert page.table.rowCount() == 2
    assert page.table.item(0, 0).text() == "r1"
    assert page.apply_list() == plan.illegal_rules

    page_file = tmp_path / "rules.xml"
    assert page.export(str(page_file)) is True
    assert os.path.isfile(page_file)
    page2 = IllegalRulesPage(plan_getter=lambda: plan)
    assert page2.import_path(str(page_file)) is True
    assert page2.table.rowCount() == 2
    assert page2.table.item(1, 0).text() == "r2"

    bl = BlackListRulesPage(plan_getter=lambda: plan)
    bl.show_list(
        [UserInfo(uid="u1", portrait="tb.1.a", trig_count=1, note="note", day2_free="[正常]")]
    )
    assert bl.table.rowCount() == 1
    assert bl.table.item(0, 0).text() == "u1"
    bl.set_prefill_info("nick", "tb.1.b")
    bl.set_rule_d2y("tb.1.a", "[正常]")
    assert bl.rules[0].day2_free == "[正常]"


# ---------------------------------------------------------------------------
# explorer
# ---------------------------------------------------------------------------
def test_explorer_dialog_threads_posts_lzl_and_callbacks(core, qapp, tmp_path):
    from tieba_manager.ui.explorer import ExplorerDialog

    core.operator._forum_name = "测试吧"
    core.operator._forum_id = "12345"
    threads = [
        ThreadInfo(
            tid="100",
            title="主题100",
            author="alice",
            author_show_name="Alice",
            author_portrait_url="tb.1.abc",
            author_level="5",
            author_g_level="8",
            reply=12,
            preview="preview text",
            fid=12345,
            page_count=2,
            timestamp=1700000000,
            is_tid_author=True,
        )
    ]
    posts = [
        PostInfo(
            tid="100",
            pid="200",
            floor="1",
            content="post1",
            author="alice",
            author_show_name="Alice",
            author_portrait_url="tb.1.abc",
            author_level="5",
            author_g_level="8",
            ip_address="1.2.3.4",
            timestamp=1700000000,
            is_tid_author=True,
        )
    ]
    lzls = [
        LzlInfo(
            tid="100",
            cid="300",
            floor="2",
            content="lzl",
            author="bob",
            author_show_name="Bob",
            author_portrait_url="tb.1.def",
            author_level="2",
            author_g_level="3",
            ip_address="5.6.7.8",
            timestamp=1700000001,
        )
    ]

    thread_pages: list[int] = []
    post_pages: list[int] = []

    class FakeApi:
        last_error = ""

        def get_threads(self, fname, page=1, rn=50):
            assert fname == "测试吧"
            thread_pages.append(page)
            return SimpleNamespace(threads=threads, total_page=3)

        def get_posts(self, tid, page=1, rn=30, comment_rn=5):
            assert tid == "100"
            post_pages.append(page)
            return SimpleNamespace(posts=posts, lzls=lzls, error="", page_count=3)

    def pump(predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            qapp.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        qapp.processEvents()
        return bool(predicate())

    ed = ExplorerDialog(None, core, api=FakeApi(), auto_load=False)
    assert ed.windowTitle().startswith("贴吧浏览器-")

    ed.load_threads_sync(1)
    assert ed.thread_page.row_count() == 1
    assert ed.thread_page.total_label.text() == "总共 3 页"
    assert ed.thread_page.first_button.isEnabled() is False
    assert ed.thread_page.prev_button.isEnabled() is False
    assert ed.thread_page.next_button.isEnabled() is True
    assert ed.thread_page.last_button.isEnabled() is True
    ed.thread_page.select_row(0)
    qapp.processEvents()
    assert "主题100" in ed.last_info_text

    # thread pagination: next / first / last / previous page
    ed.thread_page.on_next_page()
    assert pump(lambda: thread_pages[-1] == 2 and ed.thread_page.page_number == 2)
    assert ed.thread_page.page_edit.text() == "2"
    assert ed.thread_page.first_button.isEnabled() is True
    assert ed.thread_page.prev_button.isEnabled() is True
    assert ed.thread_page.next_button.isEnabled() is True
    ed.thread_page.on_first_page()
    assert pump(lambda: thread_pages[-1] == 1 and ed.thread_page.page_number == 1)
    assert ed.thread_page.first_button.isEnabled() is False
    assert ed.thread_page.prev_button.isEnabled() is False
    assert ed.thread_page.next_button.isEnabled() is True
    ed.thread_page.on_last_page()
    assert pump(lambda: ed.thread_page.page_number == 3)
    assert thread_pages[-1] == 3 and ed.thread_page.page_edit.text() == "3"
    assert ed.thread_page.first_button.isEnabled() is True
    assert ed.thread_page.prev_button.isEnabled() is True
    assert ed.thread_page.next_button.isEnabled() is False
    assert ed.thread_page.last_button.isEnabled() is False
    ed.thread_page.on_prev_page()
    assert pump(lambda: thread_pages[-1] == 2 and ed.thread_page.page_number == 2)
    assert ed.thread_page.page_edit.text() == "2"

    ed.load_posts_sync("100", 1)
    assert ed.post_page.row_count() == 1
    assert ed.lzl_page.row_count() == 1
    assert ed.post_page.total_label.text() == "总共 3 页"
    assert ed.post_page.first_button.isEnabled() is False
    assert ed.post_page.prev_button.isEnabled() is False
    assert ed.post_page.next_button.isEnabled() is True
    assert ed.post_page.last_button.isEnabled() is True

    # post pagination: next / previous / last page
    ed.post_page.on_next_page()
    assert pump(lambda: ed.post_page.page_number == 2)
    assert post_pages[-1] == 2 and ed.post_page.page_edit.text() == "2"
    assert ed.post_page.prev_button.isEnabled() is True
    assert ed.post_page.first_button.isEnabled() is True
    ed.post_page.on_prev_page()
    assert pump(lambda: ed.post_page.page_number == 1)
    assert post_pages[-1] == 1 and ed.post_page.page_edit.text() == "1"
    assert ed.post_page.prev_button.isEnabled() is False
    ed.post_page.on_last_page()
    assert pump(lambda: ed.post_page.page_number == 3)
    assert post_pages[-1] == 3 and ed.post_page.page_edit.text() == "3"
    assert ed.post_page.next_button.isEnabled() is False
    assert ed.post_page.last_button.isEnabled() is False
    assert ed.post_page.first_button.isEnabled() is True
    ed.post_page.on_first_page()
    assert pump(lambda: post_pages[-1] == 1 and ed.post_page.page_number == 1)
    assert ed.post_page.page_edit.text() == "1"

    # manual goto clamps to the last page
    ed.post_page.page_edit.setText("99")
    ed.post_page.on_goto()
    assert pump(lambda: post_pages[-1] == 3 and ed.post_page.page_number == 3)
    assert ed.post_page.page_edit.text() == "3"

    ed.tabs.setCurrentIndex(1)
    ed.post_page.select_row(0)
    qapp.processEvents()
    assert "post1" in ed.last_info_text
    assert ed.is_lz_label.isHidden() is False

    ed.tabs.setCurrentIndex(2)
    ed.lzl_page.select_row(0)
    qapp.processEvents()
    assert "lzl" in ed.last_info_text

    bl = []
    ed.on_open_blacklist = lambda nick, por: bl.append((nick, por))
    ed.on_add_blacklist()
    assert bl and bl[0][0] == "Bob"

    # Image header / QR helper buttons and the two extra boxes were removed;
    # the main tabs take the larger share of the dialog height.
    for attr in ("img_head_button", "img_qr_button", "output_edit", "log_browser"):
        assert not hasattr(ed, attr)
    ed.resize(900, 640)
    ed.show()
    qapp.processEvents()
    assert ed.tabs.height() > ed.info_edit.height()
    ed.hide()

    ed.log("<font color=red>hello</font>")
    logpath = ed.save_log(str(tmp_path))
    assert logpath and os.path.isfile(logpath)


def test_image_viewer_navigation_and_total(qapp, tmp_path):
    from PIL import Image

    from tieba_manager.ui.image_view import ImageViewDialog

    def pump(predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            qapp.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        qapp.processEvents()
        return bool(predicate())

    paths = []
    for i, color in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255)], 1):
        p = tmp_path / f"img{i}.png"
        Image.new("RGB", (8, 8), color).save(p)
        paths.append(str(p))

    dlg = ImageViewDialog()
    try:
        dlg.set_images(paths)
        assert dlg.total_label.text() == "总共 3 张"
        assert dlg.index_edit.text() == "1"
        assert dlg.first_button.isEnabled() is False
        assert dlg.prev_button.isEnabled() is False
        assert dlg.next_button.isEnabled() is True
        assert dlg.last_button.isEnabled() is True
        assert pump(lambda: 0 in dlg._images)

        dlg.on_next_image()
        assert dlg.index_edit.text() == "2"
        assert dlg.first_button.isEnabled() is True
        assert dlg.prev_button.isEnabled() is True
        assert dlg.next_button.isEnabled() is True
        assert dlg.last_button.isEnabled() is True
        assert pump(lambda: 1 in dlg._images and dlg.status_label.text() == "2/3")

        dlg.on_last_image()
        assert dlg.index_edit.text() == "3"
        assert dlg.next_button.isEnabled() is False
        assert dlg.last_button.isEnabled() is False
        assert pump(lambda: 2 in dlg._images and dlg.status_label.text() == "3/3")

        dlg.on_prev_image()
        assert dlg.index_edit.text() == "2"
        assert dlg.next_button.isEnabled() is True
        dlg.on_first_image()
        assert dlg.index_edit.text() == "1"
        assert dlg.prev_button.isEnabled() is False

        dlg.index_edit.setText("99")
        dlg._on_go()
        assert dlg.index_edit.text() == "3"
        assert dlg.next_button.isEnabled() is False

        dlg.set_images([])
        assert dlg.total_label.text() == "总共 0 张"
        assert dlg.index_edit.text() == "0"
        for button in (dlg.first_button, dlg.prev_button, dlg.next_button, dlg.last_button):
            assert button.isEnabled() is False
    finally:
        dlg.close()


def test_about_page_texts_and_no_author_signature(core, qapp):
    from tieba_manager.ui.settings_dialog import ABOUT_TEXT, SettingsDialog

    assert "by 盗我原号的没J8" not in ABOUT_TEXT
    assert "你可以在https://github.com/tomingqiao/TiebaManager得到此版本源码，求star" in ABOUT_TEXT
    assert "你可以在https://github.com/dog194/TiebaManager得到原版源码" in ABOUT_TEXT
    assert "你可以在https://github.com/dog194/TiebaManager得到此版本源码" not in ABOUT_TEXT
    # Removed original-author notices / email block
    for removed in (
        "原作者宣布停更帖",
        "6930244267",
        "软件介绍贴被度娘删了",
        "对更新日志感兴趣的话看这里",
        "dog194/TiebaManager/commits/master",
        "xfgryujk/TiebaManager得到原版源码",
        "原作者xfgryujk的邮箱",
        "xfgryujk@126.com",
        "By:Dog194",
    ):
        assert removed not in ABOUT_TEXT
    assert "详细教程：https://github.com/xfgryujk/TiebaManager/wiki" in ABOUT_TEXT
    assert "此程序通过GPLv2协议开源" in ABOUT_TEXT

    sd = SettingsDialog(core)
    try:
        assert not hasattr(sd.about_page, "author_label")
        assert not hasattr(sd.about_page, "m_authorStatic")
        assert not hasattr(sd.about_page, "on_author_clicked")
        text = sd.about_page.about_edit.toPlainText()
        assert "by 盗我原号的没J8" not in text
        assert "tomingqiao/TiebaManager" in text
        assert "dog194/TiebaManager得到原版源码" in text
    finally:
        sd._finish_without_prompt = True
        sd.reject()


def test_tools_clear_image_cache(core, qapp, tmp_path, monkeypatch):
    from tieba_manager.core.db import ImgInfoRecord
    from tieba_manager.ui import settings_dialog as sdmod
    from tieba_manager.ui.settings_dialog import ToolsPage

    cache_dir = core.paths.image_cache_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    f1 = cache_dir / "a.jpg"
    f2 = cache_dir / "b.jpg"
    f1.write_bytes(b"aaa")
    f2.write_bytes(b"bbb")
    core.image_db.insert_img_info(ImgInfoRecord(img_id="a.jpg", img_head="abc"))
    assert core.image_db.count() == 1

    prompts: list[str] = []
    infos: list[str] = []
    monkeypatch.setattr(sdmod, "ask_yes_no", lambda parent, text: prompts.append(text) or False)
    monkeypatch.setattr(sdmod, "info", lambda parent, text: infos.append(text))
    page = ToolsPage(core=core, root_dir=tmp_path, version_getter=lambda p: "")
    assert page.clear_image_cache_button.text() == "删除图片缓存"
    # The legacy curl.exe / 7za.exe / libcurl.dll tools were replaced by the
    # GitHub (httpx + zipfile) updater. Only the repository button remains,
    # without the update-source or check-update description labels.
    assert page.open_github_button.text() == "打开 GitHub 仓库"
    assert not hasattr(page, "update_source_label")
    from PySide6.QtWidgets import QLabel

    label_texts = [w.text() for w in page.findChildren(QLabel)]
    assert not any("更新源" in t or "检查更新" in t for t in label_texts)
    for attr in (
        "curl_exe_version_label",
        "seven_zip_version_label",
        "curl_version_label",
        "update_button",
        "open_qq_button",
    ):
        assert not hasattr(page, attr)
    page.update_version_label()

    # Cancelled: nothing is removed.
    page.on_clear_image_cache()
    assert prompts and "2" in prompts[0] and "1" in prompts[0]
    assert f1.exists() and f2.exists() and core.image_db.count() == 1
    assert not infos

    # Confirmed: cache files and database rows are removed.
    monkeypatch.setattr(sdmod, "ask_yes_no", lambda parent, text: True)
    page.on_clear_image_cache()
    assert not f1.exists() and not f2.exists()
    assert core.image_db.count() == 0
    assert infos and "已删除 2 个" in infos[-1] and "1 条" in infos[-1]


# ---------------------------------------------------------------------------
# blacklist user-info dialog
# ---------------------------------------------------------------------------
def test_user_info_input_dialog_validation_and_d2f(qapp):
    from tieba_manager.ui.user_info_dialog import UserInfoInputDialog

    portrait = "tb.1." + "a" * 30  # PORT_LEN_MIN <= len <= PORT_LEN_MAX
    user = UserInfo()
    dlg = UserInfoInputDialog(
        user,
        None,
        prefill=UserInfo(portrait=portrait, note="prefill note"),
        lookup_profile=lambda p: {
            "ok": True,
            "error": "",
            "name": "u1",
            "user_id": "u1",
            "portrait": p,
            "display_name": "Nick",
        },
        check_d2f=lambda p: (0, "[正常]", "u1"),
    )
    assert dlg.uid_edit.text() == ""
    assert dlg.portrait_edit.text() == portrait
    assert dlg.note_edit.toPlainText() == "prefill note"

    dlg.on_check_d2f()
    assert "u1" in dlg.status_label.text()
    assert "[正常]" in dlg.status_label.text()
    assert "正常" in dlg.userinfo.day2_free
    assert "[校验:" in dlg.userinfo.day2_free
    # uid was empty, so the check fills it from the returned user name
    assert dlg.uid_edit.text() == "u1"

    # Empty uid is rejected with a balloon.
    dlg.uid_edit.setText("")
    dlg.on_ok()
    assert dlg._accepted is False
    assert "不能为空" in dlg.last_balloon

    dlg.uid_edit.setText("u1")
    dlg.note_edit.setPlainText("updated note")
    dlg.on_ok()
    assert dlg._accepted is True
    assert dlg.userinfo.note == "updated note"

    # Short portrait is rejected before calling check_d2f.
    called: list[str] = []
    dlg2 = UserInfoInputDialog(
        UserInfo(),
        None,
        check_d2f=lambda p: called.append(p) or (0, "[正常]", "u1"),
    )
    dlg2.portrait_edit.setText("tb.1.short")
    dlg2.on_check_d2f()
    assert "长度不足" in dlg2.status_label.text()
    assert called == []
