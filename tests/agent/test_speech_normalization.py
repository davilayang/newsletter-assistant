"""Tests for TTS speech normalisation rules (markdown stripping + existing rules)."""

from collections.abc import AsyncIterable

from agent.speech import buffered_normalize_stream, normalize_for_speech


async def _collect(stream: AsyncIterable[str]) -> str:
    return "".join([chunk async for chunk in stream])


async def _from_chunks(chunks: list[str]) -> AsyncIterable[str]:
    for c in chunks:
        yield c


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
        assert normalize_for_speech("RAGs") == "rags"

    def test_dollar_billions(self):
        assert normalize_for_speech("$5B") == "5 billion dollars"

    def test_multiplier(self):
        assert normalize_for_speech("10x") == "10 times"


class TestAcronymPeriodStyle:
    """Letter-spelled acronyms use periods (TTS pronounces letters cleanly)."""

    def test_openai(self):
        assert normalize_for_speech("OpenAI") == "Open A.I."

    def test_chatgpt(self):
        assert normalize_for_speech("ChatGPT") == "Chat G.P.T."

    def test_llm_singular(self):
        assert normalize_for_speech("LLM") == "L.L.M."

    def test_llm_plural(self):
        assert normalize_for_speech("LLMs") == "L.L.M.s"

    def test_nlp(self):
        assert normalize_for_speech("NLP") == "N.L.P."

    def test_bi(self):
        assert normalize_for_speech("BI") == "B.I."

    def test_mlops(self):
        assert normalize_for_speech("MLOps") == "M.L. ops"

    def test_sql_stays_sequel(self):
        assert normalize_for_speech("SQL") == "sequel"


class TestBufferedNormalizeStream:
    """Trailing-holdback buffer rescues rules that span chunk boundaries."""

    async def test_openai_split_across_chunks(self):
        result = await _collect(
            buffered_normalize_stream(_from_chunks(["Open", "AI", " is fast."]))
        )
        assert "Open A.I." in result
        assert "OpenAI" not in result

    async def test_decimal_percent_split_across_chunks(self):
        result = await _collect(
            buffered_normalize_stream(
                _from_chunks(["Recall hit 98", ".3", "% on the bench."])
            )
        )
        assert "98 point 3 percent" in result

    async def test_abbreviation_does_not_split_mid_sentence(self):
        # Mr. / Inc. / e.g. would have falsely flushed under sentence-boundary
        # detection; trailing-holdback ignores punctuation entirely.
        result = await _collect(
            buffered_normalize_stream(_from_chunks(["Mr. Smith from Acme Inc. spoke."]))
        )
        assert result == "Mr. Smith from Acme Inc. spoke."

    async def test_flushes_remainder_at_stream_end(self):
        result = await _collect(
            buffered_normalize_stream(_from_chunks(["trailing text no period"]))
        )
        assert result == "trailing text no period"

    async def test_full_sentence_round_trips_intact(self):
        result = await _collect(
            buffered_normalize_stream(
                _from_chunks(["First sentence. Second sentence."])
            )
        )
        assert result == "First sentence. Second sentence."

    async def test_decimal_in_one_chunk_still_works(self):
        result = await _collect(
            buffered_normalize_stream(_from_chunks(["Hit 98.3% recall."]))
        )
        assert "98 point 3 percent" in result

    async def test_long_input_flushes_mid_stream(self):
        # Long sentence past the holdback window emits incremental chunks
        # rather than waiting for stream end (latency floor stays low).
        emitted: list[str] = []
        long_text = ("word " * 100).strip()
        async for c in buffered_normalize_stream(_from_chunks([long_text])):
            emitted.append(c)
        assert len(emitted) > 1, "expected mid-stream flush for long input"
        assert "".join(emitted) == long_text

    async def test_max_buffer_force_flush(self):
        # A long run with no whitespace must still drain (no deadlock).
        long_word = "a" * 500
        result = await _collect(buffered_normalize_stream(_from_chunks([long_word])))
        assert result == long_word
