# SPDX-License-Identifier: GPL-2.0

CC ?= cc
CFLAGS ?= -O2

.PHONY: check
check:
	@binary=$$(mktemp /tmp/fm10k-transaction-test.XXXXXX); \
	trap 'rm -f "$$binary"' EXIT; \
	$(CC) $(CFLAGS) -std=c11 -Wall -Wextra -Werror -I../src \
		fm10k_transaction_test.c -o "$$binary"; \
	"$$binary"
	python3 fm10k_source_contract_test.py
