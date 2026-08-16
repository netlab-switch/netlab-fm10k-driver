#!/usr/bin/env python3
"""Scoped, recoverable hardware regression tests for the NetLab fm10k driver."""

from __future__ import annotations

import argparse
import errno
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import threading
import time


SYSFS_PCI = Path("/sys/bus/pci/devices")
DEBUGFS_FM10K = Path("/sys/kernel/debug/fm10k")
SUPPORTED_VENDOR = "0x8086"
SUPPORTED_DEVICES = {"0x15a4", "0x15a5", "0x15d0", "0x15d5"}
LOCAL_DRIVER_VERSION = "0.27.1-netlab"
FATAL_KERNEL_PATTERNS = (
    r"\bBUG:",
    r"\bOops:",
    r"kernel BUG at",
    r"general protection fault",
    r"unable to handle kernel NULL pointer",
    r"KASAN:",
    r"KFENCE:",
    r"use-after-free",
    r"slab-out-of-bounds",
    r"list_(?:add|del) corruption",
    r"refcount_t: .*saturated",
    r"NETDEV WATCHDOG",
    r"soft lockup",
    r"hard LOCKUP",
    r"rcu: .*stall",
    r"DMA-API:",
    r"\bWARNING: CPU:",
    r"fm10k.*DMA quiesce failed",
    r"fm10k.*failed to (?:stop|reset)",
)


class TestFailure(RuntimeError):
    """A hardware test precondition or assertion failed."""


def run(command: list[str], *, timeout: int = 60,
        check: bool = True, quiet: bool = False) -> subprocess.CompletedProcess[str]:
    if not quiet:
        print("+", " ".join(command), flush=True)
    result = subprocess.run(
        command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=timeout, check=False,
    )
    if check and result.returncode:
        raise TestFailure(
            f"command failed ({result.returncode}): {' '.join(command)}\n"
            f"{result.stdout.rstrip()}"
        )
    return result


def normalize_bdf(value: str) -> str:
    value = value.lower()
    if re.fullmatch(r"[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", value):
        value = "0000:" + value
    if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", value):
        raise argparse.ArgumentTypeError(f"invalid PCI BDF: {value}")
    return value


def read_text(path: Path) -> str:
    return path.read_text().strip()


def driver_for_bdf(bdf: str) -> str | None:
    link = SYSFS_PCI / bdf / "driver"
    return link.resolve().name if link.exists() else None


def netdev_for_bdf(bdf: str) -> str:
    net_dir = SYSFS_PCI / bdf / "net"
    names = sorted(entry.name for entry in net_dir.iterdir()) if net_dir.exists() else []
    if len(names) != 1:
        raise TestFailure(f"{bdf}: expected exactly one netdev, found {names}")
    return names[0]


def validate_fm10k_device(bdf: str, *, require_bound: bool = True) -> None:
    device = SYSFS_PCI / bdf
    if not device.exists():
        raise TestFailure(f"{bdf}: PCI device does not exist")
    vendor = read_text(device / "vendor")
    device_id = read_text(device / "device")
    if vendor != SUPPORTED_VENDOR or device_id not in SUPPORTED_DEVICES:
        raise TestFailure(
            f"{bdf}: not a supported Intel FM10K function "
            f"({vendor}:{device_id})"
        )
    if require_bound and driver_for_bdf(bdf) != "fm10k":
        raise TestFailure(f"{bdf}: expected fm10k binding, got {driver_for_bdf(bdf)}")


def all_bound_fm10k_devices() -> set[str]:
    driver_dir = Path("/sys/bus/pci/drivers/fm10k")
    if not driver_dir.exists():
        return set()
    return {
        entry.name for entry in driver_dir.iterdir()
        if re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", entry.name)
    }


def parse_ring_parameters(output: str) -> tuple[int, int]:
    marker = "Current hardware settings:"
    if marker not in output:
        raise TestFailure("ethtool ring output has no current settings")
    current = output.split(marker, 1)[1]
    rx_match = re.search(r"^RX:\s+(\d+)\s*$", current, re.MULTILINE)
    tx_match = re.search(r"^TX:\s+(\d+)\s*$", current, re.MULTILINE)
    if not rx_match or not tx_match:
        raise TestFailure("could not parse current Rx/Tx ring sizes")
    return int(rx_match.group(1)), int(tx_match.group(1))


