# Contributing

## Scope

This repository contains production code, validation code, and long-window research artifacts. Keep changes scoped. Do not mix product logic, validation protocol changes, and unrelated cleanup in one patch unless they are inseparable.

## Local Setup

Build:

```bash
make build
```

Local runtime configuration:

```bash
cp tachyon.env.example tachyon.env
$EDITOR tachyon.env
source tachyon.env
```

`tachyon.env` is intentionally untracked. Adjust it for your own backend, build path, and local storage layout.

## Verification

Minimum verification for most code changes:

```bash
make test
make hygiene
```

Long-window and backend-backed validation entry points live under `tests/scripts/`.

## Repository Guidance

- Human-facing project entry points are `README.md`, this file, and `docs/README.md`.
- Repository-specific automation guidance lives in `AGENTS.md`.
- Keep generated outputs out of source directories. Use existing output roots such as `.tachyon-validation/` and `tmp/`.
- Preserve machine-readable artifacts and script marker conventions when touching `tests/scripts/`.
