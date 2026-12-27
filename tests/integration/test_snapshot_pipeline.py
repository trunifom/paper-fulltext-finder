import json
from pathlib import Path

import httpx
import pikepdf
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.models import ReferenceRecord, RetrievalStatus
from fulltext_retriever.pipeline import process_records


async def test_pipeline_uses_snapshot_before_network_providers(tmp_path: Path) -> None:
    source_pdf = tmp_path / "source.pdf"
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page()
    pdf.save(source_pdf)
    pdf_bytes = source_pdf.read_bytes()

    snapshot_path = tmp_path / "unpaywall.jsonl"
    snapshot_path.write_text(
        json.dumps(
            {
                "doi": "10.1234/snapshot",
                "is_oa": True,
                "best_oa_location": {
                    "url_for_pdf": "https://repository.example/paper.pdf",
                },
            }
        ),
        encoding="utf-8",
    )
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        quarantine_dir=tmp_path / "quarantine",
        unpaywall_snapshot_path=snapshot_path,
        enabled_stages=[1],
        min_pdf_bytes=100,
        copy_valid_to_zotero_staging=False,
    )

    with respx.mock as router:
        download = router.get("https://repository.example/paper.pdf").mock(
            return_value=httpx.Response(
                200,
                content=pdf_bytes,
                headers={"Content-Type": "application/pdf"},
            )
        )
        results = await process_records(
            [ReferenceRecord(source_file="input.csv", doi="10.1234/snapshot")],
            settings,
        )

    assert download.call_count == 1
    assert results[0].status == RetrievalStatus.FOUND_PDF
    assert results[0].winning_provider == "local_snapshot"
    assert results[0].saved_path is not None and results[0].saved_path.is_file()
