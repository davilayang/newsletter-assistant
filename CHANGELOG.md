# Changelog

All notable changes to this project will be documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Added
- Context compression for voice agent sessions — older conversation turns are automatically compressed via sub-agent LLM call when context exceeds ~4K tokens (#162)
- `sub_agent.py` — reusable standalone LLM call helper for processing content outside the main ChatContext (#162)
- `on_user_turn_completed` hook on `NewsletterAssistant` with structured logging (before/after chars, tokens saved, compression ratio) (#162)

### Removed
- `set_preference` tool — user preferences feature was unused and added unnecessary tokens to every LLM call (#161)
- Preferences injection from `build_chat_context` in `memory.py` (#161)
- "User preferences" instruction block from system prompt template (#161)

### Changed
- Reorder `build_chat_context`: session summaries now come before timestamp for better provider-level prefix cache hits (#161)

## [2025-04-16]

### Added
- Stream resilience: survive page refresh during research panel sessions (#159)

### Fixed
- Gemini tool progress: use correct `tool_use`/`tool_result` event types (#160)

## [2025-04-15]

### Changed
- Collapse provider toggle to initials on mobile (#158)

### Fixed
- Add Gemini CLI to frontend Docker image (#157)
- Fix permission denied for `/app/.nicegui` in frontend container (#156)
- Increase NiceGUI reconnect timeout to 30s for mobile resilience (#155)
- Fix migration: convert role during INSERT, not UPDATE on old table (#154)

## [2025-04-14]

### Added
- Gemini CLI toggle for research panel (#152)
- Provider column to research sessions table (#153)
- Web research toggle (WebSearch, WebFetch) (#150)

### Changed
- Compact markdown tables: smaller font, capped cell width, horizontal scroll (#151)
- Style markdown tables: inherit font size, add borders and header bg (#147)
- Use NiceGUI date picker and update quick reply chips (#148)
- Extract shared UI helpers to reduce duplication (Phase 1) (#144)
- Apply scrollbar padding and dvh to research chat scroll area (#143)

### Fixed
- Fetch YouTube metadata via oEmbed; unify fetcher return type to FetchResult (#149)
