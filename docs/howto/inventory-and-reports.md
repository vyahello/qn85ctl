# How to inspect apps and generate reports

## What's installed

```bash
qn85ctl apps list                     # user apps: version, size, use count, protected ★
qn85ctl apps list --detailed          # + install date, path, removable, network, update status
qn85ctl apps search netflix           # user apps and system packages
qn85ctl apps info org.tizen.netflix-app
qn85ctl apps packages                 # every package entry with an inferred category
qn85ctl apps packages --category advertising-analytics
```

Categories:

- `core-home-ui`
- `web-runtime`
- `av-hdmi-cec`
- `network`
- `input-accessibility`
- `package-update-security`
- `system-maintenance`
- `advertising-analytics`
- `preview-recommendation`
- `smartthings-iot`
- `voice-assistant`
- `ambient-art`
- `gaming`
- `help-docs`
- `hotel-enterprise`
- `app-runtime`
- `owner-app`
- `uncategorized`

Categories are **inferred from package names**, not measured. Anything unknown
is treated as protected.

> The package catalog (`applist`) lists **installed entries, not running
> processes**. Retail firmware has no way to list what's running.

## Tracking changes

```bash
qn85ctl inventory
```

Each run saves a snapshot and lists apps or packages that were added, removed
or changed since the previous snapshot, such as version bumps after a firmware
update.

## Launching apps

```bash
qn85ctl apps launch --name YouTube
qn85ctl apps launch org.tizen.netflix-app
```

The app ID is checked against the TV's live inventory before anything is sent.
The two times printed (`dispatch` and Samsung's `wascmd`) measure the command,
**not** how long the app takes to appear. For that, see
[benchmarking](benchmarking.md).

## Reports

```bash
qn85ctl report                         # Markdown + JSON in ~/.qn85ctl/reports
qn85ctl report --format markdown --out ./reports
qn85ctl report --compare baseline latest
```

A full report contains:

- device identity
- capabilities
- probe results
- diagnostics
- inventory
- root assessment
- recommendations
- recent actions
- known limitations

Every value is tagged with where it came from:

| Tag | Meaning |
|---|---|
| `measured:sdb` | read from the TV over SDB during this run |
| `measured:tv-rest` | the TV's device-info endpoint (port 8001) |
| `measured:tizen-api` | the companion app |
| `measured:host` | timed on your computer |
| `manual` | typed in by you |
| `recorded` | saved earlier, not re-checked (e.g. firmware) |
| `inferred` | reasoning, e.g. package categories |
| `unavailable` | can't be obtained with retail access |

Reports never contain the DUID, MAC address or other device identifiers.
Still, look one over before sharing it publicly: it lists your installed apps.
