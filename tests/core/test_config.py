# tests/core/test_config.py
"""Settings-level boot validators."""

import pytest

from core.config import Settings
from pydantic import ValidationError

# These tests build Settings on top of the developer's .env, whose values are
# live API keys. pytest prints a Settings repr, or a ValidationError's
# input_value, whenever an assertion or an unexpected raise touches one, so:
# every test first checks the field names on the class, builds Settings only
# through `_boot` (a failure reports the validator message alone) or
# `_rejects` (the expected error stays inside pytest.raises), and asserts on
# plain values, never on a Settings instance. Not covered: the module-level
# `settings` that `core.config` builds at import.
_FIELDS = ("notion_lookup_token",)


@pytest.fixture(autouse=True)
def _notion_fields_exist():
    missing = [f for f in _FIELDS if f not in Settings.model_fields]
    if missing:
        pytest.fail(f"Settings lacks {missing}", pytrace=False)


def _boot(**notion) -> dict[str, str]:
    try:
        s = Settings(**notion)
    except ValidationError as exc:
        pytest.fail(f"rejected at boot: {exc.errors()[0]['msg']}", pytrace=False)
    return {k: getattr(s, k) for k in notion}


def _rejects(**notion) -> str:
    with pytest.raises(ValidationError) as exc_info:
        Settings(**notion)
    return exc_info.value.errors()[0]["msg"]


class TestNotionQueueConfig:
    """The kp_queue source needs the lookup token and the queue data source
    id together. Either alone is a misconfig the boot validator rejects, so
    it is fixed before the agent takes traffic instead of surfacing as a
    401 / 404 mid-call."""

    def test_all_empty_is_valid(self):
        got = _boot(
            notion_lookup_token="",
            notion_queue_data_source_id="",
        )
        assert got["notion_lookup_token"] == ""

    def test_token_and_queue_id_is_valid(self):
        got = _boot(
            notion_lookup_token="secret_tok",
            notion_queue_data_source_id="ds",
        )
        assert got["notion_queue_data_source_id"] == "ds"

    @pytest.mark.parametrize("tok,ds", [("secret_tok", ""), ("", "ds")])
    def test_partial_set_raises(self, tok, ds):
        msg = _rejects(
            notion_lookup_token=tok,
            notion_queue_data_source_id=ds,
        )
        assert "Notion env partially configured" in msg

    def test_the_old_names_are_gone(self):
        fields = set(Settings.model_fields)
        assert "notion_integration_token" not in fields
        assert "notion_queue_db_id" not in fields
