from fulltext_retriever.ingest.normalizer import normalize_doi


def test_normalize_plain_and_prefix() -> None:
    assert normalize_doi("10.1000/XYZ123.") == "10.1000/xyz123"
    assert normalize_doi("https://doi.org/10.1000/xyz123") == "10.1000/xyz123"
    assert normalize_doi("doi: 10.1000/xyz123;") == "10.1000/xyz123"


def test_normalize_ebsco_openurl() -> None:
    url = "https://openurl.ebsco.com/openurl?rft_id=info%3Adoi%2F10.1000%2Fxyz456"
    assert normalize_doi(url) == "10.1000/xyz456"


def test_normalize_empty_or_invalid() -> None:
    assert normalize_doi(None) is None
    assert normalize_doi("kein-doi-hier") is None


def test_normalize_legacy_doi_with_embedded_angle_brackets() -> None:
    doi = "10.1002/(SICI)1234-5678(2000)26:2<169::AID-AB3>3.0.CO;2-A"
    expected = doi.lower()

    assert normalize_doi(doi) == expected
    assert normalize_doi(f"https://doi.org/{doi}") == expected
    assert normalize_doi(f"<https://doi.org/{doi}>") == expected
