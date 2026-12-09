# Changelog

## 0.3.0

- **Unattended e2e performance tests:** `qn85ctl e2e run --suite smoke|standard|soak`
  - Launches apps like a person and measures when they're **on screen**, using
    the TV's own window state (`:8001/api/v2/applications/<id>`, `visible`).
  - Presses Home through the remote-control channel and times how long the app
    takes to leave the screen.
  - Times round trips and the inventory read, and snapshots which apps are
    running in the background.
  - Reports warm and cold launches separately and detects slow-down over a
    soak run.
  - Ends with a verdict (FAST / ACCEPTABLE / SLOW / DEGRADED), findings with
    evidence and confidence, and a speed-up playbook. `e2e compare` checks
    whether a change helped.
- **Remote control:** `qn85ctl remote pair|status|press|unpair`. Minimal
  WebSocket client using only the standard library. Navigation keys only; the
  token is secret.
- **Cast to TV:** `qn85ctl cast show <file|URL>`, `cast status` and
  `cast stop` show images, video and audio full screen via the TV's DLNA
  renderer. Local files are served one at a time on the LAN at a secret path,
  after a firewall self-check.
- **e2e teardown:** restores the TV's starting state. It presses Home
  (verified), closes only the apps the test started, and brings back the app
  that was on screen. Apps that the TV keeps reporting as "visible" behind the
  Home screen are learned and handled.
- Database schema v2 (`e2e_runs`); existing databases upgrade automatically.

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
