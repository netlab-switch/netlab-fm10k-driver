// SPDX-License-Identifier: GPL-2.0
/* Offline fault-injection tests for fm10k resource transactions. */

#include <stdio.h>
#include <string.h>

#include "fm10k_transaction.h"

static char lifecycle_events[32];
static unsigned int lifecycle_event_count;
static int workqueue_error;
static int pci_error;

static void lifecycle_event(char event)
{
	lifecycle_events[lifecycle_event_count++] = event;
	lifecycle_events[lifecycle_event_count] = '\0';
}

static int create_workqueue(void)
{
	lifecycle_event('W');
	return workqueue_error;
}

static void destroy_workqueue(void)
{
	lifecycle_event('w');
}

static void add_packet_handler(void)
{
	lifecycle_event('H');
}

static void remove_packet_handler(void)
{
	lifecycle_event('h');
}

static void debugfs_init(void)
{
	lifecycle_event('D');
}

static void debugfs_exit(void)
{
	lifecycle_event('d');
}

static int register_pci_driver(void)
{
	lifecycle_event('P');
	return pci_error;
}

static void unregister_pci_driver(void)
{
	lifecycle_event('p');
}

static const struct fm10k_module_lifecycle_ops lifecycle_ops = {
	.workqueue_create = create_workqueue,
	.workqueue_destroy = destroy_workqueue,
	.add_packet_handler = add_packet_handler,
	.remove_packet_handler = remove_packet_handler,
	.debugfs_init = debugfs_init,
	.debugfs_exit = debugfs_exit,
	.register_pci_driver = register_pci_driver,
	.unregister_pci_driver = unregister_pci_driver,
};

static int expect_string(const char *name, const char *actual,
			 const char *expected)
{
	if (!strcmp(actual, expected))
		return 0;
	fprintf(stderr, "FAIL: %s: got %s, expected %s\n",
		name, actual, expected);
	return 1;
}

static int test_module_lifecycle(void)
{
	int failed = 0;
	int err;

	lifecycle_event_count = 0;
	workqueue_error = -12;
	pci_error = 0;
	err = fm10k_module_lifecycle_start(&lifecycle_ops);
	if (err != -12)
		failed++;
	failed += expect_string("workqueue failure owns nothing",
				lifecycle_events, "W");

	lifecycle_event_count = 0;
	workqueue_error = 0;
	pci_error = -19;
	err = fm10k_module_lifecycle_start(&lifecycle_ops);
	if (err != -19)
		failed++;
	failed += expect_string("PCI failure unwinds in reverse order",
				lifecycle_events, "WHDPdhw");

	lifecycle_event_count = 0;
	pci_error = 0;
	err = fm10k_module_lifecycle_start(&lifecycle_ops);
	if (err)
		failed++;
	fm10k_module_lifecycle_stop(&lifecycle_ops);
	failed += expect_string("successful lifecycle exits in reverse order",
				lifecycle_events, "WHDPpdhw");

	return failed;
}

struct ring_test_context {
	int active_tx[3];
	int active_rx[2];
	int staged_tx[3];
	int staged_rx[2];
	int fail_tx;
	int fail_rx;
	unsigned int discarded_tx;
	unsigned int discarded_rx;
	unsigned int commits;
};

static int stage_tx(void *data, unsigned int index)
{
	struct ring_test_context *context = data;

	if ((int)index == context->fail_tx)
		return -12;
	context->staged_tx[index] = 100 + (int)index;
	return 0;
}

static int stage_rx(void *data, unsigned int index)
{
	struct ring_test_context *context = data;

	if ((int)index == context->fail_rx)
		return -12;
	context->staged_rx[index] = 200 + (int)index;
	return 0;
}

static void discard_tx(void *data, unsigned int index)
{
	struct ring_test_context *context = data;

	context->staged_tx[index] = 0;
	context->discarded_tx++;
}

static void discard_rx(void *data, unsigned int index)
{
	struct ring_test_context *context = data;

	context->staged_rx[index] = 0;
	context->discarded_rx++;
}

static void commit_rings(void *data)
{
	struct ring_test_context *context = data;

	memcpy(context->active_tx, context->staged_tx,
	       sizeof(context->active_tx));
	memcpy(context->active_rx, context->staged_rx,
	       sizeof(context->active_rx));
	context->commits++;
}

static const struct fm10k_ring_resize_ops ring_ops = {
	.stage_tx = stage_tx,
	.stage_rx = stage_rx,
	.discard_tx = discard_tx,
	.discard_rx = discard_rx,
	.commit = commit_rings,
};

static char resize_exit_events[4];
static unsigned int resize_exit_event_count;

static void clear_reset(void *context)
{
	(void)context;
	resize_exit_events[resize_exit_event_count++] = 'C';
	resize_exit_events[resize_exit_event_count] = '\0';
}

static void resume_macvlan(void *context)
{
	(void)context;
	resize_exit_events[resize_exit_event_count++] = 'M';
	resize_exit_events[resize_exit_event_count] = '\0';
}

static void request_recovery(void *context)
{
	(void)context;
	resize_exit_events[resize_exit_event_count++] = 'R';
	resize_exit_events[resize_exit_event_count] = '\0';
}

