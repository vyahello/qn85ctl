# Safety model

qn85ctl is meant to be run against a TV people actually watch. Its rules are
enforced in code and covered by tests, not just written here.

## Rules

1. **Read-only by default.** The only things that change what's on the TV's
   screen are launching an app (`was_execute`) and, if you paired the remote
   channel, pressing navigation keys. Both happen only when you ask: `e2e run`
   shows its plan and waits for you to type `start`.
2. **Allowlist, no shell.** Every SDB call is a named operation in
   `core/sdb_client.py` with a fixed command template. App IDs are validated
   against a strict pattern and the live inventory. Commands are run as argument
   lists with `shell=False`. There's no "run any command" feature.
3. **Unverified means disabled.** `kill` and `vd_appuninstall` exist in
   Samsung's tooling but haven't been verified on retail firmware, so they're
   refused.
4. **Destructive actions need your exact confirmation.** If one is ever
   enabled, qn85ctl shows the exact command, target, consequence and how to
   undo it, then requires you to **type the exact package ID**. There is no
   `--force` or `--yes`, and a test fails if one is added. There are no bulk
   operations.
5. **No made-up numbers.** Every value carries its source. Anything that can't
   be measured is shown as `unavailable`.
6. **Empty is not success.** An SDB command that exits 0 with no output is
   recorded as `EMPTY_RESULT`.
7. **Retries only for read-only operations.** A temporary SDB error triggers
   one retry for reads, never for a launch.
8. **Identifiers stay private.** The DUID, MAC address and other IDs are
   redacted in output, logs (`~/.qn85ctl/transcripts`, kept for 14 days), the
   database and reports. `device duid --reveal` is the only way to show the
   DUID.
9. **No root, no firmware changes.** The root module only reads capability
   flags and compares your model and firmware with public reports. It never
   runs exploits, installs root tools, downgrades firmware or touches
   partitions.
10. **Remote keys are allowlisted.** The remote-control channel (`:8002`) can
    only send Home, Back, Exit, arrows and OK. Power, volume, mute, number
    keys, Menu/Info and input switching are refused, so no key sequence can
    reach service menus, factory settings or a reset. The pairing token is
    stored hidden in the config (chmod 600) and redacted everywhere.
11. **Tests clean up after themselves.** `e2e run` restores the TV's
    starting state: Home, verified; apps it started are closed again with the
    TV's own close request (verified on the reference TV); an app that was on
    screen is brought back. Apps that were already running are never closed.
12. **Local network only.** The monitor receiver listens only on a private LAN
    address, needs a random per-session token, and accepts only strictly
    validated measurement data.

## Undoing things

| What | How to undo |
|---|---|
| App launch | Home or Back on the remote |
| Settings changes suggested by `cleanup plan` | Switch them back in the same menu |
| Removing an app via the TV's Apps menu | Reinstall from the Samsung app store |
| Companion app | Home → Apps → Settings → QN85 Monitor → Delete |
| macOS firewall rule for Python | `sudo /usr/libexec/ApplicationFirewall/socketfilterfw --remove "<Python.app>"` |
| Remote-control pairing | `qn85ctl remote unpair`; on the TV: Settings → General → External Device Manager → Device Connection Manager → Device List |
| Developer Mode | Apps → 1 2 3 4 5 → Off → restart TV |
| All qn85ctl data | Delete `~/.qn85ctl` |