def parse_combined_channels(output: str) -> int:
    marker = "Current hardware settings:"
    if marker not in output:
        raise TestFailure("ethtool channel output has no current settings")
    current = output.split(marker, 1)[1]
    match = re.search(r"^Combined:\s+(\d+)\s*$", current, re.MULTILINE)
    if not match:
        raise TestFailure("could not parse current combined channel count")
    return int(match.group(1))


def ethtool_driver_info(interface: str) -> dict[str, str]:
    output = run(["ethtool", "-i", interface], quiet=True).stdout
    info: dict[str, str] = {}
    for line in output.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            info[key.strip()] = value.strip()
    return info


def link_json(interface: str) -> dict[str, object]:
    output = run(["ip", "-j", "link", "show", "dev", interface], quiet=True).stdout
    values = json.loads(output)
    if len(values) != 1:
        raise TestFailure(f"{interface}: could not read link state")
    return values[0]


def interface_is_configured(interface: str) -> list[str]:
    reasons: list[str] = []
    address_output = run(
        ["ip", "-j", "address", "show", "dev", interface], quiet=True
    ).stdout
    address_data = json.loads(address_output)
    addresses = address_data[0].get("addr_info", []) if address_data else []
    if addresses:
        reasons.append("has IP addresses")
    routes = json.loads(run(
        ["ip", "-j", "route", "show", "table", "all", "dev", interface],
        quiet=True,
    ).stdout)
    if routes:
        reasons.append("has routes")
    if (Path("/sys/class/net") / interface / "master").exists():
        reasons.append("is attached to a master device")
    return reasons


class DeviceSnapshot:
    def __init__(self, bdf: str):
        self.bdf = bdf
        self.interface = netdev_for_bdf(bdf)
        link = link_json(self.interface)
        self.up = "UP" in link.get("flags", [])
        self.mtu = int(link["mtu"])
        self.rx_ring, self.tx_ring = parse_ring_parameters(
            run(["ethtool", "-g", self.interface], quiet=True).stdout
        )
        self.channels = parse_combined_channels(
            run(["ethtool", "-l", self.interface], quiet=True).stdout
        )
        self.sriov_numvfs = int(read_text(SYSFS_PCI / bdf / "sriov_numvfs"))
        self.driver_version = ethtool_driver_info(self.interface).get("version", "")


def wait_for_binding(bdf: str, timeout: float = 15.0) -> str:
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            validate_fm10k_device(bdf)
            return netdev_for_bdf(bdf)
        except (FileNotFoundError, TestFailure) as error:
            last_error = str(error)
            time.sleep(0.1)
    raise TestFailure(f"{bdf}: fm10k did not bind: {last_error}")


def set_sriov_numvfs(bdf: str, value: int) -> None:
    path = SYSFS_PCI / bdf / "sriov_numvfs"
    print(f"+ write {value} to {path}", flush=True)
    payload = f"{value}\n".encode()
    fd = os.open(path, os.O_WRONLY)
    try:
        written = os.write(fd, payload)
        if written != len(payload):
            raise TestFailure(f"{path}: short sysfs write ({written}/{len(payload)})")
    finally:
        os.close(fd)


def journal_cursor() -> str | None:
    result = run(
        ["journalctl", "-k", "-n", "0", "--show-cursor", "--no-pager"],
        check=False, quiet=True,
    )
    match = re.search(r"-- cursor: (\S+)", result.stdout)
    return match.group(1) if match else None


def kernel_messages_after(cursor: str | None) -> str:
    if not cursor:
        return ""
    result = run(
        ["journalctl", "-k", f"--after-cursor={cursor}", "--no-pager",
         "-o", "short-monotonic"],
        check=False, quiet=True,
    )
    return result.stdout


