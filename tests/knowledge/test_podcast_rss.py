# tests/knowledge/test_podcast_rss.py
# Unit tests for the podcast RSS parser.
# No network access — all input is inline XML fixtures.

from knowledge.parsers.podcast_rss import parse_podcast_feed

# ---------------------------------------------------------------------------
# Fixture XML
# ---------------------------------------------------------------------------

# Two episodes:
#   1. Newest (2026-05-03) — has audio enclosure AND a YouTube link in content.
#   2. Older  (2026-05-01) — has audio enclosure but NO YouTube link.
# One entry has no audio enclosure and must be skipped.

_FEED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>My Podcast</title>
    <link>https://example.com</link>
    <description>A great podcast</description>

    <!-- Newest episode with YouTube link in content -->
    <item>
      <title>Episode 42: The Future</title>
      <author>Alice Host</author>
      <pubDate>Sat, 03 May 2026 10:00:00 +0000</pubDate>
      <enclosure url="https://cdn.example.com/ep42.mp3" type="audio/mpeg" length="123456"/>
      <content:encoded><![CDATA[
        Great episode. Watch the full video here:
        https://www.youtube.com/watch?v=dQw4w9WgXcQ
      ]]></content:encoded>
      <description>A short description of episode 42.</description>
    </item>

    <!-- Older episode — no YouTube link -->
    <item>
      <title>Episode 41: The Past</title>
      <author>Bob Co-host</author>
      <pubDate>Thu, 01 May 2026 10:00:00 +0000</pubDate>
      <enclosure url="https://cdn.example.com/ep41.m4a" type="audio/x-m4a" length="99999"/>
      <description>A short description of episode 41. No video available.</description>
    </item>

    <!-- Blog post — no audio enclosure, must be skipped -->
    <item>
      <title>Blog: Our Newsletter</title>
      <pubDate>Fri, 02 May 2026 10:00:00 +0000</pubDate>
      <link>https://example.com/blog/newsletter</link>
      <description>Just a blog post.</description>
    </item>
  </channel>
</rss>
"""

# Feed with entries that have no pubDate — should still parse.
_FEED_NO_DATES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Undated Podcast</title>
    <item>
      <title>Episode A</title>
      <enclosure url="https://cdn.example.com/a.mp3" type="audio/mpeg" length="1"/>
      <description>Episode A description.</description>
    </item>
    <item>
      <title>Episode B</title>
      <enclosure url="https://cdn.example.com/b.mp3" type="audio/mpeg" length="1"/>
      <description>Episode B description.</description>
    </item>
  </channel>
</rss>
"""

# Feed with 25 entries — parser must cap at 20.
_FEED_MANY_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Busy Podcast</title>
    {items}
  </channel>
