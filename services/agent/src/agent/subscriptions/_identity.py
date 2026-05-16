from knowledge import store
from knowledge.fetcher.orchestrator import normalize_url


def make_subscription_content_id(source_key: str, url: str) -> str:
    return store.make_content_id(source_key, normalize_url(url))
