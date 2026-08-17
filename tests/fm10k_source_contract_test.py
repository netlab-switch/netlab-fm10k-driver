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
    iov_source = (ROOT / "src/fm10k_iov.c").read_text()
    kcompat_source = (ROOT / "src/kcompat.h").read_text()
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
        "/**\n * fm10k_init_msix_capability",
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
    fetch_rx = function_body(
        main_source, "static struct sk_buff *fm10k_fetch_rx_buffer(",
        "static inline void fm10k_rx_checksum(",
    )
    xmit_ring = function_body(
        main_source, "netdev_tx_t fm10k_xmit_frame_ring(",
        "static u64 fm10k_get_tx_completed(",
    )
    tx_map = function_body(
        main_source, "static void fm10k_tx_map(",
        "netdev_tx_t fm10k_xmit_frame_ring(",
    )
    # Keep these cross-subsystem lifetime contracts close to the crash-path
    # ordering checks above; they intentionally validate ownership, not style.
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
        "EL9.8 is the only build baseline and uses modern networking APIs",
        "RHEL_RELEASE_CODE != RHEL_RELEASE_VERSION(9,8)" in kcompat_source
        and "qualified only for AlmaLinux/RHEL 9.8" in kcompat_source
        and "timer_container_of(interface, t" in pci_source
        and "struct ethtool_rxfh_param *rxfh" in ethtool_source
        and "struct udp_tunnel_nic_info fm10k_udp_tunnels" in netdev_source
        and "dev->udp_tunnel_nic_info = &fm10k_udp_tunnels" in netdev_source
        and "u64_stats_fetch_begin(&ring->syncp)" in netdev_source
        and "from_timer(interface, t" not in pci_source
        and "ndo_udp_tunnel_add" not in netdev_source,
    )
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
    uio_work_init = uio_probe.find("INIT_WORK(&interface->uio_task")
    uio_bar_check = uio_probe.find("if (!interface->sw_addr)")
    failed += check(
        "UIO work exists even when hardware denies BAR4 access",
        0 <= uio_work_init < uio_bar_check
        and "set_bit(__FM10K_UIO_IRQ_DISABLED" in
        uio_probe[uio_work_init:uio_bar_check]
        and "cancel_work_sync(&interface->uio_task);" in uio_free,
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
    debug_open = function_body(
        debugfs_source, "static int fm10k_dbg_desc_open(",
        "static int fm10k_dbg_desc_release(",
    )
    failed += check(
        "debugfs descriptor opens never wait on RTNL behind removal",
        0 <= debug_open.find("if (!rtnl_trylock())")
        < debug_open.find("return -EAGAIN;")
        < debug_open.find("debugfs_file_get(")
        < debug_open.find("memcpy(snapshot->data, ring->desc")
        < debug_open.find("rtnl_unlock()")
        and "rtnl_lock();" not in debug_open,
    )
    failed += check(
        "IES classification always uses the parent fm10k interface",
        "struct fm10k_intfc *interface = netdev_priv(dev);" in main_source
        and "fm10k_is_ies(interface)" in main_source
        and "fm10k_is_ies(dev)" not in main_source
        and "fm10k_is_ies(netdev)" not in netdev_source
        and "fm10k_is_ies(dev)" not in netdev_source
        and "netdev_priv(dev))->hw" not in main_source,
    )
    failed += check(
        "PEP metadata mode preserves FTAG without changing legacy IES semantics",
        "FM10K_FLAG_IES_METADATA_MODE" in header_source
        and '"ies-metadata"' in ethtool_source
        and "if (metadata && !ies)" in ethtool_source
        and "fm10k_is_ies_metadata(interface)" in main_source
        and "(!fm10k_is_ies_metadata(interface) &&" in main_source
        and "fm10k_glort_valid_pf" in main_source
        and "if (reset_requested)" in ethtool_source,
    )
    failed += check(
        "Rx and IES Tx lengths are validated before DMA mapping",
        "if (unlikely(!size || size > FM10K_RX_BUFSZ))" in fetch_rx
        and fetch_rx.find("if (unlikely(!size || size > FM10K_RX_BUFSZ))")
        < fetch_rx.find("dma_sync_single_range_for_cpu(")
        and "pskb_may_pull(skb, sizeof(struct fm10k_ies))" in xmit_ring
        and xmit_ring.find("pskb_may_pull(skb, sizeof(struct fm10k_ies))")
        < xmit_ring.find("fm10k_tx_map(tx_ring, first)"),
    )
    ies_last = tx_map.find("flags |= FM10K_TXD_FLAG_LAST;")
    ies_completion = tx_map.find(
        "flags |= FM10K_TXD_FLAG_RS | FM10K_TXD_FLAG_INT;", ies_last
    )
    final_push = tx_map.find("fm10k_tx_desc_push(tx_ring, tx_desc, i++", ies_last)
    failed += check(
        "low-volume IES Tx requests completion on its terminal descriptor",
        0 <= ies_last < ies_completion < final_push
        and "if (skb->protocol == htons(ETH_P_IES))" in
        tx_map[ies_last:ies_completion]
        and tx_map.count(
            "flags |= FM10K_TXD_FLAG_RS | FM10K_TXD_FLAG_INT;"
        ) == 1,
    )
    iov_get = function_body(
        iov_source, "struct fm10k_iov_data *fm10k_iov_data_get(",
        "void fm10k_iov_data_put(",
    )
    iov_free = function_body(
        iov_source, "static void fm10k_iov_free_data(",
        "static s32 fm10k_iov_alloc_data(",
    )
    failed += check(
        "SR-IOV data is unpublished and drained before destruction",
        "struct fm10k_iov_data __rcu *iov_data" in header_source
        and "atomic_inc(&iov_data->active_readers);" in iov_get
        and 0 <= iov_get.find("rcu_read_lock();")
        < iov_get.find("rcu_dereference(interface->iov_data);")
        < iov_get.find("atomic_inc(&iov_data->active_readers);")
        < iov_get.find("rcu_read_unlock();")
        and "RCU_INIT_POINTER(interface->iov_data, NULL);" in
        iov_free
        and iov_free.find(
            "RCU_INIT_POINTER(interface->iov_data, NULL);"
        ) < iov_free.find(
            "synchronize_rcu();"
        ) < iov_free.find(
            "wait_for_completion(&iov_data->readers_done);"
        ) < iov_free.find(
            "kfree(iov_data);"
        )
        and "rcu_assign_pointer(interface->iov_data, iov_data);" in
        iov_source
        and iov_source.count("rcu_read_lock();") == 1
        and "rcu_read_lock();" not in pci_source
        and "fm10k_iov_data_get(interface);" in pci_source
        and "fm10k_iov_data_put(iov_data);" in pci_source
        and "fault->func <= iov_data->num_vfs" in pci_source,
    )
    configure_iov = function_body(
        iov_source, "int fm10k_iov_configure(",
        "/**\n * fm10k_iov_update_stats",
    )
    enable_failure = configure_iov[configure_iov.find("pci_enable_sriov"):]
    alloc_iov = function_body(
        iov_source, "static s32 fm10k_iov_alloc_data(",
        "void fm10k_iov_disable(",
    )
    failed += check(
        "SR-IOV enable failure releases VF resources",
        "fm10k_iov_free_data(pdev);" in enable_failure
        and enable_failure.find("fm10k_iov_free_data(pdev);")
        < enable_failure.find("return err;"),
    )
    failed += check(
        "SR-IOV allocation validates VF count and hardware setup",
        "num_vfs < 0 || num_vfs > hw->iov.total_vfs" in alloc_iov
        and "err = fm10k_iov_resume_data(interface, iov_data);" in alloc_iov
        and alloc_iov.find("if (err) {")
        < alloc_iov.find("rcu_assign_pointer(interface->iov_data, iov_data);"),
    )
    resume_iov = function_body(
        iov_source, "static int fm10k_iov_resume_data(",
        "int fm10k_iov_resume(",
    )
    suspend_iov = function_body(
        iov_source, "static void fm10k_iov_suspend_data(",
        "void fm10k_iov_suspend(",
    )
    reset_vf = function_body(
        iov_source, "static inline void fm10k_reset_vf_info(",
        "int fm10k_ndo_set_vf_mac(",
    )
    handle_reset = function_body(
        pci_source, "static int fm10k_handle_reset(",
        "static void fm10k_detach_subtask(",
    )
    failed += check(
        "reset propagates a fail-closed SR-IOV resume",
        "err = hw->iov.ops.assign_resources" in resume_iov
        and "err = hw->mac.ops.configure_dglort_map" in resume_iov
        and "err = hw->iov.ops.assign_default_mac_vlan" in resume_iov
        and "err = vf_info->mbx.ops.connect" in resume_iov
        and "err_suspend:" in resume_iov
        and "fm10k_iov_suspend_data(interface, iov_data);" in resume_iov
        and 0 <= handle_reset.find("err = fm10k_iov_resume(interface->pdev);")
        < handle_reset.find("fm10k_open(netdev)"),
    )
    failed += check(
        "VF reset drains requests using the pre-reset GLORT",
        "u16 glort = vf_info->glort;" in suspend_iov
        and suspend_iov.find("u16 glort = vf_info->glort;")
        < suspend_iov.find("hw->iov.ops.reset_lport(hw, vf_info);")
        < suspend_iov.find("fm10k_clear_macvlan_queue(interface, glort, false);")
        and "u16 glort = vf_info->glort;" in reset_vf
        and reset_vf.find("u16 glort = vf_info->glort;")
        < reset_vf.find("hw->iov.ops.reset_lport(hw, vf_info);")
        < reset_vf.find("fm10k_clear_macvlan_queue(interface, glort, false);"),
    )
    failed += check(
        "MAC/VLAN control-plane queue is bounded and selectively drained",
        "FM10K_MACVLAN_QUEUE_MAX" in header_source
        and "macvlan_requests_pending >= FM10K_MACVLAN_QUEUE_MAX" in
        netdev_source
        and "remove = r->mac.glort == glort;" in netdev_source
        and "remove = vlans;" in netdev_source
        and "macvlan_requests_pending--" in netdev_source
        and "macvlan_requests_pending--" in pci_source
        and "macvlan_requests_pending <\n\t\t\t    FM10K_MACVLAN_QUEUE_MAX" in
        pci_source
        and "fm10k_clear_all_macvlan_queue(interface);" in netdev_source
        and pci_source.count("fm10k_clear_all_macvlan_queue(interface);") >= 2,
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
