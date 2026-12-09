# How to make the TV faster, safely

The goal isn't to remove as many Samsung components as possible. It's to find
out what actually makes the TV slow, change as little as possible, and prove
each change helped.

qn85ctl **never removes or disables system packages**. Its suggestions use the
TV's own Settings menus, which are supported by Samsung and fully reversible.

## The workflow

```
measure → change one thing → measure again → keep or revert
```

### 1. Mark the apps you use

```bash
qn85ctl config protect Netflix YouTube MEGOGO
```

Protected apps are never suggested for removal.

### 2. Record a baseline

See [Measure speed](benchmarking.md). At minimum:

```bash
qn85ctl bench run home --runs 5 --label baseline
qn85ctl bench run app --name YouTube --runs 5 --label baseline
```

### 3. Read the plan

```bash
qn85ctl cleanup audit    # your apps, usage counts, sizes; component categories
qn85ctl cleanup plan     # recommendations with evidence, risk and confidence
```

Each recommendation lists:

- the Settings path to use
- the evidence behind it
- the expected storage, memory and speed benefit
- the risks
- how to undo it
- a confidence level

Most say *confidence: low*. That's deliberate: without a process list,
qn85ctl can't prove a background service is running, only that it's
installed.

### 4. Change one thing, then re-measure

Typical changes, roughly from most to least likely to matter. Menu names vary
slightly by firmware.

| Change | Where |
|---|---|
| Turn off viewing-information services (ACR) and interest-based ads | Settings → General (or Support) → Terms & Privacy |
| Turn off Smart Hub autorun / autorun last app / auto-play previews | Settings → General → Smart Features |
| Turn off hands-free voice wake-up if you don't use it | Settings → General → Voice |
| Restart the TV fully (unplug for 30 s) | — |
| Remove apps you never open (e.g. e-Manual) | Home → Apps → Settings → app → Delete |

After **each** change:

```bash
qn85ctl bench run home --runs 5 --label after-ads-off
qn85ctl report --compare baseline after-ads-off
```

Keep the change only if the comparison says `significant=True`, or if you want
it for privacy anyway. Otherwise revert it in the same menu.

## What qn85ctl won't do, and why

| Request | Why not |
|---|---|
| Uninstall or disable system packages | No supported or reversible way to do it; it risks breaking Smart Hub, HDMI or updates |
| Stop running apps | The `kill` command is unverified on retail firmware |
| Uninstall user apps from the command line | `vd_appuninstall` is unverified; use the TV's Apps menu |
| Root, firmware changes, downgrades | See `qn85ctl root assess`; never automated |
| Claim removing an app frees RAM | Not supported by measurements; an app you never open isn't in memory |

Contributors who verify one of these operations on real hardware can propose
enabling it. See [architecture.md](../architecture.md#verifying-an-operation).
