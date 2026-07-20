from agent.tools.grounding import (
    Claim,
    ContentAnswer,
    GroundingResult,
    answer_stats,
    build_citable_units,
    compose_answer_instruction,
    unchecked_claims,
    verify_call_stats,
    verify_grounding,
)


def test_answer_stats_counts_and_coverage():
    units = ["u0", "u1", "u2", "u3"]
    ans = ContentAnswer(
        rendered_answer="x",
        claims=[
            Claim(text="a", cited_indices=[0, 1]),
            Claim(text="b", cited_indices=[]),  # uncited
            Claim(text="c", cited_indices=[99]),  # dangling
        ],
    )
    s = answer_stats(ans, units)
    assert s["claim_count"] == 3
    assert s["uncited_count"] == 1
    assert s["dangling_count"] == 1
    assert s["coverage"] == 0.5  # distinct valid cited units {0,1} / 4


def test_unchecked_claims_flags_tokenless_grounded_claim():
    # No number/quote, no capitalized entity -> nothing for Layer 1 to check.
    claims = [
        Claim(text="it improves throughput", cited_indices=[0]),  # unchecked
        Claim(text="Trained on 8 GPUs", cited_indices=[0]),  # has hard token
        Claim(
            text="Written by Ada", cited_indices=[1]
        ),  # has entity (not sentence-initial)
    ]
    got = unchecked_claims(claims)
    assert [c.text for c in got] == ["it improves throughput"]


def test_verify_call_stats_counts_outcome_and_buckets():
    res = GroundingResult(
        grounded_claims=[
            Claim(text="it scales well", cited_indices=[0]),  # unchecked
            Claim(text="Trained on 8 GPUs", cited_indices=[0]),  # has hard token
        ],
        ungrounded_claims=[Claim(text="cost 64 dollars", cited_indices=[0])],
    )
    assert verify_call_stats(res) == {
        "outcome": "hedge",  # has ungrounded -> hedge
        "grounded": 2,
        "ungrounded": 1,
        "unchecked": 1,
    }


def test_answer_instruction_has_question_and_schema_markers():
    out = compose_answer_instruction("How many GPUs?")
    assert "Question: How many GPUs?" in out
    assert "rendered_answer" in out
    assert "claims" in out
    assert "[i]" in out
    assert out.startswith("Answer the user")  # source-answer shaping still leads


def test_build_citable_units_splits_and_strips():
    md = "First sentence here. Second one follows!\n\n  Third?  "
    assert build_citable_units(md) == [
        "First sentence here.",
        "Second one follows!",
        "Third?",
    ]


def test_build_citable_units_empty_input():
    assert build_citable_units("   \n  ") == []


def test_build_citable_units_windows_unpunctuated_transcript():
    # Safety-net guard for the legacy unpunctuated-caption case (May-2026 rows like
    # youtube::Il-hzD6CRnw, 72KB/~4 periods). Recent captions are structured upstream
    # by kp-fetcher so this rarely fires — but a bad caption must NOT collapse to 1 unit.
    blob = "word " * 400  # ~2000 chars, ZERO sentence marks
    units = build_citable_units(blob)
    assert len(units) > 1  # not one blob
    assert all(len(u) <= 500 for u in units)  # each unit localises a citation


UNITS = [
    "The model was trained on 8 GPUs.",  # 0
    "Ada Lovelace wrote the first algorithm.",  # 1
    "It cost about forty dollars.",  # 2
]


def test_grounded_when_tokens_present_in_cited_units():
    ans = ContentAnswer(claims=[Claim(text="Trained on 8 GPUs", cited_indices=[0])])
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_claims == []


def test_ungrounded_when_number_absent_from_cited_unit():
    ans = ContentAnswer(claims=[Claim(text="Trained on 64 GPUs", cited_indices=[0])])
    res = verify_grounding(ans, UNITS)
    assert [c.text for c in res.ungrounded_claims] == ["Trained on 64 GPUs"]


def test_ungrounded_when_entity_absent_from_cited_unit():
    ans = ContentAnswer(claims=[Claim(text="Grace Hopper wrote it", cited_indices=[1])])
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_claims) == 1  # neither "Grace" nor "Hopper" in unit 1


def test_entity_paraphrase_passes_per_word():
    # codex review: per-word match tolerates paraphrase — "Lovelace" alone resolves
    ans = ContentAnswer(
        claims=[Claim(text="The Lovelace algorithm", cited_indices=[1])]
    )
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_claims == []


def test_ungrounded_on_dangling_index():
    ans = ContentAnswer(claims=[Claim(text="8 GPUs", cited_indices=[9])])
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_claims) == 1


def test_tokenless_claim_passes_layer1():
    ans = ContentAnswer(claims=[Claim(text="it was expensive", cited_indices=[2])])
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_claims == []  # no checkable token — Layer 2's job (deferred)


