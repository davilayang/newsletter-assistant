"""Tests for STT-input normalisation rules (config/stt_rewrites.yaml).

Symmetric to test_speech_normalization.py — same shape, opposite direction.
Speech rules normalise *output* before TTS; STT rewrites normalise *input*
after STT so the LLM (and the help/stop bypass matchers) see canonical text.
"""

from agent.input import normalize_stt_input


class TestKnowledgeQueueGarbles:
    """STT mistranscriptions of 'knowledge queue' route to the same canonical form."""

    def test_q_period(self):
        assert (
            normalize_stt_input("check my Knowledge Q.") == "check my knowledge queue"
        )

    def test_qe(self):
        assert normalize_stt_input("knowledge QE") == "knowledge queue"

    def test_kill_bare(self):
        # Drop trailing "you" requirement — rewrites on "knowledge kill" alone.
        assert normalize_stt_input("check knowledge kill") == "check knowledge queue"

    def test_kill_with_trailing_you(self):
        # `\bknowledge\s+kill\b` matches the prefix; trailing " you" is left
        # intact. LLM still infers intent from "knowledge queue you".
        assert (
            normalize_stt_input("check knowledge kill you")
            == "check knowledge queue you"
        )

    def test_already_canonical_unchanged(self):
        assert normalize_stt_input("knowledge queue") == "knowledge queue"


class TestFalsePositiveGuards:
    """Pins for phrases dropped after the false-positive audit.

    If any of these starts rewriting again, a rule was re-added without thought.
    """

    def test_memory_cue_unchanged(self):
        # "memory cue" / "knowledge cue" are real cognitive-science terms in
        # this project's domain — must not be rewritten to "queue".
        assert normalize_stt_input("the knowledge cue triggered recall") == (
            "the knowledge cue triggered recall"
        )

    def test_knowledge_qa_unchanged(self):
        # "knowledge Q&A" / "knowledge quality assurance" are legitimate uses.
        assert normalize_stt_input("knowledge QA session") == "knowledge QA session"

    def test_knowledge_qed_unchanged(self):
        # "Q.E.D." (proof shorthand) must not chomp into "queueD."
        assert normalize_stt_input("knowledge Q.E.D. proof") == "knowledge Q.E.D. proof"

    # `knowledge cube` USED to be guarded here on the theory that it might be a
    # real product or metaphor. It is now rewritten — see TestKnowledgeCubeGarble
    # below. What still needs guarding is "cube" in its genuine senses, which the
    # two-word rule does not touch.
    def test_data_cube_unchanged(self):
        assert normalize_stt_input("the data cube refresh failed") == (
            "the data cube refresh failed"
        )

    def test_knowledge_q1_quarterly_unchanged(self):
        # `(?=\s|$)` lookahead must block Q1/Q2 quarterly references.
        assert normalize_stt_input("knowledge Q1 review") == "knowledge Q1 review"

    def test_knowledge_kpqa_unchanged(self):
        # Dropped — not rewriting.
        assert normalize_stt_input("knowledge KPQA") == "knowledge KPQA"

    def test_noledge_queue_unchanged(self):
        # Dropped — swallowed-k variants too varied to pattern reliably.
        assert normalize_stt_input("noledge queue") == "noledge queue"

    def test_kp_queue_unchanged(self):
        # Dropped — speakers reach for "knowledge queue", not "KP queue".
        assert normalize_stt_input("KP queue has new items") == "KP queue has new items"

    def test_kp_q_unchanged(self):
        # Dropped with KP queue.
        assert normalize_stt_input("KP Q has new items") == "KP Q has new items"


class TestPassthrough:
    """Unrelated text is unchanged."""

    def test_empty_string(self):
        assert normalize_stt_input("") == ""

    def test_unrelated_query(self):
        text = "what's in the latest TLDR newsletter"
        assert normalize_stt_input(text) == text

    def test_help_request_untouched(self):
        # Help triggers must reach _try_help_bypass intact.
        assert normalize_stt_input("help") == "help"
        assert normalize_stt_input("what can you do") == "what can you do"


