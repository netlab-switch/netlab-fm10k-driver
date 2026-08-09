// SPDX-License-Identifier: GPL-2.0
/* Copyright(c) 2026 NetLab Switch OS. */

#ifndef _FM10K_TRANSACTION_H_
#define _FM10K_TRANSACTION_H_

/*
 * Keep the two small lifecycle state machines free of kernel-only types so
 * their failure paths can be exercised by the offline test harness.  The
 * production callbacks below remain the only owners of the real resources.
 */
struct fm10k_module_lifecycle_ops {
	int (*workqueue_create)(void);
	void (*workqueue_destroy)(void);
	void (*add_packet_handler)(void);
	void (*remove_packet_handler)(void);
	void (*debugfs_init)(void);
	void (*debugfs_exit)(void);
	int (*register_pci_driver)(void);
	void (*unregister_pci_driver)(void);
};

static inline int
fm10k_module_lifecycle_start(const struct fm10k_module_lifecycle_ops *ops)
{
	int err;

	err = ops->workqueue_create();
	if (err)
		return err;

	ops->add_packet_handler();
	ops->debugfs_init();

	err = ops->register_pci_driver();
	if (!err)
		return 0;

	ops->debugfs_exit();
	ops->remove_packet_handler();
	ops->workqueue_destroy();
	return err;
}

static inline void
fm10k_module_lifecycle_stop(const struct fm10k_module_lifecycle_ops *ops)
{
	ops->unregister_pci_driver();
	ops->debugfs_exit();
	ops->remove_packet_handler();
	ops->workqueue_destroy();
}

struct fm10k_ring_resize_ops {
	int (*stage_tx)(void *context, unsigned int index);
	int (*stage_rx)(void *context, unsigned int index);
	void (*discard_tx)(void *context, unsigned int index);
	void (*discard_rx)(void *context, unsigned int index);
	void (*commit)(void *context);
};

struct fm10k_ring_resize_exit_ops {
	void (*clear_reset)(void *context);
	void (*resume_macvlan)(void *context);
	void (*request_recovery)(void *context);
};

struct fm10k_terminal_release_ops {
	void (*free_qv_irq)(void *context);
	int (*stop_dma)(void *context);
	void (*free_ring_resources)(void *context);
	void (*free_queue_topology)(void *context);
};

/*
 * The stop_dma callback is the terminal ownership boundary.  It must not
 * return success only after PCI bus mastering has been disabled and posted
 * transactions have drained, a function reset has completed, or surprise
 * removal proves the function can no longer issue DMA.  Any failure retains
 * rings and their containing q-vectors.
 */
static inline int
fm10k_terminal_release(const struct fm10k_terminal_release_ops *ops,
		       void *context)
{
	int err;

	ops->free_qv_irq(context);
	err = ops->stop_dma(context);
	if (err)
		return err;

	ops->free_ring_resources(context);
	ops->free_queue_topology(context);
	return 0;
}

/*
 * fm10k_up() intentionally leaves the MAC/VLAN worker suspended while the
 * RESETTING bit is set.  A ring-resize owner that stopped the worker must
 * therefore clear RESETTING first and then resume it on every exit path.
 * Recovery is requested last so the service task can acquire RESETTING and
 * cannot consume-and-drop the request while the resize still owns the bit.
 */
static inline void
fm10k_ring_resize_exit(const struct fm10k_ring_resize_exit_ops *ops,
		       void *context, int resume_macvlan,
		       int request_recovery)
{
	ops->clear_reset(context);
	if (resume_macvlan)
		ops->resume_macvlan(context);
	if (request_recovery)
		ops->request_recovery(context);
}

/*
 * No active ring is mutated until every requested Tx and Rx ring has been
 * staged.  Consequently, every allocation failure has one cleanup path and
 * leaves the active ring set unchanged.
 */
static inline int
fm10k_ring_resize_stage_and_commit(const struct fm10k_ring_resize_ops *ops,
				   void *context, unsigned int tx_count,
				   unsigned int rx_count)
{
	unsigned int tx_staged = 0;
	unsigned int rx_staged = 0;
	int err;

	while (tx_staged < tx_count) {
		err = ops->stage_tx(context, tx_staged);
		if (err)
			goto discard;
		tx_staged++;
	}

	while (rx_staged < rx_count) {
		err = ops->stage_rx(context, rx_staged);
		if (err)
			goto discard;
		rx_staged++;
	}

	ops->commit(context);
	return 0;

discard:
	while (rx_staged)
		ops->discard_rx(context, --rx_staged);
	while (tx_staged)
		ops->discard_tx(context, --tx_staged);
	return err;
}

#endif /* _FM10K_TRANSACTION_H_ */
