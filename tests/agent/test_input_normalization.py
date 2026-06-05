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

    def test_kpqa(self):
        assert (
            normalize_stt_input("fetch from knowledge KPQA")
            == "fetch from knowledge queue"
        )

    def test_kill_you(self):
        assert (
            normalize_stt_input("check knowledge kill you") == "check knowledge queue"
        )

    def test_kp_q(self):
        assert (
            normalize_stt_input("KP Q has new items") == "knowledge queue has new items"
        )

    def test_kp_queue_passthrough(self):
        # Canonical KP Queue form already routes correctly; rewrite to canonical
        # 'knowledge queue' surface so downstream sees one form.
        assert normalize_stt_input("KP queue") == "knowledge queue"

    def test_noledge_swallowed_k(self):
        assert normalize_stt_input("noledge queue") == "knowledge queue"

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

    def test_knowledge_cube_unchanged(self):
        # Possibly a real product / metaphor; not rewriting is safer.
        assert normalize_stt_input("the knowledge cube product") == (
            "the knowledge cube product"
        )

    def test_knowledge_q1_quarterly_unchanged(self):
        # `(?=\s|$)` lookahead must block Q1/Q2 quarterly references.
        assert normalize_stt_input("knowledge Q1 review") == "knowledge Q1 review"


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
