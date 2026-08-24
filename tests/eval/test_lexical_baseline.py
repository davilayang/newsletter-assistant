from core.grounding import ContentAnswer, Statement
from eval.grader_validation.verifier.lexical_baseline import (
    GroundingResult,
    unchecked_statements,
    verify_call_stats,
    verify_grounding,
)


def test_unchecked_statements_flags_tokenless_grounded_claim():
    # No number/quote, no capitalized entity -> nothing for Layer 1 to check.
    statements = [
        Statement(text="it improves throughput", cited_indices=[0]),  # unchecked
        Statement(text="Trained on 8 GPUs", cited_indices=[0]),  # has hard token
        Statement(
            text="Written by Ada", cited_indices=[1]
        ),  # has entity (not sentence-initial)
    ]
    got = unchecked_statements(statements)
    assert [c.text for c in got] == ["it improves throughput"]


def test_verify_call_stats_counts_outcome_and_buckets():
    res = GroundingResult(
        grounded_statements=[
            Statement(text="it scales well", cited_indices=[0]),  # unchecked
            Statement(text="Trained on 8 GPUs", cited_indices=[0]),  # has hard token
        ],
        ungrounded_statements=[Statement(text="cost 64 dollars", cited_indices=[0])],
    )
    assert verify_call_stats(res) == {
        "outcome": "hedge",  # has ungrounded -> hedge
        "grounded": 2,
        "ungrounded": 1,
        "unchecked": 1,
    }


UNITS = [
    "The model was trained on 8 GPUs.",  # 0
    "Ada Lovelace wrote the first algorithm.",  # 1
    "It cost about forty dollars.",  # 2
]


def test_grounded_when_tokens_present_in_cited_units():
    ans = ContentAnswer(
        statements=[Statement(text="Trained on 8 GPUs", cited_indices=[0])]
    )
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_statements == []


def test_ungrounded_when_number_absent_from_cited_unit():
    ans = ContentAnswer(
        statements=[Statement(text="Trained on 64 GPUs", cited_indices=[0])]
    )
    res = verify_grounding(ans, UNITS)
    assert [c.text for c in res.ungrounded_statements] == ["Trained on 64 GPUs"]


def test_ungrounded_when_entity_absent_from_cited_unit():
    ans = ContentAnswer(
        statements=[Statement(text="Grace Hopper wrote it", cited_indices=[1])]
    )
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_statements) == 1  # neither "Grace" nor "Hopper" in unit 1


def test_entity_paraphrase_passes_per_word():
    # codex review: per-word match tolerates paraphrase — "Lovelace" alone resolves
    ans = ContentAnswer(
        statements=[Statement(text="The Lovelace algorithm", cited_indices=[1])]
    )
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_statements == []


def test_ungrounded_on_dangling_index():
    ans = ContentAnswer(statements=[Statement(text="8 GPUs", cited_indices=[9])])
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_statements) == 1


def test_tokenless_claim_passes_layer1():
    ans = ContentAnswer(
        statements=[Statement(text="it was expensive", cited_indices=[2])]
    )
    res = verify_grounding(ans, UNITS)
    assert (
        res.ungrounded_statements == []
    )  # no checkable token — Layer 2's job (deferred)


def test_uncited_claim_is_ungrounded():
    # A statement citing NOTHING is uncited by definition — must not vacuously pass.
    # Distinct from an empty statements LIST (that path refuses); here a statement exists
    # but points at no source unit, so there's nothing to ground it against.
    ans = ContentAnswer(
        statements=[Statement(text="it uses a consensus protocol", cited_indices=[])]
    )
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_statements) == 1


def test_number_substring_does_not_false_pass():
    # codex 2026-07-12: "4" must NOT match inside "64" — word-boundary, not substring.
    units = ["The model used 64 GPUs."]
    ans = ContentAnswer(
        statements=[Statement(text="It used 4 GPUs", cited_indices=[0])]
    )
    res = verify_grounding(ans, units)
    assert len(res.ungrounded_statements) == 1


