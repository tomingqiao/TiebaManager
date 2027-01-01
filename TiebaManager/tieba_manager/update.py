"""Port of the C++ ``Update`` library (Update/Update.cpp).

The original module checks an XML update descriptor, compares the version
number and optionally starts a detached update thread that downloads a file
pack, backs up replaced files and swaps them in place.

The Python port keeps the same observable behaviour while making the network,
prompt and update execution injectable for tests:

* :class:`FileInfo` / :class:`UpdateInfo` mirror ``CUpdateInfo::FileInfo`` and
  ``CUpdateInfo`` including the ``<item><value>...`` XML layout.
* :func:`check_update` returns ``(status, depend_files)`` where ``status`` is
  one of ``"no_update"``, ``"has_update"``, ``"failed"`` or
  ``"need_restart"``.
* :func:`download_files`, :func:`backup`, :func:`replace_files` and
  :func:`update_thread` port the Windows update helpers.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

import xml.etree.ElementTree as ET

from . import __version__ as APP_VERSION
from .utils import atoi

# ---------------------------------------------------------------------------
# Constants (mirroring Update.cpp)
# ---------------------------------------------------------------------------
UPDATE_CURRENT_VERSION = APP_VERSION
# Legacy numeric form used by the old XML update descriptor.
UPDATE_CURRENT_VERSION_NUM = 10000

UPDATE_NO_UPDATE = "no_update"
UPDATE_HAS_UPDATE = "has_update"
UPDATE_FAILED_TO_GET_INFO = "failed"
UPDATE_NEED_RESTART = "need_restart"
# Convenience alias
UPDATE_FAILED = UPDATE_FAILED_TO_GET_INFO

STR_HAS_UPDATE = "-有新版本"
STR_NEED_RESTART = "-更新完毕，请重启"

UPDATE_INFO_URL_TEMPLATE = "https://tieba.bakasnow.com/TiebaManager/?update&client=%d"
UPDATE_PACK_URL_TEMPLATE = "https://tieba.bakasnow.com/TiebaManager/?download&client=%d"
MANUALLY_UPDATE_URL_TEMPLATE = "https://tieba.bakasnow.com/TiebaManager/?download&client=%d"

UPDATE_INFO_URL = UPDATE_INFO_URL_TEMPLATE % UPDATE_CURRENT_VERSION_NUM
UPDATE_PACK_URL = UPDATE_PACK_URL_TEMPLATE % UPDATE_CURRENT_VERSION_NUM
MANUAL_UPDATE_URL = MANUALLY_UPDATE_URL_TEMPLATE % UPDATE_CURRENT_VERSION_NUM
MANUALLY_UPDATE_URL = MANUAL_UPDATE_URL

UPDATE_DIR_PATH = "Update"
UPDATE_BAT_NAME = "Update.bat"
BACKUP_DIR_PATH = "Backup"
RESTORE_BAT_NAME = "Restore.bat"
UNZIP_BAT_NAME = "unzip.bat"
PACK_FILE_NAME = "TBGuanLiQi.zip"

# ---------------------------------------------------------------------------
# GitHub update source (pure Python: httpx download + zipfile extraction)
# ---------------------------------------------------------------------------
GITHUB_OWNER = "tomingqiao"
GITHUB_REPO = "TiebaManager"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"
GITHUB_RELEASES_PAGE = GITHUB_REPO_URL + "/releases"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}"
GITHUB_LATEST_RELEASE_URL = GITHUB_API_URL + "/releases/latest"
GITHUB_USER_AGENT = "TiebaManager-Python-Updater"

# Top-level archive paths that hold user data and must never be overwritten.
UPDATE_PRESERVED_NAMES = frozenset(
    {
        "options.xml",
        "tb.db",
        "user",
        "option",
        "imagecache",
        "log",
        "model",
        "update",
        "backup",
        "plugins",
        ".venv",
        ".git",
        "__pycache__",
        ".pytest_cache",
    }
)
UPDATE_PRESERVED_PREFIXES = ("tb.db",)
_HTTPS_VERIFY: Any = None


# ---------------------------------------------------------------------------
# Update descriptor
# ---------------------------------------------------------------------------
@dataclass
class FileInfo:
    """Port of ``CUpdateInfo::FileInfo``."""

    dir: str = ""
    name: str = ""
    url: str = ""
    md5: str = ""
    version: str = ""

    _FIELDS = ("dir", "name", "url", "md5", "version")

    # -- mapping style access used by some callers/tests -------------------
    def __getitem__(self, key: str) -> Any:
        key_l = str(key).lower()
        if key_l in self._FIELDS:
            return getattr(self, key_l)
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key: object) -> bool:
        return str(key).lower() in self._FIELDS

    def keys(self) -> list[str]:
        return list(self._FIELDS)

    def values(self) -> list[str]:
        return [getattr(self, name) for name in self._FIELDS]

    def items(self) -> list[tuple[str, str]]:
        return [(name, getattr(self, name)) for name in self._FIELDS]

    def to_dict(self) -> dict[str, str]:
        return dict(self.items())

    # XML-style property aliases (convenience)
    @property
    def Dir(self) -> str:  # noqa: N802
        return self.dir

    @property
    def Name(self) -> str:  # noqa: N802
        return self.name

    @property
    def URL(self) -> str:  # noqa: N802
        return self.url

    @property
    def MD5(self) -> str:  # noqa: N802
        return self.md5

    @property
    def VERSION(self) -> str:  # noqa: N802
        return self.version


@dataclass
class UpdateInfo:
    """Port of ``CUpdateInfo``."""

    version: str = ""
    version_num: int = 0
    update_log: str = ""
    history_log: str = ""
    files: list[FileInfo] = field(default_factory=list)
    depend_files: list[FileInfo] = field(default_factory=list)
    # "xml" = legacy descriptor, "github" = GitHub release archive
    source: str = "xml"
    digest: str = ""
    release_url: str = ""
    version_key: tuple[int, ...] = ()

    # ------------------------------------------------------------------
    @staticmethod
    def _read_file_items(node: Optional[ET.Element]) -> list[FileInfo]:
        result: list[FileInfo] = []
        if node is None:
            return result
        for item in node.findall("item"):
            value = item.find("value")
            if value is None:
                continue
            dir_ = _child_text(value, "Dir")
            name = _child_text(value, "Name")
            url = _child_text(value, "URL")
            md5 = _child_text(value, "MD5")
            version = _child_text(value, "VERSION")
            result.append(
                FileInfo(
                    dir=dir_,
                    name=name,
                    url=url,
                    md5=md5,
                    version=version,
                )
            )
        return result

    @classmethod
    def load_from_string(cls, data: bytes | str) -> Optional["UpdateInfo"]:
        """Parse update XML; returns ``None`` on any error (C++ bool result)."""
        try:
            if isinstance(data, str):
                raw = data.encode("utf-8")
            else:
                raw = bytes(data)
            # strip UTF-8 BOM if present
            if raw.startswith(b"\xef\xbb\xbf"):
                raw = raw[3:]
            root = ET.fromstring(raw)
        except Exception:
            return None
        if root.tag != "UpdateInfo":
            return None
        info = cls()
        info.version = _child_text(root, "Version")
        info.version_num = atoi(_child_text(root, "VersionNum"))
        info.update_log = _child_text(root, "UpdateLog")
        info.history_log = _child_text(root, "HistoryLog")
        info.files = cls._read_file_items(root.find("Files"))
        info.depend_files = cls._read_file_items(root.find("DependFiles"))
        return info

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> Optional["UpdateInfo"]:
        try:
            data = Path(path).read_bytes()
        except OSError:
            return None
        return cls.load_from_string(data)

    # Compatibility aliases
    @property
    def versionNum(self) -> int:  # noqa: N802
        return self.version_num

    @property
    def updateLog(self) -> str:  # noqa: N802
        return self.update_log

    @property
    def dependFiles(self) -> list[FileInfo]:  # noqa: N802
        return self.depend_files

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "version_num": self.version_num,
            "update_log": self.update_log,
            "history_log": self.history_log,
            "files": [f.to_dict() for f in self.files],
            "depend_files": [f.to_dict() for f in self.depend_files],
        }


def _child_text(node: ET.Element, name: str) -> str:
    child = node.find(name)
    if child is None or child.text is None:
        return ""
    return child.text


def parse_update_info(data: bytes | str) -> Optional[UpdateInfo]:
    return UpdateInfo.load_from_string(data)


# ---------------------------------------------------------------------------
# Network / prompt helpers (injectable in check_update)
# ---------------------------------------------------------------------------
def _https_verify() -> Any:
    """Return an SSL context trusting both certifi and the OS certificate store.

    httpx's default ``verify=True`` only loads certifi's CA bundle; on machines
    behind a local proxy / antivirus / corporate TLS inspection that installs
    its root CA into the Windows certificate store, GitHub requests then fail
    with ``CERTIFICATE_VERIFY_FAILED``.  Loading the system certificates in
    addition to certifi fixes those environments without disabling TLS checks.
    """
    global _HTTPS_VERIFY
    if _HTTPS_VERIFY is None:
        try:
            import ssl

            try:
                import certifi

                ctx = ssl.create_default_context(cafile=certifi.where())
            except Exception:
                ctx = ssl.create_default_context()
            try:
                ctx.load_default_certs()
            except Exception:
                pass
            _HTTPS_VERIFY = ctx
        except Exception:
            _HTTPS_VERIFY = True
    return _HTTPS_VERIFY


https_verify = _https_verify


def http_get_raw(url: str, *, timeout: float = 10.0) -> Optional[bytes]:
    """GET ``url`` and return the raw bytes (``None`` on failure)."""
    try:
        import httpx

        resp = httpx.get(
            url,
            timeout=timeout,
            follow_redirects=True,
            verify=_https_verify(),
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
                )
            },
        )
        if resp.status_code >= 400:
            return None
        return bytes(resp.content)
    except Exception:
        return None


def _default_fetch(url: str) -> Optional[bytes]:
    return http_get_raw(url, timeout=10.0)


def _default_ask(text: str) -> bool:
    # Lazy import so headless use of check_update(silent=True) never touches Qt.
    try:
        from .ui import common as ui_common

        return bool(ui_common.ask_yes_no(None, text))
    except Exception:
        return False


def _call_fetch(fetch: Callable[..., Any], url: str) -> Any:
    try:
        return fetch(url)
    except TypeError:
        # Some test doubles are zero-argument callables.
        return fetch()


def _default_start_update(info: UpdateInfo) -> None:
    t = threading.Thread(
        target=update_thread,
        args=(info,),
        name="tbm-update",
        daemon=True,
    )
    t.start()


def check_update(
    silent: bool = False,
    *,
    fetch: Optional[Callable[..., Any]] = None,
    ask: Optional[Callable[[str], bool]] = None,
    start_update: Optional[Callable[[UpdateInfo], Any]] = None,
    info_url: Optional[str] = None,
) -> tuple[str, list[FileInfo]]:
    """Port of ``CheckUpdate``.

    Returns ``(status, depend_files)``.  ``fetch`` may return ``bytes``/``str``
    or ``None``/raise to signal a failed request.  ``ask`` receives the prompt
    text and returns ``True`` to update.  ``start_update`` receives the parsed
    :class:`UpdateInfo` when the user accepts.
    """
    fetch_fn = fetch if fetch is not None else _default_fetch
    url = info_url if info_url is not None else UPDATE_INFO_URL

    try:
        data = _call_fetch(fetch_fn, url)
    except Exception:
        data = None
    if data is None:
        return UPDATE_FAILED_TO_GET_INFO, []

    if isinstance(data, str):
        raw: bytes | str = data
    elif isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
    else:
        # Unknown return type; let the parser fail cleanly.
        raw = data  # type: ignore[assignment]

    info = UpdateInfo.load_from_string(raw)
    if info is None:
        return UPDATE_FAILED_TO_GET_INFO, []

    depend_files = list(info.depend_files)

    # 无更新
    if int(info.version_num) <= UPDATE_CURRENT_VERSION_NUM:
        return UPDATE_NO_UPDATE, depend_files

    if silent:
        return UPDATE_HAS_UPDATE, depend_files

    prompt = (
        "最新版本"
        + info.version
        + "\r\n\r\n"
        + info.update_log
        + "\r\n\r\n是否更新？"
    )
    ask_fn = ask if ask is not None else _default_ask
    accepted = False
    try:
        accepted = bool(ask_fn(prompt))
    except Exception:
        accepted = False
    if not accepted:
        return UPDATE_HAS_UPDATE, depend_files

    starter = start_update if start_update is not None else _default_start_update
    try:
        starter(info)
    except Exception:
        pass
    return UPDATE_NEED_RESTART, depend_files


# ---------------------------------------------------------------------------
# GitHub release update (default update source, no curl.exe / 7za.exe)
# ---------------------------------------------------------------------------
def parse_version_num(text: Any) -> int:
    """Extract the legacy numeric version (e.g. ``v250701`` / ``250622(2.9)``)."""
    match = re.search(r"\d{4,}", str(text or ""))
    if match is None:
        return 0
    try:
        return int(match.group(0))
    except ValueError:
        return 0


def parse_version_key(text: Any) -> tuple[int, ...]:
    """Parse a version string into a comparable tuple of integers.

    Supports semantic versions (``1.0.0`` / ``v1.2.3`` / ``1.0``) and the
    legacy date versions (``250622(2.9)`` / ``v250701``).
    """
    source = str(text or "").strip()
    if not source:
        return ()
    source = source.lstrip("vV")
    match = re.search(r"\d+(?:\.\d+)*", source)
    if match is None:
        return ()
    try:
        return tuple(int(part) for part in match.group(0).split("."))
    except ValueError:
        return ()


def compare_version_keys(a: Sequence[int], b: Sequence[int]) -> int:
    """Compare two version tuples with zero padding (``1.0`` == ``1.0.0``)."""
    left = tuple(int(x) for x in a)
    right = tuple(int(x) for x in b)
    if not left and not right:
        return 0
    length = max(len(left), len(right))
    left = left + (0,) * (length - len(left))
    right = right + (0,) * (length - len(right))
    return (left > right) - (left < right)


def _github_headers() -> dict[str, str]:
    headers = {
        "User-Agent": GITHUB_USER_AGENT,
        "Accept": "application/vnd.github+json",
    }
    token = (
        os.environ.get("GITHUB_TOKEN")
        or os.environ.get("TIEBA_MANAGER_GITHUB_TOKEN")
        or ""
    ).strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def github_fetch_release(
    url: str = GITHUB_LATEST_RELEASE_URL, *, timeout: float = 10.0
) -> tuple[int, Any]:
    """Fetch the latest release descriptor from GitHub.

    Returns ``(http_status, parsed_json_or_None)``; a network error yields
    ``(0, None)`` so callers can distinguish it from an empty repository.
    """
    try:
        import httpx

        resp = httpx.get(
            url,
            timeout=timeout,
            follow_redirects=True,
            verify=_https_verify(),
            headers=_github_headers(),
        )
    except Exception:
        return 0, None
    if resp.status_code != 200:
        return int(resp.status_code), None
    try:
        return 200, resp.json()
    except Exception:
        return 0, None


def github_release_to_update_info(data: Any) -> Optional[UpdateInfo]:
    """Convert a GitHub ``releases/latest`` JSON payload into :class:`UpdateInfo`."""
    if not isinstance(data, dict):
        return None
    tag = str(data.get("tag_name") or "").strip()
    name = str(data.get("name") or "").strip()
    body = str(data.get("body") or "").strip()
    if not tag and not name:
        return None
    version_num = parse_version_num(tag) or parse_version_num(name)
    version_key = parse_version_key(tag) or parse_version_key(name)

    zip_url = ""
    asset_name = ""
    digest = ""
    assets = data.get("assets")
    if isinstance(assets, list):
        zip_assets = [
            asset
            for asset in assets
            if isinstance(asset, dict)
            and str(asset.get("name", "")).lower().endswith(".zip")
            and asset.get("browser_download_url")
        ]
        # Prefer an asset that looks like the TiebaManager package.
        zip_assets.sort(
            key=lambda a: 0 if "tieba" in str(a.get("name", "")).lower() else 1
        )
        if zip_assets:
            asset = zip_assets[0]
            zip_url = str(asset.get("browser_download_url") or "")
            asset_name = str(asset.get("name") or "update.zip")
            digest = str(asset.get("digest") or "")
    if not zip_url:
        # GitHub provides a zipball of the tagged source tree automatically.
        zip_url = str(data.get("zipball_url") or "")
        if zip_url:
            asset_name = f"tieba-manager-{tag or 'latest'}.zip"

    display_version = tag[1:] if tag[:1] in ("v", "V") else tag
    if not display_version:
        display_version = name or tag
    files = (
        [
            FileInfo(
                dir="",
                name=asset_name,
                url=zip_url,
                md5="",
                version=display_version,
            )
        ]
        if zip_url
        else []
    )
    return UpdateInfo(
        version=display_version,
        version_num=version_num,
        update_log=body or name or f"更新到 {display_version}",
        history_log="",
        files=files,
        depend_files=[],
        source="github",
        digest=digest,
        release_url=str(data.get("html_url") or GITHUB_RELEASES_PAGE),
        version_key=version_key,
    )


def check_github_update(
    silent: bool = False,
    *,
    fetch: Optional[Callable[..., Any]] = None,
    ask: Optional[Callable[[str], bool]] = None,
    start_update: Optional[Callable[[UpdateInfo], Any]] = None,
    url: Optional[str] = None,
) -> tuple[str, list[FileInfo]]:
    """Check GitHub releases for a newer version.

    Returns the same ``(status, depend_files)`` tuple as :func:`check_update`.
    An empty repository (GitHub returns 404/409) counts as ``no_update`` so
    users are not bothered before the first release is published.
    """
    fetch_fn = fetch if fetch is not None else github_fetch_release
    target = url or GITHUB_LATEST_RELEASE_URL
    try:
        try:
            result = fetch_fn(target)
        except TypeError:
            result = fetch_fn()
    except Exception:
        return UPDATE_FAILED_TO_GET_INFO, []

    status_code = 200
    data: Any = result
    if isinstance(result, tuple) and len(result) == 2:
        status_code = int(result[0] or 0)
        data = result[1]
    elif result is None:
        return UPDATE_FAILED_TO_GET_INFO, []
    elif isinstance(result, (bytes, bytearray, str)):
        try:
            payload = (
                result.decode("utf-8")
                if isinstance(result, (bytes, bytearray))
                else result
            )
            data = json.loads(payload)
        except Exception:
            return UPDATE_FAILED_TO_GET_INFO, []

    if status_code in (404, 409):
        # Empty repository or no releases published yet.
        return UPDATE_NO_UPDATE, []
    if status_code != 200:
        return UPDATE_FAILED_TO_GET_INFO, []

    info = github_release_to_update_info(data)
    if info is None or not info.files:
        return UPDATE_FAILED_TO_GET_INFO, []
    current_key = parse_version_key(UPDATE_CURRENT_VERSION)
    release_key = info.version_key or parse_version_key(info.version)
    if not release_key or compare_version_keys(release_key, current_key) <= 0:
        return UPDATE_NO_UPDATE, []
    if silent:
        return UPDATE_HAS_UPDATE, []

    prompt = (
        "最新版本"
        + info.version
        + "\r\n\r\n"
        + info.update_log
        + "\r\n\r\n是否更新？"
    )
    ask_fn = ask if ask is not None else _default_ask
    accepted = False
    try:
        accepted = bool(ask_fn(prompt))
    except Exception:
        accepted = False
    if not accepted:
        return UPDATE_HAS_UPDATE, []

    starter = start_update if start_update is not None else _default_start_update
    try:
        starter(info)
    except Exception:
        pass
    return UPDATE_NEED_RESTART, []


# The app's default update check now uses GitHub releases.
check_app_update = check_github_update


def verify_digest(path: str | os.PathLike[str], digest: str) -> bool:
    """Verify a ``sha256:...`` / ``md5:...`` (or bare md5) digest."""
    text = (digest or "").strip()
    if not text:
        return True
    algo, sep, expected = text.partition(":")
    if not sep:
        algo, expected = ("md5" if len(text) == 32 else "sha256"), text
    algo = algo.strip().lower()
    if algo not in ("sha256", "md5"):
        return True
    hasher = hashlib.new(algo)
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                hasher.update(chunk)
    except OSError:
        return False
    return hasher.hexdigest().lower() == expected.strip().lower()


def github_download_file(
    url: str,
    target_path: str | os.PathLike[str],
    *,
    timeout: float = 120.0,
) -> bool:
    """Download ``url`` to ``target_path`` with httpx (no external tools)."""
    target = Path(target_path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    partial = target.with_name(target.name + ".part")
    try:
        import httpx

        headers = {
            "User-Agent": GITHUB_USER_AGENT,
            "Accept": "application/octet-stream",
        }
        token = (
            os.environ.get("GITHUB_TOKEN")
            or os.environ.get("TIEBA_MANAGER_GITHUB_TOKEN")
            or ""
        ).strip()
        if token and "github" in url.lower():
            headers["Authorization"] = f"Bearer {token}"
        with httpx.stream(
            "GET",
            url,
            timeout=timeout,
            follow_redirects=True,
            verify=_https_verify(),
            headers=headers,
        ) as resp:
            if resp.status_code != 200:
                return False
            with open(partial, "wb") as f:
                for chunk in resp.iter_bytes():
                    if chunk:
                        f.write(chunk)
        if not partial.is_file() or partial.stat().st_size <= 0:
            return False
        try:
            partial.replace(target)
        except OSError:
            return False
        return True
    except Exception:
        try:
            partial.unlink()
        except OSError:
            pass
        return False


def _should_skip_archive_path(path: str) -> bool:
    parts = [p for p in path.split("/") if p]
    if not parts:
        return True
    low_parts = [p.lower() for p in parts]
    if any(
        p in ("__macosx", "__pycache__", ".git", ".venv", ".pytest_cache")
        for p in low_parts
    ):
        return True
    if low_parts[-1] == ".ds_store":
        return True
    first = low_parts[0]
    if first in UPDATE_PRESERVED_NAMES:
        return True
    if first.startswith(UPDATE_PRESERVED_PREFIXES):
        return True
    return False


_ARCHIVE_PROGRAM_TOP_LEVELS = frozenset(
    {
        "tieba_manager",
        "run.py",
        "requirements.txt",
        "pyproject.toml",
        "readme.md",
        "tests",
    }
)


def _normalize_archive_entries(entries: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
    """Normalise archive paths and drop user-data files that must be preserved."""
    cleaned: list[tuple[str, Any]] = []
    for raw_name, info in entries:
        name = str(raw_name or "").replace("\\", "/")
        while name.startswith("./"):
            name = name[2:]
        name = name.lstrip("/")
        parts = [p for p in name.split("/") if p and p != "."]
        if not parts or any(p == ".." for p in parts):
            continue
        cleaned.append(("/".join(parts), info))
    if not cleaned:
        return []

    # Strip a single wrapper folder (GitHub archive / zipped project folder).
    tops = {name.split("/", 1)[0] for name, _ in cleaned}
    if len(tops) == 1:
        top = next(iter(tops))
        if any("/" in name for name, _ in cleaned) and top.lower() not in _ARCHIVE_PROGRAM_TOP_LEVELS:
            cleaned = [
                (name.split("/", 1)[1], info)
                for name, info in cleaned
                if "/" in name
            ]
    if not cleaned:
        return []

    # A full repository archive contains the project directory (``TiebaManager/``)
    # along with root files; use that project subtree as the application.
    # Older layouts (e.g. ``python_port/`` or lowercase ``tieba_manager/``)
    # are intentionally not supported.
    prefix = "TiebaManager/"
    subset = [
        (name[len(prefix):], info)
        for name, info in cleaned
        if name.startswith(prefix) and len(name) > len(prefix)
    ]
    if subset:
        inner_names = [n.lower() for n, _ in subset]
        looks_like_project = any(
            n in ("run.py", "requirements.txt", "pyproject.toml")
            or n.startswith("tieba_manager/")
            for n in inner_names
        )
        if looks_like_project:
            cleaned = subset

    return [
        (name, info) for name, info in cleaned if not _should_skip_archive_path(name)
    ]


def extract_update_archive(
    zip_path: str | os.PathLike[str],
    staging_dir: str | os.PathLike[str],
) -> Optional[list[FileInfo]]:
    """Extract a release zip into ``staging_dir``; returns the staged files."""
    import zipfile

    zip_path = Path(zip_path)
    staging = Path(staging_dir)
    try:
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            entries = [
                (info.filename, info)
                for info in zf.infolist()
                if not info.is_dir()
            ]
            normalized = _normalize_archive_entries(entries)
            if not normalized:
                return None
            root_resolved = staging.resolve()
            files: list[FileInfo] = []
            seen: set[str] = set()
            for rel_name, info in normalized:
                if rel_name in seen:
                    continue
                target = staging / Path(*rel_name.split("/"))
                try:
                    target_resolved = target.resolve()
                except OSError:
                    continue
                if root_resolved not in target_resolved.parents:
                    continue
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                except Exception:
                    continue
                seen.add(rel_name)
                dir_part, _, name = rel_name.rpartition("/")
                files.append(
                    FileInfo(
                        dir=(dir_part + "/") if dir_part else "",
                        name=name,
                        md5=md5_file(target),
                    )
                )
            return files or None
    except Exception:
        return None


def _apply_github_update(
    info: UpdateInfo,
    relative_dir: Optional[str | os.PathLike[str]] = None,
    *,
    on_error: Optional[Callable[[str], Any]] = None,
    on_info: Optional[Callable[[str], Any]] = None,
    download_package: Optional[Callable[[str, Path], bool]] = None,
) -> bool:
    """Download, extract and apply a GitHub release archive without external tools."""
    if relative_dir is None:
        relative_dir = default_relative_dir()
    rel_dir = Path(os.fspath(relative_dir))
    update_dir = rel_dir / UPDATE_DIR_PATH
    file_info = info.files[0] if info.files else None
    if file_info is None or not file_info.url:
        _report_error(on_error, "获取更新包地址失败！")
        return False
    try:
        update_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        _report_error(on_error, "创建更新目录失败！")
        return False

    raw_name = Path(str(file_info.name or "update.zip")).name or "update.zip"
    asset_name = raw_name if raw_name.lower().endswith(".zip") else raw_name + ".zip"
    zip_path = update_dir / asset_name
    try:
        if zip_path.exists():
            zip_path.unlink()
    except OSError:
        pass

    downloader = download_package if download_package is not None else github_download_file
    try:
        downloaded = bool(downloader(str(file_info.url), zip_path))
    except Exception:
        downloaded = False
    if not downloaded or not zip_path.is_file() or zip_path.stat().st_size <= 0:
        _report_error(
            on_error,
            "下载更新包失败，请检查网络连接或前往 GitHub Releases 手动下载！",
        )
        return False
    if info.digest and not verify_digest(zip_path, info.digest):
        _report_error(on_error, "更新包校验失败！")
        try:
            zip_path.unlink()
        except OSError:
            pass
        return False

    staging = update_dir / "staging"
    files = extract_update_archive(zip_path, staging)
    if not files:
        _report_error(on_error, "解压更新包失败或更新包中没有可用文件！")
        return False

    if not backup(files, rel_dir, on_error=on_error):
        _report_error(on_error, "创建备份失败，请手动备份！")
    if not replace_files(files, rel_dir, staging, on_error=on_error):
        return False

    try:
        shutil.rmtree(staging, ignore_errors=True)
    except Exception:
        pass
    try:
        zip_path.unlink()
    except OSError:
        pass
    _report_info(on_info, "更新完毕，重启本程序后生效")
    return True


# ---------------------------------------------------------------------------
# Windows update helpers
# ---------------------------------------------------------------------------
def _report_error(on_error: Optional[Callable[[str], Any]], text: str) -> None:
    if on_error is not None:
        try:
            on_error(text)
        except Exception:
            pass
        return
    try:
        from PySide6.QtWidgets import QApplication

        if QApplication.instance() is None:
            return
        from .ui import common as ui_common

        ui_common.error(None, text)
    except Exception:
        pass


def _report_info(on_info: Optional[Callable[[str], Any]], text: str) -> None:
    if on_info is not None:
        try:
            on_info(text)
        except Exception:
            pass
        return
    try:
        from PySide6.QtWidgets import QApplication

        if QApplication.instance() is None:
            return
        from .ui import common as ui_common

        ui_common.info(None, text)
    except Exception:
        pass


def _dir_prefix(path: str | os.PathLike[str]) -> str:
    text = os.fspath(path)
    if not text:
        return "." + os.sep
    if text.endswith(("/", "\\")):
        return text
    return text + os.sep


def _join_rel(prefix: str, file_dir: str, name: str) -> str:
    return f"{prefix}{file_dir}{name}"


def md5_file(path: str | os.PathLike[str]) -> str:
    try:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def download_files(
    files: Sequence[FileInfo],
    relative_dir: str | os.PathLike[str],
    update_dir: str | os.PathLike[str],
    update_files: list[FileInfo],
    *,
    fetch: Optional[Callable[[str], Any]] = None,
    on_error: Optional[Callable[[str], Any]] = None,
) -> bool:
    """Port of ``DownloadFiles``.

    ``update_files`` is used as an output list (like the C++ reference
    parameter) and receives every file that needs updating.
    """
    rel_prefix = _dir_prefix(relative_dir)
    upd_prefix = _dir_prefix(update_dir)
    fetch_fn = fetch if fetch is not None else _default_fetch

    for fileInfo in files:
        local_path = Path(rel_prefix + fileInfo.dir + fileInfo.name)
        if local_path.is_file() and md5_file(local_path) == fileInfo.md5:
            continue

        update_files.append(fileInfo)

        staged_path = Path(upd_prefix + fileInfo.dir + fileInfo.name)
        if staged_path.is_file() and md5_file(staged_path) == fileInfo.md5:
            continue

        try:
            data = fetch_fn(fileInfo.url)
        except Exception:
            data = None
        if data is None:
            _report_error(on_error, f'下载文件"{fileInfo.dir}{fileInfo.name}"失败！')
            return False
        if isinstance(data, str):
            data = data.encode("utf-8")
        else:
            data = bytes(data)

        try:
            staged_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        try:
            with open(staged_path, "wb") as f:
                f.write(data)
        except OSError:
            _report_error(
                on_error,
                f'打开文件"{upd_prefix}{fileInfo.dir}{fileInfo.name}"失败！',
            )
            return False
    return True


def replace_files(
    files: Sequence[FileInfo],
    relative_dir: str | os.PathLike[str],
    update_dir: str | os.PathLike[str],
    *,
    on_error: Optional[Callable[[str], Any]] = None,
) -> bool:
    """Port of ``ReplaceFiles``."""
    rel_prefix = _dir_prefix(relative_dir)
    upd_prefix = _dir_prefix(update_dir)

    # 验证文件是否完整
    for fileInfo in files:
        full_update = Path(upd_prefix + fileInfo.dir + fileInfo.name)
        if not full_update.exists():
            _report_error(
                on_error,
                f'文件"{fileInfo.dir}{fileInfo.name}"不存在！请到群里反馈或重试！',
            )
            return False

    for fileInfo in files:
        try:
            (Path(upd_prefix + fileInfo.dir)).mkdir(parents=True, exist_ok=True)
            (Path(rel_prefix + fileInfo.dir)).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        full_update = Path(upd_prefix + fileInfo.dir + fileInfo.name)
        bak_path = Path(str(full_update) + ".bak")
        original = Path(rel_prefix + fileInfo.dir + fileInfo.name)

        if bak_path.exists():
            try:
                bak_path.unlink()
            except OSError:
                _report_error(
                    on_error,
                    f'移动文件"{rel_prefix}{fileInfo.dir}{fileInfo.name}"失败！',
                )
                return False
        if original.exists():
            try:
                shutil.move(str(original), str(bak_path))
            except OSError:
                _report_error(
                    on_error,
                    f'移动文件"{rel_prefix}{fileInfo.dir}{fileInfo.name}"失败！',
                )
                return False
        try:
            shutil.move(str(full_update), str(original))
        except OSError:
            _report_error(
                on_error,
                f'移动文件"{upd_prefix}{fileInfo.dir}{fileInfo.name}"失败！',
            )
            return False
    return True


def backup(
    files: Sequence[FileInfo],
    relative_dir: str | os.PathLike[str],
    *,
    on_error: Optional[Callable[[str], Any]] = None,
) -> bool:
    """Port of ``Backup`` (copies originals and writes ``Backup/Restore.bat``)."""
    rel_prefix = _dir_prefix(relative_dir)
    backup_prefix = rel_prefix + BACKUP_DIR_PATH + os.sep
    backup_dir = Path(backup_prefix)
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False

    bat = (
        "@echo off\n"
        ":Restore\n"
        "ping 127.0.0.1 -n 1 >nul\n"
    )
    for fileInfo in files:
        original = Path(rel_prefix + fileInfo.dir + fileInfo.name)
        if original.exists():
            # 原来存在的文件，复制一份，在批处理中复制回去
            try:
                (backup_dir / fileInfo.dir).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(
                    original,
                    Path(backup_prefix + fileInfo.dir + fileInfo.name),
                )
            except OSError:
                return False
            rel_file = ".\\" + fileInfo.dir + fileInfo.name
            bat += (
                f'if exist "{rel_file}" copy /y "{rel_file}" '
                f'"..\\{fileInfo.dir}{fileInfo.name}" || goto Restore\n'
            )
        else:
            # 原来不存在的文件，在批处理中删除掉
            bat += (
                f'if exist "..\\{fileInfo.dir}{fileInfo.name}" '
                f'del /f "..\\{fileInfo.dir}{fileInfo.name}" || goto Restore\n'
            )
    bat += "pause\n"

    try:
        Path(backup_prefix + RESTORE_BAT_NAME).write_text(bat, encoding="utf-8")
    except OSError:
        return False
    return True


def build_update_bat(relative_dir: str | os.PathLike[str]) -> str:
    """Build the text of ``Update/unzip.bat`` (pack download + extraction)."""
    rel_prefix = _dir_prefix(relative_dir)
    update_prefix = rel_prefix + UPDATE_DIR_PATH + os.sep
    files_pack_url = UPDATE_PACK_URL_TEMPLATE % UPDATE_CURRENT_VERSION_NUM

    lines: list[str] = []
    lines.append("@echo off")
    lines.append("echo ============================================")
    lines.append("echo 贴吧管理器更新辅助程序，请不要手动关闭本程序")
    lines.append("echo ============================================")
    lines.append("echo 开始下载更新包......")
    lines.append("echo.")
    lines.append(
        f'"{rel_prefix}curl.exe" -o "{update_prefix}{PACK_FILE_NAME}" "{files_pack_url}"'
    )
    lines.append("echo.")
    lines.append("echo 下载结束......")
    lines.append("echo 开始解压......")
    lines.append(
        f'"{rel_prefix}7za.exe" x "{update_prefix}{PACK_FILE_NAME}" -o"{update_prefix}" -y'
    )
    lines.append("echo 解压结束......")
    for left in (5, 4, 3, 2, 1):
        lines.append(f"echo 延时{left}秒关闭......")
        lines.append("choice /t 1 /d y /n >nul")
    lines.append("del %0")
    return "\n".join(lines)


def _default_run_bat(bat_path: Path, cwd: Path) -> None:
    try:
        subprocess.run(
            ["cmd", "/c", str(bat_path)],
            cwd=str(cwd),
            check=False,
        )
    except Exception:
        pass


def default_relative_dir() -> Path:
    """Directory containing the application (exe dir; project dir when run from source)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def update_thread(
    update_info: UpdateInfo,
    relative_dir: Optional[str | os.PathLike[str]] = None,
    *,
    run_bat: Optional[Callable[[Path, Path], Any]] = None,
    on_error: Optional[Callable[[str], Any]] = None,
    on_info: Optional[Callable[[str], Any]] = None,
    download_package: Optional[Callable[[str, Path], bool]] = None,
) -> bool:
    """Port of ``UpdateThread``.

    GitHub releases (``update_info.source == "github"``) are downloaded with
    httpx and extracted with :mod:`zipfile`, without ``curl.exe``/``7za.exe``.
    Legacy XML updates still write and run ``Update/unzip.bat``.
    """
    if getattr(update_info, "source", "xml") == "github":
        return _apply_github_update(
            update_info,
            relative_dir,
            on_error=on_error,
            on_info=on_info,
            download_package=download_package,
        )
    if relative_dir is None:
        relative_dir = default_relative_dir()
    rel_prefix = _dir_prefix(relative_dir)
    update_prefix = rel_prefix + UPDATE_DIR_PATH + os.sep
    update_dir = Path(update_prefix)
    rel_dir = Path(os.fspath(relative_dir))

    try:
        update_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False

    bat_path = update_dir / UNZIP_BAT_NAME
    try:
        bat_path.write_text(build_update_bat(relative_dir), encoding="utf-8")
    except OSError:
        pass

    runner = run_bat if run_bat is not None else _default_run_bat
    try:
        try:
            runner(bat_path, rel_dir)
        except TypeError:
            runner(bat_path)
    except Exception:
        pass

    # 备份
    if not backup(update_info.files, relative_dir, on_error=on_error):
        _report_error(on_error, "创建备份失败，请手动备份！")

    # 替换旧文件
    if not replace_files(update_info.files, relative_dir, update_prefix, on_error=on_error):
        return False

    _report_info(on_info, "更新完毕，重启本程序后生效")
    return True


