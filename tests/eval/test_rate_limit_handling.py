# tests/eval/test_rate_limit_handling.py
# A probe that never reached the model measured nothing about it. Counting a
# rate-limited probe as a failure inflates every red count and makes runs
# incomparable — observed directly: three consecutive full-suite runs scored
# 23, 45 and 79 red, where runs 2 and 3 carried 24 and 60 HTTP 429s and run 1
# carried none. The model had not changed.


from eval.merge_gates.llm_probe.runner import is_rate_limited


class TestIsRateLimited:
    def test_detects_openai_rate_limit_error(self):
        from openai import RateLimitError

        err = RateLimitError.__new__(RateLimitError)
        assert is_rate_limited(err) is True

    def test_detects_rate_limit_wrapped_by_tenacity_retry(self):
        """The eval client retries through tenacity, which surfaces the
        original error wrapped in a RetryError whose text names it."""

        class FakeRetryError(Exception):
            pass

        assert (
            is_rate_limited(
                FakeRetryError("RetryError[<Future ... raised RateLimitError>]")
            )
            is True
        )

    def test_detects_429_status_text(self):
        assert is_rate_limited(Exception("Error code: 429 - Too Many Requests")) is True

    def test_ordinary_assertion_is_not_rate_limited(self):
        assert is_rate_limited(AssertionError("Expected no tool calls")) is False

    def test_connection_error_is_not_rate_limited(self):
        assert is_rate_limited(Exception("Connection error.")) is False