def fatal_kernel_messages(messages: str) -> list[str]:
    combined = re.compile("|".join(f"(?:{item})" for item in FATAL_KERNEL_PATTERNS), re.I)
    return [line for line in messages.splitlines() if combined.search(line)]


def descriptor_paths(bdf: str, *, last_vector: bool = False) -> list[Path]:
    root = DEBUGFS_FM10K / bdf
    paths = sorted(root.glob("q_vector.*/[rt]x_ring.*"))
    if not paths:
        raise TestFailure(f"{bdf}: no fm10k debugfs descriptor files")
    if last_vector:
        vector = max(path.parent.name for path in paths)
        return [path for path in paths if path.parent.name == vector]
    return paths[:2]


def open_descriptor(path: Path, *, attempts: int = 100) -> object:
    """Open a descriptor snapshot, tolerating the driver's RTNL trylock."""
    for attempt in range(attempts):
        try:
            return path.open("rb", buffering=0)
        except OSError as error:
            if error.errno not in (errno.EAGAIN, errno.EBUSY) or attempt + 1 == attempts:
                raise
            time.sleep(0.01)
    raise AssertionError("unreachable")


def open_descriptors(paths: list[Path]) -> list[object]:
    handles: list[object] = []
    try:
        for path in paths:
            handles.append(open_descriptor(path))
    except BaseException:
        for handle in handles:
            handle.close()
        raise
    return handles


def read_held_descriptors(handles: list[object], *, allow_removed: bool = False) -> None:
    try:
        for handle in handles:
            try:
                data = handle.read(4096)
            except OSError as error:
                if allow_removed and error.errno in (errno.EIO, errno.ENODEV):
                    continue
                raise
            if not data:
                raise TestFailure("held debugfs descriptor snapshot became empty")
    finally:
        for handle in handles:
            handle.close()


def uio_devices_for_bdf(bdf: str) -> list[Path]:
    result: list[Path] = []
    root = Path("/sys/class/uio")
    if not root.exists():
        return result
    for entry in root.glob("uio*"):
        device = entry / "device"
        if device.exists() and bdf in str(device.resolve()):
            result.append(entry)
    return sorted(result)


def exercise_uio(bdf: str, *, required: bool, toggle_irq: bool = False) -> None:
    devices = uio_devices_for_bdf(bdf)
    if required and len(devices) != 1:
        raise TestFailure(f"{bdf}: expected one UIO device, found {devices}")
    for device in devices:
        if read_text(device / "name") != "fm10k":
            raise TestFailure(f"{device}: unexpected UIO name")
        if read_text(device / "version") != LOCAL_DRIVER_VERSION:
            raise TestFailure(f"{device}: unexpected UIO version")
        map_size = int(read_text(device / "maps/map0/size"), 0)
        if map_size <= 0:
            raise TestFailure(f"{device}: BAR4 UIO map is empty")
        if toggle_irq:
            node = Path("/dev") / device.name
            print(f"+ toggle custom IRQ control through {node}", flush=True)
            fd = os.open(node, os.O_RDWR | os.O_NONBLOCK)
            try:
                os.write(fd, struct.pack("=i", 1))
                os.write(fd, struct.pack("=i", 0))
            finally:
                os.close(fd)


def validate_uio_set(bdfs: list[str], *, required: bool) -> None:
    devices = [device for bdf in bdfs for device in uio_devices_for_bdf(bdf)]
    if required and not devices:
        raise TestFailure("no selected FM10K PF exposed an allowed BAR4 UIO device")
    if len({device.name for device in devices}) != len(devices):
        raise TestFailure(f"duplicate UIO ownership in selected PF set: {devices}")


