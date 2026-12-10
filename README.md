# eventfdtrace

**eventfdtrace** is a Linux administrative utility for inspecting and tracing
`eventfd(2)` kernel objects (`struct eventfd_ctx`), including kernel-side
endpoints such as KVM `irqfd` / `ioeventfd`, `vhost`, and `epoll` callbacks.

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
