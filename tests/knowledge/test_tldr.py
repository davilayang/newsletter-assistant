# tests/knowledge/test_tldr.py

from knowledge.parsers.tldr import parse_tldr_newsletter

# ---------------------------------------------------------------------------
# Sample TLDR email HTML (minimal but realistic structure)
# ---------------------------------------------------------------------------

_SAMPLE_HTML = """
<html><body>
<table><tbody><tr><td class="container">
<div class="text-block">
<span>
  <a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fwww.datatinkerer.io%2Fp%2Fnotion-scaled%3Futm_source%3Dtldrdata/1/abc123/xyz=450">
    <span><strong>How Notion Scaled AI Q&amp;A to Millions (11 minute read)</strong></span>
  </a>
  <br><br>
  <span style="font-family: Helvetica;">
    Notion scaled its vector search architecture through dual ingestion.
  </span>
</span>
</div>
</td></tr></tbody></table>

<table><tbody><tr><td class="container">
<div class="text-block">
<span>
  <a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fwww.datadoghq.com%2Fblog%2Fquery-latency%2F%3Futm_source%3Dtldrdata/1/abc123/xyz=450">
    <span><strong>Analyzing round-trip query latency (6 minute read)</strong></span>
  </a>
  <br><br>
  <span style="font-family: Helvetica;">
    Datadog focused on round-trip query latency with custom observability.
  </span>
</span>
</div>
</td></tr></tbody></table>

<table><tbody><tr><td class="container">
<div class="text-block">
<span>
  <a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fgo.fivetran.com%2Fsignups%2Fsmb%3Futm_source%3Dtldrdata/1/abc123/xyz=450">
    <span><strong>Your pipeline works great for 3 data sources (Sponsor)</strong></span>
  </a>
  <br><br>
  <span style="font-family: Helvetica;">
    Manage data sources without rebuilding pipelines.
    <a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fgo.fivetran.com%2Fsignups%2Fsmb/1/abc123/xyz=450">
      <span><strong>Try Fivetran free</strong></span>
    </a>
  </span>
</span>
</div>
</td></tr></tbody></table>

<table><tbody><tr><td class="container">
<div class="text-block">
<span>
  <a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fgithub.com%2Freplikativ%2Fdatahike%3Futm_source%3Dtldrdata/1/abc123/xyz=450">
    <span><strong>Datahike (GitHub Repo)</strong></span>
  </a>
  <br><br>
  <span style="font-family: Helvetica;">
    Datahike is a Datalog-based, immutable, Git-like database.
  </span>
</span>
</div>
</td></tr></tbody></table>

<table><tbody><tr><td>
<p style="font-size: 22px;">Want to advertise in TLDR? &#x1F4F0;</p>
<div class="text-block">
  <a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fadvertise.tldr.tech/1/abc123/xyz=450">
    <strong>advertise with us</strong>
  </a>
</div>
</td></tr></tbody></table>

<table><tbody><tr><td class="container">
<div class="text-block">
  <a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Ftldr.tech%2Fdata%2Fmanage/1/abc123/xyz=450">Manage your subscriptions</a>
</div>
</td></tr></tbody></table>
</body></html>
"""


# ---------------------------------------------------------------------------
# Tests: parse_tldr_newsletter (email HTML parser)
# ---------------------------------------------------------------------------


def test_parse_finds_articles():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    assert len(listings) >= 2
    titles = [item.title for item in listings]
    assert any("Notion" in t for t in titles)
    assert any("latency" in t.lower() for t in titles)


def test_parse_strips_read_time():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    for item in listings:
        assert "minute read" not in item.title


def test_parse_strips_type_tags():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    for item in listings:
        assert "(GitHub Repo)" not in item.title


def test_parse_filters_sponsors():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    titles = [item.title for item in listings]
    assert not any("pipeline works great" in t.lower() for t in titles)


def test_parse_filters_sponsor_sublinks():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    urls = [item.url for item in listings]
    assert not any("fivetran.com" in u for u in urls)


def test_parse_filters_nav_links():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    urls = [item.url for item in listings]
    assert not any("tldr.tech" in u for u in urls)
    assert not any("advertise.tldr.tech" in u for u in urls)


def test_parse_strips_query_params():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    for item in listings:
        assert "utm_source" not in item.url
        assert "?" not in item.url


def test_parse_extracts_real_url():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    urls = [item.url for item in listings]
    assert any("datatinkerer.io" in u for u in urls)
    assert not any("tracking.tldrnewsletter.com" in u for u in urls)


def test_parse_has_snippets():
    listings = parse_tldr_newsletter(_SAMPLE_HTML)
    snippets = [item.snippet for item in listings if item.snippet]
    assert len(snippets) >= 1


def test_parse_empty():
    assert parse_tldr_newsletter("") == []
    assert parse_tldr_newsletter("   ") == []
