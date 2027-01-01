"""Image download cache, QR decoding and image head retrieval.

Port of TiebaManagerCore/TBMCoreImageHelper.cpp.

All methods are synchronous and safe to call from background threads.
"""

from __future__ import annotations

import io
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from ..utils import AUTHOR_PORTRAIT_URL_PREFIX_BIG
from .db import ImageDb, ImgInfoRecord

_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Referer": "https://tieba.baidu.com/",
}


def get_image_name(img_url: str) -> str:
    """Port of GetImageName(): file name used inside ImageCache/."""
    prefix = "H." if AUTHOR_PORTRAIT_URL_PREFIX_BIG in img_url else ""
    pos = img_url.rfind("/")
    name = img_url if pos == -1 else img_url[pos + 1 :]
    q = name.find("?")
    if q != -1:
        name = name[:q]
    if name[-4:].lower() != ".jpg":
        name += ".jpg"
    return prefix + name


def decode_image_bytes(data: bytes) -> Optional[Any]:
    """Decode image bytes into an OpenCV BGR ndarray (with PIL fallback for GIF)."""
    if not data:
        return None
    try:
        import cv2
        import numpy as np

        arr = np.frombuffer(data, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is not None:
            return img
    except Exception:
        pass
    # OpenCV cannot decode GIF: fall back to Pillow if available
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            rgb = im.convert("RGB")
            try:
                import numpy as np

                arr = np.asarray(rgb)
                return arr[:, :, ::-1].copy()  # RGB -> BGR
            except Exception:
                return None
    except Exception:
        return None


def read_local_img_head(path: str | os.PathLike[str]) -> str:
    """Port of GetLocalImgHead(): first 3 raw bytes as latin-1 string."""
    try:
        with open(path, "rb") as f:
            data = f.read(3)
        if len(data) == 3:
            return data.decode("latin-1")
    except OSError:
        pass
    return ""


class ImageCache:
    """Implements the ImageContext protocol used by image rules."""

    def __init__(
        self,
        cache_dir: str | os.PathLike[str],
        db: Optional[ImageDb] = None,
        data_root: Optional[str | os.PathLike[str]] = None,
        timeout: float = 15.0,
    ):
        self.cache_dir = Path(cache_dir)
        self.db = db
        self.timeout = timeout
        self.base_dirs: list[str] = []
        if data_root is not None:
            self.base_dirs.append(str(data_root))
        self.base_dirs.append(os.getcwd())
        self._qr_model = None
        self._qr_fallback = None
        self._qr_lock = threading.Lock()
        self._qr_init_tried = False
        self._log_sink = None  # optional callable(html) for debug logs

    # ------------------------------------------------------------------
    # Context protocol
    # ------------------------------------------------------------------
    def log(self, html: str) -> None:
        if self._log_sink is not None:
            try:
                self._log_sink(html)
            except Exception:
                pass

    def get_image(self, img_url: str) -> Optional[Any]:
        if not img_url:
            return None
        name = get_image_name(img_url)
        path = self.cache_dir / name
        if path.is_file():
            try:
                data = path.read_bytes()
            except OSError:
                data = b""
            img = decode_image_bytes(data)
            if img is not None:
                return img
        data = self._download(img_url)
        if data is None:
            return None
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError:
            pass
        return decode_image_bytes(data)

    def get_img_head(self, img_url: str) -> str:
        if not img_url:
            return ""
        name = get_image_name(img_url)
        info: Optional[ImgInfoRecord] = None
        if self.db is not None:
            info = self.db.get_img_info(name)
            if info.img_head:
                self.db.touch(info)  # update access time
                return info.img_head
        path = self.cache_dir / name
        head = ""
        if path.is_file():
            head = read_local_img_head(path)
        else:
            head = self._download_head(img_url)
        if head != "" and len(head) < 4 and self.db is not None:
            if info is None:
                info = ImgInfoRecord(img_id=name)
            info.img_head = head
            self.db.insert_img_info(info)
        return head

    def qr_scan(self, img_url: str) -> tuple[bool, str]:
        if not img_url:
            return False, ""
        name = get_image_name(img_url)
        info: Optional[ImgInfoRecord] = None
        if self.db is not None:
            info = self.db.get_img_info(name)
            if info.qr is not None:  # not SQL NULL -> cached (even empty string)
                self.db.touch(info)
                return True, info.qr
        img = self.get_image(img_url)
        if img is None:
            return False, ""
        ok, content = self.qr_scan_image(img)
        if ok and self.db is not None:
            if info is None:
                info = ImgInfoRecord(img_id=name)
            info.qr = content
            self.db.insert_img_info(info)
        return ok, content

    # ------------------------------------------------------------------
    # QR decoding
    # ------------------------------------------------------------------
    def _ensure_qr_detector(self) -> None:
        if self._qr_init_tried:
            return
        with self._qr_lock:
            if self._qr_init_tried:
                return
            self._qr_init_tried = True
            model_dirs = [Path(d) / "Model" for d in self.base_dirs]
            model_dirs.append(Path("Model"))
            for d in model_dirs:
                files = [
                    d / "detect.prototxt", d / "detect.caffemodel",
                    d / "sr.prototxt", d / "sr.caffemodel",
                ]
                if all(f.is_file() for f in files):
                    try:
                        import cv2

                        self._qr_model = cv2.wechat_qrcode.WeChatQRCode(
                            str(files[0]), str(files[1]), str(files[2]), str(files[3])
                        )
                        return
                    except Exception:
                        self._qr_model = None
            # fallback: OpenCV built-in QRCodeDetector
            try:
                import cv2

                self._qr_fallback = cv2.QRCodeDetector()
            except Exception:
                self._qr_fallback = None

    @staticmethod
    def _format_results(results: list[str], threshold: bool = False) -> str:
        suffix = "[threshold]" if threshold else ""
        return "".join(f"[{i}]{text}{suffix}" for i, text in enumerate(results, 1))

    def _detect_with_fallback(self, img, threshold: bool = False) -> str:
        det = self._qr_fallback
        if det is None:
            return ""
        try:
            ok, decoded, _, _ = det.detectAndDecodeMulti(img)
            if ok and decoded:
                found = [d for d in decoded if d]
                if found:
                    return self._format_results(found, threshold)
        except Exception:
            pass
        try:
            data, _, _ = det.detectAndDecode(img)
            if data:
                return self._format_results([data], threshold)
        except Exception:
            pass
        return ""

    def qr_scan_image(self, img) -> tuple[bool, str]:
        """Port of QRCodeScan(const cv::Mat&, CString&)."""
        self._ensure_qr_detector()
        if self._qr_model is not None:
            try:
                results, _ = self._qr_model.detectAndDecode(img)
                if results:
                    return True, self._format_results(list(results))
            except Exception:
                return False, ""
            # retry with thresholded grayscale image
            try:
                import cv2

                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                _, gray = cv2.threshold(gray, 245, 255, cv2.THRESH_BINARY)
                results, _ = self._qr_model.detectAndDecode(gray)
                if results:
                    return True, self._format_results(list(results), threshold=True)
                return True, ""
            except Exception:
                return False, ""
        if self._qr_fallback is not None:
            content = self._detect_with_fallback(img)
            if content:
                return True, content
            try:
                import cv2

                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                _, gray = cv2.threshold(gray, 245, 255, cv2.THRESH_BINARY)
                content = self._detect_with_fallback(gray, threshold=True)
                if content:
                    return True, content
            except Exception:
                pass
            return True, ""
        return False, ""

    # ------------------------------------------------------------------
    # Network
    # ------------------------------------------------------------------
    def _download(self, url: str) -> Optional[bytes]:
        try:
            import httpx

            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=_HTTP_HEADERS) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    return resp.content
        except Exception:
            pass
        return None

    def _download_head(self, url: str) -> str:
        """Fetch only the first 3 bytes of the remote image."""
        try:
            import httpx

            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=_HTTP_HEADERS) as client:
                with client.stream("GET", url) as resp:
                    if resp.status_code != 200:
                        return ""
                    data = b""
                    for chunk in resp.iter_bytes():
                        data += chunk
                        if len(data) >= 3:
                            break
                    if len(data) >= 3:
                        return data[:3].decode("latin-1")
        except Exception:
            pass
        return ""

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------
    def clean_old_files(self, max_age_minutes: int = 30) -> int:
        """Delete cached image files older than ``max_age_minutes``."""
        if not self.cache_dir.is_dir():
            return 0
        limit = time.time() - max_age_minutes * 60
        removed = 0
        for f in self.cache_dir.iterdir():
            if not f.is_file():
                continue
            try:
                if f.stat().st_mtime < limit:
                    f.unlink()
                    removed += 1
            except OSError:
                pass
        return removed

    def clear_files(self) -> int:
        if not self.cache_dir.is_dir():
            return 0
        removed = 0
        for f in self.cache_dir.iterdir():
            if f.is_file():
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    def clear_all(self) -> tuple[int, int]:
        """Delete every cached image file and all image info database rows.

        Returns ``(removed_files, removed_db_rows)``.
        """
        removed = self.clear_files()
        rows = 0
        if self.db is not None:
            try:
                rows = max(0, int(self.db.clear()))
            except Exception:
                rows = 0
        return removed, rows
