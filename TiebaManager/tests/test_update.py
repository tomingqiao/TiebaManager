"""Tests for update info parsing, update checking and Windows file helpers."""

from __future__ import annotations

import hashlib
from pathlib import Path

from tieba_manager import update
from tieba_manager.update import (
    BACKUP_DIR_PATH,
    FileInfo,
    PACK_FILE_NAME,
    RESTORE_BAT_NAME,
    UNZIP_BAT_NAME,
    UPDATE_BAT_NAME,
    UPDATE_CURRENT_VERSION_NUM,
    UPDATE_DIR_PATH,
    UPDATE_FAILED_TO_GET_INFO,
    UPDATE_HAS_UPDATE,
    UPDATE_NEED_RESTART,
    UPDATE_NO_UPDATE,
    UpdateInfo,
    backup,
    build_update_bat,
    check_update,
    download_files,
    md5_file,
    replace_files,
    update_thread,
)


def make_update_xml(version="250623(2.91)", version_num=None, depend=None, files=None):
    if version_num is None:
        version_num = UPDATE_CURRENT_VERSION_NUM + 1
    deps = depend or []
    fls = files or []
    dep_xml = "".join(
        "<item><value>"
        f"<Dir>{f['dir']}</Dir><Name>{f['name']}</Name><URL>{f['url']}</URL>"
        f"<MD5>{f['md5']}</MD5><VERSION>{f.get('version', '')}</VERSION>"
        "</value></item>"
        for f in deps
    )
    files_xml = "".join(
        "<item><value>"
        f"<Dir>{f['dir']}</Dir><Name>{f['name']}</Name><URL>{f['url']}</URL>"
        f"<MD5>{f['md5']}</MD5><VERSION>{f.get('version', '')}</VERSION>"
        "</value></item>"
        for f in fls
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<UpdateInfo>"
        f"<Version>{version}</Version>"
        f"<VersionNum>{version_num}</VersionNum>"
        "<UpdateLog>更新日志内容</UpdateLog>"
        "<HistoryLog>历史日志</HistoryLog>"
        f"<DependFiles>{dep_xml}</DependFiles>"
        f"<Files>{files_xml}</Files>"
        "</UpdateInfo>"
    )


def test_update_info_parsing():
    xml = make_update_xml(
        depend=[{"dir": "", "name": "libcurl.dll", "url": "http://x/libcurl.dll", "md5": "aaa", "version": "8.0"}],
        files=[{"dir": "sub/", "name": "app.exe", "url": "http://x/app.exe", "md5": "bbb", "version": "2.0"}],
    )
    info = UpdateInfo.load_from_string(xml)
    assert info is not None
    assert info.version == "250623(2.91)"
    assert info.version_num == UPDATE_CURRENT_VERSION_NUM + 1
    assert info.update_log == "更新日志内容"
    assert info.history_log == "历史日志"
    assert len(info.depend_files) == 1
    dep = info.depend_files[0]
    assert isinstance(dep, FileInfo)
    assert (dep.dir, dep.name, dep.url, dep.md5, dep.version) == (
        "",
        "libcurl.dll",
        "http://x/libcurl.dll",
        "aaa",
        "8.0",
    )
    # mapping-style and C++-style access
    assert dep["name"] == "libcurl.dll"
    assert dep["URL"] == "http://x/libcurl.dll"
    assert dep.Name == "libcurl.dll" and dep.VERSION == "8.0"
    assert dep.get("missing", "d") == "d"
    assert info.files[0].dir == "sub/" and info.files[0].name == "app.exe"
    assert info.files[0].to_dict()["md5"] == "bbb"
    # aliases
    assert info.versionNum == info.version_num
    assert info.dependFiles is info.depend_files

    # file loading
    import tempfile

    p = Path(tempfile.mkdtemp()) / "UpdateInfo.xml"
    p.write_text(xml, encoding="utf-8")
    assert UpdateInfo.load(p).version == info.version
    assert UpdateInfo.load(p.with_name("missing.xml")) is None

    # malformed / wrong root / invalid version
    assert UpdateInfo.load_from_string("not xml") is None
    assert UpdateInfo.load_from_string("<Other/>") is None
    assert UpdateInfo.load_from_string(xml.encode("utf-8-sig")).version_num == info.version_num


