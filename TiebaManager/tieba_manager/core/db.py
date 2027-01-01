"""SQLite image info cache (port of TBMCoreDbHelper.cpp).

Schema (identical to the C++ version)::

    CREATE TABLE ImgInfo (
        imgID TEXT NOT NULL UNIQUE,
        QR TEXT,
        imgHead TEXT,
        OCR TEXT,
        lastUpdate INTEGER NOT NULL,
        PRIMARY KEY(imgID)
    );
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

TABLE_NAME_IMG_INFO = "ImgInfo"


@dataclass
class ImgInfoRecord:
    img_id: str
    qr: Optional[str] = None       # None <=> SQL NULL
    img_head: str = ""
    ocr: Optional[str] = None      # None <=> SQL NULL
    last_update: int = 0


class ImageDb:
    def __init__(self, db_path: str | os.PathLike[str]):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS ImgInfo ("
            "imgID TEXT NOT NULL UNIQUE,"
            "QR TEXT,"
            "imgHead TEXT,"
            "OCR TEXT,"
            "lastUpdate INTEGER NOT NULL,"
            "PRIMARY KEY(imgID)"
            ")"
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def get_img_info(self, img_id: str) -> ImgInfoRecord:
        with self._lock:
            cur = self._conn.execute(
                "SELECT QR, imgHead, OCR, lastUpdate FROM ImgInfo WHERE imgID=?",
                (img_id,),
            )
            row = cur.fetchone()
        if row is None:
            return ImgInfoRecord(img_id=img_id, last_update=int(time.time()))
        qr, head, ocr, last_update = row
        return ImgInfoRecord(
            img_id=img_id,
            qr=qr,                 # None when NULL
            img_head=head or "",
            ocr=ocr,
            last_update=int(last_update) if last_update is not None else 0,
        )

    def insert_img_info(self, info: ImgInfoRecord) -> bool:
        """INSERT OR REPLACE the whole record (like CSqlDb::insert2imgInfo)."""
        now = int(time.time())
        info.last_update = now
        try:
            with self._lock:
                self._conn.execute(
                    "INSERT OR REPLACE INTO ImgInfo (imgID, QR, imgHead, OCR, lastUpdate) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        info.img_id,
                        info.qr if info.qr is not None else None,
                        info.img_head if info.img_head != "" else None,
                        info.ocr if info.ocr is not None else None,
                        now,
                    ),
                )
                self._conn.commit()
            return True
        except sqlite3.Error:
            return False

    def touch(self, info: ImgInfoRecord) -> bool:
        """Update lastUpdate without changing cached content."""
        return self.insert_img_info(info)

    def delete_older_than(self, days: int = 30) -> int:
        limit = int(time.time()) - int(days) * 24 * 3600
        try:
            with self._lock:
                cur = self._conn.execute("DELETE FROM ImgInfo WHERE lastUpdate < ?", (limit,))
                self._conn.commit()
                return cur.rowcount
        except sqlite3.Error:
            return -1

    def count(self) -> int:
        with self._lock:
            cur = self._conn.execute("SELECT COUNT(*) FROM ImgInfo")
            return int(cur.fetchone()[0])

    def clear(self) -> int:
        try:
            with self._lock:
                cur = self._conn.execute("DELETE FROM ImgInfo")
                self._conn.commit()
                return cur.rowcount
        except sqlite3.Error:
            return -1
