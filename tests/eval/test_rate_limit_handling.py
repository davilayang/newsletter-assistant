# tests/eval/test_rate_limit_handling.py
# A probe that never reached the model measured nothing about it. Counting a
# rate-limited probe as a failure inflates every red count and makes runs
# incomparable — observed directly: three consecutive full-suite runs scored
# 23, 45 and 79 red, where runs 2 and 3 carried 24 and 60 HTTP 429s and run 1
# carried none. The model had not changed.


from eval.merge_gates.turn_decisions.runner import is_rate_limited


class TestIsRateLimited:
    def test_detects_openai_rate_limit_error(self):
        from openai import RateLimitError

        err = RateLimitError.__new__(RateLimitError)
        assert is_rate_limited(err) is True

    def test_detects_rate_limit_wrapped_by_tenacity_retry(self):
        """The eval client retries through tenacity, which raises a RetryError
        once attempts are exhausted. Detected by exception type and cause, not
        by scanning the message — messages are unsafe to scan because assertion
        failures embed the model's entire response in theirs."""

        class RetryError(Exception):  # matches tenacity's class name
            pass

        assert (
            is_rate_limited(
                RetryError("RetryError[<Future ... raised RateLimitError>]")
            )
            is True
        )

    def test_detects_429_status_text(self):
        assert is_rate_limited(Exception("Error code: 429 - Too Many Requests")) is True

    def test_ordinary_assertion_is_not_rate_limited(self):
        assert is_rate_limited(AssertionError("Expected no tool calls")) is False

    def test_connection_error_is_not_rate_limited(self):
        assert is_rate_limited(Exception("Connection error.")) is False


class TestDoesNotSwallowRealFailures:
    """The assertion helpers embed the model's whole response in their message
    (`Full response: {text!r}`), so a substring scan of the outermost exception
    can misread a genuine failure whose RESPONSE mentions rate limiting as a
    rate-limit error — skipping a real regression instead of reporting it.
    Classification must look at the exception chain, not the message text.
    """

    def test_assertion_quoting_a_429_in_the_response_is_not_rate_limited(self):
        exc = AssertionError(
            "Response contained forbidden phrase(s) ['the article']. Full response: "
            "'The article explains that Error code: 429 means rate limiting.'"
        )
        assert is_rate_limited(exc) is False

    def test_assertion_quoting_ratelimiterror_in_the_response_is_not_rate_limited(self):
        exc = AssertionError(
            "Response did not contain any of ['Leonie']. Full response: "
            "'You handle RateLimitError with exponential backoff.'"
        )
        assert is_rate_limited(exc) is False

    def test_real_rate_limit_wrapped_by_tenacity_is_still_detected(self):
        from openai import RateLimitError

        cause = RateLimitError.__new__(RateLimitError)
        wrapper = Exception(
            "RetryError[<Future ... state=finished raised RateLimitError>]"
        )
        wrapper.__cause__ = cause
        assert is_rate_limited(wrapper) is True
