# Shortcuts for the commands documented in README.md (each target is a plain docker compose call).
N ?= 4
COUNT ?= 32
VIDEO_DIR ?= videos

.PHONY: up down logs ps seed test lint chaos mediamtx-config

up:  ## build and start the whole stack
	docker compose up -d --build

down:  ## stop the stack (the database volume is kept)
	docker compose down

logs:
	docker compose logs -f --tail=100

ps:
	docker compose ps

seed:  ## register N simulated cameras through the REST API (default 4)
	docker compose exec backend python scripts/seed.py --count $(N)

test:
	docker compose exec backend pytest

lint:
	docker compose exec backend ruff check --no-cache .

chaos:  ## break streams on purpose, measure detection/recovery -> docs/results/chaos.md
	python3 scripts/chaos.py

mediamtx-config:  ## regenerate rtsp-sim/mediamtx.yml for COUNT cameras
	python3 scripts/gen_mediamtx.py --videos $(VIDEO_DIR) --count $(COUNT)
