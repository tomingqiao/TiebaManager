"""Readers/writers for the standalone XML/TXT files used by the UI.

The layouts mirror the original Helpers:

* Single rule (``CRuleFile``): root ``<Rule>`` -> child ``<Rule>``.
* Rule list (``CRuleListFile``): root ``<RuleList>`` -> child ``<RuleList>``
  -> ``<item><value>...</value></item>``.
* Black list (``CBlackListFile``, also ``CRuleListFile`` with root
  ``BlackList``): root ``<BlackList>`` -> child ``<BlackList>`` -> items with
  ``uid``/``portrait``/``trigCount``/``note``/``d2f``.
* Normal list (``CNormalListFile``): root ``<NormalList>`` -> child
  ``<NormalList>`` -> ``<item><value>text</value></item>``.
"""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from ..config import xmlstore as xs
from ..core.rules import IllegalRule, Rule
from ..models import UserInfo


# ==========================================================================
# Single rule file
# ==========================================================================
def write_rule_file(path: str | os.PathLike[str], rule: Rule) -> bool:
    try:
        root = xs.new_document("Rule")
        inner = ET.SubElement(root, "Rule")
        xs.write_str(inner, "Name", rule.name)
        conditions_node = ET.SubElement(inner, "Conditions")
        for cond in rule.conditions:
            item = ET.SubElement(conditions_node, "item")
            cond.write_xml(item)
        if isinstance(rule, IllegalRule):
            xs.write_bool(inner, "ForceToConfirm", rule.force_to_confirm)
            xs.write_bool(inner, "AceDel", rule.delete_if_is_lz)
            xs.write_int(inner, "TrigCount", rule.trig_count)
        return xs.save_root(root, path)
    except Exception:
        return False


def read_rule_file(path: str | os.PathLike[str], rule_cls=Rule) -> Optional[Rule]:
    root = xs.load_root(path, "Rule")
    if root is None:
        return None
    inner = root.find("Rule")
    if inner is None:
        return None
    try:
        return rule_cls.read_from_value(inner)
    except Exception:
        return None


# ==========================================================================
# Rule list file
# ==========================================================================
def write_rule_list_file(path: str | os.PathLike[str], rules: list) -> bool:
    try:
        root = xs.new_document("RuleList")
        list_node = ET.SubElement(root, "RuleList")
        for rule in rules:
            item = ET.SubElement(list_node, "item")
            rule.write_xml(item)
        return xs.save_root(root, path)
    except Exception:
        return False


def read_rule_list_file(path: str | os.PathLike[str], rule_cls=Rule) -> Optional[list]:
    root = xs.load_root(path, "RuleList")
    if root is None:
        return None
    list_node = root.find("RuleList")
    if list_node is None:
        return None
    result = []
    try:
        for item in list_node.findall("item"):
            value = item.find("value")
            if value is None:
                continue
            result.append(rule_cls.read_from_value(value))
    except Exception:
        return None
    return result


# ==========================================================================
# Black list file
# ==========================================================================
def write_blacklist_file(path: str | os.PathLike[str], rules: list[UserInfo]) -> bool:
    try:
        root = xs.new_document("BlackList")
        list_node = ET.SubElement(root, "BlackList")
        for rule in rules:
            item = ET.SubElement(list_node, "item")
            value = ET.SubElement(item, "value")
            xs.write_str(value, "uid", rule.uid)
            xs.write_str(value, "portrait", rule.portrait)
            xs.write_int(value, "trigCount", rule.trig_count)
            xs.write_str(value, "note", rule.note)
            xs.write_str(value, "d2f", rule.day2_free)
        return xs.save_root(root, path)
    except Exception:
        return False


def read_blacklist_file(path: str | os.PathLike[str]) -> Optional[list[UserInfo]]:
    root = xs.load_root(path, "BlackList")
    if root is None:
        return None
    list_node = root.find("BlackList")
    if list_node is None:
        return None
    result: list[UserInfo] = []
    try:
        for item in list_node.findall("item"):
            value = item.find("value")
            if value is None:
                continue
            result.append(
                UserInfo(
                    uid=xs.read_str(value, "uid", ""),
                    portrait=xs.read_str(value, "portrait", ""),
                    trig_count=xs.read_int(value, "trigCount", 0),
                    note=xs.read_str(value, "note", ""),
                    day2_free=xs.read_str(value, "d2f", ""),
                )
            )
    except Exception:
        return None
    return result


# ==========================================================================
# Normal list XML file
# ==========================================================================
def write_normal_list_file(path: str | os.PathLike[str], values: list[str]) -> bool:
    try:
        root = xs.new_document("NormalList")
        list_node = ET.SubElement(root, "NormalList")
        for value in values:
            xs.write_set_item(list_node, value)
        return xs.save_root(root, path)
    except Exception:
        return False


def read_normal_list_file(path: str | os.PathLike[str]) -> Optional[list[str]]:
    root = xs.load_root(path, "NormalList")
    if root is None:
        return None
    list_node = root.find("NormalList")
    if list_node is None:
        return None
    return xs.find_item_values(list_node)


# ==========================================================================
# Plain text list files (one item per line)
# ==========================================================================
def read_text_list(path: str | os.PathLike[str]) -> Optional[list[str]]:
    p = Path(path)
    if not p.is_file():
        return None
    data = b""
    try:
        data = p.read_bytes()
    except OSError:
        return None
    for enc in ("utf-8-sig", "mbcs", "gbk", "utf-16"):
        try:
            text = data.decode(enc)
            return text.splitlines()
        except (UnicodeDecodeError, LookupError):
            continue
    return None


def write_text_list(path: str | os.PathLike[str], values: list[str]) -> bool:
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8", newline="") as f:
            for value in values:
                f.write(str(value) + "\n")
        return True
    except OSError:
        return False