def test_check_update_statuses():
    old_xml = make_update_xml(version_num=UPDATE_CURRENT_VERSION_NUM - 1)
    new_xml = make_update_xml(
        depend=[{"dir": "", "name": "curl.exe", "url": "http://x/curl.exe", "md5": "m", "version": "1"}]
    )
    same_xml = make_update_xml(version_num=UPDATE_CURRENT_VERSION_NUM)

    # network failure
    status, deps = check_update(True, fetch=lambda url: None)
    assert status == UPDATE_FAILED_TO_GET_INFO and deps == []

    status, deps = check_update(True, fetch=lambda url: (_ for _ in ()).throw(RuntimeError("boom")))
    assert status == UPDATE_FAILED_TO_GET_INFO and deps == []

    # invalid data
    assert check_update(True, fetch=lambda url: b"garbage")[0] == UPDATE_FAILED_TO_GET_INFO

    # no update (older or same version)
    status, deps = check_update(True, fetch=lambda url: old_xml)
    assert status == UPDATE_NO_UPDATE and deps == []
    status, deps = check_update(True, fetch=lambda url: same_xml)
    assert status == UPDATE_NO_UPDATE and deps == []

    # silent update: returns has_update and depend files
    status, deps = check_update(True, fetch=lambda url: new_xml)
    assert status == UPDATE_HAS_UPDATE
    assert [d.name for d in deps] == ["curl.exe"]

    # non-silent, user declines
    prompts = []

    def ask_no(text):
        prompts.append(text)
        return False

    called = []
    status, deps = check_update(
        False, fetch=lambda url: new_xml, ask=ask_no, start_update=called.append
    )
    assert status == UPDATE_HAS_UPDATE
    assert len(prompts) == 1
    assert "最新版本250623(2.91)" in prompts[0]
    assert "更新日志内容" in prompts[0] and "是否更新？" in prompts[0]
    assert called == []

    # non-silent, user accepts -> updater started, need_restart
    def ask_yes(text):
        return True

    status, deps = check_update(
        False, fetch=lambda url: new_xml, ask=ask_yes, start_update=called.append
    )
    assert status == UPDATE_NEED_RESTART
    assert len(called) == 1
    assert isinstance(called[0], UpdateInfo)
    assert called[0].version_num == UPDATE_CURRENT_VERSION_NUM + 1


def test_md5_and_download_files(tmp_path):
    root = tmp_path / "root"
    upd = root / "Update"
    root.mkdir()
    upd.mkdir()

    # local existing file matching md5 is skipped
    (root / "same.txt").write_bytes(b"same")
    same_md5 = hashlib.md5(b"same").hexdigest()
    f_same = FileInfo(dir="", name="same.txt", url="http://x/same", md5=same_md5)
    (root / "old.txt").write_bytes(b"old")
    new_md5 = hashlib.md5(b"new-data").hexdigest()
    f_old = FileInfo(dir="", name="old.txt", url="http://x/old", md5=new_md5)
    f_missing = FileInfo(dir="sub/", name="new.txt", url="http://x/new", md5="?")

    fetched = []

    def fetch(url):
        fetched.append(url)
        return b"new-data" if url.endswith("/old") else b"fresh"

    out: list[FileInfo] = []
    assert download_files([f_same, f_old, f_missing], root, upd, out, fetch=fetch) is True
    assert [f.name for f in out] == ["old.txt", "new.txt"]
    assert fetched == ["http://x/old", "http://x/new"]
    assert (upd / "old.txt").read_bytes() == b"new-data"
    assert (upd / "sub" / "new.txt").read_bytes() == b"fresh"

    # already staged update file with matching md5 is not fetched again
    fetched.clear()
    out2: list[FileInfo] = []
    assert download_files([f_old], root, upd, out2, fetch=fetch) is True
    assert out2 == [f_old] and fetched == []

    # download failure reports error and returns False
    errors = []
    out3: list[FileInfo] = []
    assert (
        download_files(
            [f_missing],
            root,
            upd,
            out3,
            fetch=lambda url: None,
            on_error=errors.append,
        )
        is False
    )
    assert errors and "下载文件" in errors[0]
    assert md5_file(root / "same.txt") == same_md5
    assert md5_file(root / "missing") == ""


