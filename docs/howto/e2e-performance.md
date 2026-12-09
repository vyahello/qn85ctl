# How to test the TV's performance automatically (e2e)

`qn85ctl e2e` uses the TV the way a person does, opening apps and pressing
Home, and times every step. When the run ends you get a **verdict** and a list
of things to change to make the TV faster. You don't need to watch it or press
anything.

## What it does

| Step | How it's automated | What's measured |
|---|---|---|
| Open an app | SDB `was_execute` (the same request a Home-screen tile sends) | time until the TV says the app is **on screen** |
| Leave the app | **Home** key via the TV's remote-control channel | time until the app is **off screen** |
| Check the TV's load | reads the app inventory, pings SDB and the TV's info endpoint | how fast the TV answers |
| Background apps | asks the TV which apps are kept running | how many apps sit in memory |

The TV reports "on screen" itself: `GET :8001/api/v2/applications/<id>`
returns `visible: true` once the app owns the screen. qn85ctl checks this every
100 ms. No camera, no stopwatch, no human.

**Warm** means the app was already running in the background and is resumed.
**Cold** means it starts from scratch. They're reported separately because
they differ a lot, typically under 1 s versus several seconds.

## One-time setup

```bash
qn85ctl config protect Netflix YouTube MEGOGO Browser "Apple TV"   # apps to test (default target list)
qn85ctl remote pair      # the TV asks "Allow qn85ctl?" — choose Allow
qn85ctl remote status    # → Paired and reachable
```

Pairing is optional, but without it the Home-key steps are skipped.

**About the remote channel:**

- Only navigation keys can be sent: Home, Back, Exit, arrows and OK.
- Power, volume, mute, number keys, Menu/Info and source switching are refused
  in code.
- To undo pairing, run `qn85ctl remote unpair` and remove *qn85ctl* on the TV
  under **Settings → General → External Device Manager → Device Connection
  Manager → Device List**.

## Run it

```bash
qn85ctl e2e plan                                    # what each suite does (runs nothing)
qn85ctl e2e run --suite smoke                       # ~1 min sanity check
qn85ctl e2e run --suite standard --label baseline   # ~5 min, 5 rounds per app
qn85ctl e2e run --suite soak --label soak           # ~20 min, finds "gets slower with use"
```

qn85ctl shows exactly what will happen on the TV and asks you to type `start`.
After that it runs by itself; Ctrl+C stops it after the current step. Apps open
and close on screen, but nothing is installed, removed or changed.

Options:

- `--apps YouTube Netflix`: test only these apps.
- `--rounds N`: override the number of rounds.
- `--pace 3`: seconds between actions (default 2).
- `--no-remote`: skip the Home-key steps.

## Afterwards: the TV is put back as it was

When the run finishes, including after Ctrl+C, the teardown:

1. presses **Home** and checks that no tested app is still on screen
   (retrying once);
2. **closes only the apps the test started**: apps that weren't running
   before. Apps you already had open are never touched;
3. if an app was on screen when you started, such as a show in Netflix,
   **brings it back to the screen**.

Apps are closed with `DELETE :8001/api/v2/applications/<id>`, which has the
same effect as closing them from Recent apps. It was verified on the reference
QN85B: the app reports `running: false` within a second and reopens normally.
Each close is checked afterwards.

The run output and report end with **TEARDOWN**, showing whether the TV was
restored, what the test started and what was closed again. If something
couldn't be restored, the verdict says so.

Not restorable: if you were on **live TV or an HDMI input**, the TV ends on
Home, because the TV doesn't report the input source.

## Read the verdict

```
VERDICT
SLOW — Several measurements are outside the targets.

ℹ️ 5 apps were kept running in the background — running before the test: …
⚠️ YouTube: slow to resume — warm launch p50 3400 ms (target ≤ 1500 ms)
   → Restart the TV fully … (cause confidence: medium)

HOW TO SPEED IT UP
1. Restart the TV fully — …
2. Turn off background Smart Hub features — …
```

| Grade | Meaning |
|---|---|
| **FAST** | everything within the targets |
| **ACCEPTABLE** | one measurement outside a target |
| **SLOW** | two or more outside the targets |
| **DEGRADED** | an app failed to come on screen at all |
| **INCONCLUSIVE** | nothing could be measured |

The targets are heuristics for a smooth-feeling TV, not Samsung
specifications:

- warm launch ≤ 1.5 s
- cold launch ≤ 4 s
- Home ≤ 1 s
- round-trip p95 ≤ 150 ms

The **measurements** are facts. The **cause** attached to each finding is an
inference, and its confidence is shown.

Each run is saved, and a Markdown + JSON report is written to
`~/.qn85ctl/reports/`.

```bash
qn85ctl e2e show              # latest verdict again
qn85ctl e2e history           # all runs with grades and medians
```

## Speed the TV up, one proven step at a time

The verdict's "How to speed it up" list is built from what this run measured.
Possible steps:

| Finding | What to do | Why it can help |
|---|---|---|
| Many background apps / slow warm resume / slower with use | **Restart the TV fully**: hold Power until it restarts, or unplug for 30 s | "Off" is standby; suspended apps stay in RAM |
| Several apps resume slowly / slow Home / inconsistent times | Turn off **Autorun Smart Hub**, **Autorun Last App**, **Viewing Information Services**, **Interest-Based Ads**, and voice wake-up if you don't use it | Less background work competing for the CPU |
| One app has a slow cold start | **Clear that app's cache** (Device Care → Manage Storage → app → Clear Cache) and update it | Bloated caches slow app start-up |
| Slow inventory read right after power-on | Wait 5–10 min after switching on; check the auto-update schedule | Updates and sync run right after boot |
| Slow or jittery round trips | Prefer wired, reboot the router | Network, not the TV |
| An app never appears | Reinstall it | Broken install or app-side problem |

Then **prove it**:

```bash
qn85ctl e2e run --label baseline           # before
# … do ONE thing, e.g. restart the TV …
qn85ctl e2e run --label after-restart      # after
qn85ctl e2e compare baseline after-restart
```

`compare` marks a metric **faster** or **slower** only when both runs have at
least 3 samples and the median moved by more than twice the run-to-run spread.
Otherwise it says "no clear change". Keep a change only if it shows up as
faster.

A good routine for finding out whether the TV slows down with use:

1. Restart the TV, then run `--suite standard --label fresh`.
2. Use the TV normally for a day.
3. Run `--suite standard --label after-a-day`.
4. Run `qn85ctl e2e compare fresh after-a-day`.

A clear slow-down means a scheduled restart is the most effective fix.

## Limits

- **Some apps keep reporting "visible" behind the Home screen.** On the
  reference QN85B (checked by eye), Home works, but Browser, Apple TV and MEGOGO
  stay `visible: true` under the Home screen.
  - When Home takes effect for other apps in the same run, qn85ctl recognises
    this quirk.
  - It records those apps' Home timings as *not measurable* rather than as
    failures.
  - It remembers the apps in `home_sticky_apps` in the config.
  - From then on, such an app being "visible" at the start doesn't count as
    being on screen, so the teardown won't reopen it.

- **"On screen" can include the app's splash screen**, so content may appear a
  bit later. That's consistent across runs, so comparisons stay valid.
- There's no CPU or RAM figure per app; retail firmware doesn't expose one.
  Background app counts are the best available signal. Add the [companion
  app](measure-ram-cpu.md) for total and free RAM.
- HDMI switching and the Home screen's own drawing time can't be observed by
  software. Use the stopwatch benchmarks for those
  ([benchmarking](benchmarking.md)).
- Apps whose status the TV doesn't report are skipped and listed in the
  report.
