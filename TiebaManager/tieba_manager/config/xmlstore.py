"""Low level XML helpers replicating the tinyxml2 option layout.

The C++ application stores options as::

    <Global>
        <FirstRun>1</FirstRun>
        <UserName>...</UserName>
        ...
    </Global>

Every value is the text content of a child element.  This module provides
``read_*`` / ``write_*`` helpers with the same fallback-to-default semantics
as ``COption<T>::Read`` / ``Write`` in Helper/ConfigFile.cpp.
"""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from ..utils import atof, atoi, format_float


# --------------------------------------------------------------------------
# Document IO
# --------------------------------------------------------------------------
def parse_bytes(data: bytes, root_name: Optional[str] = None) -> Optional[ET.Element]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    if root_name is not None and root.tag != root_name:
        return None
    return root


def load_root(path: str | os.PathLike[str], root_name: Optional[str] = None) -> Optional[ET.Element]:
    """Load XML document and return root element or ``None`` on any error."""
    p = Path(path)
    if not p.is_file():
        return None
    try:
        data = p.read_bytes()
    except OSError:
        return None
    return parse_bytes(data, root_name)


def save_root(root: ET.Element, path: str | os.PathLike[str]) -> bool:
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        body = ET.tostring(root, encoding="unicode")
        text = '<?xml version="1.0" encoding="UTF-8"?>\n' + body
        p.write_bytes(text.encode("utf-8"))
        return True
    except OSError:
        return False


def new_document(root_name: str) -> ET.Element:
    return ET.Element(root_name)


# --------------------------------------------------------------------------
# Primitive readers (missing / empty / invalid -> default)
# --------------------------------------------------------------------------
def _text(node: ET.Element, name: str) -> Optional[str]:
    child = node.find(name)
    if child is None or child.text is None:
        return None
    return child.text


def read_str(node: ET.Element, name: str, default: str = "") -> str:
    text = _text(node, name)
    if text is None:
        return default
    return text


def read_int(
    node: ET.Element,
    name: str,
    default: int = 0,
    *,
    min_value: Optional[int] = None,
    max_value: Optional[int] = None,
) -> int:
    text = _text(node, name)
    if text is None:
        return default
    value = atoi(text)
    if min_value is not None and value < min_value:
        return default
    if max_value is not None and value > max_value:
        return default
    return value


def read_bool(node: ET.Element, name: str, default: bool = False) -> bool:
    text = _text(node, name)
    if text is None:
        return default
    return atoi(text) != 0


def read_float(
    node: ET.Element,
    name: str,
    default: float = 0.0,
    *,
    min_value: Optional[float] = None,
    max_value: Optional[float] = None,
) -> float:
    text = _text(node, name)
    if text is None:
        return default
    value = atof(text)
    if min_value is not None and value < min_value:
        return default
    if max_value is not None and value > max_value:
        return default
    return value


def read_double(node: ET.Element, name: str, default: float = 0.0) -> float:
    text = _text(node, name)
    if text is None:
        return default
    return atof(text)


# --------------------------------------------------------------------------
# Primitive writers
# --------------------------------------------------------------------------
def new_child(parent: ET.Element, name: str) -> ET.Element:
    return ET.SubElement(parent, name)


def write_str(parent: ET.Element, name: str, value: str) -> ET.Element:
    child = ET.SubElement(parent, name)
    child.text = "" if value is None else str(value)
    return child


def write_int(parent: ET.Element, name: str, value: int) -> ET.Element:
    child = ET.SubElement(parent, name)
    child.text = str(int(value))
    return child


def write_bool(parent: ET.Element, name: str, value: bool) -> ET.Element:
    child = ET.SubElement(parent, name)
    child.text = "1" if value else "0"
    return child


def write_float(parent: ET.Element, name: str, value: float) -> ET.Element:
    child = ET.SubElement(parent, name)
    child.text = format_float(value)
    return child


def write_double(parent: ET.Element, name: str, value: float) -> ET.Element:
    child = ET.SubElement(parent, name)
    child.text = format_float(value)
    return child


def write_set_item(parent: ET.Element, value: str) -> ET.Element:
    """Append ``<item><value>value</value></item>`` (layout of COption<set<T>>)."""
    item = ET.SubElement(parent, "item")
    val = ET.SubElement(item, "value")
    val.text = str(value)
    return item


def find_item_values(parent: Optional[ET.Element]) -> list[str]:
    """Read the ``<value>`` texts of ``<item>`` children of an option node."""
    if parent is None:
        return []
    result: list[str] = []
    for item in parent.findall("item"):
        val = item.find("value")
        if val is not None and val.text is not None:
            result.append(val.text)
    return result
