# eval/session_replays — session-replay substrate
#
# Loads a recorded voice-agent session (sessions.db + corpus.db) into a
# faithful sequence of ReplayTurns whose Topic / Profile cards and Response
# Policy match what the agent saw at session time. Notebooks consume the
# library; production composers live in `core.prompts.composers` and are
# imported by both sides so replay cannot silently drift from prod.

from .grounding import (
    GroundingReport,
    JudgeInvokeFn,
    judge_grounding,
    judge_variants_batch,
)
from .overrides import TurnOverride, reclassify_intent, rotate_anchor
from .render import (
    DEFAULT_ACCENTS,
    column_html,
    columns_row_html,
    display_columns,
)
from .runner import (
    InvokeFn,
    Message,
    ReplayResult,
    ToolCall,
    TurnResponse,
    TurnResult,
    build_messages,
    run_ab,
)
from .session import (
    PreflightContentStatus,
    PreflightFailure,
    PreflightReport,
    ReplayTurn,
    SessionContext,
    SessionMetadata,
    SessionReplay,
)
from .sub_agent_lookup import (
    V032_DEPLOY_TS,
    CallSource,
    CoreLLMCallNotFound,
    get_core_llm_call,
)
from .tools import ToolStub, recorded_tool_result

__all__ = [
    "DEFAULT_ACCENTS",
    "CallSource",
    "CoreLLMCallNotFound",
    "GroundingReport",
    "InvokeFn",
    "JudgeInvokeFn",
    "Message",
    "PreflightContentStatus",
    "PreflightFailure",
    "PreflightReport",
    "ReplayResult",
    "ReplayTurn",
    "SessionContext",
    "SessionMetadata",
    "SessionReplay",
    "ToolCall",
    "ToolStub",
    "TurnOverride",
    "TurnResponse",
    "TurnResult",
    "V032_DEPLOY_TS",
    "build_messages",
    "column_html",
    "columns_row_html",
    "display_columns",
    "get_core_llm_call",
    "judge_grounding",
    "judge_variants_batch",
    "recorded_tool_result",
    "reclassify_intent",
    "rotate_anchor",
    "run_ab",
]
