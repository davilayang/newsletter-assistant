# agent/subscriptions/_pagination.py
# Shared header-building helper for paginated subscription listings.
#
# Headers carry a binary "more available" / "this is all" signal and an
# item range — never a page index. The LLM tracks its own page number
# across turns from its own prior tool-call args; the header doesn't
# need to expose a routing identifier the model could accidentally
# narrate (the v3->v4 prompt incident is direct evidence that
# don't-narrate prose coaching can fail under live latency).


def build_listing_header(
    *,
    source_key: str,
    kind: str,
    page: int,
    max_results: int,
    page_slice_len: int,
    total_matching: int,
    total_unfiltered: int,
    topic: str | None,
) -> str:
    """Build the header line for a paginated listing.

    Shape:
    - Total fits in one page: ``Latest N <source> <kind> (this is all):``
    - Last page of multi-page set: ``<source> <kind> S–E of T (this is all):``
    - Non-last page, multi-page set: ``<source> <kind> S–E of T (more available):``
    - Page 1 of multi-page set: ``Latest N <source> <kind> (feed has T, more
      available):``
    - Topic-filtered variants mirror the above with a "matching <topic>" clause.
    """
    start = (page - 1) * max_results + 1
    end = start + page_slice_len - 1
    total = total_matching if topic else total_unfiltered
    last_page = end >= total

    if topic:
        topic_clause = f" matching {topic!r}"
        if last_page and page == 1:
            return f"All {page_slice_len} {source_key} {kind}{topic_clause}:\n"
        boundary = "this is all" if last_page else "more available"
        return (
            f"{source_key} {kind}{topic_clause} — {start}–{end} of "
            f"{total} ({boundary}):\n"
        )

    if last_page and page == 1:
        return f"Latest {page_slice_len} {source_key} {kind} (this is all):\n"
    if page == 1:
        return (
            f"Latest {page_slice_len} {source_key} {kind} "
            f"(feed has {total}, more available):\n"
        )
    boundary = "this is all" if last_page else "more available"
    return f"{source_key} {kind} {start}–{end} of {total} ({boundary}):\n"


def build_capped_header(
    *,
    source_key: str,
    kind: str,
    page: int,
    max_results: int,
    page_slice_len: int,
) -> str:
    """Header for kp_queue when Notion's 100-row cap was hit — the true total
    is unknown, so the header admits the cap rather than inventing a count."""
    start = (page - 1) * max_results + 1
    end = start + page_slice_len - 1
    return f"{source_key} {kind} {start}–{end} " "(can't reach further than this):\n"
