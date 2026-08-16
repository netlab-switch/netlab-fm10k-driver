// SPDX-License-Identifier: GPL-2.0
/* Copyright(c) 2013 - 2019 Intel Corporation. */

#include "fm10k.h"

#include <linux/debugfs.h>
#include <linux/mutex.h>
#include <linux/seq_file.h>
#include <linux/vmalloc.h>

static struct dentry *dbg_root;
static LIST_HEAD(fm10k_dbg_desc_files);
static DEFINE_MUTEX(fm10k_dbg_desc_lock);

enum fm10k_dbg_desc_type {
	FM10K_DBG_TX_DESC,
	FM10K_DBG_RX_DESC,
};

/*
 * inode->i_private must outlive a debugfs dentry: an open can race with
 * debugfs_remove_recursive().  The open path holds debugfs_file_get() while
 * snapshotting, and removal invalidates ring pointers before waiting for
 * those users.  Handles are freed only after that wait completes.
 */
struct fm10k_dbg_desc_file {
	struct list_head list;
	struct fm10k_intfc *interface;
	struct fm10k_q_vector *q_vector;
	struct fm10k_ring *ring;
	enum fm10k_dbg_desc_type type;
};

/* Each open fd owns an immutable descriptor copy, never a live ring. */
struct fm10k_dbg_desc_snapshot {
	u16 count;
	bool allocated;
	enum fm10k_dbg_desc_type type;
	u8 data[];
};

/* Descriptor Seq Functions */

static void *fm10k_dbg_desc_seq_start(struct seq_file *s, loff_t *pos)
{
	struct fm10k_dbg_desc_snapshot *snapshot = s->private;

	return (*pos < snapshot->count) ? pos : NULL;
}

static void *fm10k_dbg_desc_seq_next(struct seq_file *s,
				     void __always_unused *v,
				     loff_t *pos)
{
	struct fm10k_dbg_desc_snapshot *snapshot = s->private;

	return (++(*pos) < snapshot->count) ? pos : NULL;
}

static void fm10k_dbg_desc_seq_stop(struct seq_file __always_unused *s,
				    void __always_unused *v)
{
	/* Do nothing. */
}

static void fm10k_dbg_desc_break(struct seq_file *s, int i)
{
	while (i--)
		seq_putc(s, '-');

	seq_putc(s, '\n');
}

static int fm10k_dbg_tx_desc_seq_show(struct seq_file *s, void *v)
{
	struct fm10k_dbg_desc_snapshot *snapshot = s->private;
	int i = *(loff_t *)v;
	static const char tx_desc_hdr[] =
		"DES BUFFER_ADDRESS     LENGTH VLAN   MSS    HDRLEN FLAGS\n";

	/* Generate header */
	if (!i) {
		seq_printf(s, tx_desc_hdr);
		fm10k_dbg_desc_break(s, sizeof(tx_desc_hdr) - 1);
	}

	/* Validate descriptor allocation */
	if (!snapshot->allocated) {
		seq_printf(s, "%03X Descriptor ring not allocated.\n", i);
	} else {
		struct fm10k_tx_desc *txd;

		txd = &((struct fm10k_tx_desc *)snapshot->data)[i];

		seq_printf(s, "%03X %#018llx %#06x %#06x %#06x %#06x %#04x\n",
			   i, txd->buffer_addr, txd->buflen, txd->vlan,
			   txd->mss, txd->hdrlen, txd->flags);
	}

	return 0;
}

