"""The Notion "Agent context" fixtures carry real response shapes, never the
user's real content.

`tests/agent/fixtures/notion_user_context/` holds one `data_sources.query`
response and one `pages.retrieve_markdown` response captured from the real
database, then scrubbed: every title, alias and body is replaced by the
invented text below, every Notion id by a zero-prefixed fake, and the
`created_by` / `last_edited_by` user objects are removed. The markdown
response comes from a page holding an uploaded image, so the fixture keeps
the shape of Notion's signed file link (with fake values) for the sync's
text-first placeholder to be tested against.
"""

import json
import re

from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "notion_user_context"

INVENTED_TEXT = {
    "Sample project",
    "sample, sp",
    "Second sample project",
    "",
}
INVENTED_BODY_LINES = {
    "Sample body line one.",
    "Sample body line two.",
}
FILE_LINK = re.compile(
    r"https://prod-files-secure\.s3\.[a-z0-9-]+\.amazonaws\.com/[^)\s]+"
)
HEX_ID = re.compile(
    r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.I
)
IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]*)\)")
FAKE_LINK_VALUES = {
    "X-Amz-Credential": "FAKECREDENTIAL%2F20261011%2Fus-west-2%2Fs3%2Faws4_request",
    "X-Amz-Security-Token": "FAKETOKEN",
    "X-Amz-Signature": "0" * 64,
}


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _walk(node, key=None):
    """Yield (key, value) for every value at every depth, list items
    included (a list item is yielded under the list's key)."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield k, v
            yield from _walk(v, k)
    elif isinstance(node, list):
        for item in node:
            yield key, item
            yield from _walk(item, key)


def _all_strings(node) -> list[str]:
    return [v for _, v in _walk(node) if isinstance(v, str)]


def test_the_directory_holds_only_the_two_scrubbed_files() -> None:
    assert sorted(f.name for f in FIXTURES.iterdir()) == [
        "markdown.json",
        "query.json",
    ]


def test_fixtures_hold_no_notion_user_objects() -> None:
    for name in ("query", "markdown"):
        keys = {k for k, _ in _walk(_load(name))}
        assert not keys & {"created_by", "last_edited_by"}, name


def test_every_notion_id_is_a_fake() -> None:
    for name in ("query", "markdown"):
        for text in _all_strings(_load(name)):
            for found in HEX_ID.findall(text):
                assert found.replace("-", "").startswith("00000000"), (name, found)


def test_every_title_and_alias_is_invented() -> None:
    query = _load("query")
    assert len(query["results"]) >= 2
    for row in query["results"]:
        props = row["properties"]
        assert set(props) == {"Name", "Aliases", "Is Active"}
        for field in ("Name", "Aliases"):
            for rich in props[field][props[field]["type"]]:
                assert rich["plain_text"] in INVENTED_TEXT
                assert rich["text"]["content"] in INVENTED_TEXT
                assert rich["href"] is None


def test_markdown_body_is_invented_and_keeps_a_signed_file_link() -> None:
    markdown = _load("markdown")["markdown"]

    links = FILE_LINK.findall(markdown)
    assert links, "the capture must come from the page holding an uploaded image"
    for link in links:
        assert "X-Amz-Signature=" in link and "X-Amz-Expires=" in link

    for link in links:
        path, _, query = link.partition("?")
        assert path.rsplit("/", 1)[-1] == "image.png"
        params = dict(kv.split("=", 1) for kv in query.split("&"))
        for name, fake in FAKE_LINK_VALUES.items():
            assert params[name] == fake, name

    for caption, _ in IMAGE.findall(markdown):
        assert caption in INVENTED_TEXT, "image caption must be invented"

    text = IMAGE.sub("", markdown)
    lines = {line.strip() for line in text.splitlines() if line.strip()}
    assert lines <= INVENTED_BODY_LINES, lines - INVENTED_BODY_LINES
