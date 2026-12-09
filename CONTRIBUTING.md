# Contributing

Thanks for helping. The most valuable contributions are:

1. **Device reports.** Run `qn85ctl device capabilities --json` and `qn85ctl
   device probe` on your TV and open a [device
   report](.github/ISSUE_TEMPLATE/device_report.md). This tells everyone what
   works on which model and firmware.
2. **Verified operations.** Proof that an `UNVERIFIED` operation works safely on
   real hardware. See [architecture.md](docs/architecture.md#verifying-an-operation).
3. **Bug fixes and docs.**

## Ground rules

These are enforced by tests and review:

- All SDB access goes through the allowlist in `core/sdb_client.py`. Don't add
  a generic "run a shell command" path, and never use `shell=True`.
- Don't add `--force`, `--yes` or bulk destructive operations.
- Every reported value needs a `Provenance`. Don't estimate what you can't
  measure.
- Never log, store or print the DUID or other device identifiers. Use
  `register_secret()` and `redact()`.
- No exploit code, root installers or firmware modification. Root research is
  limited to documented public evidence.
- Tests must run without a TV. Put captured outputs in `tests/fixtures/`, after
  removing anything identifying.

## Workflow

```bash
pip install -e ".[dev]"
ruff check src tests
pytest
```

Keep pull requests focused, and add a test for every behaviour change.
