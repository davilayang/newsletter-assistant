# tests/knowledge/test_youtube_playlist.py
# Unit tests for parse_youtube_playlist_feed.
# No network access — uses inline Atom XML fixtures.

import textwrap

from knowledge.parsers.youtube_playlist import parse_youtube_playlist_feed

# YouTube playlist Atom feed (trimmed shape — real feeds carry more namespaces
# but feedparser tolerates the subset).
_ATOM_XML = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
          xmlns:media="http://search.yahoo.com/mrss/"
          xmlns="http://www.w3.org/2005/Atom">
      <title>Data Science Playlist</title>

      <entry>
        <id>yt:video:abc123</id>
        <yt:videoId>abc123</yt:videoId>
        <title>Episode A — Newest</title>
        <author><name>Jon Krohn</name></author>
        <published>2024-01-03T10:00:00+00:00</published>
        <link rel="alternate" href="https://www.youtube.com/watch?v=abc123"/>
        <media:group><media:description>First episode about agents.</media:description></media:group>
        <summary>First episode about agents.</summary>
      </entry>

      <entry>
        <id>yt:video:def456</id>
        <yt:videoId>def456</yt:videoId>
        <title>Episode B — Middle</title>
        <author><name>Jon Krohn</name></author>
        <published>2024-01-02T10:00:00+00:00</published>
        <link rel="alternate" href="https://www.youtube.com/watch?v=def456"/>
        <summary>Second episode about RAG.</summary>
      </entry>

      <entry>
        <id>yt:video:ghi789</id>
        <yt:videoId>ghi789</yt:videoId>
        <title>Episode C — Oldest</title>
        <author><name>Jon Krohn</name></author>
        <published>2024-01-01T10:00:00+00:00</published>
        <link rel="alternate" href="https://www.youtube.com/watch?v=ghi789"/>
        <summary>Third episode about evals.</summary>
      </entry>
    </feed>
    """
)


def test_parse_returns_canonical_watch_urls() -> None:
    items = parse_youtube_playlist_feed(_ATOM_XML)
    urls = [item.url for item in items]
    assert "https://www.youtube.com/watch?v=abc123" in urls
    assert "https://www.youtube.com/watch?v=def456" in urls
    assert "https://www.youtube.com/watch?v=ghi789" in urls


def test_parse_orders_newest_first() -> None:
    items = parse_youtube_playlist_feed(_ATOM_XML)
    titles = [item.title for item in items]
    # Newest published date (2024-01-03) appears first
    assert titles.index("Episode A — Newest") < titles.index("Episode B — Middle")
    assert titles.index("Episode B — Middle") < titles.index("Episode C — Oldest")


def test_parse_falls_back_to_feed_title_for_author() -> None:
    """When the entry has no <author>, fall back to the feed's <title>."""
    xml = textwrap.dedent(
        """\
        <?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
              xmlns="http://www.w3.org/2005/Atom">
          <title>Some Channel</title>
          <entry>
            <yt:videoId>nope</yt:videoId>
            <title>Anonymous video</title>
            <link rel="alternate" href="https://www.youtube.com/watch?v=nope"/>
            <summary>desc</summary>
          </entry>
        </feed>
        """
    )
    items = parse_youtube_playlist_feed(xml)
    assert items[0].author == "Some Channel"


def test_parse_caps_at_15_entries() -> None:
    """YouTube's videos.xml feeds are capped at 15; the parser respects that."""
    items_block = "\n".join(
        f"""<entry>
        <yt:videoId>vid{i:02d}</yt:videoId>
        <title>Video {i:02d}</title>
        <published>2024-{(i % 12) + 1:02d}-01T10:00:00+00:00</published>
        <link rel="alternate" href="https://www.youtube.com/watch?v=vid{i:02d}"/>
        <summary>Desc {i}</summary>
      </entry>"""
        for i in range(20)
    )
    xml = textwrap.dedent(
        f"""\
        <?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
              xmlns="http://www.w3.org/2005/Atom">
          <title>Big Channel</title>
          {items_block}
        </feed>
        """
    )
    items = parse_youtube_playlist_feed(xml)
    assert len(items) == 15


def test_parse_skips_entries_without_video_id() -> None:
    """Non-video entries (e.g. nested feed metadata) are filtered out."""
    xml = textwrap.dedent(
        """\
        <?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
              xmlns="http://www.w3.org/2005/Atom">
          <title>Channel</title>
          <entry>
            <title>Bare entry, no video id</title>
          </entry>
          <entry>
            <yt:videoId>real_vid</yt:videoId>
            <title>Real video</title>
            <link rel="alternate" href="https://www.youtube.com/watch?v=real_vid"/>
            <summary>desc</summary>
          </entry>
        </feed>
        """
    )
    items = parse_youtube_playlist_feed(xml)
    assert len(items) == 1
    assert items[0].title == "Real video"