static int fm10k_dbg_rx_desc_seq_show(struct seq_file *s, void *v)
{
	struct fm10k_dbg_desc_snapshot *snapshot = s->private;
	int i = *(loff_t *)v;
	static const char rx_desc_hdr[] =
	"DES DATA       RSS        STATERR    LENGTH VLAN   DGLORT SGLORT TIMESTAMP\n";

	/* Generate header */
	if (!i) {
		seq_printf(s, rx_desc_hdr);
		fm10k_dbg_desc_break(s, sizeof(rx_desc_hdr) - 1);
	}

	/* Validate descriptor allocation */
	if (!snapshot->allocated) {
		seq_printf(s, "%03X Descriptor ring not allocated.\n", i);
	} else {
		union fm10k_rx_desc *rxd;

		rxd = &((union fm10k_rx_desc *)snapshot->data)[i];

		seq_printf(s,
			   "%03X %#010x %#010x %#010x %#06x %#06x %#06x %#06x %#018llx\n",
			   i, rxd->d.data, rxd->d.rss, rxd->d.staterr,
			   rxd->w.length, rxd->w.vlan, rxd->w.dglort,
			   rxd->w.sglort, rxd->q.timestamp);
	}

	return 0;
}

static const struct seq_operations fm10k_dbg_tx_desc_seq_ops = {
	.start = fm10k_dbg_desc_seq_start,
	.next  = fm10k_dbg_desc_seq_next,
	.stop  = fm10k_dbg_desc_seq_stop,
	.show  = fm10k_dbg_tx_desc_seq_show,
};

static const struct seq_operations fm10k_dbg_rx_desc_seq_ops = {
	.start = fm10k_dbg_desc_seq_start,
	.next  = fm10k_dbg_desc_seq_next,
	.stop  = fm10k_dbg_desc_seq_stop,
	.show  = fm10k_dbg_rx_desc_seq_show,
};

static int fm10k_dbg_desc_open(struct inode *inode, struct file *filep)
{
	struct fm10k_dbg_desc_file *desc_file;
	struct fm10k_dbg_desc_snapshot *snapshot;
	const struct seq_operations *desc_seq_ops;
	struct fm10k_ring *ring;
	size_t desc_bytes;
	size_t desc_size;
	int err;

	/*
	 * Ring descriptors are allocated, replaced and freed under RTNL.  A
	 * debugfs open is already pinned by the debugfs open proxy, while queue
	 * teardown can hold RTNL and wait in debugfs_remove().  Never wait for
	 * RTNL from that pinned open or the two paths deadlock.  Failing the open
	 * with -EAGAIN lets the proxy drop its pin so teardown can finish.
	 */
	if (!rtnl_trylock())
		return -EAGAIN;
	err = debugfs_file_get(filep->f_path.dentry);
	if (err)
		goto unlock_rtnl;
	desc_file = inode->i_private;

	mutex_lock(&fm10k_dbg_desc_lock);
	ring = desc_file->ring;
	if (!ring) {
		mutex_unlock(&fm10k_dbg_desc_lock);
		debugfs_file_put(filep->f_path.dentry);
		err = -ENODEV;
		goto unlock_rtnl;
	}

	desc_size = desc_file->type == FM10K_DBG_TX_DESC ?
		    sizeof(struct fm10k_tx_desc) : sizeof(union fm10k_rx_desc);
	desc_bytes = array_size((size_t)ring->count, desc_size);
	if (desc_bytes == SIZE_MAX ||
	    desc_bytes > SIZE_MAX - sizeof(*snapshot)) {
		mutex_unlock(&fm10k_dbg_desc_lock);
		debugfs_file_put(filep->f_path.dentry);
		err = -EOVERFLOW;
		goto unlock_rtnl;
	}

	snapshot = vzalloc(sizeof(*snapshot) + desc_bytes);
	if (!snapshot) {
		mutex_unlock(&fm10k_dbg_desc_lock);
		debugfs_file_put(filep->f_path.dentry);
		err = -ENOMEM;
		goto unlock_rtnl;
	}

	snapshot->count = ring->count;
	snapshot->type = desc_file->type;
	snapshot->allocated = !!ring->desc;
	if (ring->desc) {
		dma_rmb();
		memcpy(snapshot->data, ring->desc, desc_bytes);
	}
	mutex_unlock(&fm10k_dbg_desc_lock);
	debugfs_file_put(filep->f_path.dentry);
	rtnl_unlock();

	if (snapshot->type == FM10K_DBG_TX_DESC)
		desc_seq_ops = &fm10k_dbg_tx_desc_seq_ops;
	else
		desc_seq_ops = &fm10k_dbg_rx_desc_seq_ops;

	err = seq_open(filep, desc_seq_ops);
	if (err) {
		vfree(snapshot);
		return err;
	}

	((struct seq_file *)filep->private_data)->private = snapshot;

	return 0;

unlock_rtnl:
	rtnl_unlock();
	return err;
}

