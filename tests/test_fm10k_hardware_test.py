#!/usr/bin/env python3
"""Offline unit tests for the fm10k hardware harness itself."""

import argparse
import errno
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import fm10k_hardware_test as hardware


class HardwareHarnessTest(unittest.TestCase):
    def test_normalize_bdf(self) -> None:
        self.assertEqual(hardware.normalize_bdf("6F:00.0"), "0000:6f:00.0")
        self.assertEqual(hardware.normalize_bdf("0000:70:00.0"), "0000:70:00.0")
        with self.assertRaises(argparse.ArgumentTypeError):
            hardware.normalize_bdf("enp1s0")

    def test_parse_ring_parameters(self) -> None:
        output = """Pre-set maximums:\nRX: 4096\nTX: 4096\nCurrent hardware settings:\nRX:\t256\nTX:\t512\n"""
        self.assertEqual(hardware.parse_ring_parameters(output), (256, 512))

    def test_parse_combined_channels(self) -> None:
        output = """Pre-set maximums:\nCombined: 128\nCurrent hardware settings:\nCombined:\t64\n"""
        self.assertEqual(hardware.parse_combined_channels(output), 64)

    def test_kernel_crash_gate(self) -> None:
        normal = "fm10k 0000:6f:00.0 ens11: NIC Link is Down"
        crash = normal + "\nBUG: unable to handle page fault\n"
        self.assertEqual(hardware.fatal_kernel_messages(normal), [])
        self.assertEqual(len(hardware.fatal_kernel_messages(crash)), 1)

    def test_supported_id_scope(self) -> None:
        self.assertEqual(hardware.SUPPORTED_VENDOR, "0x8086")
        self.assertEqual(
            hardware.SUPPORTED_DEVICES,
            {"0x15a4", "0x15a5", "0x15d0", "0x15d5"},
        )

    def test_hardware_source_keeps_preflight_read_only(self) -> None:
        source = Path(hardware.__file__).read_text(encoding="utf-8")
        self.assertIn("if mutating:\n            for snapshot", source)
        self.assertNotIn("insmod", source)
        self.assertNotIn('["modprobe", "-r", "fm10k"]', source)

    def test_descriptor_open_retries_transient_rtnl_contention(self) -> None:
        path = mock.Mock()
        descriptor = io.BytesIO(b"snapshot")
        path.open.side_effect = [
            OSError(errno.EAGAIN, "Resource temporarily unavailable"),
            descriptor,
        ]
        with mock.patch.object(hardware.time, "sleep") as sleep:
            self.assertIs(hardware.open_descriptor(path), descriptor)
        self.assertEqual(path.open.call_count, 2)
        sleep.assert_called_once_with(0.01)

    def test_descriptor_reader_tolerates_disappearing_debugfs_directory(self) -> None:
        stop = hardware.threading.Event()
        reader = hardware.DescriptorReader(["0000:6f:00.0"], stop)
        missing = FileNotFoundError(errno.ENOENT, "directory replaced")
        with mock.patch.object(hardware, "descriptor_paths", side_effect=missing), \
             mock.patch.object(hardware.time, "sleep", side_effect=lambda _: stop.set()):
            reader.run()
        self.assertEqual(reader.errors, [])

    def test_sriov_missing_glort_is_a_verified_fail_closed_path(self) -> None:
        bdf = "0000:6f:00.0"
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory) / bdf
            device.mkdir()
            (device / "sriov_numvfs").write_text("0\n", encoding="utf-8")
            missing_glort = FileNotFoundError(errno.ENOENT, "no switch GLORT")
            with mock.patch.object(hardware, "SYSFS_PCI", Path(directory)), \
                 mock.patch.object(hardware, "set_sriov_numvfs",
                                   side_effect=missing_glort), \
                 mock.patch.object(hardware, "validate_fm10k_device"), \
                 mock.patch.object(hardware, "netdev_for_bdf", return_value="ens11"), \
                 mock.patch.object(hardware, "run") as run:
                hardware.sriov_lifecycle_test([bdf], 1)
        self.assertEqual(run.call_count, 3)

    def test_sriov_control_uses_one_unbuffered_write(self) -> None:
        with mock.patch.object(hardware.os, "open", return_value=17) as open_fd, \
             mock.patch.object(hardware.os, "write", return_value=2) as write, \
             mock.patch.object(hardware.os, "close") as close:
            hardware.set_sriov_numvfs("0000:6f:00.0", 1)
        open_fd.assert_called_once_with(
            hardware.SYSFS_PCI / "0000:6f:00.0" / "sriov_numvfs",
            hardware.os.O_WRONLY,
        )
        write.assert_called_once_with(17, b"1\n")
        close.assert_called_once_with(17)


if __name__ == "__main__":
    unittest.main()
