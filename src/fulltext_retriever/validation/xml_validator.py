"""Grundlegende Wohlgeformtheitspruefung fuer JATS-/Volltext-XML."""

from __future__ import annotations

from pathlib import Path

from lxml import etree


def is_valid_xml(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    try:
        etree.parse(str(path))
        return True
    except etree.XMLSyntaxError:
        return False
