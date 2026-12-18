.PHONY: install api check check-api check-workflows verify-smoke land dev dev-backend dev-frontend import-legacy backup refresh refresh-spx refresh-fundamentals backfill-macro-history seed start serve serve-install serve-restart serve-uninstall schedule-install schedule-uninstall systemd-render systemd-install systemd-restart systemd-uninstall sidecar-install digest-dry-run deploy

BACKEND := cd backend && uv run
FRONTEND := cd frontend && npm run --silent

install:
	cd backend && uv sync
	cd frontend && npm ci

# Regenerate openapi.json and the frontend types from the backend models.
api:
	$(BACKEND) python -m scripts.export_openapi
	$(FRONTEND) gen:api

# Fail when openapi.json or the generated types are stale relative to the backend.
check-api:
	@tmp=$$(mktemp -d); \
	(cd backend && uv run python -c "import json; from app.main import app; print(json.dumps(app.openapi(), indent=2, ensure_ascii=False))") > $$tmp/openapi.json && \
	(cd frontend && npx --no-install openapi-typescript $$tmp/openapi.json -o $$tmp/schema.d.ts >/dev/null) && \
	cmp -s $$tmp/openapi.json openapi.json && cmp -s $$tmp/schema.d.ts frontend/src/api/schema.d.ts \
	|| { echo "API contract is stale: run 'make api'"; exit 1; }

# Validate GitHub Actions workflow YAML syntax, structure, and validator self-tests.
check-workflows:
	node scripts/check_workflows_yaml.mjs
	node --test scripts/check_workflows_yaml.test.mjs

check:
	$(MAKE) --no-print-directory check-workflows
	$(BACKEND) ruff check .
	$(BACKEND) ruff format --check .
	$(BACKEND) pytest -n auto --dist loadscope -m "not slow" -k "not perf_gate" -q
	$(BACKEND) pytest -m "not slow" -k "perf_gate" -q
	$(MAKE) --no-print-directory check-api
	$(FRONTEND) typecheck
	$(FRONTEND) test
	$(FRONTEND) build

# Run offline isolated verification smoke (non-4200 port + synthetic disposable DB).
verify-smoke:
	./scripts/verify-smoke.sh

# Mechanically land a verified branch into main per main:tier-map.yaml (`make land BRANCH=... STAGE=...`).
land:
	uv run --project backend python scripts/land.py \
		--branch "$(BRANCH)" \
		$(if $(APPROVE),--approve-patch-id "$(APPROVE)",) \
		$(if $(AUDIT),--audit "$(AUDIT)",) \
		$(if $(AUTHOR_TIER),--author-tier "$(AUTHOR_TIER)",) \
		$(if $(STAGE),--stage "$(STAGE)",) \
		$(if $(DRY_RUN),--dry-run,)

# One-time read-only import of the old project's daily bars.
import-legacy: backup
	$(BACKEND) python -m scripts.import_legacy

# Refresh daily bars from FMP (with Longbridge fallback): `make refresh`, `make refresh SOURCE=longbridge`, or `make refresh SYMBOLS="MU SPX"`.
refresh:
	cd backend && uv run --env-file ../.env python -m scripts.refresh $(if $(SOURCE),--source $(SOURCE),) $(SYMBOLS)

# Incrementally refresh all SPX constituents + custom tech baskets for the momentum board.
# Pass SOURCE=longbridge to bypass FMP directly when rate-limited (e.g. `make refresh-spx SOURCE=longbridge`).
refresh-spx:
	cd backend && uv run --env-file ../.env python -m scripts.refresh --spx $(if $(SOURCE),--source $(SOURCE),)

# On-demand refresh of fundamentals & consensus estimate snapshots for the stateless valuation studio.
refresh-fundamentals:
	cd backend && uv run --env-file ../.env python -m scripts.refresh --fundamentals $(if $(FORCE),--force,) $(SYMBOLS)

# Zero-splice pre-2010 macro/index historical backfill (append-only < min stored date).
# Optional: START=1990-01-01 SYMBOLS="SPX NDX" CSV_DIR=/path/to/csvs
backfill-macro-history:
	cd backend && uv run --env-file ../.env python -m scripts.backfill_macro $(if $(START),--start $(START),) $(if $(SYMBOLS),--symbols $(SYMBOLS),) $(if $(CSV_DIR),--csv-dir $(CSV_DIR),) $(if $(SKIP_FMP),--skip-fmp,) $(if $(SKIP_FRED),--skip-fred,)

# First run: fixed index/XL sections plus initial holdings and watch lists.
seed:
	$(BACKEND) python -m scripts.seed_watchlist

# Daily refresh via launchd (Tue-Sat 07:00 local). Missed runs while asleep run once on wake.
PLIST := $(HOME)/Library/LaunchAgents/com.tradingboard.refresh.plist
schedule-install:
	@mkdir -p $(HOME)/Library/LaunchAgents data/logs
	@sed -e "s#__REPO__#$(CURDIR)#" -e "s#__PATH__#$(dir $(shell command -v uv)):$(dir $(shell command -v node)):/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin#" \
		ops/launchd/com.tradingboard.refresh.plist > $(PLIST)
	@plutil -lint $(PLIST)
	-@launchctl bootout gui/$$(id -u) $(PLIST) 2>/dev/null
	launchctl bootstrap gui/$$(id -u) $(PLIST)
	@echo "installed; logs in data/logs/refresh.log"

