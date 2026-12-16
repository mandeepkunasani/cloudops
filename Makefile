.PHONY: up down logs test kind-up kind-down chaos-errors chaos-reset
up:            ## build & start the whole local stack
	docker compose up -d --build
up-kind:       ## start with the local kind cluster attached
	docker compose -f docker-compose.yml -f docker-compose.kind.yml up -d --build
down:
	docker compose down
logs:
	docker compose logs -f backend
test:          ## backend tests (SQLite, no services needed)
	cd backend && python3 -m pytest -q
kind-up:
	./scripts/kind-up.sh
kind-down:
	./scripts/kind-down.sh
chaos-errors:
	./scripts/demo-chaos.sh errors
chaos-reset:
	./scripts/demo-chaos.sh reset
