# --- Local dev ---

.PHONY: build up down logs pipeline

build:  ## Build images for local dev
	docker compose build

up:  ## Start all services locally
	docker compose up -d

down:  ## Stop all services
	docker compose down

logs:  ## Tail logs for all services
	docker compose logs -f

pipeline:  ## Run pipeline locally
	docker compose --profile pipeline run --rm pipeline

# --- Helpers ---

.PHONY: help

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

.DEFAULT_GOAL := help
