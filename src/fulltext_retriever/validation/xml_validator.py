"""Strukturelle Pruefung fuer JATS- und BioC-Volltext-XML."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lxml import etree


@dataclass(frozen=True)
class XmlCheckResult:
    valid: bool
    reason: str


def is_valid_xml(path: Path) -> bool:
    return validate_xml_file(path).valid


def validate_xml_file(path: Path) -> XmlCheckResult:
    if not path.is_file():
        return XmlCheckResult(False, "XML-Datei existiert nicht.")
    if path.stat().st_size == 0:
        return XmlCheckResult(False, "XML-Datei ist leer.")

    root_name = ""
    has_article = False
    has_body_text = False
    body_depth = 0
    document_depth = 0
    passage_depth = 0
    has_bioc_text = False
    try:
        for event, element in etree.iterparse(
            str(path),
            events=("start", "end"),
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
            huge_tree=False,
        ):
            local_name = element.tag.rsplit("}", 1)[-1].casefold()
            if event == "start":
                if not root_name:
                    root_name = local_name
                if local_name == "article":
                    has_article = True
                if local_name == "body":
                    body_depth += 1
                if local_name == "document":
                    document_depth += 1
                if local_name == "passage" and document_depth:
                    passage_depth += 1
            else:
                if body_depth and (
                    (element.text is not None and element.text.strip())
                    or (element.tail is not None and element.tail.strip())
                ):
                    has_body_text = True
                if local_name == "text" and passage_depth and element.text:
                    has_bioc_text = has_bioc_text or bool(element.text.strip())
                if local_name == "body":
                    body_depth -= 1
                if local_name == "passage" and passage_depth:
                    passage_depth -= 1
                if local_name == "document":
                    document_depth -= 1
                element.clear()
                while element.getprevious() is not None:
                    del element.getparent()[0]
    except (etree.XMLSyntaxError, OSError) as exc:
        return XmlCheckResult(False, f"Ungueltiges XML: {type(exc).__name__}.")

    if root_name == "collection":
        if has_bioc_text:
            return XmlCheckResult(True, "BioC-XML mit Volltext strukturell validiert.")
        return XmlCheckResult(False, "BioC-XML enthaelt keinen Dokument-Volltext.")
    if not has_article:
        return XmlCheckResult(False, "XML enthaelt keinen JATS-Artikel.")
    if not has_body_text:
        return XmlCheckResult(False, "JATS-Artikel enthaelt keinen Volltext.")
    return XmlCheckResult(True, "JATS-XML strukturell validiert.")
