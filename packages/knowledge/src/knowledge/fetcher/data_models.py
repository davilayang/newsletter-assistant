from dataclasses import dataclass


@dataclass
class FetchResult:
    """Unified return type for all fetcher modules.

    All fetchers return a ``FetchResult``. An empty ``content`` signals failure.
    ``title`` and ``author`` are optional metadata that the orchestrator
    uses to fill in missing fields before persisting to the store.
    """

    content: str = ""
    title: str = ""
    author: str = ""
