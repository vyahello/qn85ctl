# QN85 Monitor — optional Tizen companion app (Level 2 access)

A small Tizen **web** application that reads, through the **public** Tizen
SystemInfo API:

| Value | API | Notes |
|---|---|---|
| Total RAM | `tizen.systeminfo.getTotalMemory()` | bytes |
| Available RAM | `tizen.systeminfo.getAvailableMemory()` | bytes |
| Used RAM | total − available | only when both come from the same sample |
| CPU load | `tizen.systeminfo.getPropertyValue("CPU", …)` → `.load` | 0..1; shown as n/a if the TV doesn't provide it |

Every call is feature-detected. Unsupported calls or invalid values are shown
under "API errors" and sent as `null`; nothing is estimated. No API gives
per-process memory, so the app doesn't show it.

**Not yet verified on real hardware.** Whether `CPU.load` and the memory calls
return real values depends on the firmware and only becomes known once the app
runs on the TV. qn85ctl labels these samples `measured:tizen-api`.

## Privileges

Only `http://tizen.org/privilege/internet`, which the optional LAN upload
needs. The SystemInfo memory and CPU reads need no privilege. The app uses no
root, partner or platform privileges and no private APIs.

## Data sent (optional)

`POST http://<mac-lan-ip>:<port>/v1/samples` with header `X-QN85-Token`, body:

```json
{"v": 1, "samples": [{"ts": 1765148000000, "total_memory": 2700000000,
  "available_memory": 900000000, "cpu_load": 0.31, "errors": []}]}
```

The upload contains no DUID, no account data and no other identifiers. The app
only accepts a private IPv4 (10/8, 172.16/12, 192.168/16) as the upload host.

## Build and install (manual, on purpose)

qn85ctl doesn't install this app for you. Retail Samsung TVs only install WGT
packages signed with a **Samsung** certificate (author + distributor). The
distributor certificate must list the TV's DUID. The generic Tizen
`default_author_signer.p12` / `tizen_*_signer.p12` certificates that ship with
the SDK are **not** accepted.

1. Check prerequisites: `qn85ctl companion check`
2. Create a Samsung certificate profile with *Samsung Certificate Manager*
   (Tizen Studio or the Tizen VS Code extension). Choose **TV** and add the TV's
   DUID (`qn85ctl device duid --reveal`, shown only on that explicit request).
3. Package and sign, e.g. with the Tizen CLI:
   ```bash
   qn85ctl companion export ./tizen-monitor
   tizen package -t wgt -s <your-samsung-profile> -- ./tizen-monitor
   ```
   or open the folder in Tizen Studio / VS Code and run *Build Signed Package*.
4. Install the signed `.wgt` with **Apps2Samsung**, or
   `tizen install -n QN85Monitor.wgt -s <serial>`.
5. On your computer: `qn85ctl monitor start`. Note the URL and token it prints.
6. On the TV: open **QN85 Monitor**, enter your computer's LAN IP, the port and the
   token, then choose **Save & start upload**.

Full walkthrough: `docs/howto/measure-ram-cpu.md` in the qn85ctl repository.

Rollback: remove the app via Home > Apps > Settings > QN85 Monitor > Delete.

## Limitation: background sampling

`background-support` is disabled, and Tizen TV suspends web apps that aren't in
the foreground. While MEGOGO or another app is in front, **no samples are
taken**. So benchmark "before/after" RAM figures are only available just
before a launch and after you return to the monitor app. qn85ctl records a
missing sample as unavailable and never fills it in.