def smoke_test(bdf: str) -> None:
    validate_fm10k_device(bdf)
    interface = netdev_for_bdf(bdf)
    info = ethtool_driver_info(interface)
    if info.get("driver") != "fm10k" or info.get("bus-info") != bdf:
        raise TestFailure(f"{bdf}: bad ethtool identity: {info}")
    for arguments in (["-g"], ["-l"], ["-k"], ["-S"]):
        run(["ethtool", *arguments, interface], quiet=True)
    for path in descriptor_paths(bdf):
        with open_descriptor(path) as descriptor:
            if not descriptor.read(256):
                raise TestFailure(f"{path}: empty descriptor output")
    total_vfs = int(read_text(SYSFS_PCI / bdf / "sriov_totalvfs"))
    if total_vfs < 1:
        raise TestFailure(f"{bdf}: SR-IOV capability is absent")
    exercise_uio(bdf, required=False)
    print(f"PASS: {bdf}/{interface} identity, ethtool and debugfs smoke")


class DescriptorReader(threading.Thread):
    def __init__(self, bdfs: list[str], stop: threading.Event):
        super().__init__(name="fm10k-debugfs-reader", daemon=True)
        self.bdfs = bdfs
        self.stop = stop
        self.errors: list[str] = []
        self.read_count = 0

    def run(self) -> None:
        while not self.stop.is_set():
            for bdf in self.bdfs:
                try:
                    paths = descriptor_paths(bdf)
                except TestFailure:
                    continue
                except OSError as error:
                    if error.errno in (errno.ENOENT, errno.ENODEV):
                        continue
                    self.errors.append(f"{bdf}: debugfs scan: {error}")
                    continue
                for path in paths:
                    try:
                        with path.open("rb", buffering=0) as descriptor:
                            descriptor.read(1024)
                        self.read_count += 1
                    except OSError as error:
                        if error.errno not in (
                            errno.EAGAIN, errno.EBUSY, errno.ENOENT, errno.ENODEV
                        ):
                            self.errors.append(f"{path}: {error}")
            time.sleep(0.002)


