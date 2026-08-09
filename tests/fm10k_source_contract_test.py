#!/usr/bin/env python3
"""Static regression gates for kernel-only fm10k failure ordering."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def check(name: str, condition: bool) -> int:
    print(("PASS" if condition else "FAIL") + f": {name}")
    return 0 if condition else 1


def function_body(source: str, signature: str, next_signature: str) -> str:
    start = source.find(signature)
    end = source.find(next_signature, start + len(signature))
    return source[start:end] if start >= 0 and end > start else ""


def main() -> int:
    header_source = (ROOT / "src/fm10k.h").read_text()
    transaction_source = (ROOT / "src/fm10k_transaction.h").read_text()
    main_source = (ROOT / "src/fm10k_main.c").read_text()
    pci_source = (ROOT / "src/fm10k_pci.c").read_text()
    ethtool_source = (ROOT / "src/fm10k_ethtool.c").read_text()
    netdev_source = (ROOT / "src/fm10k_netdev.c").read_text()
    uio_source = (ROOT / "src/fm10k_uio.c").read_text()
    debugfs_source = (ROOT / "src/fm10k_debugfs.c").read_text()
    down = function_body(pci_source, "int fm10k_down(", "/**\n * fm10k_sw_init")
    resize = function_body(
        ethtool_source, "static int fm10k_set_ringparam(",
        "static int fm10k_get_coalesce(",
    )
    close = function_body(netdev_source, "int fm10k_close(",
                          "static netdev_tx_t fm10k_xmit_frame(")
    setup_tc = function_body(netdev_source, "int fm10k_setup_tc(",
                             "static int __fm10k_setup_tc")
    queue_init = function_body(
        main_source, "int fm10k_init_queueing_scheme(",
        "/**\n * fm10k_clear_queueing_scheme",
    )
    queue_clear_impl = function_body(
        main_source, "static void __fm10k_clear_queueing_scheme(",
        "/**\n * f10k_init_msix_capability",
    )
    queue_clear_start = main_source.find("void fm10k_clear_queueing_scheme(")
    queue_clear_end = main_source.find(
        "/**\n * fm10k_terminal_clear_queueing_scheme", queue_clear_start
    )
    queue_clear = (
        main_source[queue_clear_start:queue_clear_end]
        if queue_clear_start >= 0 and queue_clear_end > queue_clear_start
        else ""
    )
    qv_free = function_body(
        pci_source, "void fm10k_qv_free_irq(",
        "/**\n * fm10k_qv_request_irq",
    )
    qv_request = function_body(
        pci_source, "int fm10k_qv_request_irq(",
        "static void fm10k_terminal_free_qv_irq(",
    )
    mbx_free = function_body(
        pci_source, "void fm10k_mbx_free_irq(",
        "static s32 fm10k_mbx_mac_addr(",
    )
    mbx_request = function_body(
        pci_source, "int fm10k_mbx_request_irq(",
        "/**\n * fm10k_qv_free_irq",
    )
    uio_request = function_body(
        uio_source, "int fm10k_uio_request_irq(",
        "void fm10k_uio_free_irq(",
    )
    uio_free = function_body(
        uio_source, "void fm10k_uio_free_irq(",
        "int fm10k_uio_probe(",
    )
    uio_probe = function_body(
        uio_source, "int fm10k_uio_probe(",
        "void fm10k_uio_remove(",
    )
    reset_subtask = function_body(
        pci_source, "static void fm10k_reset_subtask(",
        "/**\n * fm10k_configure_swpri_map",
    )
    update_stats = function_body(
        pci_source, "void fm10k_update_stats(",
        "/**\n * fm10k_watchdog_flush_tx",
    )
    pci_barrier = function_body(
        pci_source, "static bool fm10k_pci_master_barrier(",
        "static bool fm10k_quiesce_dma_before_release(",
    )
    quiesce = function_body(
        pci_source, "static bool fm10k_quiesce_dma_before_release(",
        "static irqreturn_t fm10k_msix_clean_rings(",
    )
    up = function_body(pci_source, "int fm10k_up(",
                       "static void fm10k_napi_disable_all(")
    terminal_dma = function_body(
        pci_source, "static int fm10k_terminal_stop_dma(",
        "static void fm10k_terminal_free_rings(",
    )
    remove_start = pci_source.find("static void fm10k_remove(")
    remove_end = pci_source.find(
        "static void fm10k_prepare_suspend(", remove_start
    )
    remove = (
        pci_source[remove_start:remove_end]
        if remove_start >= 0 and remove_end > remove_start
        else ""
    )
    terminal_release = function_body(
        transaction_source, "fm10k_terminal_release(",
        "/*\n * fm10k_up() intentionally",
    )
    failed = 0
    failed += check(
        "DMA failure has one shared ring-topology guard",
        "static inline bool fm10k_ring_topology_blocked" in header_source
        and "__FM10K_DMA_QUIESCE_FAILED" in header_source[
            header_source.find("static inline bool fm10k_ring_topology_blocked"):
        ],
    )
    already_down = down.find("test_and_set_bit(__FM10K_DOWN")
    mask_vectors = down.find("fm10k_mask_q_vectors", already_down)
    failed += check(
        "already-down retry remains fail-closed after DMA quiesce failure",
        0 <= already_down < mask_vectors
        and "fm10k_ring_topology_blocked(interface)" in
        down[already_down:mask_vectors]
        and "-EBUSY" in down[already_down:mask_vectors],
    )
    reset_filter = down.find("rx_state_err = fm10k_reset_rx_state")
    napi_disable = down.find("fm10k_napi_disable_all", reset_filter)
    dma_quiesce = down.find("fm10k_quiesce_dma_before_release", napi_disable)
    final_return = down.rfind("return rx_state_err;")
    failed += check(
        "Rx-filter failure still stops NAPI and quiesces DMA",
        0 <= reset_filter < napi_disable < dma_quiesce < final_return
        and "return rx_state_err;" not in down[reset_filter:napi_disable],
    )
    exit_call = resize.find("fm10k_ring_resize_exit(")
    failed += check(
        "ring resize records both down/up failures for post-reset recovery",
        "recovery_required = true;" in resize
        and resize.count("recovery_required = true;") == 2
        and exit_call > resize.find("up_err = fm10k_up(interface)"),
    )
    dma_resize_guard = resize.find(
        "fm10k_ring_topology_blocked(interface)"
    )
    offline_resize = resize.find("if (!netif_running(interface->netdev))")
    resize_down = resize.find("err = fm10k_down(interface)")
    failed += check(
        "ring resize cannot bypass retained DMA rings through offline path",
        0 <= dma_resize_guard < offline_resize < resize_down
        and "err = -EBUSY;" in resize[dma_resize_guard:offline_resize]
        and "goto clear_reset;" in resize[dma_resize_guard:offline_resize],
    )
    failed += check(
        "ring resize exit owns reset release, worker resume and recovery",
        "macvlan_suspended, recovery_required" in resize,
    )
    down_call = close.find("err = fm10k_down(interface)")
    irq_free = close.find("fm10k_qv_free_irq", down_call)
    resource_free = close.find("fm10k_free_all_rx_resources", irq_free)
    failed += check(
        "close frees IRQ and rings after any safely-quiesced down error",
        0 <= down_call < irq_free < resource_free
        and "fm10k_ring_topology_blocked(interface)" in
        close[down_call:irq_free]
        and "err == -EBUSY" in close[down_call:irq_free]
        and "if (err)\n\t\treturn err;" not in close[down_call:irq_free]
        and close.rfind("return err;") > resource_free,
    )
    tc_dma_guard = setup_tc.find("fm10k_ring_topology_blocked(interface)")
    tc_close = setup_tc.find("fm10k_close(dev)")
    tc_clear_queues = setup_tc.find("fm10k_clear_queueing_scheme")
    failed += check(
        "offline traffic-class changes preserve retained DMA rings",
        0 <= tc_dma_guard < tc_close < tc_clear_queues
        and "return -EBUSY;" in setup_tc[tc_dma_guard:tc_close],
    )
    init_guard = queue_init.find("fm10k_ring_topology_blocked(interface)")
    init_topology = queue_init.find("fm10k_set_num_queues(interface)")
    clear_guard = queue_clear.find("fm10k_ring_topology_blocked(interface)")
    clear_topology = queue_clear.find("__fm10k_clear_queueing_scheme")
    failed += check(
        "shared queue topology authorities are fail-closed",
        0 <= init_guard < init_topology
        and "return -EBUSY;" in queue_init[init_guard:init_topology]
        and 0 <= clear_guard < clear_topology
        and "return;" in queue_clear[clear_guard:clear_topology]
        and "fm10k_free_q_vectors(interface)" in queue_clear_impl
        and "fm10k_reset_msix_capability(interface)" in queue_clear_impl,
    )
    irq_owner = qv_free.find(
        "test_and_clear_bit(__FM10K_QV_IRQ_REQUESTED"
    )
    irq_entries = qv_free.find("interface->msix_entries")
    irq_set = qv_request.find(
        "set_bit(__FM10K_QV_IRQ_REQUESTED"
    )
    irq_success = qv_request.find("return 0;", irq_set)
    irq_unwind = qv_request.find("err_out:")
    failed += check(
        "queue-vector IRQ ownership is explicit and idempotent",
        "__FM10K_QV_IRQ_REQUESTED" in header_source
        and 0 <= irq_owner < irq_entries
        and "return;" in qv_free[irq_owner:irq_entries]
        and 0 <= irq_set < irq_success < irq_unwind
        and qv_request.count("set_bit(__FM10K_QV_IRQ_REQUESTED") == 1,
    )
    failed += check(
        "mailbox and UIO IRQ ownership are independent and idempotent",
        "__FM10K_MBX_IRQ_REQUESTED" in header_source
        and "__FM10K_UIO_IRQ_REQUESTED" in header_source
        and "test_and_clear_bit(__FM10K_MBX_IRQ_REQUESTED" in mbx_free
        and mbx_free.find("test_and_clear_bit(__FM10K_MBX_IRQ_REQUESTED")
        < mbx_free.rfind("free_irq(")
        and "set_bit(__FM10K_MBX_IRQ_REQUESTED" in mbx_request
        and mbx_request.find("set_bit(__FM10K_MBX_IRQ_REQUESTED")
        < mbx_request.find("ops.connect")
        and "test_and_clear_bit(__FM10K_UIO_IRQ_REQUESTED" in uio_free
        and uio_free.find("test_and_clear_bit(__FM10K_UIO_IRQ_REQUESTED")
        < uio_free.rfind("free_irq(")
        and "set_bit(__FM10K_UIO_IRQ_REQUESTED" in uio_request
        and "set_bit(__FM10K_UIO_IRQ_REQUESTED" in uio_probe,
    )
    request_check = reset_subtask.find(
        "test_bit(FM10K_FLAG_RESET_REQUESTED"
    )
    owner_acquire = reset_subtask.find("if (!fm10k_prepare_for_reset(")
    request_consume = reset_subtask.find(
        "test_and_clear_bit(FM10K_FLAG_RESET_REQUESTED"
    )
    retry_schedule = reset_subtask.find(
        "fm10k_service_event_schedule(interface)", owner_acquire
    )
    failed += check(
        "reset intent is consumed only after RESETTING ownership",
        0 <= request_check < owner_acquire < request_consume
        and owner_acquire < retry_schedule < request_consume
        and "fm10k_ring_topology_blocked(interface)" in
        reset_subtask[request_check:owner_acquire],
    )
    stats_wait = down.find(
        "test_and_set_bit(__FM10K_UPDATING_STATS"
    )
    stats_retain = down.find(
        "set_bit(__FM10K_STATS_QUIESCE_FAILED", stats_wait
    )
    stats_busy = down.find("return -EBUSY;", stats_retain)
    clean_rings = down.find("fm10k_clean_all_tx_rings", stats_busy)
    failed += check(
        "stats timeout retains topology until the reader exits",
        "__FM10K_STATS_QUIESCE_FAILED" in header_source
        and 0 <= stats_wait < stats_retain < stats_busy < clean_rings
        and "test_and_clear_bit(__FM10K_STATS_QUIESCE_FAILED" in
        update_stats
        and "FM10K_FLAG_RESET_REQUESTED" in update_stats,
    )
    clear_master = pci_barrier.find("pci_clear_master(pdev)")
    command_read = pci_barrier.find(
        "pci_read_config_word(pdev, PCI_COMMAND", clear_master
    )
    removed_check = pci_barrier.find("command == 0xffff", command_read)
    pending_wait = pci_barrier.find(
        "pci_wait_for_pending_transaction(pdev)", removed_check
    )
    flr = pci_barrier.find("pci_reset_function(pdev)", pending_wait)
    failed += check(
        "stop failures require a PCI barrier, never an ACTIVE=0 sample",
        0 <= clear_master < command_read < removed_check < pending_wait < flr
        and "stop_hw_failed" in quiesce
        and quiesce.find("if (stop_hw_failed)")
        < quiesce.find("fm10k_wait_dma_quiesced")
        and "fm10k_pci_master_barrier(interface, context, false)" in
        quiesce[quiesce.find("if (stop_hw_failed)"):
                 quiesce.find("fm10k_wait_dma_quiesced")]
        and "fm10k_pci_master_barrier" in terminal_dma
        and "__FM10K_STATS_QUIESCE_FAILED" in terminal_dma
        and "return -EBUSY;" in terminal_dma,
    )
    start_error = up.find("if (err)")
    start_return = up.find("return err;", start_error)
    failed += check(
        "partial start_hw failure is quiesced before open frees rings",
        0 <= start_error < start_return
        and "hw->mac.ops.stop_hw(hw)" in up[start_error:start_return]
        and "fm10k_quiesce_dma_before_release" in
        up[start_error:start_return]
        and "__FM10K_DMA_QUIESCE_FAILED" in up[start_error:start_return],
    )
    free_irq = terminal_release.find("ops->free_qv_irq(context)")
    stop_dma = terminal_release.find("ops->stop_dma(context)")
    stop_error = terminal_release.find("if (err)", stop_dma)
    stop_return = terminal_release.find("return err;", stop_error)
    free_rings = terminal_release.find("ops->free_ring_resources(context)")
    free_topology = terminal_release.find(
        "ops->free_queue_topology(context)"
    )
    terminal_call = remove.find("fm10k_terminal_release(")
    disable_device = remove.find("pci_disable_device(pdev)", terminal_call)
    failed += check(
        "remove releases only after a successful terminal proof",
        0 <= free_irq < stop_dma < stop_error < stop_return < free_rings
        < free_topology
        and 0 <= terminal_call < disable_device
        and "if (err)" in remove[terminal_call:disable_device]
        and remove.find("return;", terminal_call) < disable_device
        and pci_source.count(
            "fm10k_terminal_release(&fm10k_terminal_release_ops"
        ) == 1,
    )
    failed += check(
        "debugfs descriptor fds own snapshots, not live rings",
        "struct fm10k_dbg_desc_snapshot" in debugfs_source
        and "debugfs_file_get(filep->f_path.dentry)" in debugfs_source
        and "debugfs_file_put(filep->f_path.dentry)" in debugfs_source
        and "memcpy(snapshot->data, ring->desc" in debugfs_source
        and "->private = snapshot" in debugfs_source
        and "vfree(snapshot)" in debugfs_source
        and "desc_file->ring = NULL" in debugfs_source
        and "s->private;" in debugfs_source
        and "struct fm10k_ring *ring = s->private" not in debugfs_source,
    )
    probe_start = pci_source.find("static int fm10k_probe(")
    probe_end = pci_source.find("/**\n * fm10k_remove", probe_start)
    probe = pci_source[probe_start:probe_end]
    failed += check(
        "probe failure unwinds the per-interface debugfs tree",
        "goto err_debugfs;" in probe
        and "err_debugfs:" in probe
        and "fm10k_dbg_intfc_exit(interface);" in probe,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
