# How to measure your TV's speed

Retail Samsung TVs can't report when a screen has finished loading. qn85ctl
uses a stopwatch instead: you press **Enter** when an action starts and again
when it's done. That's crude but honest, and it's accurate enough to compare
"before" and "after" a change.

## Scenarios

```bash
qn85ctl bench list
```

| Scenario | What you time | Command |
|---|---|---|
| `home` | Home button → Home bar usable | `qn85ctl bench run home` |
| `return-home` | From inside an app → Home bar usable | `qn85ctl bench run return-home` |
| `cold-start` | Power on after unplugging → Home works | `qn85ctl bench run cold-start` |
| `hdmi-switch` | Selecting an HDMI input → picture appears | `qn85ctl bench run hdmi-switch --input PS5` |
| `app` | Launching an app → its content is visible | `qn85ctl bench run app --name Netflix` |

`app` is the only scenario where qn85ctl touches the TV: it **launches the app**
for you through SDB. All the others are pure stopwatches; you press the remote
yourself.

## Recording a baseline

Run each scenario you care about **5 times** under the same label:

```bash
qn85ctl bench run home --runs 5 --label baseline
qn85ctl bench run hdmi-switch --input PS5 --runs 5 --label baseline
qn85ctl bench run app --name YouTube --runs 5 --label baseline
```

Tips for consistent numbers:

- Keep your eyes on the TV and your finger on Enter. Each run includes your
  reaction time (about 0.2–0.3 s), which is the same every time and cancels out
  in comparisons.
- For `app`, close the app between runs (Home → Recent → close). Otherwise the
  TV only *resumes* it, which is much faster than a real launch. The launch
  output says `resumed` when that happens.
- Use `--cooldown 10` to pause between runs if the TV needs time to settle.
- Use `--responsive` with `app` to also time when the app first reacts to the
  remote.

## Reading the results

```bash
qn85ctl bench history --label baseline
```

| Column | Meaning |
|---|---|
| dispatch | How long the `sdb` launch command took to return. **Not** startup time. |
| visual | From issuing the launch (or your first Enter) until your second Enter |
| resp | Until the app reacted to the remote (`--responsive` only) |
| RAM avail | Free RAM before → after, if the [companion app](measure-ram-cpu.md) is running |

The summary table shows the **median**. Use medians, not single runs; one slow
run is usually a network hiccup.

## Comparing before and after

1. Record a `baseline` (above).
2. Change **one** thing (see [Optimize safely](optimize-safely.md)).
3. Record the same scenarios with a new label, e.g. `--label after-ads-off`.
4. Compare:

   ```bash
   qn85ctl report --compare baseline after-ads-off
   ```

The comparison counts a change as **significant** only when both labels have
≥3 runs and the median moved by more than twice the run-to-run spread (2σ).
Smaller differences are noise.
