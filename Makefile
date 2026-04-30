.PHONY: install dev migrate test bot parser processor delivery

install:
	pip install -e ".[dev]"

migrate:
	alembic upgrade head

test:
	PYTHONPATH=src pytest -q

bot:
	python -m wp.cli bot

parser:
	python -m wp.cli parser

processor:
	python -m wp.cli processor

delivery:
	python -m wp.cli delivery