schedule-uninstall:
	-launchctl bootout gui/$$(id -u) $(PLIST)
	rm -f $(PLIST)

# Copy the database to data/backups/<timestamp>.sqlite before risky changes.
backup:
	@mkdir -p data/backups
	@if [ -f data/tradingboard.sqlite ]; then \
		sqlite3 data/tradingboard.sqlite ".backup data/backups/$$(date +%Y%m%d-%H%M%S).sqlite" && echo "backup written"; \
	else echo "no database yet, nothing to back up"; fi

# Daily use: build the frontend and serve app and API together on http://127.0.0.1:4200.
start:
	$(FRONTEND) build
	$(MAKE) --no-print-directory serve

serve:
	cd backend && uv run --env-file ../.env uvicorn app.main:app --host 127.0.0.1 --port 4200

# Keep the app running on 4200 via launchd: starts at login, restarts on exit. It serves the
# checked-out code, so run `make serve-restart` after switching branches or pulling.
SERVER_PLIST := $(HOME)/Library/LaunchAgents/com.tradingboard.server.plist
serve-install:
	$(FRONTEND) build
	@mkdir -p $(HOME)/Library/LaunchAgents data/logs
	@sed -e "s#__REPO__#$(CURDIR)#" -e "s#__PATH__#$(dir $(shell command -v uv)):$(dir $(shell command -v node)):/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin#" \
		ops/launchd/com.tradingboard.server.plist > $(SERVER_PLIST)
	@plutil -lint $(SERVER_PLIST)
	-@launchctl bootout gui/$$(id -u) $(SERVER_PLIST) 2>/dev/null
	launchctl bootstrap gui/$$(id -u) $(SERVER_PLIST)
	@echo "serving http://127.0.0.1:4200; logs in data/logs/server.log"

serve-restart:
	$(FRONTEND) build
	launchctl kickstart -k gui/$$(id -u)/com.tradingboard.server

serve-uninstall:
	-launchctl bootout gui/$$(id -u) $(SERVER_PLIST)
	rm -f $(SERVER_PLIST)

# Linux deployment via systemd (Ubuntu 24.04+): render, install, restart, uninstall.
SYSTEMD_OUT ?= data/systemd
SYSTEMD_DIR ?= /etc/systemd/system
SYSTEMD_USER ?= $(shell id -un)
SYSTEMD_PATH ?= $(patsubst %/,%,$(dir $(shell command -v uv 2>/dev/null || echo /usr/local/bin/uv))):$(patsubst %/,%,$(dir $(shell command -v node 2>/dev/null || echo /usr/local/bin/node))):$(patsubst %/,%,$(dir $(shell command -v longbridge 2>/dev/null || echo /usr/local/bin/longbridge))):/usr/local/bin:/usr/bin:/bin

systemd-render:
	@mkdir -p $(SYSTEMD_OUT)
	@sed -e "s#__REPO__#$(CURDIR)#g" -e "s#__USER__#$(SYSTEMD_USER)#g" -e "s#__PATH__#$(SYSTEMD_PATH)#g" \
		ops/systemd/tradingboard-server.service.tmpl > $(SYSTEMD_OUT)/tradingboard-server.service
	@sed -e "s#__REPO__#$(CURDIR)#g" -e "s#__USER__#$(SYSTEMD_USER)#g" -e "s#__PATH__#$(SYSTEMD_PATH)#g" \
		ops/systemd/tradingboard-refresh.service.tmpl > $(SYSTEMD_OUT)/tradingboard-refresh.service
	@cp ops/systemd/tradingboard-refresh.timer $(SYSTEMD_OUT)/tradingboard-refresh.timer
	@sed -e "s#__REPO__#$(CURDIR)#g" -e "s#__USER__#$(SYSTEMD_USER)#g" -e "s#__PATH__#$(SYSTEMD_PATH)#g" \
		ops/systemd/tradingboard-refresh-catchup.service.tmpl > $(SYSTEMD_OUT)/tradingboard-refresh-catchup.service
	@cp ops/systemd/tradingboard-refresh-catchup.timer $(SYSTEMD_OUT)/tradingboard-refresh-catchup.timer
	@sed -e "s#__REPO__#$(CURDIR)#g" -e "s#__USER__#$(SYSTEMD_USER)#g" -e "s#__PATH__#$(SYSTEMD_PATH)#g" \
		ops/systemd/tradingboard-refresh-weekly.service.tmpl > $(SYSTEMD_OUT)/tradingboard-refresh-weekly.service
	@cp ops/systemd/tradingboard-refresh-weekly.timer $(SYSTEMD_OUT)/tradingboard-refresh-weekly.timer
	@echo "rendered systemd units to $(SYSTEMD_OUT)/"