static int fm10k_dbg_desc_release(struct inode *inode, struct file *filep)
{
	struct seq_file *seq = filep->private_data;
	struct fm10k_dbg_desc_snapshot *snapshot = seq->private;
	int err;

	err = seq_release(inode, filep);
	vfree(snapshot);
	return err;
}

static const struct file_operations fm10k_dbg_desc_fops = {
	.owner   = THIS_MODULE,
	.open    = fm10k_dbg_desc_open,
	.read    = seq_read,
	.llseek  = seq_lseek,
	.release = fm10k_dbg_desc_release,
};

static void fm10k_dbg_desc_file_init(struct fm10k_q_vector *q_vector,
				     struct fm10k_ring *ring,
				     enum fm10k_dbg_desc_type type,
				     const char *name)
{
	struct fm10k_dbg_desc_file *desc_file;
	struct dentry *dentry;

	desc_file = kzalloc(sizeof(*desc_file), GFP_KERNEL);
	if (!desc_file)
		return;

	desc_file->interface = q_vector->interface;
	desc_file->q_vector = q_vector;
	desc_file->ring = ring;
	desc_file->type = type;

	dentry = debugfs_create_file(name, 0600, q_vector->dbg_q_vector,
				    desc_file, &fm10k_dbg_desc_fops);
	if (IS_ERR_OR_NULL(dentry)) {
		kfree(desc_file);
		return;
	}

	mutex_lock(&fm10k_dbg_desc_lock);
	list_add_tail(&desc_file->list, &fm10k_dbg_desc_files);
	mutex_unlock(&fm10k_dbg_desc_lock);
}

/**
 * fm10k_dbg_q_vector_init - setup debugfs for the q_vectors
 * @q_vector: q_vector to allocate directories for
 *
 * A folder is created for each q_vector found. In each q_vector
 * folder, a debugfs file is created for each tx and rx ring
 * allocated to the q_vector.
 **/
void fm10k_dbg_q_vector_init(struct fm10k_q_vector *q_vector)
{
	struct fm10k_intfc *interface = q_vector->interface;
	char name[16];
	int i;

	if (!interface->dbg_intfc)
		return;

	/* Generate a folder for each q_vector */
	snprintf(name, sizeof(name), "q_vector.%03d", q_vector->v_idx);

	q_vector->dbg_q_vector = debugfs_create_dir(name, interface->dbg_intfc);
	if (IS_ERR_OR_NULL(q_vector->dbg_q_vector)) {
		q_vector->dbg_q_vector = NULL;
		return;
	}

	/* Generate a file for each rx ring in the q_vector */
	for (i = 0; i < q_vector->tx.count; i++) {
		struct fm10k_ring *ring = &q_vector->tx.ring[i];

		snprintf(name, sizeof(name), "tx_ring.%03d", ring->queue_index);

		fm10k_dbg_desc_file_init(q_vector, ring, FM10K_DBG_TX_DESC,
					 name);
	}

	/* Generate a file for each rx ring in the q_vector */
	for (i = 0; i < q_vector->rx.count; i++) {
		struct fm10k_ring *ring = &q_vector->rx.ring[i];

		snprintf(name, sizeof(name), "rx_ring.%03d", ring->queue_index);

		fm10k_dbg_desc_file_init(q_vector, ring, FM10K_DBG_RX_DESC,
					 name);
	}
}

