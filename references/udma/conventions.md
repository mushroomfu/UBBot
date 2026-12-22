# UDMA Conventions

## Development Conventions

- Follow Linux kernel C style and existing UDMA naming.
- Prefer high-level UBCORE/UDMA APIs over direct low-level ioctl shortcuts.
- Keep user-mode and kernel-mode responsibilities separated.
- Treat UMMU interactions as integration boundaries, not internal implementation details.

## Team Conventions

The UDMA development assets use a multi-agent pattern:

- team lead for orchestration and task splitting
- architect for design and dependency reasoning
- developer for implementation
- QA engineer for tests
- debug expert for failure analysis

## UT Conventions

- Unit tests are C++14 with gtest/mockcpp.
- Tests include the tested `.c` file directly rather than linking `.o` artifacts.
- Shared stubs live in `test_stub.c`.
- The template uses AAA structure and calls `GlobalMockObject::verify()`.

## Review Conventions

Reviews must cover resource lifetime, lock/concurrency, API contract, security, queue state, UMMU integration, and diagnostics. A green compile is not enough.
