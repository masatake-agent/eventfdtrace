% EVENTFDTRACE 8 "2026-12" "eventfdtrace" "System Manager's Manual"

# NAME

eventfdtrace - inspect and trace Linux eventfd objects

# SYNOPSIS

**eventfdtrace** **help** [*SUBCOMMAND*]

**eventfdtrace** **list** [**-n**|**--noheading**] [*TARGET* ...]

**eventfdtrace** **waiters** [**-k**|**--stack-trace**] [**-n**|**--noheading**] [*TARGET* ...]

**eventfdtrace** **trace** [**-c** *COUNT*|**--count** *COUNT*] [**-k**|**--stack-trace**] [**-K**|**--kernel-only** | **-U**|**--user-only**] [**-e** *EVENT*[*,EVENT*...]|**--event** *EVENT*[*,EVENT*...]] [**-q**|**--quiet** | **-v**|**--verbose**] [*TARGET* ...]

# DESCRIPTION

**eventfdtrace** is an administrative tool for inspecting and dynamically
tracing Linux **eventfd**(2) kernel objects (`struct eventfd_ctx`).

While user-space tools such as **lsfd**(1) and **strace**(1) can inspect
eventfd file descriptors and system calls made by processes, they cannot
observe kernel-side endpoints that signal or consume an eventfd directly
inside the kernel, such as KVM `irqfd` / `ioeventfd`, `vhost` workers, or
`epoll` callbacks. **eventfdtrace** combines **drgn** (for resolving file
descriptors to kernel `struct eventfd_ctx` objects and walking wait queues)
with BCC/eBPF kprobes (for real-time tracing of kernel-space and user-space
operations).

Because **eventfdtrace** inspects live kernel memory and attaches eBPF
kprobes, it requires root privileges (`CAP_SYS_ADMIN` / `CAP_BPF`).

# TARGETS

The **list**, **waiters**, and **trace** subcommands accept zero or more
space-separated *TARGET* arguments. When multiple targets are given, their
union is inspected or traced. When no *TARGET* is given, all eventfds on
the system are selected.

Each *TARGET* takes one of the following forms:

*PID*
:   A positive decimal process ID. Selects all eventfd file descriptors
    currently open in that process.

*PID*:*FD*
:   A positive decimal process ID and a non-negative decimal file descriptor
    number separated by a colon (for example, `1119:7`). Selects that
    specific eventfd.

*EVENTFDCTX*
:   A `0x`-prefixed hexadecimal kernel address of a `struct eventfd_ctx`
    object (for example, `0xffff8a1640331280`). Supported by **waiters**
    and **trace**.

# SUBCOMMANDS

## help [*SUBCOMMAND*]

Display usage information for **eventfdtrace** or for a specific
*SUBCOMMAND*.

## list [**-n**|**--noheading**] [*TARGET* ...]

List open eventfd objects on the system (or those matching *TARGET* ...) in
a table with the following columns:

- **COMMAND**: Process command name (left-aligned, matching **lsfd**(1)).
- **PID**: Process ID.
- **FD**: File descriptor number.
- **ID**: Kernel eventfd ID (`EVENTFD.ID` from `/proc/PID/fdinfo/FD`).
- **CONTEXT**: Kernel address of `struct eventfd_ctx` in `0x`-prefixed hex.

Options:

**-n**, **--noheading**
:   Suppress the table header line.

## waiters [**-k**|**--stack-trace**] [**-n**|**--noheading**] [*TARGET* ...]

Statically inspect the wait queue (`ctx->wqh`) of each selected eventfd and
print all registered waiters in a table aligned with **list**:

- **COMMAND**, **PID**, **FD**, **ID**, **CONTEXT**: Same as **list**.
  When targeting a raw *EVENTFDCTX* address directly, **COMMAND**, **PID**,
  and **FD** are printed as `-`.
- **FUNC**: Kernel wake-up callback symbol registered on the wait queue
  (for example, `pollwake`, `default_wake_function`, `ep_poll_callback`,
  `irqfd_wakeup`, or `vhost_poll_wakeup`).
- **WAITER**: `COMM[TID]` for a waiting task, or `-` for asynchronous
  kernel callbacks that are not associated with a blocked thread.

Options:

