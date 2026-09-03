---
content_id: kp_queue::ai-engineer-roadmap
title: An AI engineer learning roadmap
source: knowledge-pipeline queue.db extraction_calls id=154, prompt_label narrative_v3
captured: 2026-09-03
---
Speakers and author:
Louis-François Bouchard (author, Maintainer of the GitHub repo and Towards AI/What's AI channels)

Structure:
a sequence - a step-by-step learning and resource roadmap for becoming an AI engineer in 2026, organized from beginner entry points through courses, books, projects, advanced topics, and job advice.

Core idea:
A practical, mostly-free learning path and resource catalog to become an AI engineer in 2026: learn vocabulary and Python, pick one course and one framework, build projects with evaluations/observability, understand RAG/agents/tools/safety, and ship public projects showing judgment.

Load bearing claims (23):
1. AI engineering in 2026 is the applied skill of taking foundation models (GPT, Claude, Gemini, Llama, Mistral, Qwen, DeepSeek, etc.) and turning them into useful, reliable systems that combine product thinking, data, context, retrieval, evals, deployment, monitoring, safety, cost, and user feedback — not just prompting or demoing agents. Anchor: named models list and the definition phrase 'AI engineering is the applied skill of taking foundation models and turning them into useful, reliable systems.'
2. The valuable hireable skill is judgment: choosing between prompting, RAG, fine-tuning, workflows, agents, or no LLM, proving the system works, and improving it when reality disagrees. Anchor: statement 'The valuable skill companies pay for is judgment'.
3. The recommended learning path (if starting from scratch) is: 1) watch foundational videos, 2) pick one free course and one framework and read their docs end-to-end, 3) pick one or two books for foundations, 4) optionally take advanced applied courses, 5) build 2–3 small real projects, 6) add evals, tracing, logging, cost tracking, and deployment before calling anything production-ready. Anchor: the numbered six-step learning path.
4. Difficulty of resources is encoded 1-10 where 1 is absolute beginner and 10 is senior-level research; use that to choose resources. Anchor: explanation of the difficulty marker scale 1️⃣ to 🔟.
5. Start learning with short videos to build vocabulary (transformer, token, embedding, context window, RAG, reranker, tool call, agent, eval, hallucination). Anchor: curated video list including 'AI Engineering Foundations' workshop and Andrej Karpathy presentations.
6. If you have no coding background, learn Python first; resources recommended include learnpython.org and DeepLearning.AI's 'AI Python for Beginners'. Anchor: explicit beginner Python resources and statement 'You do not need a mathematics PhD.'
7. After basics, pick one structured course and one framework to commit to reading the docs end-to-end; recommended free courses include Hugging Face LLM Course, Anthropic Academy, Hugging Face Agents Course, LangChain Academy, plus DeepLearning.AI short courses. Anchor: list of named courses and the advice 'Do not try to take ten courses at the same time.'
8. Read articles and blogs to slow down thinking; recommended articles include Simon Willison on using LLMs for code, Hamel Husain on evals and field guide, Anthropic on building effective agents, and multiple context-engineering and harness-engineering posts. Anchor: named articles and authors.
9. Books remain useful foundation tools; recommended titles include 'Building LLMs for Production' (Towards AI), 'Hands-On Large Language Models' (Alammar & Grootendorst), 'Prompt Engineering for LLMs', 'The LLM Engineer's Handbook', Chip Huyen's 'AI Engineering', and Sebastian Raschka's 'Build a Large Language Model From Scratch'. Anchor: named book list.
10. Practice by building projects that fail in instructive ways; suggested first projects include a document QA assistant with citations and evals, a customer support workflow with tool calls and structured outputs, a research assistant, a coding helper for a narrow task, a multimodal invoice/receipt parser, and a small agent with planning/acting/checking/retrying. Anchor: enumerated project suggestions and 'build systems that fail in educational ways.'
11. Prompting in 2026 is about reliable contracts and structured outputs (JSON schemas, few-shot examples, grounding, citations, verification loops, tool-use instructions, completion criteria, prompt versioning) not just 'magic words'. Anchor: recommended resources like OpenAI Prompt Engineering Guide, Anthropic Prompt Engineering Overview, Learn Prompting, OpenAI GPT-5 Prompting Guide, Instructor/Pydantic references.
12. RAG still core but naive chunk-into-prompt is insufficient; builders must understand chunking, embeddings, vector search, hybrid search, BM25, reranking, citations, provenance, metadata filters, query rewriting, corrective RAG, retrieval evaluation, and when RAG is wrong. Anchor: explicit RAG guidance and links (LlamaIndex, Pinecone, Anthropic articles).
13. There is an ecosystem of embedding providers and vector DBs to learn: Cohere, Voyage AI, Jina, Nomic, Hugging Face MTEB, Qdrant, Weaviate, LanceDB, Pinecone, pgvector, Chroma. Anchor: named providers and docs links.
14. Tools, MCP (Model Context Protocol), workflows and agents: prefer starting with workflows; add autonomy only when it buys something; study MCP, Anthropic's tool use/skills, Hugging Face MCP course, LangGraph, LlamaIndex workflows, and 12-Factor Agents checklist. Anchor: MCP references and 'Most teams should start with a workflow' recommendation.
15. Evaluations, observability and harnesses are essential before production: learn golden datasets, rule-based checks, LLM-as-judge, regression testing, traces/spans, prompt versioning, error analysis, offline evaluations, online monitoring, and harness design. Anchor: Hamel Husain 'Your AI Product Needs Evals', LangSmith, Ragas, Arize Phoenix, and Harness Engineering references.
16. Fine-tuning matters but should come after establishing baselines and evals; recommended fine-tuning resources include Hugging Face smol course, OpenAI model optimization, PEFT docs, and practitioner's how-tos. Anchor: advice 'Only fine-tune after you understand the baseline'.
17. Multimodal, vision, document understanding, voice and realtime APIs: Anthropic Vision, OpenAI vision guide, Google Gemini multimodal, Docling, DeepLearning.AI document AI, ElevenLabs, Deepgram, OpenAI Realtime API, Gemini Live API, Pipecat, LiveKit Agents. Anchor: named APIs and tools.
18. Deployment and inference options include Ollama and LM Studio (local), vLLM and Text Generation Inference (serving), llama.cpp (edge/CPU), Modal (serverless GPU), BentoML LLM Inference Handbook, LiteLLM, OpenRouter. Anchor: named deployment tools and the expectation to justify API vs open-weight decisions.
19. AI coding agents and agent-native editors are now common tools for engineers but should not replace thinking; recommended tools include Claude Code, Cursor, GitHub Copilot, Codex CLI, Gemini CLI, Windsurf. Anchor: 'pick one coding agent and commit to it for a month' rule of thumb.
20. AI safety, security, and guardrails are mandatory when systems touch web, tools, private data or external actions; learn prompt injection, system prompt leakage, tool permissions, excessive agency risks, red teaming, governance; resources include OWASP GenAI Top 10 2025, NIST AI RMF, OpenAI Safety Evaluations Hub, Simon Willison 'Lethal Trifecta' and prompt-injection design patterns. Anchor: named frameworks and articles.
21. Communities, newsletters, podcasts and people to follow: Towards AI Discord, Learn AI Together, Hugging Face/LangChain/LlamaIndex Discords, newsletters like Towards AI, Last Week in AI, The Batch, Decoding AI, podcasts like What's AI, Latent Space; people: Louis-François Bouchard, Andrew Ng, swyx, Harrison Chase, Simon Willison, Hamel Husain, Jason Liu, Andrej Karpathy, Lilian Weng, Yann LeCun, etc. Anchor: named communities and people list.
22. To find AI engineering jobs: ship 2–4 public, small-but-serious projects with READMEs explaining architecture, cost/latency tradeoffs, failure modes, tests and at least one evaluation dataset; show traces/monitoring when relevant and demonstrate judgment in choosing between prompting, RAG, fine-tuning, workflows and agents. Anchor: explicit job-hunting checklist and 'Ship two to four public projects'.
23. The guide exists as an always-updated GitHub repo 'louisfb01/start-ai-engineering' maintained by the author; most resources are free or clearly labeled paid and some links are affiliate links. Anchor: GitHub repo link and maintainer credit.