systemd-install: systemd-render
	@mkdir -p data/logs data/backups
	@chmod +x ops/systemd/refresh-job.sh scripts/deploy-linux.sh
	sudo install -m 0644 $(SYSTEMD_OUT)/tradingboard-server.service $(SYSTEMD_DIR)/tradingboard-server.service
	sudo install -m 0644 $(SYSTEMD_OUT)/tradingboard-refresh.service $(SYSTEMD_DIR)/tradingboard-refresh.service
	sudo install -m 0644 $(SYSTEMD_OUT)/tradingboard-refresh.timer $(SYSTEMD_DIR)/tradingboard-refresh.timer
	sudo install -m 0644 $(SYSTEMD_OUT)/tradingboard-refresh-catchup.service $(SYSTEMD_DIR)/tradingboard-refresh-catchup.service
	sudo install -m 0644 $(SYSTEMD_OUT)/tradingboard-refresh-catchup.timer $(SYSTEMD_DIR)/tradingboard-refresh-catchup.timer
	sudo install -m 0644 $(SYSTEMD_OUT)/tradingboard-refresh-weekly.service $(SYSTEMD_DIR)/tradingboard-refresh-weekly.service
	sudo install -m 0644 $(SYSTEMD_OUT)/tradingboard-refresh-weekly.timer $(SYSTEMD_DIR)/tradingboard-refresh-weekly.timer
	sudo systemctl daemon-reload
	sudo systemctl enable --now tradingboard-server.service tradingboard-refresh.timer tradingboard-refresh-catchup.timer tradingboard-refresh-weekly.timer
	@echo "installed systemd units; logs in data/logs/{server,refresh}.log"

systemd-restart:
	$(FRONTEND) build
	sudo systemctl restart tradingboard-server.service

systemd-uninstall:
	-sudo systemctl disable --now tradingboard-server.service tradingboard-refresh.timer tradingboard-refresh-catchup.timer tradingboard-refresh-weekly.timer
	sudo rm -f $(SYSTEMD_DIR)/tradingboard-server.service $(SYSTEMD_DIR)/tradingboard-refresh.service $(SYSTEMD_DIR)/tradingboard-refresh.timer $(SYSTEMD_DIR)/tradingboard-refresh-catchup.service $(SYSTEMD_DIR)/tradingboard-refresh-catchup.timer $(SYSTEMD_DIR)/tradingboard-refresh-weekly.service $(SYSTEMD_DIR)/tradingboard-refresh-weekly.timer
	sudo systemctl daemon-reload

# Install isolated DeepSeek Sidecar (optional: WITH_CADDY=1 WITH_DIGEST=1 STATE_DIR=... DRY_RUN=1).
sidecar-install:
	@chmod +x scripts/install-sidecar-linux.sh
	./scripts/install-sidecar-linux.sh \
		$(if $(filter 1 true yes,$(WITH_CADDY)),--with-caddy,) \
		$(if $(filter 1 true yes,$(WITH_DIGEST)),--with-digest,) \
		$(if $(STATE_DIR),--state-dir "$(STATE_DIR)",) \
		$(if $(filter 1 true yes,$(DRY_RUN)),--render-only,)

# Preview the pre-market War-Room morning digest locally without sending SMTP email.
digest-dry-run:
	PYTHONPATH="$(CURDIR)" uv run --project backend --no-sync python -m sidecar.notifier --mode morning --dry-run \
		$(if $(TB_API_URL),--tb-url "$(TB_API_URL)",) \
		$(if $(TB_SIDECAR_URL),--sidecar-url "$(TB_SIDECAR_URL)",)

# Deploy latest origin/main to a remote Linux host via its guarded scripts/deploy-linux.sh.
# Never hardcode hostnames or IPs in Git: pass TB_DEPLOY_HOST=<ssh-alias> (optional TB_DEPLOY_DIR, TB_SSH_OPTS).
TB_DEPLOY_DIR ?= tradingboard
TB_SSH_OPTS ?=
deploy:
	@if [ -z "$(TB_DEPLOY_HOST)" ]; then \
		echo "error: TB_DEPLOY_HOST is required (e.g. 'TB_DEPLOY_HOST=my-tb-vm make deploy')" >&2; \
		exit 2; \
	fi
	@if [ -z "$(TB_DEPLOY_DIR)" ]; then \
		echo "error: TB_DEPLOY_DIR must not be empty" >&2; \
		exit 2; \
	fi
	@case "$(TB_DEPLOY_DIR)" in \
		*[!A-Za-z0-9._/~-]*) echo "error: TB_DEPLOY_DIR contains unsafe characters" >&2; exit 2 ;; \
	esac
	ssh $(TB_SSH_OPTS) "$(TB_DEPLOY_HOST)" "bash -lc 'cd -- $(TB_DEPLOY_DIR) && ./scripts/deploy-linux.sh'"

dev:
	$(MAKE) -j2 dev-backend dev-frontend

dev-backend:
	cd backend && uv run --env-file ../.env uvicorn app.main:app --reload --port 8000

dev-frontend:
	$(FRONTEND) dev