# C++-style aliases (handy for callers coming from the original code base)
Backup = backup
ReplaceFiles = replace_files
DownloadFiles = download_files
UpdateThread = update_thread
CheckUpdate = check_update
write_update_bat = build_update_bat
CreateUpdateBat = build_update_bat


__all__ = [
    "GITHUB_OWNER",
    "GITHUB_REPO",
    "GITHUB_REPO_URL",
    "GITHUB_RELEASES_PAGE",
    "GITHUB_API_URL",
    "GITHUB_LATEST_RELEASE_URL",
    "UPDATE_PRESERVED_NAMES",
    "UPDATE_CURRENT_VERSION",
    "UPDATE_CURRENT_VERSION_NUM",
    "UPDATE_NO_UPDATE",
    "UPDATE_HAS_UPDATE",
    "UPDATE_FAILED_TO_GET_INFO",
    "UPDATE_NEED_RESTART",
    "UPDATE_FAILED",
    "STR_HAS_UPDATE",
    "STR_NEED_RESTART",
    "UPDATE_INFO_URL",
    "UPDATE_PACK_URL",
    "MANUAL_UPDATE_URL",
    "MANUALLY_UPDATE_URL",
    "FileInfo",
    "UpdateInfo",
    "parse_update_info",
    "check_update",
    "check_github_update",
    "check_app_update",
    "github_fetch_release",
    "github_release_to_update_info",
    "github_download_file",
    "verify_digest",
    "extract_update_archive",
    "parse_version_num",
    "parse_version_key",
    "compare_version_keys",
    "https_verify",
    "download_files",
    "backup",
    "replace_files",
    "update_thread",
    "build_update_bat",
    "write_update_bat",
    "md5_file",
    "http_get_raw",
    "CheckUpdate",
    "Backup",
    "ReplaceFiles",
    "DownloadFiles",
    "UpdateThread",
]
