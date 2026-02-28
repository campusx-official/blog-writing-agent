.PHONY: api frontend compose-up compose-down

api:
	uvicorn backend_api.main:app --reload --port 8000

frontend:
	cd product_frontend && npm run dev

compose-up:
	docker compose up --build

compose-down:
	docker compose down

