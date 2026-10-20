---
content_id: kp_queue::3dfd130d-6131-80a1-8824-c1c2ed856468
title: "OKF Is More Than Markdown: Portable Knowledge for AI Agents"
source: sessions.db tool_calls id=1336, session newsletter-23516529ebcb, 2026-09-22
captured: 2026-10-20
---
Speakers and author:
Vincent (author, independent writer), published on Medium

Structure:
one throughline - the article builds a single argument that Google Open Knowledge Format (OKF) is a lightweight, vendor-neutral packaging convention for organizational knowledge that becomes valuable when treated as a shared artifact for agents and humans, not merely 'Markdown with YAML'.

Core idea:
OKF's value is its role as a portable, interoperable artifact that standardizes how knowledge is packaged and exchanged between producers and consumers (humans, agents, tools), enabling progressive disclosure, provenance and attestation, and integration with retrieval patterns like RAG rather than replacing them.

Load bearing claims (18):
1. An OKF Knowledge Bundle is essentially a directory of Markdown files with optional YAML frontmatter; files become Concepts and a Concept ID is derived from the file path (Anchor: example file tree with index.md and concept files).
2. The important innovation of OKF is not that it uses Markdown and YAML but that it defines a shared artifact format that separates producers and consumers, enabling different systems (LLMs, search engines, websites, knowledge tools) to interoperate without adopting the same platform (Anchor: quote: "What’s missing is a format, not another service.").
3. OKF reserves index.md files for directory listings and progressive disclosure, letting agents explore hierarchies one level at a time instead of loading entire bundles into context (Anchor: progressive disclosure navigation: bundle -> index.md -> policies/index.md -> refund-eligibility.md).
4. Normal Markdown links allow making the knowledge graph-shaped rather than strictly tree-shaped, so concepts can reference each other beyond directory hierarchy (Anchor: linking Order Lifecycle from refund policy using ../orders/order-lifecycle.md).
5. OKF is complementary to RAG: RAG answers 'how do I find relevant knowledge' while OKF answers 'how is that knowledge represented, organized, and exchanged'; they can be combined such that retrieval finds OKF concepts which are then read and navigated (Anchor: diagram showing vector/hybrid search -> find OKF concept -> follow indexes/links).
6. Agent Skills and OKF serve different purposes: Skills define 'how to do something' (workflows) while OKF provides the domain knowledge the skill may consult; they fit together naturally (Anchor: customer-support-skill example with references to commerce-knowledge bundle).
7. A practically valuable OKF use case is project-local bundles stored alongside code (e.g., repository knowledge/ with index.md and topic subfolders), enabling coding agents to read code plus domain knowledge to make safer changes and update knowledge together with code (Anchor: storefront example with knowledge/ next to src/).
8. Local project knowledge and central organization-wide knowledge can coexist; OKF artifacts can be consumed locally while a central layer handles discovery, governance and serving (Anchor: local OKF vs central OKF diagram and mention of Google Knowledge Catalog integration).
9. OKF v0.1 intentionally stayed minimal (Markdown + YAML + small conventions) to keep adoption easy (Anchor: statement that simplicity was part of the point).
10. OKF v0.2 introduced provenance, trust, freshness, lifecycle and attestation fields so consumers can know where a Concept came from, who generated it, verification status, and stale_after dates — enabling consumers to treat machine-produced knowledge differently (Anchor: example frontmatter fields: sources, generated.by, generated.at, verified, status: stable, stale_after: 2026-12-31).
11. Type remains the only required frontmatter field in v0.2; trust and lifecycle families are optional so producers can add them when needed without making every concept a large schema (Anchor: explicit note that 'type' remains the only always-required field).
12. v0.2 adds the concept of Attested Computation: sanctioned computations that describe how to compute a metric deterministically and how to verify the receipt, so agents use an approved method rather than improvising queries (Anchor: example: 'approved way to calculate the refund rate' and attested computation receipts).
13. Attested Computation shifts knowledge from 'here is something we know' to 'here is the approved way to establish that something is true', addressing the need for reproducible, verifiable calculations when agents act on knowledge (Anchor: distinction between raw metric and attested computation).
14. OKF intentionally does not prescribe storage, serving, query infrastructure, domain-specific schemas (OpenAPI/Protobuf), or replacement of existing knowledge platforms; it is format-only and interoperable by design (Anchor: repeated statement 'OKF is a format, not a platform' and spec restrictions).
15. A shared format like OKF enables an ecosystem of tools (producers, exporters, consumers) in the same way OpenAPI standardized API descriptions, reducing per-consumer translation work and enabling common tooling (Anchor: OpenAPI analogy and producer/consumer separation).
16. Because agents may create and maintain knowledge, trust signals (provenance, verification, lifecycle) are essential; without them consumers cannot know whether a concept is current or reliable (Anchor: scenario of two concepts generated at different times with different verification).
17. Putting OKF bundles next to projects enables workflows where developers modify code and the knowledge artifact together, letting knowledge evolve with implementation rather than being stale documentation (Anchor: modify code -> product behavior changed -> update knowledge flow diagram).
18. OKF's simplicity (Markdown + YAML + index.md structure) is its strength: the artifact remains usable by humans and machines, and survives changes in the platform serving it (Anchor: repeated point that the artifact does not disappear when the serving platform changes).

Delivery beats (6):
1. The article opens by describing what an OKF bundle looks like in practice — a directory of Markdown files with YAML frontmatter and index.md — and asks why a standard for packaging knowledge matters beyond 'it's just Markdown' [Anchor: example directory tree and sample Refund Eligibility concept] [From claims: 1, 2, 3]
2. It frames the core problem agents face: modern models are powerful but lack domain-specific product and business logic scattered across wikis, runbooks, code, tickets and people's heads, motivating a portable format so agents can get consistent context (Anchor: list of knowledge surfaces and quote 'What’s missing is a format, not another service.') [From claims: 2, 8, 15]
3. The piece explains progressive disclosure via reserved index.md files and linking: agents can navigate hierarchies one level at a time and follow links when relevant, avoiding loading thousands of documents into context at once (Anchor: navigation sequence from bundle root to order-lifecycle.md) [From claims: 3, 4]
4. It situates OKF relative to other patterns: OKF is complementary to RAG and to Agent Skills — RAG handles retrieval, Skills handle workflows, and OKF standardizes representation so retrieval can return interoperable Concepts and Skills can consult that knowledge (Anchor: diagram combining vector search -> OKF concepts and customer-support-skill example) [From claims: 5, 6]
5. The article highlights the most practical use-case the author favors: local, repo-adjacent knowledge bundles used by coding agents so code + domain knowledge are read and edited together, enabling safer changes and synchronized documentation (Anchor: storefront repository example with knowledge/ next to src/) [From claims: 7, 18]
6. Finally, it covers the evolution from v0.1 to v0.2: keeping base requirements small while adding provenance, verification, lifecycle, and Attested Computation to let consumers decide trust and to make sanctioned computations verifiable; it reiterates OKF is a format, not a serving system and that format simplicity is its strength (Anchor: v0.2 fields example, attested computation concept, 'type' remains required) [From claims: 9, 10, 11, 12, 13, 14]

Named concepts and entities:
Vincent, Google Open Knowledge Format (OKF), index.md, Knowledge Bundle, Concept ID, YAML frontmatter, progressive disclosure, RAG (retrieval-augmented generation), Agent Skills, Attested Computation, Google Knowledge Catalog, OpenAPI, v0.1, v0.2
