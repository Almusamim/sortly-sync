# ============================================================
# Sortly Sync - Makefile
# ============================================================
# Easy commands for managing the sync service
# ============================================================

.PHONY: help start stop restart status sync dashboard logs test setup clean

# Default target
help:
	@echo ""
	@echo "Sortly Inventory Sync"
	@echo "====================="
	@echo ""
	@echo "Setup:"
	@echo "  make setup      - Initial setup (copy config templates)"
	@echo "  make start      - Start all services"
	@echo "  make stop       - Stop all services"
	@echo "  make restart    - Restart all services"
	@echo ""
	@echo "Operations:"
	@echo "  make sync       - Run sync now"
	@echo "  make sync-dry   - Dry run (preview only)"
	@echo "  make status     - Show current status"
	@echo "  make dashboard  - Open live dashboard"
	@echo "  make stores     - Show per-store status"
	@echo "  make history    - Show sync history"
	@echo ""
	@echo "Maintenance:"
	@echo "  make logs       - View all logs"
	@echo "  make logs-sync  - View sync logs"
	@echo "  make logs-health- View health logs"
	@echo "  make test       - Test configuration"
	@echo "  make shell      - Open shell in app container"
	@echo "  make clean      - Remove containers and volumes"
	@echo ""

# ──────────────────────────────────────────────────────────
# Setup
# ──────────────────────────────────────────────────────────

setup:
	@echo "Setting up Sortly Sync..."
	@mkdir -p config data/mdf logs/runs
	@test -f config/.env || cp config/.env.sample config/.env
	@test -f config/config.json || cp config/config.sample.json config/config.json
	@echo ""
	@echo "✓ Setup complete!"
	@echo ""
	@echo "Next steps:"
	@echo "1. Edit config/.env with your API tokens"
	@echo "2. Edit config/config.json with your store mappings"
	@echo "3. Put your .mdf files in data/mdf/"
	@echo "4. Run: make start"
	@echo ""

# ──────────────────────────────────────────────────────────
# Service Management
# ──────────────────────────────────────────────────────────

start:
	@echo "Starting services..."
	docker-compose up -d
	@echo "✓ Services started"
	@echo "  Run 'make status' to check"

stop:
	@echo "Stopping services..."
	docker-compose down
	@echo "✓ Services stopped"

restart:
	@echo "Restarting services..."
	docker-compose restart
	@echo "✓ Services restarted"

# ──────────────────────────────────────────────────────────
# Sync Operations
# ──────────────────────────────────────────────────────────

sync:
	docker-compose exec app python cli.py sync

sync-dry:
	docker-compose exec app python cli.py sync --dry-run

sync-store:
	@read -p "Store name: " store; \
	docker-compose exec app python cli.py sync --store $$store

# ──────────────────────────────────────────────────────────
# Status & Monitoring
# ──────────────────────────────────────────────────────────

status:
	docker-compose exec app python cli.py status

dashboard:
	docker-compose exec app python cli.py dashboard --watch

stores:
	docker-compose exec app python cli.py stores

history:
	docker-compose exec app python cli.py history

health:
	docker-compose exec app python healthcheck.py

# ──────────────────────────────────────────────────────────
# Logs
# ──────────────────────────────────────────────────────────

logs:
	docker-compose logs -f

logs-sync:
	docker-compose logs -f scheduler

logs-health:
	docker-compose logs -f healthcheck

logs-sql:
	docker-compose logs -f sqlserver

# ──────────────────────────────────────────────────────────
# Testing & Development
# ──────────────────────────────────────────────────────────

test:
	docker-compose exec app python cli.py test

shell:
	docker-compose exec app /bin/bash

sql:
	docker-compose exec sqlserver /opt/mssql-tools18/bin/sqlcmd -S localhost -U sa -P "$$DB_PASSWORD" -C

# ──────────────────────────────────────────────────────────
# Cleanup
# ──────────────────────────────────────────────────────────

clean:
	@echo "This will remove all containers and volumes."
	@read -p "Are you sure? [y/N] " confirm; \
	if [ "$$confirm" = "y" ]; then \
		docker-compose down -v; \
		echo "✓ Cleaned up"; \
	fi

clean-logs:
	rm -f logs/*.log logs/runs/*.json
	@echo "✓ Logs cleaned"
