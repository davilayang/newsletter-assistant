# Eval Scenario Files

YAML files in this directory define evaluation scenarios for the voice agent.
Each file covers one behavioral dimension. The test runner loads all `*.yaml`
files from this directory automatically.

See `tests/agent/test_scenarios.py` for the test runner and
the schema reference at the top of any scenario file.


```bash
uv run poe test-eval                      # Run all eval scenarios
uv run pytest "tests/agent/test_scenarios.py::test_scenario[SCENARIO_NAME]" -v -m eval  # Run one
```
