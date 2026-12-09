<h1 align="center">📺 qn85ctl</h1>

<p align="center">
  <b>Your Samsung TV feels slow. Let's find out why, without breaking it.</b><br>
  Diagnostics, benchmarks and <i>safe</i> optimization for Samsung Tizen TVs, over SDB.
</p>

<p align="center">
  <a href="https://github.com/vyahello/qn85ctl/actions/workflows/ci.yml"><img src="https://github.com/vyahello/qn85ctl/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14%20%7C%203.15-3776AB?logo=python&logoColor=white" alt="Python 3.12–3.15">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/vyahello/qn85ctl?color=blue" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20Windows-lightgrey" alt="macOS | Linux | Windows">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Samsung-Tizen%206.5-1428A0?logo=samsung&logoColor=white" alt="Samsung Tizen 6.5">
  <img src="https://img.shields.io/badge/tested%20on-QN85B%20(2022)-1428A0" alt="Tested on QN85B">
  <img src="https://img.shields.io/badge/mode-read--only%20by%20default-2ea44f" alt="Read-only by default">
  <img src="https://img.shields.io/badge/root-never%20attempted-critical" alt="Root never attempted">
  <img src="https://img.shields.io/badge/DUID-redacted-blueviolet" alt="DUID redacted">
</p>

<p align="center">
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json" alt="Ruff"></a>
  <img src="https://img.shields.io/badge/tested%20with-pytest-0A9EDC?logo=pytest&logoColor=white" alt="pytest">
  <img src="https://img.shields.io/badge/dependencies-1%20(rich)-brightgreen" alt="1 dependency">
  <img src="https://img.shields.io/github/last-commit/vyahello/qn85ctl" alt="Last commit">
  <a href="https://github.com/vyahello/qn85ctl/issues"><img src="https://img.shields.io/github/issues/vyahello/qn85ctl" alt="Issues"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-ff69b4" alt="PRs welcome"></a>
</p>

<p align="center">
  <img src="docs/assets/smart-hub.jpg" alt="Samsung Smart Hub home screen on a Tizen TV" width="720">
</p>

---

## 🤔 Why?

Smart TVs get sluggish. The usual internet advice is "just delete stuff", but
nobody can say *what* is slow, and deleting random system packages is a great
way to turn a TV into a very expensive picture frame.

**qn85ctl takes the engineer's route:**

> 📏 **measure** → 🔧 **change one thing** → 📏 **measure again** → ✅ keep it or ↩️ undo it

It talks to your TV through Samsung's own developer bridge (SDB). It never
roots the TV, never touches firmware, and never makes up a number it couldn't
measure.

## ✨ What it does

| | Feature | In one line |
|---|---|---|
| 🔌 | **Connect** | Finds Samsung TVs on your network, reconnects when the IP changes, and shows power state |
| 🩺 | **Doctor** | One command shows what your TV allows and what it doesn't |
| 📦 | **Inventory** | Your apps with versions, sizes, use counts and install dates, plus all 400+ system packages, sorted by role |
| 🤖 | **Unattended e2e tests** | Opens apps and presses Home like a person, times everything from the TV's own state, then gives a verdict and a speed-up plan |
| 🖼️ | **Cast to TV** | Show a local photo/video or an image URL full screen in the TV's own player (DLNA) |
| ⏱️ | **Benchmarks** | Time the Home screen, app launches, HDMI switching and cold boot, then compare before and after |
| 🧠 | **RAM & CPU** | Via an optional companion TV app using Samsung's official API (SDB can't read these) |
| 🧹 | **Cleanup plan** | Suggestions with evidence, risk, how to undo them, and a confidence level. Only through the TV's own Settings |
| 🔓 | **Root check** | Compares your exact model and firmware with public research. Reads only, never runs anything |
| 📊 | **Reports** | Markdown and JSON, with every number labelled by where it came from |

## 🚀 60-second start

