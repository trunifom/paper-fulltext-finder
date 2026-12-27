"""Projektspezifische Fehlertypen."""


class RetrieverError(Exception):
    """Basisklasse fuer alle erwartbaren Pipeline-Fehler."""


class ConfigurationError(RetrieverError):
    """Fehler beim Laden oder Validieren der Anwendungskonfiguration."""


class InputParseError(RetrieverError):
    """Fehler beim Einlesen von CSV-, RIS- oder BibTeX-Eingabedateien."""


class RateLimitError(RetrieverError):
    """Signalisiert ein HTTP-429- oder Quota-Limit inklusive optionaler Wartezeit."""

    def __init__(self, message: str, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class ValidationError(RetrieverError):
    """Datei hat strukturelle Qualitaetspruefung nicht bestanden."""


class ProviderNotConfiguredError(RetrieverError):
    """Ein benoetigter API-Key oder Token ist nicht gesetzt."""


class ProviderAuthenticationError(RetrieverError):
    """Provider credentials are present but not accepted or activated."""


class ProviderUnavailableError(RetrieverError):
    """A provider cannot currently serve requests for a known transient reason."""
