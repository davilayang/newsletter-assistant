"""Tests for TTS speech normalisation rules (markdown stripping + existing rules)."""


from agent.speech import normalize_for_speech


class TestMarkdownStripping:
    """Verify markdown formatting is removed before TTS synthesis."""

    def test_strips_bold(self):
        assert normalize_for_speech("**important**") == "important"

    def test_strips_italic(self):
        assert normalize_for_speech("*emphasis*") == "emphasis"

    def test_strips_bold_italic(self):
        assert normalize_for_speech("***bold italic***") == "bold italic"

    def test_strips_backticks(self):
        assert normalize_for_speech("`inline code`") == "inline code"

    def test_strips_tilde_strikethrough(self):
        assert normalize_for_speech("~~removed~~") == "removed"

    def test_strips_heading(self):
        assert normalize_for_speech("## Title") == "Title"

    def test_strips_h1(self):
        assert normalize_for_speech("# Top Level") == "Top Level"

    def test_strips_bullet_dash(self):
        assert normalize_for_speech("- bullet point") == "bullet point"

    def test_strips_bullet_plus(self):
        assert normalize_for_speech("+ another bullet") == "another bullet"

    def test_preserves_numbered_list(self):
        # Numbered list rule removed — it broke decimal numbers like "19.2%"
        assert normalize_for_speech("1. first item") == "1. first item"

    def test_strips_link(self):
        assert normalize_for_speech("[click here](https://example.com)") == "click here"

    def test_strips_blockquote(self):
        assert normalize_for_speech("> quoted text") == "quoted text"

    def test_preserves_snake_case(self):
        assert normalize_for_speech("my_variable_name") == "my_variable_name"

    def test_strips_underscore_italic(self):
        assert normalize_for_speech("_italic_") == "italic"

    def test_strips_underscore_bold(self):
        assert normalize_for_speech("__bold__") == "bold"

    def test_mixed_markdown(self):
        result = normalize_for_speech("**Title**: read [this article](https://x.com)")
        assert result == "Title: read this article"

    def test_bold_in_sentence(self):
        result = normalize_for_speech("This is **very** important")
        assert result == "This is very important"


class TestExistingRules:
    """Sanity-check that existing acronym/currency rules still work."""

    def test_rag_acronym(self):
        assert normalize_for_speech("RAG") == "rag"

    def test_rags_plural(self):
        assert normalize_for_speech("RAGs") == "rag"

    def test_dollar_billions(self):
        assert normalize_for_speech("$5B") == "5 billion dollars"

    def test_multiplier(self):
        assert normalize_for_speech("10x") == "10 times"