def test_replace_files(tmp_path):
    root = tmp_path / "root"
    upd = root / "Update"
    (root / "dir").mkdir(parents=True)
    upd.mkdir(parents=True)
    (root / "dir" / "a.dll").write_bytes(b"old-a")
    (upd / "dir").mkdir()
    (upd / "dir" / "a.dll").write_bytes(b"new-a")
    (upd / "b.txt").write_bytes(b"new-b")
    # pre-existing stale .bak is replaced
    (upd / "b.txt.bak").write_bytes(b"stale")

    files = [
        FileInfo(dir="dir/", name="a.dll"),
        FileInfo(dir="", name="b.txt"),
    ]
    assert replace_files(files, root, upd) is True
    assert (root / "dir" / "a.dll").read_bytes() == b"new-a"
    assert (root / "b.txt").read_bytes() == b"new-b"
    assert (upd / "dir" / "a.dll.bak").read_bytes() == b"old-a"
    # stale .bak for a brand-new file is removed
    assert not (upd / "b.txt.bak").exists()

    # missing source in update dir -> error
    errors = []
    missing = FileInfo(dir="", name="nope.txt")
    assert replace_files([missing], root, upd, on_error=errors.append) is False
    assert errors and "不存在" in errors[0] and "nope.txt" in errors[0]


def test_backup_and_restore_bat(tmp_path):
    root = tmp_path / "root"
    (root / "dir").mkdir(parents=True)
    (root / "dir" / "existing.dll").write_bytes(b"orig")
    files = [
        FileInfo(dir="dir/", name="existing.dll"),
        FileInfo(dir="", name="brand-new.exe"),
    ]
    assert backup(files, root) is True
    bak = root / BACKUP_DIR_PATH
    assert (bak / "dir" / "existing.dll").read_bytes() == b"orig"
    bat = (bak / RESTORE_BAT_NAME).read_text(encoding="utf-8")
    assert bat.startswith("@echo off\n:Restore\nping 127.0.0.1 -n 1 >nul\n")
    assert 'if exist ".\\dir/existing.dll" copy /y ".\\dir/existing.dll" "..\\dir/existing.dll" || goto Restore' in bat
    assert 'if exist "..\\brand-new.exe" del /f "..\\brand-new.exe" || goto Restore' in bat
    assert bat.endswith("pause\n")


