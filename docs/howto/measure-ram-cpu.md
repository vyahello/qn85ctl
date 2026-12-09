# How to measure RAM and CPU

On retail Samsung TVs, SDB can't read memory or CPU. There's no shell,
`/proc` is off limits, and there's no process list. qn85ctl reports these
values as **unavailable** rather than guessing. There are two honest ways to
get them.

| Method | RAM | CPU load | Effort |
|---|---|---|---|
| A. TV's Device Care screen, typed in by you | used % | — | 1 minute |
| B. Companion app (official Tizen API) | total + available, every few seconds | if the firmware provides it | ~30 min one-time setup |

Neither method can show how much memory or CPU a *single app* uses. No public
interface on the TV exposes that.

## A. Record Device Care readings (quick)

1. On the TV: **Settings → Support → Device Care → Start Device Care**.
2. Note the memory and storage figures.
3. Record them:

   ```bash
   qn85ctl diagnostics record --metric devicecare_ram_used_pct --value 61 --note "idle, after restart"
   qn85ctl diagnostics record --metric devicecare_storage_free_gb --value 4.2
   ```

Recordings are labelled `manual` in every report. Take them in comparable
situations, for example right after a restart and again after a day of use.

## B. Companion app + monitor (continuous)

The companion is a small Tizen web app ("QN85 Monitor") that reads
`tizen.systeminfo.getTotalMemory()`, `getAvailableMemory()` and
`getPropertyValue("CPU").load`, and sends the values to qn85ctl on your
computer.

### 1. Get a Samsung certificate (one-time)

Retail TVs only install apps signed with a **Samsung** certificate that lists
the TV's DUID (its unique ID). The generic Tizen certificates aren't accepted.

1. Find the DUID: `qn85ctl device duid --reveal`. Keep it private.
2. In Tizen Studio's or the VS Code extension's **Certificate Manager**, create
   a new **Samsung** certificate profile: choose **TV**, sign in with a Samsung
   account, and add the DUID when asked for distributor devices.

`qn85ctl companion check` shows whether a certificate and the Tizen CLI were
found.

### 2. Build and install the app

```bash
qn85ctl companion export ./tizen-monitor
tizen package -t wgt -s <your-certificate-profile> -- ./tizen-monitor
tizen install -n ./tizen-monitor/QN85Monitor.wgt -s <TV-IP>:26101
```

Or open `./tizen-monitor` in Tizen Studio / VS Code and use **Build Signed
Package**, or install the `.wgt` with Apps2Samsung.

### 3. Start the receiver on your computer

```bash
qn85ctl monitor start
```

It prints an address and a one-time **token**:

```
Receiver listening on http://192.168.1.20:8765/v1/samples
Token (enter it in the Tizen Monitor app settings): bvUt…
```

The receiver only listens on your local network address and rejects requests
without the token. A new token is generated every time it starts.

> **macOS:** if the firewall is on, macOS drops connections to apps it has no
> rule for. `qn85ctl doctor` and `monitor start` warn you and print the two
> commands to fix it. You can also add the rule in **System Settings → Network
> → Firewall → Options**. See [Troubleshooting](../troubleshooting.md#monitor-socket-is-not-connected).

### 4. Connect the app

Open **QN85 Monitor** on the TV and enter your computer's IP, the port and the
token. Then choose **Save & start upload**. The app shows live values; on your
computer:

```bash
qn85ctl monitor status           # samples received
qn85ctl diagnostics memory
qn85ctl diagnostics cpu
qn85ctl monitor export           # all samples as JSON
```

### Limitations

- The app only samples **while it's on screen**. Tizen suspends background web
  apps, so you get readings before and after using another app, not during.
  Benchmarks pick these up automatically if the monitor is running.
- Whether `CPU.load` works depends on the firmware. If it doesn't, the app
  shows "n/a" and records the API error; nothing is estimated.
