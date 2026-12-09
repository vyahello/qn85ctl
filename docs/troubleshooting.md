# Troubleshooting

Start with `qn85ctl doctor`. It checks Python, `sdb`, the connection, the TV's
power state and (on macOS) the firewall. For any error, re-run the command with
`--debug` to see the full traceback.

## "sdb executable not found"

Install the Tizen tools ([getting started, step 2](getting-started.md#2-install-sdb)),
then either put `sdb` on your `PATH` or run:

```bash
qn85ctl config set sdb-path /path/to/sdb
```

## "No TV in 'device' state" / connection fails

1. Is the TV on? `qn85ctl doctor` checks the TV's network endpoint and reports
   its power state even when SDB is down. Standby can drop SDB.
2. Is Developer Mode on, with **this computer's current IP**? If your
   computer's IP changed (common with DHCP), update it in the Developer Mode
   dialog on the TV and **restart the TV**.
3. Did the TV's IP change? `qn85ctl connect --scan` finds it.
4. Reset the local sdb server: `sdb kill-server`, then `qn85ctl connect <TV-IP>`.

qn85ctl tries reconnecting **once** by itself when the saved TV has dropped off,
and says so.

## "No route to host" (macOS), while the TV is on

Symptoms:

- `qn85ctl remote pair` or `e2e run` fails with *No route to host*.
- `sdb connect` from your terminal fails.
- `doctor` shows **TV info endpoint: blocked on this computer**.
- Yet `sdb devices` still lists the TV.

The cause is macOS **Local Network privacy**. Apps need permission to contact
devices on your home network. The already-running `sdb` server may have that
permission while your terminal app doesn't.

Fix: **System Settings → Privacy & Security → Local Network**, switch on the
app you run qn85ctl from (Terminal, iTerm, VS Code, PyCharm…), then quit and
reopen it.

## "Port 26099 is the sdb server on this computer"

You passed 26099 as the TV port. The TV listens on **26101**. Just give the IP:
`qn85ctl connect 192.168.1.50`.

## A command returns nothing / "EMPTY_RESULT"

Expected on retail firmware. Ordinary shell commands (`uptime`, `cat
/proc/meminfo`, `df`) return exit code 0 with **no output**. qn85ctl treats that
as "unsupported", never as success. `qn85ctl device probe` shows what your TV
allows.

## "You cannot pull files from this path"

Expected. Retail firmware refuses `sdb pull` for system and app directories.

## Monitor: "Socket is not connected"

The receiver starts, but every connection is dropped before it can be read.
On macOS this is the **Application Firewall**. It's on, and the Python running
qn85ctl has no rule, so macOS silently cuts incoming connections.
`qn85ctl doctor` shows:

```
macOS firewall: firewall is on and this Python has no rule — incoming connections will be dropped
```

Fix it with the two commands doctor prints. They need your password and change
a security setting, so review them first:

```bash
sudo /usr/libexec/ApplicationFirewall/socketfilterfw --add "<path to Python.app>"
sudo /usr/libexec/ApplicationFirewall/socketfilterfw --unblockapp "<path to Python.app>"
```

Or use **System Settings → Network → Firewall → Options → +** and choose the
same `Python.app`. Each Python install (pyenv, Homebrew, uv…) is a separate
app as far as the firewall is concerned, so the rule is needed again after
switching Python versions.

Test it from a second terminal with the token from `monitor start`:

```bash
curl -H "X-QN85-Token: <token>" http://<your-LAN-IP>:8765/v1/ping   # → {"ok": true}
```

On Linux, allow the port in your firewall (e.g. `sudo ufw allow from
192.168.0.0/16 to any port 8765 proto tcp`). On Windows, allow Python on
**private** networks when prompted.

## Monitor: "Address already in use"

Another receiver or program uses the port. Check with `qn85ctl monitor status`,
stop it with `qn85ctl monitor stop`, or pick another port: `qn85ctl monitor
start --port 9000`.

## Companion app won't install

Retail TVs need a **Samsung** certificate whose distributor part lists the
TV's DUID. Generic Tizen certificates fail. See
[measure RAM and CPU](howto/measure-ram-cpu.md#1-get-a-samsung-certificate-one-time).

## Config or database problems

- A corrupt `~/.qn85ctl/config.json` is moved aside automatically
  (`config.corrupt-<time>.json`) and defaults are used.
- To start fresh, delete `~/.qn85ctl/`. This deletes your history.
- Use a different data folder with `QN85CTL_HOME=/some/dir qn85ctl …`.
