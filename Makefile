PYTHON ?= python3
VENV_PYTHON = $(if $(wildcard .venv/Scripts/python.exe),.venv/Scripts/python.exe,.venv/bin/python)
.PHONY: help setup test lint run demo demo-voz demo-agente bench-dry bench audit e2e clean check-docs audio-diagnose
setup:
	$(PYTHON) -m venv .venv
	$(VENV_PYTHON) scripts/manage.py setup
help test lint run demo demo-voz demo-agente bench-dry bench audit e2e clean check-docs audio-diagnose:
	$(VENV_PYTHON) scripts/manage.py $@