You need **Python 3.12+**, Samsung's **`sdb`** tool, and the TV in **Developer
Mode**. Not set up yet? The [getting-started guide](docs/getting-started.md)
walks you through it.

```bash
# 1. Install (pick one)
pipx install git+https://github.com/vyahello/qn85ctl.git
uv tool install git+https://github.com/vyahello/qn85ctl.git

# 2. Find and connect to your TV
qn85ctl connect --scan

# 3. Ask the doctor
qn85ctl doctor
```

```
  Device:                Samsung QE55QN85BAUXUA  measured:sdb
  Platform:              Tizen 6.5 (product 4.0)
  Connection:            CONNECTED (192.168.1.103:26101)
  Power / network:       on / wired  measured:tv-rest

    Interactive shell:         UNAVAILABLE
    Root through SDB:          UNAVAILABLE
    Package inventory:         AVAILABLE
    Application launch:        AVAILABLE

Status: Device ready for safe diagnostics.
```

Then tell it about yourself and get going:

```bash
qn85ctl config protect Netflix YouTube "Apple TV"   # apps you love, never touched
qn85ctl config set firmware T-PTMDEUC-1722.1        # Settings > Support > About This TV

qn85ctl apps list --detailed                        # what's on there?
qn85ctl bench run home --runs 5 --label baseline    # how fast is it today?
qn85ctl cleanup plan                                # what could help?
qn85ctl report                                      # write it all down
```

## 🧪 A typical session: hands-free

```bash
qn85ctl remote pair                                  # once: accept "Allow" on the TV
qn85ctl e2e run --label baseline                     # 🤖 ~5 min, the TV drives itself
# → the verdict says: restart the TV fully. Do it.
qn85ctl e2e run --label after-restart                # 🤖 again
qn85ctl e2e compare baseline after-restart           # 📊 did it help?
```

```
VERDICT
SLOW — Several measurements are outside the targets.
⚠️ YouTube: slow to resume — warm launch p50 3400 ms (target ≤ 1500 ms)
   → Restart the TV fully … (cause confidence: medium)
```

The comparison only says **faster** when the change is bigger than your
run-to-run noise (≥3 samples each, |Δ median| > 2σ). Gut feeling doesn't count. 😉

## 🕵️ What your TV will (and won't) tell you

Developer Mode on a retail Samsung TV is a **very** limited view:

| Level | What you get | How |
|---|---|---|
| 🟢 **1** | App inventory, app launch, capabilities, power state | SDB + the TV's info endpoint |
| 🟡 **2** | Total/available RAM, CPU load | Optional [companion app](docs/howto/measure-ram-cpu.md) |
| 🔴 **3** | Root | Not available on current retail firmware (`qn85ctl root assess` explains why) |

No shell, no `/proc`, no process list, no logs. So qn85ctl prints
**`unavailable`** instead of guessing.

### 🧠 Myths qn85ctl refuses to believe

- ❌ *"`sdb` connected, so I have root."* → A connection isn't root access.
- ❌ *"426 packages are running!"* → They're **installed**. Nobody can see
  what's running.
- ❌ *"The launch took 34 ms!"* → That's how long the command took. The app
  appeared seconds later.
- ❌ *"Uninstalling it freed RAM."* → An app you never open isn't in RAM.
  Measure it.
- ❌ *"Exit code 0, so it worked."* → On retail firmware, exit 0 with no output
  means *unsupported*.

## 🛡️ Safety promises

- 👀 **Read-only by default.** Launching apps and pressing navigation keys are the only actions, and only when you ask.
- 📜 **Allowlist only.** Every TV command is pre-defined and validated. There's no "run anything" mode.
- ✋ **No `--force`.** Destructive actions need you to type the exact app ID. A test fails if anyone adds a bypass.
- 🙈 **Private by design.** The DUID, MAC address and device IDs are redacted everywhere, and logs are deleted after 14 days.
- 🔒 **No root, no firmware changes, no exploits.** Ever.