</rss>
""".format(
    items="\n".join(
        f"""<item>
      <title>Episode {i}</title>
      <enclosure url="https://cdn.example.com/ep{i}.mp3" type="audio/mpeg" length="1"/>
      <pubDate>Mon, {i:02d} Apr 2026 10:00:00 +0000</pubDate>
      <description>Desc {i}</description>
    </item>"""
        for i in range(1, 26)
    )
)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_parse_returns_listing_objects() -> None:
    listings = parse_podcast_feed(_FEED_XML)
    from knowledge.parsers.data_models import SubscriptionItemRef

    assert all(isinstance(item, SubscriptionItemRef) for item in listings)


def test_parse_skips_entries_without_audio_enclosure() -> None:
    """Blog post entry has no audio enclosure and must not appear."""
    listings = parse_podcast_feed(_FEED_XML)
    urls = [listing.url for listing in listings]
    assert not any("blog" in u for u in urls)
    assert len(listings) == 2


def test_parse_ordering_newest_first() -> None:
    """Newer episode (ep42, May 3) must come before older (ep41, May 1)."""
    listings = parse_podcast_feed(_FEED_XML)
    assert listings[0].url == "https://cdn.example.com/ep42.mp3"
    assert listings[1].url == "https://cdn.example.com/ep41.m4a"


def test_parse_audio_url_from_enclosure() -> None:
    listings = parse_podcast_feed(_FEED_XML)
    assert listings[0].url == "https://cdn.example.com/ep42.mp3"
    assert listings[1].url == "https://cdn.example.com/ep41.m4a"


def test_parse_youtube_url_extracted_from_content() -> None:
    listings = parse_podcast_feed(_FEED_XML)
    assert listings[0].youtube_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_parse_youtube_url_is_none_when_absent() -> None:
    listings = parse_podcast_feed(_FEED_XML)
    assert listings[1].youtube_url is None


def test_parse_title_extracted() -> None:
    listings = parse_podcast_feed(_FEED_XML)
    assert listings[0].title == "Episode 42: The Future"
    assert listings[1].title == "Episode 41: The Past"


def test_parse_author_from_entry() -> None:
    listings = parse_podcast_feed(_FEED_XML)
    assert listings[0].author == "Alice Host"
    assert listings[1].author == "Bob Co-host"


def test_parse_author_falls_back_to_feed_title() -> None:
    """When entry has no author, fall back to the feed's <title>."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Fallback Podcast</title>
    <item>
      <title>Ep 1</title>
      <enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg" length="1"/>
      <pubDate>Mon, 01 May 2026 10:00:00 +0000</pubDate>
      <description>No author here.</description>
    </item>
  </channel>
</rss>"""
    listings = parse_podcast_feed(xml)
    assert listings[0].author == "Fallback Podcast"


def test_parse_snippet_truncated_to_280_chars() -> None:
    long_desc = "x" * 400
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Podcast</title>
    <item>
      <title>Ep</title>
      <enclosure url="https://cdn.example.com/ep.mp3" type="audio/mpeg" length="1"/>
      <pubDate>Mon, 01 May 2026 10:00:00 +0000</pubDate>
      <description>{long_desc}</description>
    </item>
  </channel>
</rss>"""
    listings = parse_podcast_feed(xml)
    assert len(listings[0].snippet) <= 280


def test_parse_snippet_strips_html() -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Podcast</title>
    <item>
      <title>Ep</title>
      <enclosure url="https://cdn.example.com/ep.mp3" type="audio/mpeg" length="1"/>
      <pubDate>Mon, 01 May 2026 10:00:00 +0000</pubDate>
      <description><![CDATA[<p>Hello <strong>world</strong>!</p>]]></description>
    </item>
  </channel>
</rss>"""
    listings = parse_podcast_feed(xml)
    assert "<" not in listings[0].snippet
    assert "Hello" in listings[0].snippet
    assert "world" in listings[0].snippet


def test_parse_caps_at_20_entries() -> None:
    listings = parse_podcast_feed(_FEED_MANY_XML)
    assert len(listings) == 20


def test_parse_entries_without_pubdate_still_returned() -> None:
    listings = parse_podcast_feed(_FEED_NO_DATES_XML)
    assert len(listings) == 2


def test_parse_empty_feed_returns_empty_list() -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Empty</title></channel></rss>"""
    assert parse_podcast_feed(xml) == []


def test_parse_youtube_url_from_summary() -> None:
    """YouTube link in <description>/<summary> should also be found."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Podcast</title>
    <item>
      <title>Ep</title>
      <enclosure url="https://cdn.example.com/ep.mp3" type="audio/mpeg" length="1"/>
      <pubDate>Mon, 01 May 2026 10:00:00 +0000</pubDate>
      <description>Watch at https://youtu.be/abcdefghijk and subscribe!</description>
    </item>
  </channel>
</rss>"""
    listings = parse_podcast_feed(xml)
    assert listings[0].youtube_url is not None
    assert "youtu.be/abcdefghijk" in listings[0].youtube_url
