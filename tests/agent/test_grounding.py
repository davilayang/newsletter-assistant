from agent.tools.grounding import (
    Claim,
    GroundedAnswer,
    build_citable_units,
    verify_grounding,
)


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
    ans = GroundedAnswer(claims=[Claim(text="Trained on 8 GPUs", cited_indices=[0])])
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_claims == []


def test_ungrounded_when_number_absent_from_cited_unit():
    ans = GroundedAnswer(claims=[Claim(text="Trained on 64 GPUs", cited_indices=[0])])
    res = verify_grounding(ans, UNITS)
    assert [c.text for c in res.ungrounded_claims] == ["Trained on 64 GPUs"]


def test_ungrounded_when_entity_absent_from_cited_unit():
    ans = GroundedAnswer(
        claims=[Claim(text="Grace Hopper wrote it", cited_indices=[1])]
    )
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_claims) == 1  # neither "Grace" nor "Hopper" in unit 1


def test_entity_paraphrase_passes_per_word():
    # codex review: per-word match tolerates paraphrase — "Lovelace" alone resolves
    ans = GroundedAnswer(
        claims=[Claim(text="The Lovelace algorithm", cited_indices=[1])]
    )
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_claims == []


def test_ungrounded_on_dangling_index():
    ans = GroundedAnswer(claims=[Claim(text="8 GPUs", cited_indices=[9])])
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_claims) == 1


def test_tokenless_claim_passes_layer1():
    ans = GroundedAnswer(claims=[Claim(text="it was expensive", cited_indices=[2])])
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_claims == []  # no checkable token — Layer 2's job (deferred)


def test_uncited_claim_is_ungrounded():
    # A claim citing NOTHING is uncited by definition — must not vacuously pass.
    # Distinct from an empty claims LIST (that path refuses); here a claim exists
    # but points at no source unit, so there's nothing to ground it against.
    ans = GroundedAnswer(
        claims=[Claim(text="it uses a consensus protocol", cited_indices=[])]
    )
    res = verify_grounding(ans, UNITS)
    assert len(res.ungrounded_claims) == 1


def test_number_substring_does_not_false_pass():
    # codex 2026-07-12: "4" must NOT match inside "64" — word-boundary, not substring.
    units = ["The model used 64 GPUs."]
    ans = GroundedAnswer(claims=[Claim(text="It used 4 GPUs", cited_indices=[0])])
    res = verify_grounding(ans, units)
    assert len(res.ungrounded_claims) == 1


def test_entity_substring_does_not_false_pass():
    # codex 2026-07-12: "Ada" must NOT match inside "Adaptive" — word-boundary.
    units = ["Adaptive routing was used."]
    ans = GroundedAnswer(claims=[Claim(text="It used Ada tooling", cited_indices=[0])])
    res = verify_grounding(ans, units)
    assert len(res.ungrounded_claims) == 1


def test_sentence_initial_capital_is_not_an_entity():
    # POC 2026-07-12 regression: a true claim whose only capitals are sentence-initial
    # ("They", "Search") must NOT false-reject. Cited unit lacks those words verbatim;
    # they're not entities. WITHOUT the _CAP_STOP filter this was 43% of real claims.
    ans = GroundedAnswer(
        claims=[Claim(text="They ran two searches.", cited_indices=[0])]
    )
    res = verify_grounding(ans, UNITS)
    assert res.ungrounded_claims == []  # "They" is not an entity → nothing to fail on