def test_github_release_update_checks_and_empty_repo():
    from tieba_manager.update import (
        GITHUB_REPO_URL,
        check_github_update,
        compare_version_keys,
        github_release_to_update_info,
        parse_version_key,
        parse_version_num,
    )

    assert GITHUB_REPO_URL == "https://github.com/tomingqiao/TiebaManager"
    assert parse_version_num("v250701") == 250701
    assert parse_version_num("250622(2.9)") == 250622
    assert parse_version_num("no-version") == 0
    assert parse_version_key("v1.0.0") == (1, 0, 0)
    assert parse_version_key("1.0.1") == (1, 0, 1)
    assert parse_version_key("250622(2.9)") == (250622,)
    assert parse_version_key("no-version") == ()
    assert compare_version_keys((1, 0), (1, 0, 0)) == 0
    assert compare_version_keys((1, 0, 1), (1, 0, 0)) == 1
    assert compare_version_keys((0, 9, 9), (1, 0, 0)) == -1

    release = {
        "tag_name": "v1.0.1",
        "name": "TiebaManager 1.0.1",
        "body": "更新日志：修复若干问题",
        "html_url": "https://github.com/tomingqiao/TiebaManager/releases/tag/v1.0.1",
        "zipball_url": "https://api.github.com/repos/tomingqiao/TiebaManager/zipball/v1.0.1",
        "assets": [
            {
                "name": "TiebaManager-1.0.1-win64.zip",
                "browser_download_url": "https://github.com/tomingqiao/TiebaManager/releases/download/v1.0.1/TiebaManager-1.0.1-win64.zip",
                "digest": "sha256:abc123",
            }
        ],
    }
    info = github_release_to_update_info(release)
    assert info is not None and info.source == "github"
    assert info.version == "1.0.1" and info.version_key == (1, 0, 1)
    assert info.update_log == "更新日志：修复若干问题"
    assert info.files and info.files[0].url.endswith("TiebaManager-1.0.1-win64.zip")
    assert info.digest == "sha256:abc123"

    # Empty repository (404) or GitHub's "empty git repository" (409) -> no_update
    assert check_github_update(True, fetch=lambda url: (404, None))[0] == UPDATE_NO_UPDATE
    assert check_github_update(True, fetch=lambda url: (409, None))[0] == UPDATE_NO_UPDATE
    # Network / API / parse failures
    assert check_github_update(True, fetch=lambda url: None)[0] == UPDATE_FAILED_TO_GET_INFO
    assert check_github_update(True, fetch=lambda url: (0, None))[0] == UPDATE_FAILED_TO_GET_INFO
    assert check_github_update(True, fetch=lambda url: (500, None))[0] == UPDATE_FAILED_TO_GET_INFO
    assert check_github_update(True, fetch=lambda url: b"garbage")[0] == UPDATE_FAILED_TO_GET_INFO
    assert check_github_update(
        True, fetch=lambda url: (_ for _ in ()).throw(RuntimeError("boom"))
    )[0] == UPDATE_FAILED_TO_GET_INFO

    # Release but no downloadable zip/zipball -> failed
    no_zip = dict(release)
    no_zip["assets"] = []
    no_zip["zipball_url"] = ""
    assert check_github_update(True, fetch=lambda url: (200, no_zip))[0] == UPDATE_FAILED_TO_GET_INFO

    # No update when tag version <= current (current version is 1.0.0)
    old = dict(release)
    old["tag_name"] = "v1.0.0"
    assert check_github_update(True, fetch=lambda url: (200, old))[0] == UPDATE_NO_UPDATE
    older = dict(release)
    older["tag_name"] = "v0.9.9"
    assert check_github_update(True, fetch=lambda url: (200, older))[0] == UPDATE_NO_UPDATE

    # Silent check reports has_update (and no depend files needed any more)
    status, deps = check_github_update(True, fetch=lambda url: (200, release))
    assert status == UPDATE_HAS_UPDATE and deps == []
    # dict / JSON bytes / (200, data) fetch styles are all accepted
    assert check_github_update(True, fetch=lambda url: release)[0] == UPDATE_HAS_UPDATE
    import json as _json

    assert check_github_update(True, fetch=lambda url: _json.dumps(release).encode("utf-8"))[0] == UPDATE_HAS_UPDATE

    # zipball is used automatically when the release has no zip asset
    only_zipball = dict(release)
    only_zipball["assets"] = []
    status, _ = check_github_update(True, fetch=lambda url: (200, only_zipball))
    assert status == UPDATE_HAS_UPDATE

    # Interactive check: prompt contains version + update log, decline / accept
    prompts = []
    started = []
    status, _ = check_github_update(
        False,
        fetch=lambda url: (200, release),
        ask=lambda text: prompts.append(text) or False,
        start_update=started.append,
    )
    assert status == UPDATE_HAS_UPDATE and started == []
    assert "最新版本1.0.1" in prompts[0] and "更新日志：修复若干问题" in prompts[0]
    assert "是否更新？" in prompts[0]

    status, _ = check_github_update(
        False,
        fetch=lambda url: (200, release),
        ask=lambda text: True,
        start_update=started.append,
    )
    assert status == UPDATE_NEED_RESTART
    assert len(started) == 1 and isinstance(started[0], UpdateInfo)
    assert started[0].source == "github" and started[0].version_key == (1, 0, 1)


