# Compatibility

## Tested devices

| Model | Year | Tizen | Firmware | Status |
|---|---|---|---|---|
| QE55QN85BAUXUA (QN85B) | 2022 | 6.5 | T-PTMDEUC-1722.1 | Reference device: everything below verified |

Other Tizen TVs from 2018 onward probably work, since they use the same SDB and
`0 vd_applist` / `0 applist` / `0 was_execute` commands. They haven't been
tested, though. Please [send a device
report](https://github.com/vyahello/qn85ctl/issues/new?template=device_report.md).

## What works on the reference device

| Operation | Result |
|---|---|
| `sdb devices`, `get-state`, `get-serialno`, `capability` | ✅ |
| `shell 0 vd_applist` — user apps with full metadata | ✅ |
| `shell 0 applist` — package catalog (426 entries; not processes) | ✅ |
| `shell 0 was_execute <app>` — launch | ✅ |
| `shell 0 getduid` | ✅ (always redacted) |
| `GET :8001/api/v2/` — power state, model code, network type | ✅ (`firmwareVersion` reports "Unknown") |
| plain `shell <cmd>` (`uptime`, `cat /proc/meminfo`, `id`, `df`) | ⚠️ exit 0, empty |
| `shell app_launcher -S`, `shell 0 appid2pid`, `shell 0 vd_appinfo` | ⚠️ exit 0, empty |
| `pull` of `/proc`, `/etc`, `/tmp`, app and SDK directories | ❌ refused |
| `shell 0 getappinstallpath` | ❌ "closed" |
| `shell 0 kill`, `shell 0 vd_appuninstall` | not tested, disabled |

Capability flags on the reference device: `intershell_support:disabled`,
`sdbd_rootperm:disabled`, `rootonoff_support:disabled`,
`appcmd_support:disabled`, `appid2pid_support:enabled`,
`filesync_support:pushpull`.

## Computers

| OS | Status |
|---|---|
| macOS (Apple silicon) | Tested |
| Linux | CI-tested (unit tests); not tested against a TV |
| Windows | Untested; `sdb.exe` discovery is implemented |

Python 3.12, 3.13, 3.14 and 3.15 are tested.
