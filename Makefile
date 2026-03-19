# --- Local dev ---

.PHONY: build up down logs pipeline dev

build:  ## Build images for local dev
	docker compose build

up:  ## Start all services locally
	docker compose up -d

down:  ## Stop all services
	docker compose down

logs:  ## Tail logs for all services
	docker compose logs -f

dev:  ## Run frontend, agent, and Kokoro TTS in dev mode
	docker compose --profile tts up -d kokoro-tts
	@echo "Waiting for Kokoro TTS to be ready..."
	@until curl -sf http://localhost:8880/v1/audio/voices > /dev/null 2>&1; do sleep 1; done
	@echo "Kokoro TTS ready."
	uv run poe frontend & uv run poe agent dev & wait
	docker compose --profile tts stop kokoro-tts

pipeline:  ## Run pipeline locally
	docker compose --profile pipeline run --rm pipeline

# --- Helpers ---

.PHONY: help

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | sort | \
	  awk 'BEGIN {FS = ":.*## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

.DEFAULT_GOAL := help
