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

build:  ## Build images for local dev
	docker compose build

up:  ## Start all services locally
	docker compose up -d

down:  ## Stop all services
	docker compose down

logs:  ## Tail logs for all services
	docker compose logs -f

dev:  ## Run frontend + agent against remote Kokoro TTS (SSH tunnel) + remote fetcher (Tailscale).
	@if [ -z "$(TAILNET_HOST)" ]; then \
	  echo "ERROR: TAILNET_HOST not set in .env.deploy — required for fetcher routing"; exit 1; fi

	@-lsof -ti tcp:$(TTS_LOCAL_PORT) -sTCP:LISTEN | xargs kill 2>/dev/null
	@echo "Opening SSH tunnel $(_SSH_TARGET):$(TTS_REMOTE_PORT) \
	  → localhost:$(TTS_LOCAL_PORT)…"
	@ssh -f -N -L $(TTS_LOCAL_PORT):127.0.0.1:$(TTS_REMOTE_PORT) \
	  $(_SSH_ID) $(_SSH_TARGET)

	@echo "Waiting for Kokoro TTS to be ready…"
	@timeout=30; elapsed=0; \
	 while ! curl -sf http://localhost:$(TTS_LOCAL_PORT)/v1/audio/voices > /dev/null 2>&1; do \
	   elapsed=$$((elapsed + 1)); \
	   if [ $$elapsed -ge $$timeout ]; then echo \
				  "ERROR: Kokoro TTS not reachable after $${timeout}s"; exit 1; fi; \
	   sleep 1; \
	 done
	@echo "Kokoro TTS ready."

	@echo "Checking remote fetcher at $(FETCHER_REMOTE_URL)/healthz…"
	@curl -sf $(FETCHER_REMOTE_URL)/healthz > /dev/null || { \
	  echo "ERROR: fetcher not reachable at $(FETCHER_REMOTE_URL)/healthz — is TAILNET_HOST set in .env.deploy and the Tailnet up?"; exit 1; }
	@echo "Remote fetcher ready."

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