def test_extract_update_archive_wrappers_and_preserved_paths(tmp_path):
    import zipfile

    from tieba_manager.update import extract_update_archive

    zip_path = tmp_path / "release.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        # GitHub repository archive layout: wrapper dir + TiebaManager project
        # directory + other repository files
        zf.writestr("TiebaManager-main/README.md", "repo readme")
        zf.writestr("TiebaManager-main/LICENSE.txt", "license")
        zf.writestr("TiebaManager-main/.github/workflows/release.yml", "name: CI")
        zf.writestr("TiebaManager-main/TiebaManager/run.py", "new run")
        zf.writestr("TiebaManager-main/TiebaManager/tieba_manager/app.py", "new app")
        # user data / junk that must be ignored
        zf.writestr("TiebaManager-main/TiebaManager/options.xml", "evil")
        zf.writestr("TiebaManager-main/TiebaManager/User/alice/ck.xml", "evil")
        zf.writestr("TiebaManager-main/TiebaManager/ImageCache/a.jpg", "evil")
        zf.writestr("TiebaManager-main/TiebaManager/tb.db", "evil")
        zf.writestr("TiebaManager-main/TiebaManager/Model/m.bin", "evil")
        zf.writestr("TiebaManager-main/TiebaManager/plugins/p.py", "evil")
        zf.writestr("TiebaManager-main/TiebaManager/__pycache__/x.pyc", "junk")
        zf.writestr("../evil.txt", "evil")
        zf.writestr("TiebaManager-main/TiebaManager/../../evil2.txt", "evil")

    staging = tmp_path / "staging"
    files = extract_update_archive(zip_path, staging)
    assert files is not None
    names = sorted((f.dir + f.name) for f in files)
    assert names == ["run.py", "tieba_manager/app.py"]
    assert (staging / "run.py").read_text(encoding="utf-8") == "new run"
    assert (staging / "tieba_manager" / "app.py").read_text(encoding="utf-8") == "new app"
    assert not (staging / "options.xml").exists()
    assert not (staging / "User").exists()
    assert not (staging / "tb.db").exists()
    # root repository files outside TiebaManager/ are not extracted
    assert not (staging / "README.md").exists()
    assert not (staging / "LICENSE.txt").exists()
    assert not (staging / ".github").exists()

    # Plain zip whose contents are already relative to the app root
    zip2 = tmp_path / "plain.zip"
    with zipfile.ZipFile(zip2, "w") as zf:
        zf.writestr("run.py", "run2")
        zf.writestr("tieba_manager/__init__.py", "init2")
        zf.writestr("options.xml", "evil")
    files2 = extract_update_archive(zip2, tmp_path / "staging2")
    assert sorted((f.dir + f.name) for f in files2 or []) == ["run.py", "tieba_manager/__init__.py"]

    # TiebaManager wrapped project folder zip and empty/all-preserved archives
    zip3 = tmp_path / "wrapped.zip"
    with zipfile.ZipFile(zip3, "w") as zf:
        zf.writestr("TiebaManager/run.py", "run3")
        zf.writestr("TiebaManager/tieba_manager/app.py", "app3")
    files3 = extract_update_archive(zip3, tmp_path / "staging3")
    assert sorted((f.dir, f.name) for f in files3 or []) == [
        ("", "run.py"),
        ("tieba_manager/", "app.py"),
    ]

    zip4 = tmp_path / "only-data.zip"
    with zipfile.ZipFile(zip4, "w") as zf:
        zf.writestr("options.xml", "evil")
        zf.writestr("User/a/ck.xml", "evil")
    assert extract_update_archive(zip4, tmp_path / "staging4") is None

    # Repo layout whose project directory is named TiebaManager/ (capitalised)
    zip5 = tmp_path / "repo_layout.zip"
    with zipfile.ZipFile(zip5, "w") as zf:
        zf.writestr("TiebaManager-main/README.md", "repo readme")
        zf.writestr("TiebaManager-main/TiebaManager/run.py", "new run")
        zf.writestr("TiebaManager-main/TiebaManager/tieba_manager/app.py", "new app")
        zf.writestr("TiebaManager-main/TiebaManager/options.xml", "evil")
        zf.writestr("TiebaManager-main/TiebaManager/User/a/ck.xml", "evil")
    files5 = extract_update_archive(zip5, tmp_path / "staging5")
    assert sorted((f.dir + f.name) for f in files5 or []) == ["run.py", "tieba_manager/app.py"]

    # Single wrapper folder named TiebaManager/ (zipped project folder)
    zip6 = tmp_path / "project_folder.zip"
    with zipfile.ZipFile(zip6, "w") as zf:
        zf.writestr("TiebaManager/run.py", "run6")
        zf.writestr("TiebaManager/tieba_manager/app.py", "app6")
    files6 = extract_update_archive(zip6, tmp_path / "staging6")
    assert sorted((f.dir + f.name) for f in files6 or []) == ["run.py", "tieba_manager/app.py"]

    # Package folder at the app root must not be stripped
    zip7 = tmp_path / "app_root.zip"
    with zipfile.ZipFile(zip7, "w") as zf:
        zf.writestr("run.py", "run7")
        zf.writestr("tieba_manager/app.py", "app7")
    files7 = extract_update_archive(zip7, tmp_path / "staging7")
    assert sorted((f.dir + f.name) for f in files7 or []) == ["run.py", "tieba_manager/app.py"]

    # Old layouts are intentionally NOT supported/remapped any more.
    zip8 = tmp_path / "old_repo_layout.zip"
    with zipfile.ZipFile(zip8, "w") as zf:
        zf.writestr("TiebaManager-main/README.md", "repo readme")
        zf.writestr("TiebaManager-main/python_port/run.py", "old run")
        zf.writestr("TiebaManager-main/python_port/tieba_manager/app.py", "old app")
    files8 = extract_update_archive(zip8, tmp_path / "staging8")
    names8 = sorted((f.dir + f.name) for f in files8 or [])
    assert "run.py" not in names8
    assert "python_port/run.py" in names8
    assert "python_port/tieba_manager/app.py" in names8

    zip9 = tmp_path / "old_lowercase_layout.zip"
    with zipfile.ZipFile(zip9, "w") as zf:
        zf.writestr("TiebaManager-main/README.md", "repo readme")
        zf.writestr("TiebaManager-main/tieba_manager/run.py", "old run")
        zf.writestr("TiebaManager-main/tieba_manager/tieba_manager/app.py", "old app")
    files9 = extract_update_archive(zip9, tmp_path / "staging9")
    names9 = sorted((f.dir + f.name) for f in files9 or [])
    assert "run.py" not in names9
    assert "tieba_manager/run.py" in names9
    assert "tieba_manager/tieba_manager/app.py" in names9


