# agent/subscriptions/_pagination.py
# Shared header-building helper for paginated subscription listings.
#
# The header's "page N of M" suffix is for the LLM's routing — the v4
# main-agent prompt's no-tool-names-aloud rule (line 46) covers it; the
# agent must never narrate "page 2 of 5" to the user. The plan
# (ai-plannings/2026-06-04_fetch-subscription-pagination.md) documents
# the full header shape.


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
    - Single-page listings (total fits in one page): legacy "this is all"
      framing — no page-of-pages suffix.
    - Page 1 with more available: "Latest N <kind> (... has T, page 1 of P):"
    - Page N>1: "<source> <kind> S–E of T (page N of P):"
    - Topic-filtered variants mirror the above with a "matching <topic>" clause.
    """
    start = (page - 1) * max_results + 1
    end = start + page_slice_len - 1
    total = total_matching if topic else total_unfiltered
    pages = max(1, (total + max_results - 1) // max_results)
    single_page = pages == 1

    if topic:
        topic_clause = f" matching {topic!r}"
        if single_page:
            return f"All {page_slice_len} {source_key} {kind}{topic_clause}:\n"
        return (
            f"{source_key} {kind}{topic_clause} — {start}–{end} of "
            f"{total} (page {page} of {pages}):\n"
        )

    if single_page:
        return f"Latest {page_slice_len} {source_key} {kind} (this is all):\n"
    if page == 1:
        return (
            f"Latest {page_slice_len} {source_key} {kind} "
            f"(feed has {total}, page 1 of {pages}):\n"
        )
    return (
        f"{source_key} {kind} {start}–{end} of {total} " f"(page {page} of {pages}):\n"
    )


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
    return (
        f"{source_key} {kind} {start}–{end} (page {page}, "
        "can't reach further than this):\n"
    )
