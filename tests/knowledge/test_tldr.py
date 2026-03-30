# tests/knowledge/test_tldr.py

from knowledge.parsers.tldr import extract_view_online_url, parse_tldr_markdown

# ---------------------------------------------------------------------------
# Minimal HTML fragment with View Online link
# ---------------------------------------------------------------------------

_SAMPLE_EMAIL_HTML = """
<html><body>
<table>
  <tr><td>
    <a href="https://a.tldrnewsletter.com/web-version?ep=1&p=abc123">View Online</a>
  </td></tr>
</table>
</body></html>
"""

_SAMPLE_EMAIL_HTML_NO_LINK = """
<html><body>
<table><tr><td>No view link here</td></tr></table>
</body></html>
"""

# ---------------------------------------------------------------------------
# Realistic Jina Reader markdown output (trimmed from real TLDR Data sample)
# ---------------------------------------------------------------------------

_SAMPLE_JINA_MARKDOWN = """\
TLDR Data

Some intro text about the newsletter.

[Sign Up](https://tldr.tech/data?utm_source=tldrdata) |\
[Advertise](https://advertise.tldr.tech/?utm_source=tldrdata) |\
[View Online](https://a.tldrnewsletter.com/web-version?ep=1)

# **Deep Dives**

[**How Notion Scaled AI Q&A to Millions of Workspaces (11 minute read)**]\
(https://www.datatinkerer.io/p/how-notion-scaled-ai-q-and-a-to-millions)
Notion's AI Q&A platform scaled to millions of users by evolving its vector search.

[**Analyzing round-trip query latency (6 minute read)**]\
(https://www.datadoghq.com/blog/analyzing-roundtrip-query-latency/)
Instead of just looking at database execution time, Datadog focused on round-trip.

# **Opinions & Advice**

[**AI Is Here, But The Hard Parts Haven't Changed (8 minute read)**]\
(https://joereis.substack.com/p/ai-is-here-but-the-hard-parts-havent)
AI adoption is now nearly universal, with Claude dominating.

# **Launches & Tools**

[**Your pipeline works great for 3 data sources. Will it work with 30? (Sponsor)**]\
(https://go.fivetran.com/signups/smb)
Manage >700 data sources without rebuilding pipelines.

[**Datahike (GitHub Repo)**](https://github.com/replikativ/datahike)
Datahike is a Datalog-based, immutable, Git-like database.

# **Quick Links**

[**Mermaid (Tool)**](https://mermaid.ai/web/)
Mermaid turns plain text into diagrams.

Want to advertise in TLDR? If your company is interested in reaching an audience...

[**advertise with us**](https://advertise.tldr.tech/?utm_source=tldrdata)

Manage your subscriptions at tldr.tech.
"""


# ---------------------------------------------------------------------------
# Tests: extract_view_online_url
# ---------------------------------------------------------------------------


def test_extract_view_online_url_found():
    url = extract_view_online_url(_SAMPLE_EMAIL_HTML)
    assert url is not None
    assert "web-version" in url


def test_extract_view_online_url_not_found():
    assert extract_view_online_url(_SAMPLE_EMAIL_HTML_NO_LINK) is None


def test_extract_view_online_url_empty():
    assert extract_view_online_url("") is None
    assert extract_view_online_url("   ") is None


# ---------------------------------------------------------------------------
# Tests: parse_tldr_markdown
# ---------------------------------------------------------------------------


def test_parse_tldr_markdown_basic():
    listings = parse_tldr_markdown(_SAMPLE_JINA_MARKDOWN)
    # Should find: Notion, Datadog, AI Hard Parts, Datahike, Mermaid (5 articles)
    # Sponsor (Fivetran) should be excluded
    assert len(listings) >= 4
    titles = [item.title for item in listings]
    assert any("Notion" in t for t in titles)
    assert any("Datadog" in t or "latency" in t for t in titles)


def test_parse_tldr_markdown_filters_sponsors():
    listings = parse_tldr_markdown(_SAMPLE_JINA_MARKDOWN)
    titles = [item.title for item in listings]
    # Sponsor entry should be filtered out
    assert not any("pipeline works great" in t.lower() for t in titles)


def test_parse_tldr_markdown_filters_nav_links():
    listings = parse_tldr_markdown(_SAMPLE_JINA_MARKDOWN)
    urls = [item.url for item in listings]
    # Nav/footer links should be excluded
    assert not any("tldr.tech" in u for u in urls)
    assert not any("advertise.tldr.tech" in u for u in urls)
    assert not any("tldrnewsletter.com" in u for u in urls)


def test_parse_tldr_markdown_has_snippets():
    listings = parse_tldr_markdown(_SAMPLE_JINA_MARKDOWN)
    # At least some listings should have snippets
    snippets = [item.snippet for item in listings if item.snippet]
    assert len(snippets) >= 1


def test_parse_tldr_markdown_returns_all_articles():
    listings = parse_tldr_markdown(_SAMPLE_JINA_MARKDOWN)
    # Should return all non-sponsor, non-nav articles without capping
    assert len(listings) >= 4


def test_parse_tldr_markdown_empty():
    assert parse_tldr_markdown("") == []
    assert parse_tldr_markdown("   ") == []


# ---------------------------------------------------------------------------
# Test with real inline Jina format (no newlines between articles)
# ---------------------------------------------------------------------------

_SAMPLE_JINA_INLINE = (
    "# TLDR Data "
    "[Sign Up](https://tldr.tech/data) |"
    "[View Online](https://a.tldrnewsletter.com/web-version?ep=1) "
    "T L D R # **TLDR Data 2026-03-30** "
    "\U0001f4f1 # **Deep Dives** "
    "[**How Notion Scaled AI Q&A (11 minute read)**]"
    "(https://www.datatinkerer.io/p/notion-scaled) "
    "Notion scaled its vector search architecture. "
    "[**Analyzing query latency (6 minute read)**]"
    "(https://www.datadoghq.com/blog/query-latency/) "
    "Datadog focused on round-trip query latency. "
    "\U0001f680 # **Opinions & Advice** "
    "[**AI Hard Parts (8 minute read)**]"
    "(https://joereis.substack.com/p/ai-hard-parts) "
    "AI adoption is universal. "
    "\U0001f4bb # **Launches & Tools** "
    "[**Fivetran Pipeline (Sponsor)**]"
    "(https://go.fivetran.com/signups/smb) "
    "Manage data sources. "
    "[**Datahike (GitHub Repo)**]"
    "(https://github.com/replikativ/datahike) "
    "Immutable Git-like database. "
    "Want to advertise in TLDR? "
    "[**advertise with us**](https://advertise.tldr.tech/) "
)


def test_parse_inline_format_finds_articles():
    listings = parse_tldr_markdown(_SAMPLE_JINA_INLINE)
    assert len(listings) >= 3
    titles = [item.title for item in listings]
    assert any("Notion" in t for t in titles)
    assert any("latency" in t.lower() for t in titles)


def test_parse_inline_format_filters_sponsors():
    listings = parse_tldr_markdown(_SAMPLE_JINA_INLINE)
    titles = [item.title for item in listings]
    assert not any("Fivetran" in t for t in titles)


def test_parse_inline_format_filters_nav():
    listings = parse_tldr_markdown(_SAMPLE_JINA_INLINE)
    urls = [item.url for item in listings]
    assert not any("tldr.tech" in u for u in urls)
    assert not any("advertise.tldr.tech" in u for u in urls)
