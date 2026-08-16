# SPDX-License-Identifier: GPL-2.0

CC ?= cc
CFLAGS ?= -O2
PYTHON ?= python3
DEVICES ?=
ITERATIONS ?= 5
DEVICE_ARGS = $(foreach device,$(DEVICES),--device $(device))

.PHONY: check unit contracts harness-unit syntax static hardware-preflight \
	hardware-smoke hardware-stress hardware-full require-devices

check: unit contracts harness-unit syntax

unit:
	@binary=$$(mktemp /tmp/fm10k-transaction-test.XXXXXX); \
	trap 'rm -f "$$binary"' EXIT; \
	$(CC) $(CFLAGS) -std=c11 -Wall -Wextra -Werror -I../src \
		fm10k_transaction_test.c -o "$$binary"; \
	"$$binary"

contracts:
	$(PYTHON) fm10k_source_contract_test.py

harness-unit:
	$(PYTHON) -B -m unittest -v test_fm10k_hardware_test.py

syntax:
	$(PYTHON) -c 'compile(open("fm10k_hardware_test.py", encoding="utf-8").read(), "fm10k_hardware_test.py", "exec")'

static: check
	$(MAKE) -C ../src checkwarnings
	$(MAKE) -C ../src sparse

require-devices:
	@test -n "$(strip $(DEVICES))" || { \
		echo "Set DEVICES to explicit FM10K PCI BDFs" >&2; exit 2; \
	}

hardware-preflight: require-devices
	$(PYTHON) fm10k_hardware_test.py $(DEVICE_ARGS)

hardware-smoke: require-devices
	$(PYTHON) fm10k_hardware_test.py $(DEVICE_ARGS) \
		--module ../src/fm10k.ko

hardware-stress: require-devices
	$(PYTHON) fm10k_hardware_test.py $(DEVICE_ARGS) \
		--module ../src/fm10k.ko --stress --iterations $(ITERATIONS)

hardware-full: require-devices
	$(PYTHON) fm10k_hardware_test.py $(DEVICE_ARGS) \
		--module ../src/fm10k.ko --stress --sriov \
		--iterations $(ITERATIONS)