class TestCasePreservation:
    """Rewrites preserve surrounding case; only the matched span is canonicalised."""

    def test_sentence_case_preserved(self):
        # The match span becomes lowercase 'knowledge queue' but capitalisation
        # of surrounding words stays — voice STT is already lowercase-dominant
        # so this mainly matters for typed input.
        assert (
            normalize_stt_input("Check my Knowledge Q please")
            == "Check my knowledge queue please"
        )


class TestMutationContract:
    """Voice-path mutation: writing to `content` updates what downstream sees.

    Pins the LiveKit ChatMessage contract — `text_content` is a read-only
    property that filters string entries from `content`. The agent writes
    rewritten text to `content`; this test pins the round-trip so a future
    SDK change that breaks the contract surfaces here.
    """

    def test_content_assignment_updates_text_content(self):
        class _StubMessage:
            def __init__(self, content: list):
                self.content = content

            @property
            def text_content(self) -> str:
                return "\n".join(c for c in self.content if isinstance(c, str))

        msg = _StubMessage(["knowledge QE"])
        raw = msg.text_content
        rewritten = normalize_stt_input(raw)
        assert rewritten == "knowledge queue"

        if rewritten != raw:
            msg.content = [rewritten]
        assert msg.text_content == "knowledge queue"


class TestSaveNoteGarble:
    """Whisper renders "save a note" as "safer note" — observed in the
    `stt_save_note_misrecognition` eval fixture. Left to the model, recovery
    depends on the model: gpt-4.1-mini fired `save_note` anyway, gpt-5.6-luna
    asked "do you mean save a note?" instead, costing a turn. Rewriting it
    deterministically removes the model dependence.
    """

    def test_safer_note_rewrites_to_save_a_note(self):
        assert normalize_stt_input("safer note") == "save a note"

    def test_safer_note_rewrites_mid_sentence(self):
        assert (
            normalize_stt_input("safer note about the RAG article")
            == "save a note about the RAG article"
        )

    def test_safer_alone_is_untouched(self):
        assert normalize_stt_input("is this safer than the alternative?") == (
            "is this safer than the alternative?"
        )


class TestGarbleRewritesFromEvalCorpus:
    """Garbles catalogued in the `stt_robustness` eval fixtures (all real
    Whisper output from production sessions) that are safe to repair
    deterministically — the token is a non-word, so there is no phrase it
    could collide with. Garbles whose surface IS a real word ("Median" for
    "Medium", "news data" for "newsletter") stay with the model; see the
    dropped-candidates audit in `config/stt_rewrites.yaml`.
    """

    def test_safe_and_note_rewrites_to_save_a_note(self):
        assert normalize_stt_input("safe and note") == "save a note"

    def test_fajon_rewrites_to_fetch(self):
        assert normalize_stt_input("Fajon the first article.") == (
            "fetch the first article."
        )

    def test_telder_rewrites_to_tldr(self):
        assert normalize_stt_input("show me the telder newsletter") == (
            "show me the tldr newsletter"
        )

    def test_da_batch_rewrites_to_the_batch(self):
        assert normalize_stt_input("read me da batch") == "read me the batch"

    def test_median_is_left_alone_for_the_model(self):
        """ "Median" is Whisper's top "Medium" error but also a real stats term
        this user says in earnest — deliberately not rewritten."""
        assert normalize_stt_input("Median, please.") == "Median, please."


class TestKnowledgeCubeGarble:
    """Whisper renders "knowledge queue" as "knowledge cube". Originally on
    this file's dropped list as "possibly a real product / metaphor in the
    domain" — re-added after hitting it in practice. The collision is weaker
    than the audit assumed: the rule fires on the two-word sequence, and while
    "data cube" and "OLAP cube" are real terms, "knowledge cube" is not a
    standard one. "cube" alone is untouched.
    """

    def test_knowledge_cube_rewrites_to_knowledge_queue(self):
        assert normalize_stt_input("what's in the knowledge cube") == (
            "what's in the knowledge queue"
        )

    def test_case_insensitive(self):
        assert normalize_stt_input("Knowledge Cube please") == "knowledge queue please"

    def test_cube_alone_is_untouched(self):
        assert normalize_stt_input("build an OLAP cube from the data") == (
            "build an OLAP cube from the data"
        )

    def test_data_cube_is_untouched(self):
        assert normalize_stt_input("the data cube refresh failed") == (
            "the data cube refresh failed"
        )