**-k**, **--stack-trace**
:   Print the kernel stack trace of each waiting task indented beneath its
    table row. Asynchronous kernel callbacks (where **WAITER** is `-`) have
    no blocked thread and therefore produce no stack trace.

**-n**, **--noheading**
:   Suppress the table header line.

## trace [*OPTIONS*] [*TARGET* ...]

Dynamically trace kernel-space and/or user-space operations on the selected
eventfds and print each event in real time.

Each event line reports the acting thread (`COMM[TID]`), whether the
operation occurred on the `kernel` or `user` side, the operation type
(`read`, `write`, `poll`, or `remove`), the `struct eventfd_ctx` address,
and associated `[pid:... fd:...]` owners.

Options:

**-c** *COUNT*, **--count** *COUNT*
:   Stop after capturing *COUNT* events. Specify `0` for unlimited tracing
    (default: `1`).

**-k**, **--stack-trace**
:   Print a stack trace for each event: a kernel stack trace for `kernel`
    events and a user-space stack trace for `user` events.

**-K**, **--kernel-only**
:   Trace only kernel-side eventfd operations (`eventfd_signal_mask`,
    `eventfd_ctx_do_read`, `eventfd_ctx_remove_wait_queue`). Mutually
    exclusive with **-U**.

**-U**, **--user-only**
:   Trace only user-space eventfd operations (`eventfd_read`,
    `eventfd_write`, `eventfd_poll`). Mutually exclusive with **-K**.

**-e** *EVENT*[*,EVENT*...], **--event** *EVENT*[*,EVENT*...]
:   Filter traced operations by a comma-separated list of event types.
    Valid values are `read`, `write`, `poll`, and `remove` (default: all).

**-q**, **--quiet**
:   Suppress the `Tracing ...` status message on standard error. Mutually
    exclusive with **-v**.

**-v**, **--verbose**
:   Print each prepared target (`Tracing 0x... (pid: ..., fd: ...)`) on
    standard error. By default, a single summary line
    (`Tracing N targets`) is printed. Mutually exclusive with **-q**.

# REQUIREMENTS

- Root privileges.
- **drgn** and kernel debuginfo for the running kernel (via local
  `kernel-debuginfo` packages or `debuginfod`).
- **lsfd**(1) from `util-linux` supporting `--json` and `EVENTFD.ID`.
- **python3-bcc** and matching kernel headers (`kernel-devel`) for the
  **trace** subcommand.

# EXAMPLES

List all eventfds on the system:

```
# eventfdtrace list
```

List all eventfds of PID 1087 together with FD 7 of PID 1119 without a
header:

```
# eventfdtrace list -n 1087 1119:7
```

Inspect all waiters on eventfds owned by a QEMU process (PID 3417406):

```
# eventfdtrace waiters 3417406
```

Show kernel stack traces for tasks waiting on PID 1119, FD 7:

```
# eventfdtrace waiters -k 1119:7
```

Discover active kernel-side eventfds (such as `vhost` or KVM `irqfd`) in a
QEMU process:

```
# eventfdtrace trace -K -c 10 3417406
```

Trace kernel-side `read` operations on a specific FD with kernel stack
traces:

```
# eventfdtrace trace -K -k -e read -c 5 3417406:48
```

# NOTES

Because **waiters** inspects live kernel wait queues via **drgn** without
holding kernel spinlocks, concurrent modifications (for example, a process
rapidly entering and leaving **poll**(2)) can invalidate an entry during
traversal. **eventfdtrace** automatically retries reading the wait queue
and emits a warning if the race persists.

The **trace** subcommand attaches kprobes to internal kernel functions
(`eventfd_signal_mask`, `eventfd_ctx_do_read`, `eventfd_read`, etc.) whose
names or inlining behavior may change across kernel versions.

# EXIT STATUS

**0**
:   Success.

**1**
:   Runtime error (for example, target PID or FD not found, target FD is
    not an eventfd, or no matching eventfds could be prepared).

**2**
:   Command-line usage or argument parsing error.

# SEE ALSO

**eventfd**(2), **lsfd**(1), **strace**(1), **drgn**(1)

# AUTHOR

Masatake YAMATO

# LICENSE

MIT License. See the `LICENSE` file distributed with **eventfdtrace**.
