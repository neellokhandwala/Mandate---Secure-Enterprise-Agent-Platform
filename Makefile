# Mandate task runner. Every target delegates to scripts/tasks.py so Make and PowerShell behave the same.
# Uses Docker Compose when docker is on PATH; set MANDATE_NATIVE=1 to force native processes.
PY ?= uv run python

.PHONY: up down seed migrate test eval lint status

up:
	$(PY) scripts/tasks.py up

down:
	$(PY) scripts/tasks.py down

seed:
	$(PY) scripts/tasks.py seed

migrate:
	$(PY) scripts/tasks.py migrate

test:
	$(PY) scripts/tasks.py test

eval:
	$(PY) scripts/tasks.py eval

lint:
	$(PY) scripts/tasks.py lint

status:
	$(PY) scripts/tasks.py status
