# Run from the repository root with make -C lab demo or make -C lab check.
PYTHON ?= python3
ENV := .venv
RUN := "$(ENV)/bin/python" -I
.PHONY: demo check smoke setup firmware bench storage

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

firmware bench storage: setup
	$(RUN) main.py $@

# Optional, process-local MIPS system emulation. Never replace the pip library.
UNICORN_REV := 8028ec436f2d9376525352dd38ed9ed6b9f6be10
BOARD := $(ENV)/board
BOARD_RUN := LIBUNICORN_PATH="$(CURDIR)/$(BOARD)" $(RUN)
.PHONY: boot-psc explore desktop launcher services check-board

boot-psc explore desktop launcher services: $(BOARD)/libunicorn.so.2
	$(BOARD_RUN) main.py $@

check-board: $(BOARD)/libunicorn.so.2
	$(BOARD_RUN) -m unittest discover -s . -p 'board_tests.py' -v

$(BOARD)/libunicorn.so.2: unicorn-mips.patch Makefile $(ENV)/.ready
	@mkdir -p "$(BOARD)"
	@set -eu; \
	tmp=$$(mktemp -d "$(CURDIR)/$(BOARD)/build.XXXXXXXX"); \
	trap 'rm -rf -- "$$tmp"' EXIT; \
	git clone --quiet --depth 1 --branch 2.1.4 --no-checkout \
		https://github.com/unicorn-engine/unicorn.git "$$tmp/src"; \
	test "$$(git -C "$$tmp/src" rev-parse HEAD)" = "$(UNICORN_REV)" || \
		{ echo "Unexpected Unicorn 2.1.4 revision" >&2; exit 1; }; \
	git -C "$$tmp/src" checkout --quiet --detach "$(UNICORN_REV)"; \
	git -C "$$tmp/src" apply "$(CURDIR)/unicorn-mips.patch"; \
	cmake -S "$$tmp/src" -B "$$tmp/out" -DCMAKE_BUILD_TYPE=Release \
		-DUNICORN_ARCH=mips -DUNICORN_BUILD_TESTS=OFF -DUNICORN_INSTALL=OFF \
		-DUNICORN_LEGACY_STATIC_ARCHIVE=OFF -DBUILD_SHARED_LIBS=ON >&2; \
	cmake --build "$$tmp/out" --target unicorn --parallel 4 >&2; \
	mv "$$tmp/out/libunicorn.so.2" "$@"
