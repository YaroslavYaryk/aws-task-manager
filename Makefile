.PHONY: up down build logs shell migrate revision psql

up:
	docker compose up --build -d

down:
	docker compose down

build:
	docker compose build

logs:
	docker compose logs -f app

shell:
	docker compose exec app bash

# Create a new migration: make revision MSG="add something"
revision:
	docker compose exec app alembic revision --autogenerate -m "$(MSG)"

migrate:
	docker compose exec app alembic upgrade head

downgrade:
	docker compose exec app alembic downgrade -1

psql:
	docker compose exec db psql -U postgres -d taskmanager
