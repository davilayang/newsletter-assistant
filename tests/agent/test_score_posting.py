# Tests for how post-session eval scores reach Langfuse.
#
# The write path matters beyond "a score appeared": the SDK's `create_score`
# helper queues onto a background consumer that posts to the legacy
# `/api/public/ingestion` endpoint, which Langfuse Cloud removes on
# 2026-11-16. `POST /api/public/scores` is explicitly NOT deprecated, so
# scores must be written there instead.

from unittest.mock import MagicMock, patch

from agent import tracing
from agent.evaluators.run import post_scores_to_langfuse


def _client() -> MagicMock:
    return MagicMock()


class TestScoreWritePath:
    def test_scores_use_the_supported_endpoint_not_legacy_ingestion(self):
        """Scores must go through the scores API. `create_score` routes to the
        SDK's score-ingestion consumer, which posts to the legacy ingestion
        endpoint being removed at the v4 cutover."""
        client = _client()
        with patch.object(tracing, "_environment", "testing"):
            post_scores_to_langfuse(
                "sess-1",
                {"evidence_grounded": 0.75},
                trace_id="abc123",
                langfuse=client,
            )

        client.create_score.assert_not_called()
        client.api.scores.create.assert_called_once()
        kwargs = client.api.scores.create.call_args.kwargs
        assert kwargs["trace_id"] == "abc123"
        assert kwargs["name"] == "evidence_grounded"
        assert kwargs["value"] == 0.75
        assert kwargs["data_type"] == "NUMERIC"

    def test_score_id_stays_idempotent(self):
        """Reruns must overwrite rather than duplicate, so the id stays the
        deterministic `<trace_id>-<name>` the legacy path used."""
        client = _client()
        with patch.object(tracing, "_environment", "testing"):
            post_scores_to_langfuse(
                "sess-1", {"evidence_grounded": 1.0}, trace_id="abc123", langfuse=client
            )
        assert (
            client.api.scores.create.call_args.kwargs["id"]
            == "abc123-evidence_grounded"
        )

    def test_environment_is_carried_explicitly(self):
        """`create_score` inherited the client's environment implicitly; the
        direct API call does not, so an omitted environment would silently
        file every score under 'default'."""
        client = _client()
        with patch.object(tracing, "_environment", "testing"):
            post_scores_to_langfuse(
                "sess-1", {"evidence_grounded": 1.0}, trace_id="abc123", langfuse=client
            )
        assert client.api.scores.create.call_args.kwargs["environment"] == "testing"
