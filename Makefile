# --- Local dev ---

.PHONY: build up down logs dev tunnel

# Load deploy config (HETZNER_SERVER, DEPLOY_TARGET, IDENTITY_FILE, etc.)
-include .env.deploy
export

# Kokoro host port on the server
TTS_REMOTE_PORT ?= 8880
# local port the agent connects to (models.yaml)
TTS_LOCAL_PORT  ?= 3000
_SSH_TARGET     := $(or $(DEPLOY_TARGET),$(HETZNER_SERVER))
_SSH_ID         := $(if $(IDENTITY_FILE),-i $(IDENTITY_FILE))
# Fetcher service URL for `make dev` — derived from TAILNET_HOST in
# .env.deploy. Unset → falls back to FETCHER_URL in .env (the in-cluster
# kp-fetcher:8000 alias, which won't resolve outside docker compose).
FETCHER_REMOTE_URL ?= $(if $(TAILNET_HOST),https://$(TAILNET_HOST)/fetcher)
# Chroma host for `make dev` — the default `chroma` only resolves on the
# kos-network inside docker compose; outside it recall lanes + MCP
# corpus_stats silently degrade to "no results" on connect error.
CHROMA_HOST ?= localhost

build:  ## Build images for local dev
	docker compose build

up:  ## Start all services locally
	docker compose up -d

down:  ## Stop all services
	docker compose down

logs:  ## Tail logs for all services
	docker compose logs -f

dev:  ## Run frontend + agent against remote Kokoro TTS (SSH tunnel) + remote fetcher (Tailscale).
	@bash scripts/prepare-dev.sh

	FETCHER_URL=$(FETCHER_REMOTE_URL) uv run poe frontend & \
	FETCHER_URL=$(FETCHER_REMOTE_URL) uv run poe agent dev & wait

	@echo "Closing SSH tunnel on port $(TTS_LOCAL_PORT)…"
	@-lsof -ti tcp:$(TTS_LOCAL_PORT) -sTCP:LISTEN | xargs kill 2>/dev/null

tunnel:  ## SSH tunnel to all remote services on their own localhost ports
	uv run poe tunnel

# --- Helpers ---

.PHONY: help

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | sort | \
	  awk 'BEGIN {FS = ":.*## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

.DEFAULT_GOAL := help