/**
 * fm10k_dbg_q_vector_exit - remove debugfs for a queue vector
 * @q_vector: q_vector to allocate directories for
 **/
void fm10k_dbg_q_vector_exit(struct fm10k_q_vector *q_vector)
{
	struct fm10k_intfc *interface = q_vector->interface;
	struct fm10k_dbg_desc_file *desc_file, *next;

	mutex_lock(&fm10k_dbg_desc_lock);
	list_for_each_entry(desc_file, &fm10k_dbg_desc_files, list) {
		if (desc_file->q_vector != q_vector)
			continue;
		desc_file->ring = NULL;
	}
	mutex_unlock(&fm10k_dbg_desc_lock);

	if (interface->dbg_intfc)
		debugfs_remove_recursive(q_vector->dbg_q_vector);
	q_vector->dbg_q_vector = NULL;

	/* Removal waits for debugfs_file_get() users, so handles are now dead. */
	mutex_lock(&fm10k_dbg_desc_lock);
	list_for_each_entry_safe(desc_file, next, &fm10k_dbg_desc_files, list) {
		if (desc_file->q_vector != q_vector)
			continue;
		list_del(&desc_file->list);
		kfree(desc_file);
	}
	mutex_unlock(&fm10k_dbg_desc_lock);
}

/**
 * fm10k_dbg_intfc_init - setup the debugfs directory for the intferface
 * @interface: the interface that is starting up
 **/

void fm10k_dbg_intfc_init(struct fm10k_intfc *interface)
{
	const char *name = pci_name(interface->pdev);

	if (dbg_root) {
		interface->dbg_intfc = debugfs_create_dir(name, dbg_root);
		if (IS_ERR(interface->dbg_intfc))
			interface->dbg_intfc = NULL;
	}
}

/**
 * fm10k_dbg_intfc_exit - clean out the interface's debugfs entries
 * @interface: the interface that is stopping
 **/
void fm10k_dbg_intfc_exit(struct fm10k_intfc *interface)
{
	struct fm10k_dbg_desc_file *desc_file, *next;

	mutex_lock(&fm10k_dbg_desc_lock);
	list_for_each_entry(desc_file, &fm10k_dbg_desc_files, list) {
		if (desc_file->interface != interface)
			continue;
		desc_file->ring = NULL;
	}
	mutex_unlock(&fm10k_dbg_desc_lock);

	if (dbg_root)
		debugfs_remove_recursive(interface->dbg_intfc);
	interface->dbg_intfc = NULL;

	mutex_lock(&fm10k_dbg_desc_lock);
	list_for_each_entry_safe(desc_file, next, &fm10k_dbg_desc_files, list) {
		if (desc_file->interface != interface)
			continue;
		list_del(&desc_file->list);
		kfree(desc_file);
	}
	mutex_unlock(&fm10k_dbg_desc_lock);
}

/**
 * fm10k_dbg_init - start up debugfs for the driver
 **/
void fm10k_dbg_init(void)
{
	dbg_root = debugfs_create_dir(fm10k_driver_name, NULL);
	if (IS_ERR(dbg_root))
		dbg_root = NULL;
}

/**
 * fm10k_dbg_exit - clean out the driver's debugfs entries
 **/
void fm10k_dbg_exit(void)
{
	struct fm10k_dbg_desc_file *desc_file, *next;

	debugfs_remove_recursive(dbg_root);
	dbg_root = NULL;

	/* Module ownership of open fds guarantees no descriptor reader here. */
	mutex_lock(&fm10k_dbg_desc_lock);
	list_for_each_entry_safe(desc_file, next, &fm10k_dbg_desc_files, list) {
		list_del(&desc_file->list);
		kfree(desc_file);
	}
	mutex_unlock(&fm10k_dbg_desc_lock);
}
