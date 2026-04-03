# Eval Scenario Files

YAML files in this directory define evaluation scenarios for the voice agent.
Each file covers one behavioral dimension. The test runner loads all `*.yaml`
files from this directory automatically.

## Running

```bash
uv run poe test-eval                          # Run all eval scenarios
uv run poe test-eval-one newsletter_name      # Run by name (substring match)
uv run poe test-eval-one stt                  # All STT scenarios
uv run poe test-eval-one write_gate           # All write-gate scenarios
```

## Scenario files

| File | Dimension | What it tests |
|------|-----------|---------------|
| `tool_selection.yaml` | Tool selection | Correct tool for user intent |
| `stt_robustness.yaml` | STT robustness | Real Whisper misrecognitions |
| `write_gate_safety.yaml` | Write-gate safety | Write tools only on explicit request |
| `workflow_adherence.yaml` | Workflow adherence | Prescribed conversational flow |
| `error_recovery.yaml` | Error recovery | Ambiguous input handling |

## Adding a scenario

Add a YAML entry to the appropriate file — no Python code needed:

```yaml
- name: my_new_scenario
  dimension: tool_selection
  description: "What this scenario verifies"
  turns:
    - role: user
      content: "user input here"
  expected_tools: ["list_newsletters"]  # empty = no tool call expected
  exact_match: true                     # exactly these tools, no others
  variations:                           # optional: alternative phrasings
    - "another way to say it"
```

See `tests/agent/test_scenarios.py` for the test runner and
the full schema reference at the top of any scenario file.
