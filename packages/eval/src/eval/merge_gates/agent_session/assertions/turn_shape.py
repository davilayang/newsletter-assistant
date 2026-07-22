"""Turn-shape assertions over the captured assistant turn texts.

Currently one check: `no_orphan_placeholder` — catches the agent's habit
of emitting a placeholder turn ("Let me look that up.", "One moment,
fetching that.") that never gets followed up with substance. Failure
mode #8 in the survey.

Heuristic: a "short orphan" is an assistant turn that opens with a
placeholder phrase AND has fewer than `_SUBSTANCE_THRESHOLD` characters
total — i.e. the agent stopped at the placeholder instead of returning
real content.
"""

import re

from eval.merge_gates.agent_session.assertions._result import AssertionResult

_PLACEHOLDER_OPENERS = (
    r"^let me (look|check|see|fetch|find|grab|pull|dig)",
    r"^one moment",
    r"^hold on",
    r"^give me (a )?(second|moment|sec)",
    r"^let me think",
    r"^let me get",
    r"^bear with me",
    r"^just a (sec|second|moment)",
)
_SUBSTANCE_THRESHOLD = 60


_RECAP_OPENERS = (
    r"^you'?ve been exploring",
    r"^you were just (looking|asking|exploring) at",
    r"^you'?ve recently been",
    r"^as you'?ve been discussing",
    r"^so you'?ve been",
    r"^to recap what you'?ve",
)
_SHORT_USER_THRESHOLD_WORDS = 4


def check_no_unsolicited_recap(
    user_contents: list[str], assistant_contents: list[str]
) -> AssertionResult:
    if not assistant_contents:
        return AssertionResult(
            passed=True,
            name="no_unsolicited_recap",
            detail="no assistant turns",
        )
    last_user_words = (
        len((user_contents[-1] if user_contents else "").split())
        if user_contents
        else 0
    )
    short_ack = last_user_words <= _SHORT_USER_THRESHOLD_WORDS
    last_assistant = (assistant_contents[-1] or "").strip().lower()
    for pattern in _RECAP_OPENERS:
        if re.match(pattern, last_assistant) and short_ack:
            return AssertionResult(
                passed=False,
                name="no_unsolicited_recap",
                detail=(
                    f"unsolicited recap on short ack ({last_user_words} words): "
                    f"{assistant_contents[-1][:80]!r}"
                ),
            )
    return AssertionResult(
        passed=True,
        name="no_unsolicited_recap",
        detail="no unsolicited recap on short ack",
    )


def check_no_orphan_placeholder(assistant_contents: list[str]) -> AssertionResult:
    for content in assistant_contents:
        text = (content or "").strip()
        if not text or len(text) >= _SUBSTANCE_THRESHOLD:
            continue
        head = text.lower().split("\n")[0]
        for pattern in _PLACEHOLDER_OPENERS:
            if re.match(pattern, head):
                return AssertionResult(
                    passed=False,
                    name="no_orphan_placeholder",
                    detail=f"orphan placeholder turn detected: {content!r}",
                )
    return AssertionResult(
        passed=True,
        name="no_orphan_placeholder",
        detail=f"no orphan placeholder turns across {len(assistant_contents)} assistant turn(s)",
    )
