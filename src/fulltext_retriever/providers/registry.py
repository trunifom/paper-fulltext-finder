"""Provider factory for the enabled retrieval stages."""

from __future__ import annotations

from fulltext_retriever.config import Settings
from fulltext_retriever.providers.base import BaseProvider
from fulltext_retriever.providers.stage1_snapshot import LocalSnapshotProvider
from fulltext_retriever.providers.stage2_open_apis import (
    ArxivProvider,
    CoreV3Provider,
    EuropePmcChainProvider,
    OpenAlexProvider,
    OpenResearchEuropeOaiProvider,
    UnpaywallProvider,
    ZenodoProvider,
)
from fulltext_retriever.providers.stage3_preprints import (
    DataCiteVersionProvider,
    DblpProvider,
    OpenAireGraphProvider,
    SemanticScholarProvider,
)
from fulltext_retriever.providers.stage4_publisher_tdm import PublisherTdmProvider
from fulltext_retriever.providers.stage5_signposting import SignpostingProvider
from fulltext_retriever.providers.stage7_archive import WaybackArchiveProvider


def build_default_providers(settings: Settings) -> list[BaseProvider]:
    """Create configured providers in cascade order."""
    providers: list[BaseProvider] = []
    if 1 in settings.enabled_stages and settings.unpaywall_snapshot_path is not None:
        providers.append(LocalSnapshotProvider())
    if 2 in settings.enabled_stages:
        providers.extend((UnpaywallProvider(), OpenAlexProvider()))
        if settings.core_api_key:
            providers.append(CoreV3Provider())
        providers.extend(
            (
                EuropePmcChainProvider(),
                ArxivProvider(),
                ZenodoProvider(),
                OpenResearchEuropeOaiProvider(),
            )
        )
    if 3 in settings.enabled_stages:
        providers.extend(
            (
                DblpProvider(),
                SemanticScholarProvider(),
                OpenAireGraphProvider(),
                DataCiteVersionProvider(),
            )
        )
    if 4 in settings.enabled_stages:
        providers.append(PublisherTdmProvider())
    if 5 in settings.enabled_stages:
        providers.append(SignpostingProvider())
    if 7 in settings.enabled_stages:
        providers.append(WaybackArchiveProvider())
    return providers
