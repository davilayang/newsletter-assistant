---
entity_id: e_3ddfee787f164aa2
title: Agent harness
entity_type: concept
aliases: [Agent Harnesses, Agentic harness, Harness (agent harness)]
related: [GitHub, IBM, Feedback sensors, MCP servers, Terraform, DeepAgent, Claude, Guardrails,
  Qwen3.5-35B-A3B, GitHub Spec Kit, Bloomberg, Cloud code, Agent Skills standard,
  Type checkers, Run harness, Cognitive overload, model-driven architecture, HashiCorp,
  Harness templates, LLM as a judge pattern]
summary: An agent harness is an infrastructure environment that engineers wrap around a
  model to enable it to do more than just be a plain chatbot.
num_sources: 6
updated_at: 2026-07-11
---

# Agent harness

## From my notes

*Harness Engineering for Self-Improvement by Lilian Weng — my note, 2026-07-10*

### Self-Improvement Harness: Optimizing Execution at a Higher Layer

This note captures the concept of self-improvement harnesses focused on optimizing the orchestration code that governs execution workflows in AI systems. The harness is not the underlying tools themselves (e.g., file system commands, shell commands, web search) but the control logic that composes and manages these tools.

Key points:
- The harness codes the control flow: how prompts, tool calls, memory, subagent spawning, and evaluation interoperate.
- Recursive optimization targets this orchestration logic to improve task performance, enabling self-improvement beyond fixed heuristics.
- This meta-level optimization aligns with a layered architecture perspective, where the harness acts as a higher execution layer implementing workflow automation and agent orchestration.
- Strong base models are needed to sustain recursive improvement; weaker models degrade performance.

This insight is directly relevant to production-grade agent workflows and context engineering, emphasizing the importance of optimizing the orchestration layer rather than just tool improvement.

---

**Personal connection:** This concept informs the design of voice-agent memory architectures and agent orchestration in your Personal Knowledge OS and Apolitical data platform projects.

**Entities:** self-improvement harness, orchestration code, recursive optimization, agent workflows, execution layer, control flow, production-grade AI

**Personal connection:** Relevant to production-grade agent workflows and orchestration.

## Reported

- An agent harness is an infrastructure environment that engineers wrap around a model to enable it to do more than just be a plain chatbot. — youtube.com
- The agent runs all four tools—fetching, classifying, deduplicating, and filing issues—based solely on descriptions and system prompts. — youtube.com
- Coding agents with harnesses can access bash in a sandbox, create test files in a repo, paste generated output, and run tests to verify if code works. — youtube.com
- The model reads tool descriptions to decide when to use them, passes inputs according to the schema, and triggers callbacks to run code. — youtube.com
- The agent implements lifecycle hooks before and after each tool call to log every decision the model makes. — youtube.com
- Debugging the agent involves editing the tool descriptions to tighten constraints if the model misclassifies entries. — youtube.com
- The agent includes safeguards written in plain English in the tool descriptions that the model respects at runtime without middleware. — youtube.com
- Agent harnesses are still largely engineered by human experts, a paradigm that scales poorly as modern LLMs become increasingly diverse and rapidly evolving. — arxiv.org
- The model sequences tool calls itself based on descriptions without requiring explicit routing logic. — youtube.com

## Opinion

- Agentic harness engineering involves all AI agent setup except the model itself, split into feed-forward guides and feedback sensors. — youtube.com
- Harnesses extend skills by bundling multiple skills and reference information to help an AI agent understand its role and environment for complex tasks. — medium.com
- An agent harness includes components such as a tool registry, a model, context management primitives, guardrails (e.g., max steps), an agent loop, and a verification step. — youtu.be
- Agent harnesses define the control layer between a model and the real world. — youtube.com
- As models get smarter, harnesses should get simpler. — youtube.com
- Agentic harness engineering anticipates unwanted outputs and prevents them with feed-forward controls, and uses feedback controls for self-correction. — youtube.com
- Large harnesses can organize skills and references into nested subdirectories, each containing SKILLS.md or REFERENCES.md files to describe their contents and aid agent exploration. — medium.com
- Precise tool descriptions lead to reliable tool selection by the model, while vague descriptions cause unpredictable behavior. — youtube.com
- While the model acts as the brain, the harness provides the hands, infrastructure, and memory that allow an agent to do real work. — youtube.com
- Agent Harnesses are a new standard in AI agent development that allow building a structure around how AI systems act and think, enabling customization for various tasks. — medium.com
- The defining challenge for developers in the current year is how to build an agent harness that can stand the test of time if a new and improved model is released. — youtube.com
- Overengineering with rigid guardrails can choke the system and create noise for the model. — youtube.com