static const struct fm10k_ring_resize_exit_ops resize_exit_ops = {
	.clear_reset = clear_reset,
	.resume_macvlan = resume_macvlan,
	.request_recovery = request_recovery,
};

static int test_ring_resize_exit(void)
{
	int failed = 0;

	resize_exit_event_count = 0;
	fm10k_ring_resize_exit(&resize_exit_ops, NULL, 1, 1);
	failed += expect_string("resize clears reset before worker resume",
				resize_exit_events, "CMR");
	resize_exit_event_count = 0;
	fm10k_ring_resize_exit(&resize_exit_ops, NULL, 0, 0);
	failed += expect_string("resize does not resume an unowned worker",
				resize_exit_events, "C");
	resize_exit_event_count = 0;
	fm10k_ring_resize_exit(&resize_exit_ops, NULL, 0, 1);
	failed += expect_string("resize requests recovery only after reset release",
				resize_exit_events, "CR");
	return failed;
}

static char terminal_events[5];
static unsigned int terminal_event_count;
static int terminal_stop_error;

static void terminal_event(char event)
{
	terminal_events[terminal_event_count++] = event;
	terminal_events[terminal_event_count] = '\0';
}

static void terminal_free_qv_irq(void *context)
{
	(void)context;
	terminal_event('I');
}

static int terminal_stop_dma(void *context)
{
	(void)context;
	terminal_event('D');
	return terminal_stop_error;
}

static void terminal_free_rings(void *context)
{
	(void)context;
	terminal_event('R');
}

static void terminal_free_topology(void *context)
{
	(void)context;
	terminal_event('T');
}

static const struct fm10k_terminal_release_ops terminal_ops = {
	.free_qv_irq = terminal_free_qv_irq,
	.stop_dma = terminal_stop_dma,
	.free_ring_resources = terminal_free_rings,
	.free_queue_topology = terminal_free_topology,
};

static int test_terminal_release(void)
{
	int failed = 0;
	int err;

	terminal_event_count = 0;
	terminal_stop_error = 0;
	err = fm10k_terminal_release(&terminal_ops, NULL);
	if (err)
		failed++;
	failed += expect_string(
		"terminal release drains DMA before rings and topology",
		terminal_events, "IDRT");

	terminal_event_count = 0;
	terminal_stop_error = -16;
	err = fm10k_terminal_release(&terminal_ops, NULL);
	if (err != -16)
		failed++;
	failed += expect_string(
		"terminal release retains rings when DMA proof fails",
		terminal_events, "ID");

	return failed;
}

static void reset_ring_context(struct ring_test_context *context)
{
	static const int original_tx[] = { 10, 11, 12 };
	static const int original_rx[] = { 20, 21 };

	memset(context, 0, sizeof(*context));
	memcpy(context->active_tx, original_tx, sizeof(original_tx));
	memcpy(context->active_rx, original_rx, sizeof(original_rx));
	context->fail_tx = -1;
	context->fail_rx = -1;
}

static int active_rings_are_original(const struct ring_test_context *context)
{
	static const int original_tx[] = { 10, 11, 12 };
	static const int original_rx[] = { 20, 21 };

	return !memcmp(context->active_tx, original_tx, sizeof(original_tx)) &&
	       !memcmp(context->active_rx, original_rx, sizeof(original_rx));
}

static int test_ring_resize_transaction(void)
{
	struct ring_test_context context;
	int failed = 0;
	int failure_index;
	int err;

	for (failure_index = 0; failure_index < 3; failure_index++) {
		reset_ring_context(&context);
		context.fail_tx = failure_index;
		err = fm10k_ring_resize_stage_and_commit(&ring_ops, &context,
							  3, 2);
		if (err != -12 || !active_rings_are_original(&context) ||
		    context.discarded_tx != (unsigned int)failure_index ||
		    context.discarded_rx || context.commits)
			failed++;
	}

	for (failure_index = 0; failure_index < 2; failure_index++) {
		reset_ring_context(&context);
		context.fail_rx = failure_index;
		err = fm10k_ring_resize_stage_and_commit(&ring_ops, &context,
							  3, 2);
		if (err != -12 || !active_rings_are_original(&context) ||
		    context.discarded_tx != 3 ||
		    context.discarded_rx != (unsigned int)failure_index ||
		    context.commits)
			failed++;
	}

	reset_ring_context(&context);
	err = fm10k_ring_resize_stage_and_commit(&ring_ops, &context, 3, 2);
	if (err || context.commits != 1 || context.discarded_tx ||
	    context.discarded_rx || context.active_tx[0] != 100 ||
	    context.active_tx[2] != 102 || context.active_rx[0] != 200 ||
	    context.active_rx[1] != 201)
		failed++;

	if (failed)
		fprintf(stderr, "FAIL: ring resize transaction fault injection\n");
	return failed;
}

int main(void)
{
	int failed = 0;

	failed += test_module_lifecycle();
	failed += test_ring_resize_transaction();
	failed += test_ring_resize_exit();
	failed += test_terminal_release();
	if (failed) {
		fprintf(stderr, "FAILED: %d fm10k transaction checks\n", failed);
		return 1;
	}

	printf("OK: fm10k transaction fault-injection checks passed\n");
	return 0;
}
