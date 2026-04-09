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

build:  ## Build images for local dev
	docker compose build

up:  ## Start all services locally
	docker compose up -d

down:  ## Stop all services
	docker compose down

logs:  ## Tail logs for all services
	docker compose logs -f

dev:  ## Run frontend + agent with Kokoro TTS via SSH tunnel to server

	@-lsof -ti tcp:$(TTS_LOCAL_PORT) | xargs kill 2>/dev/null && \
	  echo "Killed existing process on port $(TTS_LOCAL_PORT)" || true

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

	uv run poe frontend & uv run poe agent dev & wait

	@echo "Closing SSH tunnel on port $(TTS_LOCAL_PORT)…"
	@-lsof -ti tcp:$(TTS_LOCAL_PORT) -sTCP:LISTEN | xargs kill 2>/dev/null

tunnel:  ## SSH tunnel to remote services (datasette, dozzle, dagster, or all)
	uv run poe tunnel $(or $(target),all)

# --- Helpers ---

.PHONY: help

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | sort | \
	  awk 'BEGIN {FS = ":.*## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

.DEFAULT_GOAL := help
