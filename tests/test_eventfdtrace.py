#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
Test suite for eventfdtrace.

Non-root tests cover CLI argument parsing and help output.
Root tests exercise live kernel inspection (list, waiters) and eBPF tracing
(trace) against controlled eventfds, epoll, and (when available) KVM irqfd.
"""

import fcntl
import os
import re
import select
import struct
import subprocess
import sys
import threading
import time
import unittest

REPO_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EVENTFDTRACE = os.environ.get("EVENTFDTRACE", os.path.join(REPO_DIR, "eventfdtrace"))

IS_ROOT = os.geteuid() == 0
HAS_KVM = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)

requires_root = unittest.skipUnless(IS_ROOT, "requires root privileges")
requires_kvm = unittest.skipUnless(IS_ROOT and HAS_KVM, "requires root and /dev/kvm")

# KVM ioctl numbers (x86_64 / generic Linux)
KVM_CREATE_VM = 0xAE01
KVM_CREATE_IRQCHIP = 0xAE60
KVM_IRQFD = 0x4020AE76


def run_cmd(*args, timeout=30):
    return subprocess.run(
        [EVENTFDTRACE, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def wait_for_tracing_ready(proc, timeout=30.0):
    """Wait until eventfdtrace emits 'Tracing ...' on stderr."""
    deadline = time.monotonic() + timeout
    lines = []
    while time.monotonic() < deadline:
        remaining = max(0.0, deadline - time.monotonic())
        rlist, _, _ = select.select([proc.stderr], [], [], min(remaining, 0.5))
        if rlist:
            line = proc.stderr.readline()
            if not line:
                break
            lines.append(line)
            if line.startswith("Tracing "):
                return "".join(lines)
        elif proc.poll() is not None:
            break
    rest = proc.stderr.read() if proc.stderr else ""
    raise AssertionError(
        f"eventfdtrace did not report 'Tracing ...' within {timeout}s "
        f"(rc={proc.poll()}): {''.join(lines)}{rest}"
    )


class TestCLI(unittest.TestCase):
    """CLI parsing tests that do not require root privileges."""

    def test_help_root(self):
        res = run_cmd("help")
        self.assertEqual(res.returncode, 0, res.stderr)
        for sub in ("help", "list", "waiters", "trace"):
            self.assertIn(sub, res.stdout)

    def test_help_subcommands(self):
        for sub in ("list", "waiters", "trace"):
            res = run_cmd("help", sub)
            self.assertEqual(res.returncode, 0, f"{sub}: {res.stderr}")
            self.assertIn(f"eventfdtrace {sub}", res.stdout)

    def test_unknown_subcommand_help(self):
        res = run_cmd("help", "nonexistent")
        self.assertEqual(res.returncode, 2)

    def test_mutually_exclusive_trace_flags(self):
        res = run_cmd("trace", "-K", "-U")
        self.assertEqual(res.returncode, 2)

        res = run_cmd("trace", "-q", "-v")
        self.assertEqual(res.returncode, 2)

    def test_invalid_event_filter(self):
        res = run_cmd("trace", "-e", "invalid_event")
        self.assertEqual(res.returncode, 2)

    def test_invalid_target_formats(self):
        res = run_cmd("list", "notapid")
        self.assertEqual(res.returncode, 2)

        res = run_cmd("list", "0x1234")
        self.assertEqual(res.returncode, 2)

        res = run_cmd("waiters", "123:-1")
        self.assertEqual(res.returncode, 2)


@requires_root
class TestList(unittest.TestCase):
    """Tests for the 'list' subcommand."""

    def test_list_pid_fd_and_noheading(self):
        efd = os.eventfd(0)
        try:
            pid = os.getpid()
            res = run_cmd("list", f"{pid}:{efd}")
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = res.stdout.strip().splitlines()
            self.assertEqual(len(lines), 2, res.stdout)
            self.assertEqual(
                lines[0].split(), ["COMMAND", "PID", "FD", "ID", "CONTEXT"]
            )
            cols = lines[1].split()
            self.assertEqual(int(cols[1]), pid)
            self.assertEqual(int(cols[2]), efd)
            self.assertRegex(cols[4], r"^0x[0-9a-f]{16}$")

            res_n = run_cmd("list", "-n", f"{pid}:{efd}")
            self.assertEqual(res_n.returncode, 0, res_n.stderr)
            nlines = res_n.stdout.strip().splitlines()
            self.assertEqual(len(nlines), 1, res_n.stdout)
            self.assertEqual(nlines[0], lines[1])
        finally:
            os.close(efd)

    def test_list_dup_shares_context(self):
        efd1 = os.eventfd(0)
        efd2 = os.dup(efd1)
        try:
            pid = os.getpid()
            res = run_cmd("list", "-n", f"{pid}:{efd1}", f"{pid}:{efd2}")
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = res.stdout.strip().splitlines()
            self.assertEqual(len(lines), 2, res.stdout)
            ctx1 = lines[0].split()[4]
            ctx2 = lines[1].split()[4]
            self.assertEqual(ctx1, ctx2)
        finally:
            os.close(efd2)
            os.close(efd1)

    def test_list_non_eventfd_and_closed_fd_fail(self):
        rfd, wfd = os.pipe()
        try:
            pid = os.getpid()
            res = run_cmd("list", f"{pid}:{rfd}")
            self.assertEqual(res.returncode, 1)
            self.assertIn("doesn't open an eventfd", res.stderr)

            res_bad = run_cmd("list", f"{pid}:9999")
            self.assertEqual(res_bad.returncode, 1)
            self.assertIn("is not open", res_bad.stderr)
        finally:
            os.close(rfd)
            os.close(wfd)


@requires_root
class TestWaiters(unittest.TestCase):
    """Tests for the 'waiters' subcommand."""

    def test_waiters_pollwake_and_stack_trace_and_raw_ctx(self):
        efd = os.eventfd(0)
        ready = threading.Event()
        tid_box = []

        def poller():
            tid_box.append(threading.get_native_id())
            p = select.poll()
            p.register(efd, select.POLLIN)
            ready.set()
            p.poll(10000)

        t = threading.Thread(target=poller, daemon=True)
        t.start()
        ready.wait(timeout=5)
        time.sleep(0.15)
        try:
            pid = os.getpid()
            tid = tid_box[0]

            # Tabular output with header
            res = run_cmd("waiters", f"{pid}:{efd}")
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = res.stdout.strip().splitlines()
            self.assertGreaterEqual(len(lines), 2, res.stdout)
            self.assertEqual(
                lines[0].split(),
                ["COMMAND", "PID", "FD", "ID", "CONTEXT", "FUNC", "WAITER"],
            )
            cols = lines[1].split(None, 6)
            self.assertEqual(int(cols[1]), pid)
            self.assertEqual(int(cols[2]), efd)
            ctx = cols[4]
            self.assertRegex(ctx, r"^0x[0-9a-f]{16}$")
            self.assertEqual(cols[5], "pollwake")
            self.assertTrue(cols[6].endswith(f"[{tid}]"), cols[6])

            # -n / --noheading
            res_n = run_cmd("waiters", "-n", f"{pid}:{efd}")
            self.assertEqual(res_n.returncode, 0, res_n.stderr)
            self.assertEqual(len(res_n.stdout.strip().splitlines()), 1)

            # Raw EVENTFDCTX target
            res_ctx = run_cmd("waiters", "-n", ctx)
            self.assertEqual(res_ctx.returncode, 0, res_ctx.stderr)
            ctx_cols = res_ctx.stdout.strip().splitlines()[0].split(None, 6)
            self.assertEqual(ctx_cols[0], "-")
            self.assertEqual(ctx_cols[1], "-")
            self.assertEqual(ctx_cols[2], "-")
            self.assertEqual(ctx_cols[4], ctx)
            self.assertEqual(ctx_cols[5], "pollwake")
            self.assertTrue(ctx_cols[6].endswith(f"[{tid}]"), ctx_cols[6])

            # -k / --stack-trace
            res_k = run_cmd("waiters", "-k", f"{pid}:{efd}")
            self.assertEqual(res_k.returncode, 0, res_k.stderr)
            self.assertIn("        #0", res_k.stdout)
        finally:
            os.eventfd_write(efd, 1)
            t.join(timeout=5)
            os.close(efd)

    def test_waiters_blocking_read(self):
        efd = os.eventfd(0)
        ready = threading.Event()
        tid_box = []

        def reader():
            tid_box.append(threading.get_native_id())
            ready.set()
            os.eventfd_read(efd)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        ready.wait(timeout=5)
        time.sleep(0.15)
        try:
            pid = os.getpid()
            tid = tid_box[0]
            res = run_cmd("waiters", "-n", f"{pid}:{efd}")
            self.assertEqual(res.returncode, 0, res.stderr)
            cols = res.stdout.strip().splitlines()[0].split(None, 6)
            self.assertIn(
                cols[5],
                (
                    "default_wake_function",
                    "autoremove_wake_function",
                    "woken_wake_function",
                ),
            )
            self.assertTrue(cols[6].endswith(f"[{tid}]"), cols[6])
        finally:
            os.eventfd_write(efd, 1)
            t.join(timeout=5)
            os.close(efd)

    def test_waiters_epoll_callback(self):
        efd = os.eventfd(0)
        ep = select.epoll()
        ep.register(efd, select.EPOLLIN)
        try:
            pid = os.getpid()
            res = run_cmd("waiters", "-n", f"{pid}:{efd}")
            self.assertEqual(res.returncode, 0, res.stderr)
            cols = res.stdout.strip().splitlines()[0].split()
            self.assertEqual(cols[5], "ep_poll_callback")
            self.assertEqual(cols[6], "-")
        finally:
            ep.close()
            os.close(efd)

    @requires_kvm
    def test_waiters_kvm_irqfd_callback(self):
        kvm = os.open("/dev/kvm", os.O_RDWR)
        vm = None
        efd = os.eventfd(0)
        try:
            vm = fcntl.ioctl(kvm, KVM_CREATE_VM, 0)
            fcntl.ioctl(vm, KVM_CREATE_IRQCHIP)
            irqfd = struct.pack("IIII16s", efd, 4, 0, 0, b"\x00" * 16)
            fcntl.ioctl(vm, KVM_IRQFD, irqfd)

            pid = os.getpid()
            res = run_cmd("waiters", "-n", f"{pid}:{efd}")
            self.assertEqual(res.returncode, 0, res.stderr)
            cols = res.stdout.strip().splitlines()[0].split()
            self.assertEqual(cols[5], "irqfd_wakeup")
            self.assertEqual(cols[6], "-")
        finally:
            os.close(efd)
            if vm is not None:
                os.close(vm)
            os.close(kvm)


@requires_root
class TestTrace(unittest.TestCase):
    """Tests for the 'trace' subcommand."""

    def test_trace_user_write_and_read(self):
        efd = os.eventfd(0)
        pid = os.getpid()
        proc = subprocess.Popen(
            [EVENTFDTRACE, "trace", "-U", "-c", "2", f"{pid}:{efd}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            ready_msg = wait_for_tracing_ready(proc)
            self.assertIn("Tracing 1 target", ready_msg)

            os.eventfd_write(efd, 1)
            os.eventfd_read(efd)

            stdout, stderr = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, stderr)
            lines = stdout.strip().splitlines()
            self.assertEqual(len(lines), 2, stdout)
            self.assertIn("user write(", lines[0])
            self.assertIn(f"[pid:{pid} fd:{efd}]", lines[0])
            self.assertIn("user read(", lines[1])
            self.assertIn(f"[pid:{pid} fd:{efd}]", lines[1])
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            os.close(efd)

    def test_trace_event_filter(self):
        efd = os.eventfd(0)
        pid = os.getpid()
        proc = subprocess.Popen(
            [EVENTFDTRACE, "trace", "-U", "-e", "read", "-c", "1", f"{pid}:{efd}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            wait_for_tracing_ready(proc)
            os.eventfd_write(efd, 1)
            os.eventfd_read(efd)

            stdout, stderr = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, stderr)
            lines = stdout.strip().splitlines()
            self.assertEqual(len(lines), 1, stdout)
            self.assertIn("user read(", lines[0])
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            os.close(efd)

    @requires_kvm
    def test_trace_kernel_irqfd_read_with_stack_trace(self):
        kvm = os.open("/dev/kvm", os.O_RDWR)
        vm = None
        efd = os.eventfd(0)
        proc = None
        try:
            vm = fcntl.ioctl(kvm, KVM_CREATE_VM, 0)
            fcntl.ioctl(vm, KVM_CREATE_IRQCHIP)
            irqfd = struct.pack("IIII16s", efd, 4, 0, 0, b"\x00" * 16)
            fcntl.ioctl(vm, KVM_IRQFD, irqfd)

            pid = os.getpid()
            proc = subprocess.Popen(
                [
                    EVENTFDTRACE,
                    "trace",
                    "-K",
                    "-k",
                    "-e",
                    "read",
                    "-c",
                    "1",
                    f"{pid}:{efd}",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            wait_for_tracing_ready(proc)

            # Writing to the irqfd triggers irqfd_wakeup -> eventfd_ctx_do_read
            # inside the kernel.
            os.eventfd_write(efd, 1)

            stdout, stderr = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, stderr)
            self.assertIn("kernel read(", stdout)
            self.assertIn("eventfd_ctx_do_read", stdout)
            self.assertIn("irqfd_wakeup", stdout)
        finally:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            os.close(efd)
            if vm is not None:
                os.close(vm)
            os.close(kvm)


if __name__ == "__main__":
    unittest.main()
