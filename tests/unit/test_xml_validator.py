from pathlib import Path

from fulltext_retriever.validation.xml_validator import is_valid_xml, validate_xml_file


def test_accepts_namespaced_jats_article(tmp_path: Path) -> None:
    article = tmp_path / "article.xml"
    article.write_text(
        '<article xmlns="http://jats.nlm.nih.gov"><body><p>Full text</p></body></article>',
        encoding="utf-8",
    )

    result = validate_xml_file(article)

    assert result.valid
    assert is_valid_xml(article)


def test_accepts_bioc_collection_with_text_passage(tmp_path: Path) -> None:
    article = tmp_path / "bioc.xml"
    article.write_text(
        "<collection><document><passage><text>Full text</text></passage></document></collection>",
        encoding="utf-8",
    )

    result = validate_xml_file(article)

    assert result.valid
    assert "BioC-XML" in result.reason


def test_rejects_empty_malformed_and_non_article_xml(tmp_path: Path) -> None:
    empty = tmp_path / "empty.xml"
    empty.write_bytes(b"")
    malformed = tmp_path / "malformed.xml"
    malformed.write_text("<article><body>", encoding="utf-8")
    metadata = tmp_path / "metadata.xml"
    metadata.write_text("<record><title>Metadata only</title></record>", encoding="utf-8")
    no_body_text = tmp_path / "no-body-text.xml"
    no_body_text.write_text(
        "<article><front><article-title>Title only</article-title></front></article>",
        encoding="utf-8",
    )
    bioc_metadata = tmp_path / "bioc-metadata.xml"
    bioc_metadata.write_text(
        "<collection><document><passage><text>  </text></passage></document></collection>",
        encoding="utf-8",
    )

    assert not validate_xml_file(empty).valid
    assert not validate_xml_file(malformed).valid
    assert not validate_xml_file(metadata).valid
    assert not validate_xml_file(no_body_text).valid
    assert not validate_xml_file(bioc_metadata).valid