def topology_stress(bdfs: list[str], snapshots: dict[str, DeviceSnapshot],
                    iterations: int) -> None:
    stop = threading.Event()
    reader = DescriptorReader(bdfs, stop)
    reader.start()
    try:
        for iteration in range(1, iterations + 1):
            print(f"STRESS: topology iteration {iteration}/{iterations}")
            for bdf in bdfs:
                interface = netdev_for_bdf(bdf)
                snapshot = snapshots[bdf]
                run(["ip", "link", "set", "dev", interface, "up"])

                channel_target = max(1, snapshot.channels // 2)
                if channel_target != snapshot.channels:
                    handles = open_descriptors(
                        descriptor_paths(bdf, last_vector=True)
                    )
                    run(["ethtool", "-L", interface, "combined", str(channel_target)])
                    read_held_descriptors(handles, allow_removed=True)
                    run(["ethtool", "-L", interface, "combined", str(snapshot.channels)])

                ring_target = 512 if max(snapshot.rx_ring, snapshot.tx_ring) < 512 else 256
                handles = open_descriptors(
                    descriptor_paths(bdf, last_vector=True)
                )
                run([
                    "ethtool", "-G", interface, "rx", str(ring_target),
                    "tx", str(ring_target),
                ])
                read_held_descriptors(handles)
                run([
                    "ethtool", "-G", interface, "rx", str(snapshot.rx_ring),
                    "tx", str(snapshot.tx_ring),
                ])

                # FM10K_CTRL_BAR4_ALLOWED is per-PF. Only PFs granted switch
                # BAR access by hardware expose UIO.
                exercise_uio(bdf, required=False, toggle_irq=True)
                run(["ip", "link", "set", "dev", interface, "down"])
                run(["ip", "link", "set", "dev", interface, "up"])
                validate_fm10k_device(bdf)
    finally:
        stop.set()
        reader.join(timeout=5)
    if reader.is_alive():
        raise TestFailure("debugfs reader did not stop")
    if reader.errors:
        raise TestFailure("debugfs reader errors:\n" + "\n".join(reader.errors))
    if not reader.read_count:
        raise TestFailure("debugfs reader made no progress")
    print(f"PASS: debugfs/ring/channel/link/UIO stress ({reader.read_count} reads)")


def sriov_lifecycle_test(bdfs: list[str], iterations: int) -> None:
    created = 0
    rejected = 0
    for iteration in range(1, min(iterations, 3) + 1):
        print(f"SR-IOV: lifecycle iteration {iteration}/{min(iterations, 3)}")
        for bdf in bdfs:
            try:
                set_sriov_numvfs(bdf, 1)
            except OSError as error:
                # FM10K_ERR_PARAM is -2. On a PF without a switch-assigned
                # GLORT Linux therefore reports ENOENT. Exercise and verify
                # that fail-closed allocation path instead of claiming that
                # the unprovisioned hardware supports a VF lifecycle.
                if error.errno != errno.ENOENT:
                    raise
                vf_dir = SYSFS_PCI / bdf
                if int(read_text(vf_dir / "sriov_numvfs")) != 0:
                    raise TestFailure(f"{bdf}: rejected VF allocation left VFs enabled")
                if any(vf_dir.glob("virtfn*")):
                    raise TestFailure(f"{bdf}: rejected VF allocation left virtfn links")
                validate_fm10k_device(bdf)
                interface = netdev_for_bdf(bdf)
                for arguments in (["-g"], ["-l"], ["-S"]):
                    run(["ethtool", *arguments, interface], quiet=True)
                rejected += 1
                print(
                    f"PASS: {bdf} rejected VF allocation without a switch GLORT "
                    "and retained a healthy PF"
                )
                continue
            virtfn = SYSFS_PCI / bdf / "virtfn0"
            deadline = time.monotonic() + 10
            while not virtfn.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            if not virtfn.exists():
                raise TestFailure(f"{bdf}: virtfn0 was not created")
            vf_bdf = virtfn.resolve().name
            validate_fm10k_device(vf_bdf, require_bound=False)
            set_sriov_numvfs(bdf, 0)
            if virtfn.exists():
                raise TestFailure(f"{bdf}: virtfn0 remained after VF disable")
            created += 1
    if created:
        print(f"PASS: SR-IOV PF/VF allocation and destruction lifecycle ({created})")
    if rejected:
        print(f"PASS: SR-IOV fail-closed allocation cleanup ({rejected})")


def verify_loaded_candidate(bdfs: list[str], module: Path) -> None:
    if not module.is_file():
        raise TestFailure(f"module does not exist: {module}")
    expected_version = run(
        ["modinfo", "-F", "version", str(module)], quiet=True
    ).stdout.strip()
    expected_srcversion = run(
        ["modinfo", "-F", "srcversion", str(module)], quiet=True
    ).stdout.strip()
    if expected_version != LOCAL_DRIVER_VERSION:
        raise TestFailure(
            f"candidate module version is {expected_version!r}, "
            f"expected {LOCAL_DRIVER_VERSION}"
        )
    version_path = Path("/sys/module/fm10k/version")
    srcversion_path = Path("/sys/module/fm10k/srcversion")
    loaded_version = read_text(version_path) if version_path.exists() else ""
    loaded_srcversion = read_text(srcversion_path) if srcversion_path.exists() else ""
    if loaded_version != expected_version or loaded_srcversion != expected_srcversion:
        raise TestFailure(
            "the running fm10k module is not the candidate: "
            f"loaded version/srcversion={loaded_version!r}/{loaded_srcversion!r}, "
            f"candidate={expected_version!r}/{expected_srcversion!r}"
        )
    for bdf in bdfs:
        interface = netdev_for_bdf(bdf)
        version = ethtool_driver_info(interface).get("version")
        if version != LOCAL_DRIVER_VERSION:
            raise TestFailure(f"{bdf}: loaded version is {version!r}")
    print(f"PASS: running module matches candidate {module}")


def restore_device(snapshot: DeviceSnapshot) -> list[str]:
    errors: list[str] = []
    try:
        interface = wait_for_binding(snapshot.bdf)
    except TestFailure as error:
        return [str(error)]
    commands = [
        ["ip", "link", "set", "dev", interface, "down"],
        ["ethtool", "-L", interface, "combined", str(snapshot.channels)],
        ["ethtool", "-G", interface, "rx", str(snapshot.rx_ring),
         "tx", str(snapshot.tx_ring)],
        ["ip", "link", "set", "dev", interface, "mtu", str(snapshot.mtu)],
    ]
    for command in commands:
        result = run(command, check=False, quiet=True)
        if result.returncode:
            errors.append(f"{' '.join(command)}: {result.stdout.strip()}")
    try:
        current_vfs = int(read_text(SYSFS_PCI / snapshot.bdf / "sriov_numvfs"))
        if current_vfs != snapshot.sriov_numvfs:
            if current_vfs:
                set_sriov_numvfs(snapshot.bdf, 0)
            if snapshot.sriov_numvfs:
                set_sriov_numvfs(snapshot.bdf, snapshot.sriov_numvfs)
    except (OSError, ValueError) as error:
        errors.append(f"{snapshot.bdf}: restore SR-IOV: {error}")
    state = "up" if snapshot.up else "down"
    result = run(
        ["ip", "link", "set", "dev", interface, state],
        check=False, quiet=True,
    )
    if result.returncode:
        errors.append(f"{interface}: restore {state}: {result.stdout.strip()}")
    return errors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--device", action="append", required=True, type=normalize_bdf,
        help="FM10K PCI BDF; repeat for every PF under test",
    )
    parser.add_argument(
        "--module", type=Path,
        help="require the running driver to exactly match this candidate",
    )
    parser.add_argument("--stress", action="store_true",
                        help="exercise debugfs, ring, channel, link and UIO races")
    parser.add_argument("--sriov", action="store_true",
                        help="exercise VF allocation/destruction")
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument(
        "--allow-configured", action="store_true",
        help="allow mutation of an addressed, routed, or enslaved interface",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    bdfs = list(dict.fromkeys(args.device))
    if args.iterations < 1:
        raise TestFailure("--iterations must be positive")
    mutating = bool(args.stress or args.sriov)
    if mutating and os.geteuid() != 0:
        raise TestFailure("mutating hardware tests require root")
    if (args.stress or args.sriov) and not args.module:
        raise TestFailure("stress and SR-IOV tests require --module candidate.ko")

    for bdf in bdfs:
        validate_fm10k_device(bdf)
    snapshots = {bdf: DeviceSnapshot(bdf) for bdf in bdfs}
    if mutating and not args.allow_configured:
        for snapshot in snapshots.values():
            reasons = interface_is_configured(snapshot.interface)
            if reasons:
                raise TestFailure(
                    f"{snapshot.bdf}/{snapshot.interface}: mutation refused: "
                    + ", ".join(reasons)
                )

    cursor = journal_cursor()
    test_error: BaseException | None = None
    cleanup_errors: list[str] = []
    try:
        if args.module:
            verify_loaded_candidate(bdfs, args.module)
        for bdf in bdfs:
            smoke_test(bdf)
        validate_uio_set(bdfs, required=bool(args.module))
        if args.stress:
            topology_stress(bdfs, snapshots, args.iterations)
        if args.sriov:
            sriov_lifecycle_test(bdfs, args.iterations)
    except BaseException as error:  # Preserve cleanup even for Ctrl-C.
        test_error = error
    finally:
        # A read-only preflight must never call into ndo_stop or any other
        # state-changing path.  Restore only after a selected mutating test.
        if mutating:
            for snapshot in snapshots.values():
                cleanup_errors.extend(restore_device(snapshot))

    messages = kernel_messages_after(cursor)
    if messages.strip():
        print("--- kernel messages emitted during test ---")
        print(messages.rstrip())
    fatal = fatal_kernel_messages(messages)
    if fatal:
        cleanup_errors.append("fatal kernel messages:\n" + "\n".join(fatal))
    if test_error:
        print(f"FAIL: {test_error}", file=sys.stderr)
    if cleanup_errors:
        print("FAIL: cleanup/log gate:\n" + "\n".join(cleanup_errors), file=sys.stderr)
    if test_error or cleanup_errors:
        return 1
    if mutating:
        print("PASS: all selected fm10k hardware tests completed and state was restored")
    else:
        print("PASS: all selected read-only fm10k checks completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except TestFailure as error:
        print(f"FAIL: {error}", file=sys.stderr)
        raise SystemExit(1)
