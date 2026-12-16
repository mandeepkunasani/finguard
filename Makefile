.PHONY: up down logs test test-frontend integration reset
up:            ## build and start the full stack
	docker compose up -d --build
down:
	docker compose down
logs:
	docker compose logs -f api worker
test:          ## backend unit/API tests (no services needed)
	cd backend && pytest
test-frontend:
	cd frontend && npm test
integration:   ## tests against the running compose stack
	docker compose exec -e INTEGRATION=1 -e API_URL=http://localhost:8000/api api pytest tests/integration -q
reset:         ## delete all data volumes
	docker compose down -v
