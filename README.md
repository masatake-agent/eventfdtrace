# eventfdtrace

**eventfdtrace** is a Linux administrative utility for inspecting and tracing
`eventfd(2)` kernel objects (`struct eventfd_ctx`), including kernel-side
endpoints such as KVM `irqfd` / `ioeventfd`, `vhost`, and `epoll` callbacks.

## Examples

### List eventfd objects of a process

```console
# eventfdtrace list 1174
COMMAND              PID   FD     ID CONTEXT
NetworkManager      1174    3      2 0xffff8a37cfc179c0
NetworkManager      1174    4      3 0xffff8a37cfc17f40
NetworkManager      1174    7      4 0xffff8a37cfc17ac0
```

### Inspect tasks and kernel callbacks waiting on eventfds

```console
# eventfdtrace waiters 1174
COMMAND              PID   FD     ID CONTEXT            FUNC                  WAITER
NetworkManager      1174    3      2 0xffff8a37cfc179c0 pollwake              NetworkManager[1174]
NetworkManager      1174    4      3 0xffff8a37cfc17f40 pollwake              gmain[1176]
NetworkManager      1174    7      4 0xffff8a37cfc17ac0 pollwake              gdbus[1178]
```

Kernel-side callbacks (such as KVM `irqfd` or `epoll`) show their wake-up
callback symbol with `-` in the `WAITER` column:

```console
# eventfdtrace waiters 3417406:48
COMMAND              PID   FD     ID CONTEXT            FUNC                  WAITER
qemu-system-x86  3417406   48   1940 0xffff8a2fc260acc0 irqfd_wakeup          -
```

### Trace kernel-side eventfd activity in real time

Discover active kernel-side eventfds in a QEMU/KVM process (`-K`):

```console
# eventfdtrace trace -K -c 3 3417406
Tracing 24 targets
CPU 0/KVM[3417440]: kernel write(0xffff8a2fc260a100) [pid:3417406 fd:45]
vhost-3417406[3417447]: kernel write(0xffff8a2fc260acc0) [pid:3417406 fd:48]
vhost-3417406[3417447]: kernel read(0xffff8a2fc260acc0) [pid:3417406 fd:48]
```

Focus on a specific `PID:FD` with kernel stack traces (`-k`) to see
`vhost_net` signaling KVM's `irqfd`:

```console
# eventfdtrace trace -K -k -c 2 3417406:48
Tracing 1 target
vhost-3417406[3417447]: kernel write(0xffff8a2fc260acc0) [pid:3417406 fd:48]
        eventfd_signal_mask+0x5 [kernel]
        handle_rx+0x304 [vhost_net]
        vhost_run_work_list+0x4a [vhost]
        vhost_task_fn+0x51 [kernel]
        ret_from_fork+0x1a1 [kernel]
        ret_from_fork_asm+0x1a [kernel]
vhost-3417406[3417447]: kernel read(0xffff8a2fc260acc0) [pid:3417406 fd:48]
        eventfd_ctx_do_read+0x5 [kernel]
        irqfd_wakeup+0xec [kvm]
        __wake_up_common+0x8a [kernel]
        eventfd_signal_mask+0x7e [kernel]
        handle_rx+0x304 [vhost_net]
        vhost_run_work_list+0x4a [vhost]
        vhost_task_fn+0x51 [kernel]
        ret_from_fork+0x1a1 [kernel]
        ret_from_fork_asm+0x1a [kernel]
```

## Requirements

Running `eventfdtrace` requires root privileges and the following software:

- **Python 3** (3.10 or later)
- **drgn** and kernel debuginfo for the running kernel (via local
  `kernel-debuginfo` packages or `debuginfod`)
- **lsfd(1)** from `util-linux` (with `--json` and `EVENTFD.ID` support)
- **python3-bcc** and matching kernel headers (`kernel-devel`) for the
  `trace` subcommand
- **go-md2man** or **pandoc** (optional, for building the man page)

### Installing dependencies on Fedora 44

```sh
sudo dnf install drgn python3-bcc kernel-devel-$(uname -r) util-linux
```

For kernel debuginfo, either rely on Fedora's `debuginfod` service or
install the debuginfo package locally:

```sh
sudo dnf debuginfo-install kernel-core-$(uname -r)
```

To build the man page locally, also install `go-md2man` (or `pandoc`):

```sh
sudo dnf install go-md2man
```

## Documentation

See [eventfdtrace.8.md](eventfdtrace.8.md) for usage, options, requirements,
and examples.

To build and view the man page locally (requires `go-md2man` or `pandoc`):

```sh
make
man -l ./eventfdtrace.8
```

## Kernel Compatibility

Because `eventfdtrace` depends on internal Linux kernel APIs (internal data
structures and function symbols) rather than the stable UAPI, it may break
when running on different or newer kernel versions.

The author has tested this tool on RHEL 10 and Fedora 44. If it does not
work in your environment and you have access to an AI coding assistant,
consider having the AI read [METACODE.md](METACODE.md) and adapt the code
for your kernel.

## Testing

The test suite uses Python's standard `unittest` module (no external test
dependencies).

Run CLI tests without root privileges:

```sh
make check
```

Run the full test suite (including live kernel `list`, `waiters`, and
`trace` tests against controlled `eventfd`, `epoll`, and—when `/dev/kvm`
is available—KVM `irqfd` objects) as root:

```sh
sudo make check
```

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for
details.
