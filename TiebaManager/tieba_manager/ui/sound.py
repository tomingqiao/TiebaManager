"""Sound playback for 删贴.wav / 封号.wav (Windows winsound, safely no-op elsewhere)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterable, Optional

SOUND_FILES = ("删贴.wav", "封号.wav")


def _candidate_roots(data_root: Optional[str | os.PathLike[str]] = None) -> list[Path]:
    roots: list[Path] = []
    if data_root is not None:
        roots.append(Path(data_root))
    env = os.environ.get("TIEBA_MANAGER_DATA")
    if env:
        roots.append(Path(env))
    # python_port (data root by default), then repository root where the
    # original C++ assets live.
    pkg = Path(__file__).resolve()
    roots.append(pkg.parents[2])
    roots.append(pkg.parents[3])
    roots.append(Path.cwd())
    out: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        try:
            key = str(r.resolve()).lower()
        except OSError:
            key = str(r).lower()
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def resolve_sound(name: str, data_root: Optional[str | os.PathLike[str]] = None) -> Optional[Path]:
    name = Path(str(name)).name
    for root in _candidate_roots(data_root):
        direct = root / name
        if direct.is_file():
            return direct
        try:
            # The original repository keeps the wav files in a Chinese-named
            # download directory; search shallowly rather than hard-coding it.
            for p in root.iterdir():
                if p.is_dir() and p.name in (".venv", "python_port", "build", "dist", ".git"):
                    continue
                cand = p / name
                if cand.is_file():
                    return cand
        except OSError:
            continue
        if (root / "发布器下载").is_dir():
            cand = root / "发布器下载" / name
            if cand.is_file():
                return cand
    return None


def play_sound(name: str, data_root: Optional[str | os.PathLike[str]] = None) -> bool:
    """Play a wav asynchronously.  Returns True when playback was requested."""
    if sys.platform != "win32":
        return False
    path = resolve_sound(name, data_root)
    if path is None:
        return False
    try:
        import winsound

        winsound.PlaySound(
            str(path),
            winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
        return True
    except Exception:
        return False