def test_github_update_thread_applies_zip_without_external_tools(tmp_path):
    import hashlib as _hashlib
    import shutil as _shutil
    import zipfile

    from tieba_manager.update import check_github_update

    root = tmp_path / "app"
    (root / "tieba_manager").mkdir(parents=True)
    (root / "User" / "alice").mkdir(parents=True)
    (root / "run.py").write_text("old run", encoding="utf-8")
    (root / "tieba_manager" / "app.py").write_text("old app", encoding="utf-8")
    (root / "options.xml").write_text("user options", encoding="utf-8")
    (root / "User" / "alice" / "ck.xml").write_text("user cookie", encoding="utf-8")

    zip_path = tmp_path / "pkg.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("TiebaManager-250701/run.py", "new run")
        zf.writestr("TiebaManager-250701/tieba_manager/app.py", "new app")
        zf.writestr("TiebaManager-250701/tieba_manager/newmod.py", "new module")
        zf.writestr("TiebaManager-250701/options.xml", "evil options")
        zf.writestr("TiebaManager-250701/User/alice/ck.xml", "evil cookie")

    digest = "sha256:" + _hashlib.sha256(zip_path.read_bytes()).hexdigest()
    release = {
        "tag_name": "v1.0.1",
        "name": "TiebaManager 1.0.1",
        "body": "更新日志",
        "zipball_url": "",
        "assets": [
            {
                "name": "pkg.zip",
                "browser_download_url": "https://example.invalid/pkg.zip",
                "digest": digest,
            }
        ],
    }
    infos = []
    errors = []
    started: list[UpdateInfo] = []

    def fake_download(url, target):
        assert url == "https://example.invalid/pkg.zip"
        _shutil.copyfile(zip_path, target)
        return True

    # Capture the UpdateInfo created by check_github_update and apply it with
    # an injected downloader (no network / no curl.exe / no 7za.exe).
    import tieba_manager.update as update_mod

    orig_update_thread = update_mod.update_thread

    def fake_start(info):
        started.append(info)
        assert update_mod.update_thread(
            info, root, download_package=fake_download,
            on_info=infos.append, on_error=errors.append,
        ) is True

    status, _ = check_github_update(
        False, fetch=lambda url: (200, release),
        ask=lambda text: True, start_update=fake_start,
    )
    assert status == UPDATE_NEED_RESTART and len(started) == 1
    assert errors == []
    assert (root / "run.py").read_text(encoding="utf-8") == "new run"
    assert (root / "tieba_manager" / "app.py").read_text(encoding="utf-8") == "new app"
    assert (root / "tieba_manager" / "newmod.py").read_text(encoding="utf-8") == "new module"
    # user data is never overwritten by a release archive
    assert (root / "options.xml").read_text(encoding="utf-8") == "user options"
    assert (root / "User" / "alice" / "ck.xml").read_text(encoding="utf-8") == "user cookie"
    # no legacy bat helpers were generated
    assert not (root / UPDATE_DIR_PATH / UPDATE_BAT_NAME).exists()
    assert not (root / UPDATE_DIR_PATH / UNZIP_BAT_NAME).exists()
    # backup + restore script exist; staging and archive were cleaned up
    assert (root / BACKUP_DIR_PATH / RESTORE_BAT_NAME).is_file()
    assert (root / BACKUP_DIR_PATH / "run.py").read_text(encoding="utf-8") == "old run"
    assert not (root / UPDATE_DIR_PATH / "staging").exists()
    assert not (root / UPDATE_DIR_PATH / "pkg.zip").exists()
    assert infos == ["更新完毕，重启本程序后生效"]

    # digest mismatch -> aborts before touching files
    bad_release = release
    bad_info = update_mod.github_release_to_update_info(bad_release)
    bad_info.digest = "sha256:" + "0" * 64
    errors2 = []
    (root / "run.py").write_text("keep me", encoding="utf-8")
    assert update_mod.update_thread(
        bad_info, root, download_package=fake_download, on_error=errors2.append
    ) is False
    assert any("校验失败" in e for e in errors2)
    assert (root / "run.py").read_text(encoding="utf-8") == "keep me"

    # download failure -> reports error, files untouched
    errors3 = []
    assert update_mod.update_thread(
        bad_info, root,
        download_package=lambda url, target: False,
        on_error=errors3.append,
    ) is False
    assert any("下载更新包失败" in e for e in errors3)
    assert (root / "run.py").read_text(encoding="utf-8") == "keep me"

    assert orig_update_thread is not None


