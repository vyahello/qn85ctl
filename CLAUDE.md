# CLAUDE.md — qn85ctl

Python ≥3.12 CLI (`src/qn85ctl`) for retail Samsung Tizen TVs over SDB.
Reference device: QE55QN85BAUXUA (QN85B, Tizen 6.5, firmware 1722.1). The
maintainer's local interpreter is a pyenv virtualenv (3.15), but the project
must stay installer-agnostic: no pyenv assumptions in code or docs.

## Commands
- Install: `python -m pip install -e ".[dev]"`
- Lint: `ruff check src tests`
- Tests (offline): `python -m pytest`
- Other versions: `uv run --isolated --no-project --python 3.12 --with rich --with pytest --with-editable . python -m pytest`
- Integration (read-only, real TV): `QN85CTL_INTEGRATION_SERIAL=<ip>:26101 python -m pytest -m integration`

## Hard rules
- Every SDB call goes through `core/sdb_client.py` OPERATIONS (allowlist). Never add a generic "run shell command" path. Never use `shell=True`.
- Exit 0 with empty stdout is NOT success (`classify` → EMPTY_RESULT; `run_checked` raises).
- Only read-only operations may be retried. Never retry `was_execute` or anything `mutating=True`.
- Never report a number without a `Provenance`. If it can't be obtained, use `Provenance.UNAVAILABLE` and value `None`.
- `kill` / `vd_appuninstall` stay `Verification.UNVERIFIED` until a human verifies them on real hardware.
- Destructive flows: `safety.confirm_destructive` (type the exact id). No `--force` / `--yes` (test enforces). No bulk ops.
- Never store or print the raw DUID or REST identifiers (duid/id/udn/wifiMac). Use `register_secret` + `redact`.
- No hardcoded TV IPs, models or personal apps in code. Per-user data goes in `Config` (`recorded`, `protected_apps`).
- 26099 = local sdb server, 26101 = TV sdbd, 8001 = TV device-info REST, 8002 = TV remote-control (wss).
- Remote keys only from `remote/control.py` SAFE_KEYS (navigation). Never add power/volume/mute/digits/menu/info/source keys. The pairing token is a secret.
- REST `close_app` (DELETE :8001/api/v2/applications/<id>, verified on the reference TV) is only used by the e2e teardown, and only for apps the test itself started. Never close apps that were running before the test. Never retry it.
- DLNA cast (`cast/`, :9197): TV must be a private IP; URLs http(s) only; media types image/video/audio only. Local files are served one file at a time, on the private LAN IP, at a random secret path, after a self-check.
- `cast/helper_server.py` runs under Apple's /usr/bin/python3 (3.9) as a separate process: keep it stdlib-only, 3.9-compatible, never importing qn85ctl (ruff UP is disabled for it).
- `e2e run` launches apps on the real TV and needs an interactive `start` confirmation. The pytest suite tests the e2e engine only against the simulated TV.
- Root module is read-only research; never add exploit execution, firmware changes, or Vetro install.
- Don't run mutating commands (launch included) against the real TV in tests.
- Code must run on 3.12: no `except A, B:` without parentheses, no 3.13+-only APIs.

## Layout
See docs/architecture.md. Companion app is package data at `src/qn85ctl/companion/tizen-monitor/`.