Delivery beats (6):
1. AI engineering is about building reliable systems around foundation models, not just prompting or demos.  
Anchor: phrase 'AI engineering is the applied skill of taking foundation models and turning them into useful, reliable systems'  
bridge_to: why judgment matters
2. The hireable skill is judgment: choose between prompting, RAG, fine-tuning, workflows or agents and prove the system works.  
Anchor: quote 'The valuable skill companies pay for is judgment'  
bridge_to: the recommended stepwise learning path
3. Follow a stepwise learning path: watch foundational videos, pick one course and framework and read docs, read 1–2 books, optionally take applied courses, build 2–3 projects, then add evals/monitoring before production.  
Anchor: the six-step learning path list  
bridge_to: concrete beginner resources
4. If you lack coding background, learn Python first (learnpython.org, DeepLearning.AI 'AI Python for Beginners'), then commit to one course and one framework (Hugging Face LLM Course, Anthropic Academy, LangChain Academy).  
Anchor: named beginner Python and course resources  
bridge_to: project and practice recommendations
5. Practice by shipping small, real projects that include evals and observability, e.g., document QA with citations, customer support workflow with tool calls, or a multimodal invoice parser; always answer why each architectural choice was made.  
Anchor: enumerated project suggestions and 'answer why' checklist  
bridge_to: RAG, prompting and tooling specifics
6. Learn prompting, RAG/context engineering, agents, MCP, and safety: structured outputs and prompt-as-contract, chunking/embeddings/reranking for RAG, MCP/tool schemas for agents, and OWASP/NIST-level safety guardrails before production.  
Anchor: combined reference to OpenAI Prompt Guide, LlamaIndex RAG docs, MCP docs, and OWASP GenAI Top 10

Named concepts and entities:
Louis-François Bouchard, What's AI, Towards AI (Academy and publication), GitHub start-ai-engineering repo, GPT, Claude, Gemini, Llama, Mistral, Qwen, DeepSeek, transformers, tokens, embeddings, context window, RAG, reranker, tool call, agent, evals, hallucination, Hugging Face LLM Course, Anthropic Academy, LangChain Academy, DeepLearning.AI courses, LlamaIndex, Pinecone, Qdrant, Weaviate, LanceDB, pgvector, Chroma, Model Context Protocol (MCP), LangGraph, LangChain, Anthropic Skills, 12-Factor Agents, Hamel Husain, Simon Willison, Andrej Karpathy, Lilian Weng, Simon Willison 'Lethal Trifecta', OWASP GenAI Top 10, NIST AI Risk Management Framework, OpenAI Prompt Engineering Guide, OpenAI Realtime API, ElevenLabs, Deepgram, Ollama, vLLM, Text Generation Inference, llama.cpp, Modal, BentoML, Claude Code, Cursor, GitHub Copilot, Codex, Gemini CLI, Guardrails AI, LangSmith, Ragas, Arize Phoenix