def test_update_ssl_verify_uses_system_certificates(monkeypatch):
    import ssl

    import httpx

    from tieba_manager import update

    captured = {}

    class FakeResp:
        status_code = 404
        text = ""

        def json(self):
            return {}

    def fake_get(url, **kwargs):
        captured.update(kwargs)
        return FakeResp()

    monkeypatch.setattr(update, "_HTTPS_VERIFY", None)
    monkeypatch.setattr(httpx, "get", fake_get)
    status, data = update.github_fetch_release()
    assert status == 404 and data is None
    assert isinstance(captured.get("verify"), ssl.SSLContext)
    # system certificates are loaded in addition to certifi's CA bundle
    ctx = update.https_verify()
    assert isinstance(ctx, ssl.SSLContext)


def test_default_update_source_is_github():
    from tieba_manager import update
    from tieba_manager.ui import main_window as mw

    assert update.check_app_update is update.check_github_update
    assert mw._ORIGINAL_CHECK_UPDATE is update.check_github_update


def test_build_update_bat_and_update_thread(tmp_path):
    bat = build_update_bat(tmp_path)
    assert bat.startswith("@echo off")
    assert "curl.exe" in bat and PACK_FILE_NAME in bat and "7za.exe" in bat
    assert "-o" in bat and "-y" in bat and "del %0" in bat
    assert bat.count("choice /t 1 /d y /n >nul") == 5
    assert "延时5秒关闭......" in bat and "延时1秒关闭......" in bat

    root = tmp_path / "app"
    upd = root / UPDATE_DIR_PATH
    upd.mkdir(parents=True)
    (root / "app.exe").write_bytes(b"old")
    (upd / "app.exe").write_bytes(b"new")
    info = UpdateInfo(
        version="v",
        version_num=1,
        files=[FileInfo(dir="", name="app.exe")],
    )
    ran = []
    infos = []

    def run_bat(bat_path, cwd=None):
        ran.append((Path(bat_path), Path(cwd) if cwd else None))

    assert update_thread(info, root, run_bat=run_bat, on_info=infos.append) is True
    assert (upd / UNZIP_BAT_NAME).is_file()
    assert UNZIP_BAT_NAME == "unzip.bat"
    assert ran and ran[0][0] == upd / UNZIP_BAT_NAME and ran[0][1] == root
    assert (root / "app.exe").read_bytes() == b"new"
    assert (upd / "app.exe.bak").read_bytes() == b"old"
    assert (root / BACKUP_DIR_PATH / RESTORE_BAT_NAME).is_file()
    assert infos == ["更新完毕，重启本程序后生效"]

    # update failure (missing staged file) -> returns False and reports error
    info2 = UpdateInfo(files=[FileInfo(dir="", name="missing.exe")])
    errors = []
    assert update_thread(info2, root, run_bat=run_bat, on_error=errors.append) is False
    assert any("不存在" in e for e in errors)

    # default output dir helper
    assert isinstance(update.default_relative_dir(), Path)
    assert update.UPDATE_BAT_NAME == UPDATE_BAT_NAME