def test_uncited_claim_is_ungrounded():
    # A claim citing NOTHING is uncited by definition — must not vacuously pass.
    # Distinct from an empty claims LIST (that path refuses); here a claim exists
    # but points at no source unit, so there's nothing to ground it against.
    ans = ContentAnswer(
        claims=[Claim(text="it uses a consensus protocol", cited_indices=[])]
    )
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_claims) == 1


def test_number_substring_does_not_false_pass():
    # codex 2026-07-12: "4" must NOT match inside "64" — word-boundary, not substring.
    units = ["The model used 64 GPUs."]
    ans = ContentAnswer(claims=[Claim(text="It used 4 GPUs", cited_indices=[0])])
    res = verify_grounding(ans, units)
    assert len(res.ungrounded_claims) == 1


def test_number_at_sentence_end_grounds():
    # A number ending a sentence ("day 90.") must ground — the right boundary must
    # treat a trailing sentence period/comma as punctuation, not as part of the number.
    units = ["The agent scores 24 on day 90."]
    ans = ContentAnswer(
        claims=[Claim(text="It scores 24 on day 90", cited_indices=[0])]
    )
    res = verify_grounding(ans, units)
    assert res.ungrounded_claims == []


def test_version_string_produces_no_false_rejecting_stray_token():
    # A letter-glued version ("v0.1") must NOT extract a stray partial ("1") that then
    # false-rejects. It yields no hard token (Layer-2's job); the claim grounds on its
    # entity words instead.
    units = ["The spec is OKF v0.1 compliant."]
    ans = ContentAnswer(claims=[Claim(text="It follows OKF v0.1", cited_indices=[0])])
    res = verify_grounding(ans, units)
    assert res.ungrounded_claims == []


def test_number_does_not_match_inside_larger_number():
    # The relaxed right boundary must still reject a claimed "90" inside a different
    # source number — 900 (trailing digit), 90.5 (decimal), 90,000 (thousands).
    for unit in (
        "It ran 900 times.",
        "It scored 90.5 points.",
        "It cost 90,000 dollars.",
    ):
        ans = ContentAnswer(claims=[Claim(text="the value 90", cited_indices=[0])])
        res = verify_grounding(ans, [unit])
        assert len(res.ungrounded_claims) == 1, unit


def test_entity_plural_matches_singular_source():
    # A claim's fluent plural ("SDKs") must match a singular source ("an SDK") — same
    # entity; the sub-agent naturally pluralises in prose. This was a real over-refusal.
    units = ["The format works without an SDK."]
    ans = ContentAnswer(claims=[Claim(text="It needs no SDKs", cited_indices=[0])])
    res = verify_grounding(ans, units)
    assert res.ungrounded_claims == []


def test_entity_substring_does_not_false_pass():
    # codex 2026-07-12: "Ada" must NOT match inside "Adaptive" — word-boundary.
    units = ["Adaptive routing was used."]
    ans = ContentAnswer(claims=[Claim(text="It used Ada tooling", cited_indices=[0])])
    res = verify_grounding(ans, units)
    assert len(res.ungrounded_claims) == 1


def test_sentence_initial_capital_is_not_an_entity():
    # POC 2026-07-12 regression: a true claim whose only capitals are sentence-initial
    # ("They", "Search") must NOT false-reject. Cited unit lacks those words verbatim;
    # they're not entities. WITHOUT the _CAP_STOP filter this was 43% of real claims.
    ans = ContentAnswer(
        claims=[Claim(text="They ran two searches.", cited_indices=[0])]
    )
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_claims == []  # "They" is not an entity → nothing to fail on


def test_markdown_emphasis_entity_grounds():
    # Real prod over-refusal (session dac7acf6a509, 2026-07-13): Medium source wraps an
    # identifier in italic underscores — "_LLMSchemaCompareOperator_". The \b boundary
    # can't fire against a word-char "_", so the entity false-rejected and the whole
    # cited answer was refused ("couldn't confirm the names"). Emphasis must not defeat
    # the match — the source names the identifier verbatim.
    units = ["The _LLMSchemaCompareOperator_ compares schemas across databases."]
    ans = ContentAnswer(
        claims=[
            Claim(
                text="The LLMSchemaCompareOperator compares schemas", cited_indices=[0]
            )
        ]
    )
    res = verify_grounding(ans, units)
    assert res.ungrounded_claims == []


def test_markdown_emphasis_number_grounds():
    # Same prod bug: "_common-ai 0.4.0_" — the trailing italic "_" tripped the number
    # right-guard, false-rejecting a version present verbatim in the cited unit.
    units = ["It ships in _apache-airflow-providers-common-ai 0.4.0_ today."]
    ans = ContentAnswer(claims=[Claim(text="available in 0.4.0", cited_indices=[0])])
    res = verify_grounding(ans, units)
    assert res.ungrounded_claims == []
