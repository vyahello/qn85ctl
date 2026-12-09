# Changelog

## 0.2.0

- **Install:** Python 3.12+ (previously 3.15 only); install with pipx, uv or
  pip. The companion app is bundled (`qn85ctl companion export`). CI runs on
  Linux and macOS with Python 3.12–3.15.
- **Configuration:** personal data moved out of the code. New `qn85ctl config
  show|set|unset|protect|unprotect`. Protected apps, the recorded firmware and
  the model are per user. A corrupt config is backed up automatically, and
  saves are atomic.
- **Device info:** reads the TV's device-info endpoint (`:8001/api/v2/`) for
  power state, model code and network type, with identifiers stripped. New
  provenance tag `measured:tv-rest`.
- **Robustness:**
  - Read-only SDB calls retry once on temporary errors; launches never retry.
  - Reconnects once automatically when the TV drops off.
  - Output is decoded as UTF-8.
  - SQLite uses WAL mode, a busy timeout and versioned migrations.
  - Transcripts are rotated after 14 days.
  - New `--debug` flag; other unexpected errors give a short message.
- **macOS firewall:** `doctor` and `monitor start` detect when the firewall
  will drop the receiver's connections and print the fix. Dropped connections
  are logged as one line instead of a traceback.
- **Root assessment:** compares your model family and firmware build with each
  public report.
- **Benchmarks:** generic scenarios (`home`, `return-home`, `cold-start`,
  `hdmi-switch --input X`, `app --name N`).
- **Scan:** `connect --scan` lists Samsung TVs with model, power state and
  whether SDB is reachable.
- **Reports:** saved to `~/.qn85ctl/reports` by default, or `--out DIR`.
- **Docs:** getting started, how-to guides, troubleshooting, safety model,
  compatibility, architecture.

## 0.1.0

- First version, built against a QE55QN85BAUXUA (Tizen 6.5, firmware 1722.1).
