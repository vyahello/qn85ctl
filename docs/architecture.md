# Architecture (for contributors)

```
src/qn85ctl/
├── cli.py                    argparse commands → thin handlers
├── ui.py                     rich output helpers
├── core/
│   ├── sdb_client.py         THE allowlist (OPERATIONS), execution, retry, classification, transcripts
│   ├── device.py             DeviceContext: pick device, reconnect, identity with provenance
│   ├── capability.py         parse + conservatively interpret `sdb capability`
│   ├── config.py             ~/.qn85ctl/config.json, data/report dirs, port constants
│   ├── db.py                 SQLite store (WAL, versioned migrations)
│   ├── safety.py             redaction + destructive-action confirmation
│   ├── hostcheck.py          Python version, macOS firewall (read-only)
│   └── models.py             dataclasses, Provenance, ProbeStatus
├── discovery/                `sdb devices` parsing, LAN scan, :8001 REST info, probes
├── inventory/                vd_applist / applist parsers, component knowledge base
├── diagnostics/collectors.py memory/cpu/storage/network/performance items
├── management/               launcher, gated app manager, optimization planner
├── security/root_assessment.py
├── benchmarking/launch_timer.py
├── monitor/receiver.py       companion HTTP receiver
├── reporting/report.py       JSON/Markdown
└── companion/tizen-monitor/  Tizen web app (bundled as package data)
```

## Design rules

- **Provenance on every value.** Diagnostics return `Value(value,
  provenance, note)`. If you can't measure it, return `Provenance.UNAVAILABLE`
  with `None`.
- **Classify, don't trust exit codes.** Use `classify()` / `run_checked()`.
  Exit 0 with empty output is not success.
- **Test without a TV.** Real outputs live in `tests/fixtures/`. Use the
  `make_client` fixture (a fake runner) for SDB and pass injectable
  clocks/inputs for anything interactive.

## Adding a read-only SDB operation

1. Add an `Operation` to `OPERATIONS` in `core/sdb_client.py` with
   `Verification.PROBE_ONLY` and, if it takes an argument, an `arg_validator`.
2. Add it to `PROBE_KEYS` in `discovery/probe.py`.
3. Run `qn85ctl device probe` on a real TV and record the result.
4. If it's useful and returns real data, change it to `VERIFIED`, write a
   parser and fixture-based tests.

## Verifying an operation

Mutating operations (`kill`, `vd_appuninstall`) start as `UNVERIFIED` and are
refused. To propose enabling one:

1. Test it manually with `sdb` on your own TV, on a target you don't mind
   losing (e.g. an app you can reinstall).
2. Open an issue with the model, firmware, the exact command and its output, and
   how you confirmed the result (e.g. the app disappeared from `vd_applist`).
3. The PR flips `Verification` and wires the command through
   `safety.confirm_destructive` with a pre-operation inventory snapshot and a
   post-operation check. No `--force`.

## Updating root research

Append an `Evidence` entry to `security/root_assessment.py` with the source URL,
the date you read it, the model families and firmware builds it covers, whether
root worked, and an honest quality rating. Don't execute or link exploit code.

## Database migrations

`core/db.py` keeps `PRAGMA user_version`. To change the schema, append a SQL
string to `MIGRATIONS` and bump `SCHEMA_VERSION`. Never edit a migration that
has already shipped.

## Running checks

```bash
python -m pip install -e ".[dev]"
ruff check src tests
python -m pytest
QN85CTL_INTEGRATION_SERIAL=<tv-ip>:26101 python -m pytest -m integration   # read-only, real TV
```
