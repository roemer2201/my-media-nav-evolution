# Run from the repository root with make -C lab demo or make -C lab check.
PYTHON ?= python3
ENV := .venv
RUN := "$(ENV)/bin/python" -I
.PHONY: demo check smoke setup firmware bench

demo: setup
	$(RUN) main.py demo

setup: $(ENV)/.ready

$(ENV)/.ready: requirements.txt ../requirements.txt
	$(PYTHON) -m venv "$(ENV)"
	$(RUN) -m pip install -r requirements.txt
	touch "$@"

smoke: setup
	$(RUN) main.py smoke

check: setup
	$(RUN) -m unittest discover -s ../tests -v
	$(RUN) -m unittest discover -s . -v

firmware bench: setup
	$(RUN) main.py $@