Details: [safety model](docs/safety-model.md).

## 📚 Guides

| | Guide |
|---|---|
| 🏁 | [Getting started](docs/getting-started.md): Developer Mode, sdb, install, first connection |
| 🤖 | [Automated e2e performance tests](docs/howto/e2e-performance.md): run unattended, get a verdict, speed the TV up |
| 🖼️ | [Show images and videos](docs/howto/cast.md): `qn85ctl cast show robot.jpeg` |
| ⏱️ | [Measure speed](docs/howto/benchmarking.md): stopwatch benchmarks and before/after comparisons |
| 🧠 | [Measure RAM & CPU](docs/howto/measure-ram-cpu.md): Device Care readings and the companion app |
| 🧹 | [Optimize safely](docs/howto/optimize-safely.md): what to change, in what order, and how to undo it |
| 📦 | [Inventory & reports](docs/howto/inventory-and-reports.md): apps, packages, change tracking |
| 🆘 | [Troubleshooting](docs/troubleshooting.md): connection issues, empty results, the macOS firewall |
| ✅ | [Compatibility](docs/compatibility.md): tested TVs and what works on them |
| 🏗️ | [Architecture](docs/architecture.md): for contributors |

<details>
<summary><b>📋 Command cheat sheet</b> (click to expand)</summary>

```text
doctor                          environment + connection + capabilities
devices [--select]              list / choose the target TV
connect [IP] [--scan]           connect (port 26101 added automatically)
disconnect
device info|capabilities|probe|duid [--reveal]
config show|set|unset|protect|unprotect

inventory                       summary + changes since last snapshot
apps list [--detailed] | packages [--category C] | search Q | info ID
apps launch [ID] [--name N]     launch (validated against the live inventory)
apps benchmark [ID] [--name N] [--runs N] [--label L] [--responsive]
apps stop|uninstall ID          refused: unverified on retail firmware

e2e plan | run [--suite smoke|standard|soak] [--label L] [--apps …] | show | history | compare A B
remote pair | status | press KEY… | unpair     navigation keys only
cast show FILE|URL [--mime M] | status | stop   full-screen media via DLNA

bench list | history [--label L]
bench run home|return-home|cold-start|hdmi-switch --input X|app --name N

diagnostics [memory|cpu|storage|network|performance] [--json]
diagnostics record --metric M --value V [--note T]

root assess|compatibility|status
cleanup audit|plan
optimize analyze|report

monitor start [--port P] [--bind IP] | status [--show-token] | stop | export
companion check | export DIR

report [--format json|markdown|both] [--out DIR] [--compare BASELINE LATEST]
```

Global: `--debug` (full tracebacks), `--version`. Every command has `--help`.

</details>

<details>
<summary><b>🗂️ Where your data lives</b></summary>

- `~/.qn85ctl/`: config, SQLite history, SDB transcripts (14 days), reports.
- Change the location with `QN85CTL_HOME` / `QN85CTL_REPORTS`.
- Nothing leaves your network. Data only goes between your computer and your TV.

</details>

## 🤝 Contributing

Have a different Samsung TV? **Your device report is the most useful
contribution.** Run `qn85ctl device probe` and [open a device
report](https://github.com/vyahello/qn85ctl/issues/new?template=device_report.md).
That's how this tool learns what works beyond the QN85B.

```bash
git clone https://github.com/vyahello/qn85ctl.git && cd qn85ctl
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests && pytest    # no TV needed: tests use real captured outputs
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## ⚖️ Disclaimer

qn85ctl isn't affiliated with or endorsed by Samsung. It only uses Developer
Mode, SDB and documented public APIs. Samsung, Tizen, Smart Hub and the app
names and artwork shown in the screenshot are trademarks of their respective
owners. Use at your own risk.

## 📄 License

[MIT](LICENSE) © Volodymyr Yahello
