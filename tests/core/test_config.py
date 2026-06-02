# tests/core/test_config.py
"""Settings-level boot validators."""

import pytest

from core.config import Settings
from pydantic import ValidationError


class TestNotionPartialConfig:
    """All three NOTION_* env vars must be set together (kp_queue source
    wired) or all left empty (source disabled). Anything in between is a
    misconfig that the boot validator must reject so it gets fixed before
    the agent takes traffic instead of surfacing as a 401 / 404 mid-call."""

    def test_all_empty_is_valid(self):
        s = Settings(
            notion_integration_token="",
            notion_queue_db_id="",
            notion_queue_data_source_id="",
        )
        assert s.notion_integration_token == ""

    def test_all_set_is_valid(self):
        s = Settings(
            notion_integration_token="secret_tok",
            notion_queue_db_id="db",
            notion_queue_data_source_id="ds",
        )
        assert s.notion_integration_token == "secret_tok"

    @pytest.mark.parametrize(
        "tok,db,ds",
        [
            ("secret_tok", "", ""),
            ("", "db", ""),
            ("", "", "ds"),
            ("secret_tok", "db", ""),
            ("secret_tok", "", "ds"),
            ("", "db", "ds"),
        ],
    )
    def test_partial_set_raises(self, tok, db, ds):
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                notion_integration_token=tok,
                notion_queue_db_id=db,
                notion_queue_data_source_id=ds,
            )
        msg = str(exc_info.value)
        assert "Notion env partially configured" in msg
