# Getting started

This guide takes you from a fresh computer to a working `qn85ctl doctor`. It
takes about 15 minutes.

You need:

- A Samsung Smart TV running Tizen. The reference device is a 2022 QN85B
  (Tizen 6.5); other Tizen models are likely to work but are less tested.
- A computer on the **same local network** as the TV (macOS, Linux or Windows).
- Python **3.12 or newer**.
- Samsung's `sdb` tool (Smart Development Bridge).

## 1. Turn on Developer Mode on the TV

Developer Mode lets `sdb` connect to the TV over the network. It doesn't root
the TV or change its firmware.

1. Find your computer's local IP address:
   - macOS: `ipconfig getifaddr en0` (Wi-Fi) or `ipconfig getifaddr en1`
   - Linux: `hostname -I`
   - Windows: `ipconfig` (look for *IPv4 Address*)
2. On the TV, open **Apps** (the apps panel in Smart Hub).
3. On the remote, type **1 2 3 4 5**. A *Developer Mode* dialog appears. Some
   remotes need the on-screen number pad.
4. Switch Developer Mode **On**, enter your computer's IP, and choose **OK**.
5. **Restart the TV**: hold the Power button until it turns off and on again.
   Developer Mode only takes effect after a full restart.

If your computer's IP changes later, update it in this dialog and restart the
TV again.

To turn it off later, repeat the steps and switch Developer Mode **Off**.

## 2. Install `sdb`

`sdb` comes with Samsung's Tizen development tools. Any of these works:

| Option | Where sdb ends up |
|---|---|
| Tizen extension for VS Code (search "Tizen" in the Extensions panel) | `~/.tizen-extension-platform/server/sdktools/data/tools/sdb` |
| Tizen Studio with the CLI (from Samsung's Smart TV developer site) | `~/tizen-studio/tools/sdb` (`C:\tizen-studio\tools\sdb.exe` on Windows) |
| Apps2Samsung (macOS) | inside the app bundle |

qn85ctl finds `sdb` automatically in those places or on your `PATH`. If it's
somewhere else:

```bash
qn85ctl config set sdb-path /path/to/sdb     # or: export QN85CTL_SDB=/path/to/sdb
```

## 3. Install qn85ctl

Pick one method. All of them give you a `qn85ctl` command.

**pipx** (recommended for command-line tools; keeps it isolated):

```bash
pipx install git+https://github.com/vyahello/qn85ctl.git
```

**uv**:

```bash
uv tool install git+https://github.com/vyahello/qn85ctl.git
```

**pip in a virtual environment**, from a clone:

```bash
git clone https://github.com/vyahello/qn85ctl.git
cd qn85ctl
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"  # -e and [dev] only if you want to change the code
```

**pyenv** users can do the same inside a pyenv virtualenv
(`pyenv virtualenv 3.15 qn85ctl && pyenv local qn85ctl`). pyenv is optional.

Check the installation:

```bash
qn85ctl --version
```

## 4. Connect to the TV

```bash
qn85ctl connect 192.168.1.50        # your TV's IP; port 26101 is added automatically
```

Don't know the TV's IP? Let qn85ctl find it:

```bash
qn85ctl connect --scan
```

The scan checks only your own local /24 network. It lists Samsung TVs and shows
whether SDB is reachable on each one. If a TV is found but SDB is closed,
Developer Mode isn't active: go back to step 1 and restart the TV.

> **Port numbers:** 26101 is the TV's SDB port. 26099 is the `sdb` server on
> your own computer. qn85ctl refuses 26099 as a TV address because mixing them
> up is a common mistake.

## 5. First run

```bash
qn85ctl doctor
```

You should see the model, Tizen version, connection status and what this TV
allows. Then do the one-time setup:

```bash
# Apps you use, so they're never suggested for removal (titles or app ids)
qn85ctl config protect Netflix YouTube "Apple TV"

# Firmware version — the TV doesn't report it over SDB.
# Find it in Settings > Support > About This TV
qn85ctl config set firmware T-PTMDEUC-1722.1

qn85ctl config show
```

## Next steps

- [Measure speed](howto/benchmarking.md)
- [Measure RAM and CPU](howto/measure-ram-cpu.md)
- [Optimize safely](howto/optimize-safely.md)
- [Inventory and reports](howto/inventory-and-reports.md)
- [Troubleshooting](troubleshooting.md)
