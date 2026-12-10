# Guidance for AI Agents

## Overview and Specification

For the purpose, CLI specification, options, and usage examples of
`eventfdtrace`, read [eventfdtrace.8.md](eventfdtrace.8.md).

## Kernel Internal API Dependency and Maintenance

`eventfdtrace` relies directly on unstable Linux kernel internals—including
internal data structures (such as `struct eventfd_ctx`, `wait_queue_entry_t`,
and `struct poll_wqueues`), internal function symbols probed via kprobes
(such as `eventfd_signal_mask` and `eventfd_ctx_do_read`), `drgn` kernel
debugging helpers, and BCC/eBPF Clang compilation against kernel headers.
Because these interfaces are not part of the stable Linux UAPI, this tool
may break on newer or different kernel versions.

If you are asked to fix, port, or extend `eventfdtrace`—especially when
adapting to kernel changes or resolving build/runtime failures—read
[METACODE.md](METACODE.md) before making changes. It documents the
architecture, kernel-internal mappings, probe strategies, and known
kernel/BCC caveats.

## Verification

After making changes, verify them with the test suite in `tests/`:

- Non-root CLI checks: `make check`
- Full kernel integration tests (requires root, `drgn`, debuginfo, and BCC):
  `sudo make check`
