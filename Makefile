# Shortcuts for the commands documented in README.md (each target is a plain docker compose call).
N ?= 4
START ?= 1
SUFFIX ?=
COUNT ?= 32
VIDEO_DIR ?= videos
PROFILE ?= sub
CHANNELS ?= 8,16,24,32

.PHONY: up up32 down logs ps seed test lint chaos bench mediamtx-config substreams

up:  ## build and start the whole stack
	docker compose up -d --build

up32:  ## build, start, make the sub-streams and register 32 cameras on them (640x360)
	docker compose up -d --build --wait
	$(MAKE) substreams
	$(MAKE) seed N=32 SUFFIX=_sub

down:  ## stop the stack (the database volume is kept)
	docker compose down

logs:
	docker compose logs -f --tail=100

ps:
	docker compose ps

seed:  ## register N simulated cameras through the REST API (default 4; SUFFIX=_sub: sub-streams)
	docker compose exec backend python scripts/seed.py --start $(START) --count $(N) --suffix "$(SUFFIX)"

test:
	docker compose exec backend pytest

lint:
	docker compose exec backend ruff check --no-cache .

chaos:  ## break streams on purpose, measure detection/recovery -> docs/results/chaos.md
	python3 scripts/chaos.py

bench:  ## N cameras with one viewer each (PROFILE=main|sub CHANNELS=...) -> docs/results/
	docker compose run --rm --no-deps --user "$$(id -u):$$(id -g)" \
		-v "$$(pwd)/docs/results:/results" backend \
		python scripts/bench.py --profile $(PROFILE) --channels $(CHANNELS) \
		--out /results/bench-$(PROFILE).md

mediamtx-config:  ## regenerate rtsp-sim/mediamtx.yml for COUNT cameras
	python3 scripts/gen_mediamtx.py --videos $(VIDEO_DIR) --count $(COUNT)

substreams:  ## make the 640x360 sub-stream copies (videos/sub/), with the backend image's ffmpeg
	docker compose run --rm --no-deps --user "$$(id -u):$$(id -g)" \
		-v "$$(pwd)/$(VIDEO_DIR):/videos" -v "$$(pwd)/scripts:/scripts:ro" \
		backend bash /scripts/make_substreams.sh /videos