def test_number_at_sentence_end_grounds():
    # A number ending a sentence ("day 90.") must ground — the right boundary must
    # treat a trailing sentence period/comma as punctuation, not as part of the number.
    units = ["The agent scores 24 on day 90."]
    ans = ContentAnswer(
        statements=[Statement(text="It scores 24 on day 90", cited_indices=[0])]
    )
    res = verify_grounding(ans, units)
    assert res.ungrounded_statements == []


def test_version_string_produces_no_false_rejecting_stray_token():
    # A letter-glued version ("v0.1") must NOT extract a stray partial ("1") that then
    # false-rejects. It yields no hard token (Layer-2's job); the statement grounds on its
    # entity words instead.
    units = ["The spec is OKF v0.1 compliant."]
    ans = ContentAnswer(
        statements=[Statement(text="It follows OKF v0.1", cited_indices=[0])]
    )
    res = verify_grounding(ans, units)
    assert res.ungrounded_statements == []


def test_number_does_not_match_inside_larger_number():
    # The relaxed right boundary must still reject a claimed "90" inside a different
    # source number — 900 (trailing digit), 90.5 (decimal), 90,000 (thousands).
    for unit in (
        "It ran 900 times.",
        "It scored 90.5 points.",
        "It cost 90,000 dollars.",
    ):
        ans = ContentAnswer(
            statements=[Statement(text="the value 90", cited_indices=[0])]
        )
        res = verify_grounding(ans, [unit])
        assert len(res.ungrounded_statements) == 1, unit


def test_entity_plural_matches_singular_source():
    # A statement's fluent plural ("SDKs") must match a singular source ("an SDK") — same
    # entity; the sub-agent naturally pluralises in prose. This was a real over-refusal.
    units = ["The format works without an SDK."]
    ans = ContentAnswer(
        statements=[Statement(text="It needs no SDKs", cited_indices=[0])]
    )
    res = verify_grounding(ans, units)
    assert res.ungrounded_statements == []


def test_entity_substring_does_not_false_pass():
    # codex 2026-07-12: "Ada" must NOT match inside "Adaptive" — word-boundary.
    units = ["Adaptive routing was used."]
    ans = ContentAnswer(
        statements=[Statement(text="It used Ada tooling", cited_indices=[0])]
    )
    res = verify_grounding(ans, units)
    assert len(res.ungrounded_statements) == 1


def test_sentence_initial_capital_is_not_an_entity():
    # POC 2026-07-12 regression: a true statement whose only capitals are sentence-initial
    # ("They", "Search") must NOT false-reject. Cited unit lacks those words verbatim;
    # they're not entities. WITHOUT the _CAP_STOP filter this was 43% of real statements.
    ans = ContentAnswer(
        statements=[Statement(text="They ran two searches.", cited_indices=[0])]
    )
    res = verify_grounding(ans, UNITS)
    assert (
        res.ungrounded_statements == []
    )  # "They" is not an entity → nothing to fail on


def test_markdown_emphasis_entity_grounds():
    # Real prod over-refusal (session dac7acf6a509, 2026-07-13): Medium source wraps an
    # identifier in italic underscores — "_LLMSchemaCompareOperator_". The \b boundary
    # can't fire against a word-char "_", so the entity false-rejected and the whole
    # cited answer was refused ("couldn't confirm the names"). Emphasis must not defeat
    # the match — the source names the identifier verbatim.
    units = ["The _LLMSchemaCompareOperator_ compares schemas across databases."]
    ans = ContentAnswer(
        statements=[
            Statement(
                text="The LLMSchemaCompareOperator compares schemas", cited_indices=[0]
            )
        ]
    )
    res = verify_grounding(ans, units)
    assert res.ungrounded_statements == []


def test_markdown_emphasis_number_grounds():
    # Same prod bug: "_common-ai 0.4.0_" — the trailing italic "_" tripped the number
    # right-guard, false-rejecting a version present verbatim in the cited unit.
    units = ["It ships in _apache-airflow-providers-common-ai 0.4.0_ today."]
    ans = ContentAnswer(
        statements=[Statement(text="available in 0.4.0", cited_indices=[0])]
    )
    res = verify_grounding(ans, units)
    assert res.ungrounded_statements == []
