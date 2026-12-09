"""qn85ctl command-line interface."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from rich.markup import escape

from qn85ctl import __version__, ui
from qn85ctl.core import config as cfgmod
from qn85ctl.core.capability import access_level_label, interpret
from qn85ctl.core.config import Config
from qn85ctl.core.db import Store, now_iso
from qn85ctl.core.device import DeviceContext
from qn85ctl.core.exceptions import Qn85Error, SafetyAbortError
from qn85ctl.core.safety import REDACTED, confirm_destructive
from qn85ctl.core.sdb_client import OPERATIONS, SdbClient, locate_sdb
from qn85ctl.ui import console

COMPANION_SRC = Path(__file__).parent / "companion" / "tizen-monitor"
ISSUES_URL = "https://github.com/vyahello/qn85ctl/issues"


# --------------------------------------------------------------------------- helpers
def ask(prompt: str) -> str | None:
    """input() that returns None instead of crashing when stdin is closed or not a terminal."""
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        console.print()
        return None


def _ctx(need_device: bool = True) -> DeviceContext:
    ctx = DeviceContext.create(need_device=need_device)
    if ctx.reconnected:
        ui.warn(f"Reconnected to {ctx.serial} (the TV had dropped off sdb).")
    return ctx


def _protected(ctx: DeviceContext, apps) -> set[str]:
    from qn85ctl.inventory.services import protected_set

    return protected_set(apps, ctx.config.protected_apps)


def _features(ctx: DeviceContext) -> list[dict]:
    return [{"label": f.label, "status": f.status, "detail": f.detail} for f in interpret(ctx.capabilities())]


def _v(value, prov: str, note: str = "") -> dict:
    return {"value": value, "provenance": prov, "note": note, "unit": ""}


def _device_section(ctx: DeviceContext) -> dict:
    caps = ctx.capabilities()
    sec = {
        "model": ctx.model().to_dict(),
        "connection": _v(ctx.serial, "measured:sdb", "sdb devices"),
        "tizen": ctx.tizen_version().to_dict(),
        "firmware": ctx.firmware().to_dict(),
        "architecture": _v(f"{caps.get('cpu_arch')} / {caps.get('architecture')}-bit", "measured:sdb", "capability"),
        "sdbd": _v(f"{caps.get('sdbd_version')} (plugin {caps.get('sdbd_plugin_version')})", "measured:sdb"),
        "access_level": _v(access_level_label(caps), "measured:sdb"),
    }
    if rest := ctx.rest_info():
        f = rest.fields
        sec["model_code"] = _v(f.get("model"), "measured:tv-rest", "platform code from :8001")
        sec["power_state"] = _v(f.get("PowerState"), "measured:tv-rest")
        sec["network_type"] = _v(f.get("networkType"), "measured:tv-rest")
        sec["resolution"] = _v(f.get("resolution"), "measured:tv-rest")
        sec["developer_mode"] = _v(f.get("developerMode"), "measured:tv-rest")
    else:
        sec["tv_rest_endpoint"] = _v(None, "unavailable", ":8001/api/v2/ not reachable")
    return sec


def _snapshot_caps(ctx: DeviceContext) -> None:
    fw = ctx.firmware()
    ctx.store.add_capability_snapshot(ctx.serial, ctx.model().value, ctx.tizen_version().value, fw.value,
                                      str(fw.provenance), ctx.capabilities())


def _load_inventory(ctx: DeviceContext, snapshot: bool = True, reason: str = ""):
    from qn85ctl.management.app_launcher import load_packages, load_user_apps

    with console.status("Reading application inventory from the TV…"):
        apps = load_user_apps(ctx.client)
        pkgs = load_packages(ctx.client)
    if snapshot:
        ctx.store.add_inventory_snapshot(ctx.serial, "user_apps", [a.to_dict() for a in apps], reason)
        ctx.store.add_inventory_snapshot(ctx.serial, "packages", [p.to_dict() for p in pkgs], reason)
    return apps, pkgs


def _print_json(obj) -> None:
    console.print_json(json.dumps(obj, default=str, ensure_ascii=False))


def _firewall_report(indent: str = "  ") -> bool:
    from qn85ctl.core.hostcheck import firewall_fix_commands, macos_firewall_status

    fw = macos_firewall_status()
    if fw.state == "not-macos":
        return True
    if fw.ok:
        console.print(f"{indent}macOS firewall: [green]{fw.detail}[/]")
        return True
    console.print(f"{indent}macOS firewall: [yellow]{fw.detail}[/]")
    if fw.state in {"no-rule", "blocked"} and fw.app_path:
        console.print(f"{indent}[dim]Needed only for `qn85ctl monitor`. Fix (run yourself):[/]")
        for c in firewall_fix_commands(fw.app_path):
            console.print(f"{indent}  {c}")
    return False


# --------------------------------------------------------------------------- discovery
def cmd_doctor(a) -> int:
    from qn85ctl.core.hostcheck import MIN_PYTHON, python_ok

    ui.header("QN85CTL — Samsung Tizen TV Diagnostics")
    ui.kv("qn85ctl", __version__)
    ui.kv("Python", f"{platform.python_version()} " + ("[green]OK[/]" if python_ok()
                                                        else f"[red]needs ≥{MIN_PYTHON[0]}.{MIN_PYTHON[1]}[/]"))
    ui.kv("Data directory", str(cfgmod.home_dir()))
    cfg = Config.load()
    try:
        sdb = locate_sdb(cfg.sdb_path)
    except Qn85Error as e:
        ui.err(str(e))
        return 2
    client = SdbClient(sdb)
    ui.kv("SDB", f"{client.run('version').stdout.strip() or '?'}  [dim]{sdb}[/]")
    ctx = DeviceContext(cfg, client, Store())
    try:
        ctx.attach(interactive=sys.stdin.isatty())
        caps = ctx.capabilities()
    except Qn85Error as e:
        ui.kv("Connection", ui.status("DISCONNECTED"))
        ui.err(str(e))
        if cfg.last_known_host:
            from qn85ctl.discovery.rest import fetch_device_info

            rest = fetch_device_info(cfg.last_known_host)
            if rest:
                console.print(f"  TV at {cfg.last_known_host} answers on :8001 (power: {rest.power_state}). "
                              "SDB is down: check Developer Mode, or the TV may be in standby.")
            console.print("  Try `qn85ctl connect <TV-IP>` or `qn85ctl connect --scan`.")
        ctx.close()
        return 1
    if ctx.reconnected:
        ui.warn(f"Reconnected to {ctx.serial}.")
    _snapshot_caps(ctx)
    model, fw, rest = ctx.model(), ctx.firmware(), ctx.rest_info()
    console.print()
    ui.kv("Device", f"Samsung {model.value or '?'}  {ui.prov(model.provenance)}"
          + (f"  [dim]{rest.fields.get('model')}[/]" if rest else ""))
    ui.kv("Platform", f"Tizen {caps.get('platform_version')} (product {caps.get('product_version')})")
    ui.kv("Firmware", f"{fw.value or '—'}  {ui.prov(fw.provenance)}"
          + ("" if fw.value else "  [dim]→ qn85ctl config set firmware <version>[/]"))
    ui.kv("Architecture", f"{caps.get('cpu_arch', '?').upper()} / {caps.get('architecture')}-bit")
    ui.kv("Connection", f"{ui.status('CONNECTED')} ({ctx.serial})")
    if rest:
        ui.kv("Power / network", f"{rest.power_state} / {rest.fields.get('networkType')}  {ui.prov('measured:tv-rest')}")
    elif ctx.device and ctx.device.host:
        from qn85ctl.core.hostcheck import LOCAL_NETWORK_HINT, is_host_unreachable, tcp_probe

        err = tcp_probe(ctx.device.host, cfgmod.TV_REST_PORT)
        if err is not None and is_host_unreachable(err):
            ui.kv("TV info endpoint", "[yellow]blocked on this computer[/]")
            console.print(f"  [yellow]{escape(LOCAL_NETWORK_HINT)}[/]")
        else:
            ui.kv("TV info endpoint", f"[dim]not reachable on :{cfgmod.TV_REST_PORT}[/]")
    console.print("\n  SDB capabilities:")
    for f in interpret(caps):
        console.print(f"    {f.label + ':':<26} {ui.status(f.status)}  [dim]{f.detail}[/]")
    console.print(f"\n  Access level: [bold]{access_level_label(caps)}[/]  (Level 1: retail SDB)")
    from qn85ctl.monitor.receiver import read_status

    comp = ctx.store.latest_measurement("mem_available_bytes")
    ui.kv("Tizen Web API (L2)", f"last companion sample {comp['ts']}" if comp else "no companion data (Level 2 not active)")
    ui.kv("Monitor receiver", "running" if read_status() else "stopped")
    _firewall_report()
    if not cfg.protected_apps:
        console.print("\n  [yellow]Tip:[/] mark the apps you use so they're never suggested for removal:\n"
                      "    qn85ctl config protect Netflix YouTube   [dim](names or app ids)[/]")
    console.print("\n[green]Status: Device ready for safe diagnostics.[/]  [dim]Default mode is read-only.[/]")
    ctx.close()
    return 0


def cmd_devices(a) -> int:
    with _ctx(need_device=False) as ctx:
        devs = ctx.list_devices()
        t = ui.table("Serial", "State", "Name", "Selected", title="Attached devices (sdb devices)")
        for d in devs:
            t.add_row(d.serial, ui.status("CONNECTED") if d.state == "device" else d.state, d.name,
                      "★" if d.serial == ctx.config.selected_serial else "")
        console.print(t)
        if not devs:
            ui.warn("No devices. Use `qn85ctl connect <TV-IP>` (Developer Mode must be on, with this computer's IP).")
        elif a.select or not ctx.config.selected_serial:
            d = ctx.attach(interactive=True)
            ui.ok(f"Selected {d.serial} ({d.name}) — saved to {Config.path()}")
    return 0


def _scan(ctx: DeviceContext) -> str | None:
    from qn85ctl.discovery.devices import local_private_ipv4, scan_for_sdbd
    from qn85ctl.discovery.rest import fetch_device_info

    local = local_private_ipv4(ctx.config.last_known_host or "192.168.0.1")
    if not local:
        ui.err("Could not determine a private LAN address for this computer.")
        return None
    with console.status(f"Scanning {local}/24 for Samsung TVs…"):
        sdbd = set(scan_for_sdbd(local, cfgmod.TV_SDBD_PORT))
        rest_hosts = scan_for_sdbd(local, cfgmod.TV_REST_PORT)
        tvs = {h: fetch_device_info(h) for h in set(rest_hosts) | sdbd}
    if not tvs:
        ui.err("No Samsung TV found on this network. Is the TV on and on the same LAN?")
        return None
    t = ui.table("#", "IP", "Model", "Power", "SDB (26101)")
    hosts = sorted(tvs)
    for i, h in enumerate(hosts, 1):
        info = tvs[h]
        t.add_row(str(i), h, info.fields.get("modelName", "?") if info else "?",
                  (info.power_state or "?") if info else "?", "[green]open[/]" if h in sdbd else "[red]closed[/]")
    console.print(t)
    candidates = [h for h in hosts if h in sdbd]
    if not candidates:
        ui.warn("TV found but SDB port is closed: enable Developer Mode with this computer's IP, then restart the TV. "
                "See docs/getting-started.md.")
        return None
    if len(candidates) == 1:
        return candidates[0]
    choice = ask("Which number? ")
    if choice and choice.isdigit() and 1 <= int(choice) <= len(hosts) and hosts[int(choice) - 1] in sdbd:
        return hosts[int(choice) - 1]
    ui.err("Invalid selection.")
    return None


def cmd_connect(a) -> int:
    from qn85ctl.discovery.devices import normalize_target

    with _ctx(need_device=False) as ctx:
        target = _scan(ctx) if a.scan else a.host
        if a.scan and not target:
            return 1
        target = target or ctx.config.last_known_host or ask("TV IP address: ")
        if not target:
            ui.err("No TV address given.")
            return 1
        tgt = normalize_target(target)
        r = ctx.client.run("connect", tgt)
        out = (r.stdout + r.stderr).strip()
        if r.returncode == 0 and "connected" in out.lower() and "unable" not in out.lower() and "failed" not in out.lower():
            ui.ok(out)
            ctx.config.last_known_host = tgt.rsplit(":", 1)[0]
            ctx.config.selected_serial = tgt
            ctx.config.save()
            return 0
        ui.err(out or f"sdb connect exited {r.returncode} with no output")
        console.print("[dim]Check: TV on, Developer Mode enabled with THIS computer's IP, TV restarted after enabling.[/]")
        return 1


def cmd_disconnect(a) -> int:
    with _ctx(need_device=False) as ctx:
        serial = a.serial or ctx.config.selected_serial
        if not serial:
            ui.err("No device selected.")
            return 1
        r = ctx.client.run("disconnect", serial)
        console.print((r.stdout + r.stderr).strip() or f"exit {r.returncode}")
        return 0 if r.returncode == 0 else 1


def cmd_device_info(a) -> int:
    with _ctx() as ctx:
        sec = _device_section(ctx)
        _snapshot_caps(ctx)
        if a.json:
            _print_json(sec)
            return 0
        t = ui.table("Field", "Value", "Provenance", "Note", title="Device information")
        for k, v in sec.items():
            t.add_row(k, "—" if v["value"] is None else str(v["value"]), ui.prov(v["provenance"]), v["note"])
        console.print(t)
    return 0


def cmd_device_caps(a) -> int:
    with _ctx() as ctx:
        caps = ctx.capabilities()
        if a.json:
            _print_json({"raw": caps, "interpreted": _features(ctx)})
            return 0
        t = ui.table("Capability", "Value", title="Raw sdbd capabilities")
        for k, v in caps.items():
            t.add_row(k, v)
        console.print(t)
        t2 = ui.table("Feature", "Status", "Detail", title="Interpretation")
        for f in interpret(caps):
            t2.add_row(f.label, ui.status(f.status), f.detail)
        console.print(t2)
    return 0


def cmd_device_probe(a) -> int:
    from qn85ctl.discovery.probe import run_probes

    with _ctx() as ctx:
        with console.status("Probing read-only operations one at a time…"):
            res = run_probes(ctx.client, ctx.store, ctx.serial, recheck=a.recheck)
    t = ui.table("Operation", "Status", "rc", "ms", "Output / error", title="Command probes (read-only)")
    for p in res:
        t.add_row(p.description + (" [dim](cached)[/]" if p.cached else ""), ui.status(str(p.status)),
                  str(p.returncode), f"{p.duration_ms:.0f}", (p.stderr_excerpt or p.stdout_excerpt)[:70])
    console.print(t)
    console.print("[dim]EMPTY_RESULT = exit 0 with no output; never treated as success. Cached negative results are "
                  "not re-run unless --recheck.[/]")
    return 0


def cmd_device_duid(a) -> int:
    with _ctx() as ctx:
        r = ctx.client.run_checked("getduid")
    if not a.reveal:
        console.print(f"DUID: {REDACTED}  [dim](retrieval works; pass --reveal to display it. It is never logged or stored.)[/]")
        return 0
    ui.warn("Revealing device identifier on explicit request. Do not paste it into public issues.")
    console.print(r.stdout.strip())
    return 0


# --------------------------------------------------------------------------- config
def cmd_config_show(a) -> int:
    cfg = Config.load()
    if a.json:
        _print_json({**cfg.__dict__, "remote_token": REDACTED if cfg.remote_token else None,
                     "path": str(Config.path())})
        return 0
    ui.header("CONFIGURATION")
    ui.kv("File", str(Config.path()))
    ui.kv("Data directory", str(cfgmod.home_dir()))
    ui.kv("Reports directory", str(cfgmod.reports_dir()))
    ui.kv("Selected device", cfg.selected_serial or "—")
    ui.kv("Last known TV host", cfg.last_known_host or "—")
    ui.kv("sdb path override", cfg.sdb_path or "— (auto-detect)")
    for k in cfgmod.RECORDABLE:
        ui.kv(f"Recorded {k}", cfg.recorded.get(k, "—"))
    ui.kv("Protected apps", ", ".join(cfg.protected_apps) or "— (none; `qn85ctl config protect <app>`)")
    ui.kv("Remote control", "paired (token stored, hidden)" if cfg.remote_token else "not paired (`qn85ctl remote pair`)")
    return 0


def cmd_config_set(a) -> int:
    cfg = Config.load()
    if a.key == "sdb-path":
        p = Path(a.value).expanduser()
        if not p.is_file():
            ui.err(f"{p} is not a file.")
            return 1
        cfg.sdb_path = str(p)
    elif a.key in cfgmod.RECORDABLE:
        cfg.recorded[a.key] = a.value.strip()
    cfg.save()
    ui.ok(f"{a.key} = {a.value}")
    return 0


def cmd_config_unset(a) -> int:
    cfg = Config.load()
    if a.key == "sdb-path":
        cfg.sdb_path = None
    elif a.key == "device":
        cfg.selected_serial = None
    else:
        cfg.recorded.pop(a.key, None)
    cfg.save()
    ui.ok(f"{a.key} cleared")
    return 0


def cmd_config_protect(a) -> int:
    cfg = Config.load()
    added = [x for x in a.apps if x not in cfg.protected_apps]
    cfg.protected_apps += added
    cfg.save()
    ui.ok(f"Protected: {', '.join(cfg.protected_apps)}")
    console.print("[dim]Entries can be titles (Netflix), Tizen app ids, package ids or store ids; matched against "
                  "the live inventory.[/]")
    return 0


def cmd_config_unprotect(a) -> int:
    cfg = Config.load()
    cfg.protected_apps = [x for x in cfg.protected_apps if x not in a.apps]
    cfg.save()
    ui.ok(f"Protected: {', '.join(cfg.protected_apps) or '—'}")
    return 0


# --------------------------------------------------------------------------- inventory / apps
def cmd_inventory(a) -> int:
    from qn85ctl.inventory.packages import diff_inventories
    from qn85ctl.inventory.services import classify_all

    with _ctx() as ctx:
        apps, pkgs = _load_inventory(ctx, reason="inventory")
        ui.header("INVENTORY")
        ui.kv("User applications", f"{len(apps)}  [dim](vd_applist)[/]")
        ui.kv("Package entries", f"{len(pkgs)}  [dim](applist — installed entries, NOT running processes)[/]")
        ui.kv("Running processes", "[red]unavailable[/] [dim](no process list on retail SDB)[/]")
        cats = Counter(c.category for c in classify_all(pkgs, _protected(ctx, apps)))
        t = ui.table("Category (inferred)", "Entries")
        for k, v in cats.most_common():
            t.add_row(k, str(v))
        console.print(t)
        for kind, items in (("user_apps", [x.to_dict() for x in apps]), ("packages", [x.to_dict() for x in pkgs])):
            snaps = ctx.store.inventory_snapshots(kind, 2)
            if len(snaps) < 2:
                continue
            d = diff_inventories(json.loads(snaps[1]["data_json"]), items, key="app_id")
            if not any(d.values()):
                console.print(f"[dim]{kind}: no changes since {snaps[1]['ts']}[/]")
                continue
            console.print(f"[yellow]Changes in {kind} since {snaps[1]['ts']}:[/] "
                          f"+{len(d['added'])} −{len(d['removed'])} ~{len(d['changed'])}")
            for x in d["added"]:
                console.print(f"   + {x}")
            for x in d["removed"]:
                console.print(f"   − {x}")
            for c in d["changed"]:
                console.print(f"   ~ {c['id']}: {', '.join(c['fields'])}")
    return 0


def cmd_apps_list(a) -> int:
    with _ctx() as ctx:
        apps, _ = _load_inventory(ctx, reason="apps list")
        prot = _protected(ctx, apps)
    if a.json:
        _print_json([x.to_dict() | {"raw": None, "protected": x.tizen_id in prot} for x in apps])
        return 0
    cols = ["Title", "Tizen app id", "Version", "Size MiB", "Uses", "Protected"]
    if a.detailed:
        cols += ["Installed", "Path", "Removable", "Multitask", "Network", "Hidden", "Update?"]
    t = ui.table(*cols, title="User applications (vd_applist)")
    for x in apps:
        row = [x.title, x.tizen_id, x.version, f"{(x.size_bytes or 0) / 2**20:.1f}", str(x.use_count),
               "★" if x.tizen_id in prot else ""]
        if a.detailed:
            row += [x.install_date, x.installed_path, "yes" if x.is_removable else "no",
                    "yes" if x.is_multitasking else "no", "yes" if x.is_network else "no",
                    "yes" if x.is_hidden else "no", "needs update" if x.is_need_update else "current"]
        t.add_row(*row)
    console.print(t)
    console.print("[dim]is_removable=1 means Samsung permits removal — not that removal is safe or beneficial.[/]")
    return 0


def cmd_apps_packages(a) -> int:
    from qn85ctl.inventory.services import classify_all

    with _ctx() as ctx:
        apps, pkgs = _load_inventory(ctx, reason="apps packages")
        rows = classify_all(pkgs, _protected(ctx, apps))
    if a.category:
        rows = [r for r in rows if r.category == a.category]
    if a.json:
        _print_json([r.to_dict() for r in rows])
        return 0
    t = ui.table("Name", "App id", "Category (inferred)", "Protected", title=f"Package catalog — {len(rows)} entries")
    for r in sorted(rows, key=lambda r: (r.category, r.entry.app_id)):
        t.add_row(r.entry.name, r.entry.app_id, r.category, "yes" if r.protected else "no")
    console.print(t)
    console.print("[dim]Installed entries only — presence is not evidence that anything is running.[/]")
    return 0


def cmd_apps_search(a) -> int:
    from qn85ctl.inventory.applications import find_apps

    with _ctx() as ctx:
        apps, pkgs = _load_inventory(ctx, snapshot=False)
    q = a.query.casefold()
    t = ui.table("Source", "Name", "Id")
    user_ids = set()
    for x in find_apps(apps, a.query):
        t.add_row("user app", x.title, x.tizen_id)
        user_ids.add(x.tizen_id)
    for p in pkgs:
        if (q in p.name.casefold() or q in p.app_id.casefold()) and p.app_id not in user_ids:
            t.add_row("package", p.name, p.app_id)
    console.print(t)
    return 0


def cmd_apps_info(a) -> int:
    from qn85ctl.inventory.services import classify_entry

    with _ctx() as ctx:
        apps, pkgs = _load_inventory(ctx, snapshot=False)
        prot = _protected(ctx, apps)
    for x in apps:
        if a.app_id in (x.tizen_id, x.app_id, x.package_id):
            if a.json:
                _print_json(x.to_dict() | {"protected": x.tizen_id in prot})
                return 0
            t = ui.table("Field", "Value", title=x.title)
            for k, v in x.raw.items():
                t.add_row(k, v)
            console.print(t)
            console.print("Running: [yellow]unverifiable[/] (no process list on retail SDB)"
                          + ("   Protected: ★" if x.tizen_id in prot else ""))
            return 0
    for p in pkgs:
        if a.app_id == p.app_id:
            c = classify_entry(p, prot)
            if a.json:
                _print_json(c.to_dict())
            else:
                console.print(f"{p.name} ({p.app_id}) — category [bold]{c.category}[/] (inferred), "
                              f"protected={c.protected}\n{c.purpose}")
            return 0
    ui.err(f"{a.app_id!r} not found in inventory.")
    return 1


def cmd_apps_launch(a) -> int:
    from qn85ctl.management.app_launcher import launch, resolve_app

    with _ctx() as ctx:
        apps, pkgs = _load_inventory(ctx, snapshot=False)
        tizen_id, title = resolve_app(a.app_id, a.name, apps, pkgs)
        console.print(f"Launching [bold]{title}[/] ({tizen_id}) via `shell 0 was_execute`…")
        out = launch(ctx.client, tizen_id)
        ctx.store.add_action(ctx.serial, "launch", tizen_id, "shell 0 was_execute " + tizen_id,
                             "accepted" if out.accepted else "not-acknowledged", out.raw)
    if out.accepted:
        ui.ok(f"Launch acknowledged ({out.state}).")
    else:
        ui.err("was_execute did not acknowledge the launch:\n" + (out.raw or "(no output)"))
    ui.kv("Command dispatch", f"{out.dispatch_ms:.0f} ms  {ui.prov('measured:host')} [dim](sdb round trip)[/]")
    ui.kv("Samsung wascmd time", f"{out.wascmd_ms} ms  {ui.prov('measured:sdb')} [dim](TV-side command handling)[/]"
          if out.wascmd_ms is not None else "n/a")
    console.print("[dim]Neither figure is the app's startup time. Use `qn85ctl apps benchmark` for visual readiness.[/]")
    return 0 if out.accepted else 1


def _companion_snapshot(store: Store, before: str | None = None, after: str | None = None, settle: float = 0.0):
    """Return (mem_available_bytes, cpu_load_ratio) from companion data, or (None, None)."""
    if after:
        deadline = time.monotonic() + settle
        while True:
            m = store.first_measurement_after("mem_available_bytes", after)
            c = store.first_measurement_after("cpu_load_ratio", after)
            if m or time.monotonic() >= deadline:
                return (m["value"] if m else None), (c["value"] if c else None)
            time.sleep(1)
    m = store.latest_measurement("mem_available_bytes", max_age_s=120, before=before)
    c = store.latest_measurement("cpu_load_ratio", max_age_s=120, before=before)
    return (m["value"] if m else None), (c["value"] if c else None)


def _run_benchmark(ctx: DeviceContext, scn, runs: int, label: str, responsive: bool,
                   tizen_id: str | None, settle: float, cooldown: float) -> int:
    from qn85ctl.benchmarking.launch_timer import manual_stopwatch, summarize, timed_launch
    from qn85ctl.management.app_launcher import launch
    from qn85ctl.monitor.receiver import read_status

    if runs < 1:
        ui.err("--runs must be ≥ 1")
        return 2
    monitor_on = read_status() is not None
    ui.header(f"BENCHMARK — {scn.title}  (label: {label}, runs: {runs})")
    if tizen_id:
        console.print("[dim]Tip: close the app between runs (Home > Recent) so each run starts from the same state. "
                      "was_execute reports 'resumed' when the app was still in memory.[/]")
    if not monitor_on:
        ui.warn("Monitor receiver not running — RAM/CPU before/after will be recorded as unavailable.")
    results = []
    for i in range(1, runs + 1):
        console.print(f"\n[bold]Run {i}/{runs}[/]")
        if tizen_id and ask("Prepare the TV (e.g. go to Home), then press Enter to launch… ") is None:
            break
        t_start = now_iso()
        mem_b, cpu_b = _companion_snapshot(ctx.store, before=t_start) if monitor_on else (None, None)
        if tizen_id:
            timing = timed_launch(lambda: launch(ctx.client, tizen_id), scn.ready_prompt, measure_responsive=responsive)
        else:
            timing = manual_stopwatch(scn)
        mem_a, cpu_a = (_companion_snapshot(ctx.store, after=now_iso(), settle=settle) if monitor_on else (None, None))
        ctx.store.add_benchmark(serial=ctx.serial, scenario=scn.key, app_id=tizen_id, label=label, run_index=i,
                                dispatch_ms=timing.dispatch_ms, wascmd_ms=timing.wascmd_ms,
                                visual_ready_ms=timing.visual_ready_ms, responsive_ms=timing.responsive_ms,
                                mem_avail_before=mem_b, mem_avail_after=mem_a, cpu_before=cpu_b, cpu_after=cpu_a,
                                ok=int(timing.ok), notes="; ".join(timing.notes))
        results.append(timing)
        parts = []
        if timing.dispatch_ms is not None:
            parts.append(f"dispatch {timing.dispatch_ms:.0f} ms")
        if timing.visual_ready_ms is not None:
            parts.append(f"visual-ready {timing.visual_ready_ms / 1000:.2f} s")
        if timing.responsive_ms is not None:
            parts.append(f"responsive {timing.responsive_ms / 1000:.2f} s")
        (ui.ok if timing.ok else ui.err)(", ".join(parts) or "; ".join(timing.notes))
        if any("aborted" in n for n in timing.notes):
            break
        if i < runs and cooldown:
            time.sleep(cooldown)
    t = ui.table("Metric", "n", "median", "mean", "min", "max", "σ", title="Summary (ms)")
    for name, vals in (("dispatch", [r.dispatch_ms for r in results if r.ok]),
                       ("visual-ready", [r.visual_ready_ms for r in results if r.ok]),
                       ("responsive", [r.responsive_ms for r in results if r.ok])):
        if s := summarize(vals):
            d = s.to_dict()
            t.add_row(name, str(d["n"]), str(d["median"]), str(d["mean"]), str(d["minimum"]), str(d["maximum"]),
                      str(d["stdev"]))
    console.print(t)
    console.print("[dim]Visual-ready includes your reaction time (~200–300 ms); compare medians across labels.[/]")
    return 0


def cmd_apps_benchmark(a) -> int:
    from qn85ctl.benchmarking.launch_timer import resolve_scenario
    from qn85ctl.management.app_launcher import resolve_app

    with _ctx() as ctx:
        apps, pkgs = _load_inventory(ctx, snapshot=False)
        tizen_id, title = resolve_app(a.app_id, a.name, apps, pkgs)
        scn = resolve_scenario("app", app_name=a.name or title)
        return _run_benchmark(ctx, scn, a.runs, a.label, a.responsive, tizen_id, a.settle, a.cooldown)


def cmd_bench_run(a) -> int:
    from qn85ctl.benchmarking.launch_timer import resolve_scenario

    if a.scenario == "app":
        a.app_id = None
        if not a.name:
            ui.err("`bench run app` needs --name (e.g. --name MEGOGO)")
            return 2
        return cmd_apps_benchmark(a)
    try:
        scn = resolve_scenario(a.scenario, input_name=a.input)
    except ValueError as e:
        ui.err(str(e))
        return 2
    with _ctx() as ctx:
        return _run_benchmark(ctx, scn, a.runs, a.label, False, None, a.settle, a.cooldown)


def cmd_bench_list(a) -> int:
    from qn85ctl.benchmarking.launch_timer import SCENARIOS

    t = ui.table("Scenario", "Title", "Method", "Extra")
    extra = {"hdmi-switch": "--input PS5", "app": "--name MEGOGO"}
    for s in SCENARIOS.values():
        t.add_row(s.key, s.title, "was_execute + user-confirmed stopwatch" if s.app_name else "user-driven stopwatch",
                  extra.get(s.key, ""))
    console.print(t)
    with Store() as store:
        labels = store.benchmark_labels()
    console.print(f"Recorded labels: {', '.join(labels) or 'none yet'}")
    return 0


def cmd_bench_history(a) -> int:
    def mib(v):
        return f"{v / 2**20:.0f}" if v is not None else "?"

    with Store() as store:
        rows = store.benchmarks(a.label)
    t = ui.table("ts", "label", "scenario", "run", "dispatch ms", "visual ms", "resp ms", "RAM avail MiB before→after", "ok")
    for r in rows[-a.limit:]:
        mem = "—" if r["mem_avail_before"] is None and r["mem_avail_after"] is None else \
            f"{mib(r['mem_avail_before'])}→{mib(r['mem_avail_after'])}"
        fmt = lambda v: f"{v:.0f}" if v is not None else "—"  # noqa: E731
        t.add_row(r["ts"][:19], r["label"] or "", r["scenario"], str(r["run_index"]), fmt(r["dispatch_ms"]),
                  fmt(r["visual_ready_ms"]), fmt(r["responsive_ms"]), mem, "✓" if r["ok"] else "✗")
    console.print(t)
    return 0


def cmd_apps_stop(a) -> int:
    from qn85ctl.management.app_manager import ensure_verified

    ensure_verified("kill")  # raises UnsupportedOperationError while unverified
    return 1


def cmd_apps_uninstall(a) -> int:
    from qn85ctl.management.app_manager import ensure_verified, plan_uninstall

    with _ctx() as ctx:
        apps, _ = _load_inventory(ctx, snapshot=False)
        app = next((x for x in apps if a.app_id in (x.tizen_id, x.package_id, x.app_id)), None)
        if not app:
            ui.err(f"{a.app_id!r} is not an installed user application.")
            return 1
        plan = plan_uninstall(ctx.client, app, _protected(ctx, apps))
        console.print(f"[bold]Plan (not executed):[/] {plan.operation}\n  command: {' '.join(plan.command[1:])}\n"
                      f"  target: {plan.target}\n  consequence: {plan.consequence}\n  rollback: {plan.rollback}")
        ensure_verified("vd_appuninstall")
        # Reached only once the operation is verified on this TV:
        _load_inventory(ctx, reason=f"pre-uninstall {app.package_id}")
        confirm_destructive(plan)
        return 1


# --------------------------------------------------------------------------- diagnostics
def _collect_diag(ctx: DeviceContext, which: str, apps=None) -> list:
    from qn85ctl.diagnostics import collectors as c

    items = []
    if which in ("all", "memory"):
        items += c.memory(ctx.store)
    if which in ("all", "cpu"):
        items += c.cpu(ctx.store, ctx.capabilities())
    if which in ("all", "storage"):
        if apps is None:
            from qn85ctl.management.app_launcher import load_user_apps

            apps = load_user_apps(ctx.client)
        items += c.storage(ctx.store, apps)
    if which in ("all", "network"):
        items += c.network(ctx.client, ctx.device.host, ctx.device.port, ctx.rest_info())
    if which in ("all", "performance"):
        items += c.performance(ctx.store)
    return items


def cmd_diagnostics(a) -> int:
    with _ctx() as ctx:
        with console.status("Collecting diagnostics (capability-aware)…"):
            items = _collect_diag(ctx, a.area or "all")
    if a.json:
        _print_json([i.to_dict() for i in items])
        return 0
    t = ui.table("Group", "Metric", "Value  [provenance]", "Note", title="DIAGNOSTICS")
    for i in items:
        t.add_row(i.group, i.metric, ui.value_str(i.value.to_dict()), i.value.note)
    console.print(t)
    console.print("[dim]No value is estimated. 'unavailable' means retail access cannot obtain it.[/]")
    return 0


def cmd_diag_record(a) -> int:
    from qn85ctl.core.models import Provenance
    from qn85ctl.diagnostics.collectors import MANUAL_METRICS

    unit = MANUAL_METRICS[a.metric]
    if a.value < 0 or (unit == "%" and a.value > 100):
        ui.err("Value out of range.")
        return 1
    cfg = Config.load()
    with Store() as store:
        store.add_measurement(a.metric, a.value, unit, Provenance.MANUAL, source="user:device-care",
                              note=a.note or "", serial=cfg.selected_serial)
    ui.ok(f"Recorded {a.metric} = {a.value} {unit} (provenance: manual)")
    return 0


# --------------------------------------------------------------------------- root
def cmd_root(a) -> int:
    from qn85ctl.security.root_assessment import assess

    with _ctx() as ctx:
        res = assess(ctx.capabilities(), ctx.firmware().value, ctx.model().value)
    if a.json:
        _print_json(res)
        return 0
    if a.action == "status":
        ui.header("ROOT STATUS")
        ui.kv("Access level", res["access_level"])
        for b in res["blockers"]:
            console.print(f"  [red]•[/] {b}")
        return 0
    ui.header("ROOT FEASIBILITY ASSESSMENT" if a.action == "assess" else "ROOT COMPATIBILITY (public evidence)")
    ui.kv("Model", f"{res['model']} (family {res['model_family']})")
    ui.kv("Firmware", f"{res['firmware']} (build {res['firmware_build']})")
    t = ui.table("Flag", "Value")
    for k, v in res["capability_flags"].items():
        t.add_row(k, f"[red]{v}[/]" if v == "disabled" else v)
    console.print(t)
    console.print("\n[bold]Blockers:[/]")
    for b in res["blockers"]:
        console.print(f"  [red]•[/] {b}")
    t = ui.table("Source", "Claim", "Relevance to this TV", "Evidence quality",
                 title=f"Public reports (researched {res['research_date']})")
    for e in res["evidence"]:
        rel = e["applies_to_this_tv"]
        t.add_row(f"{e['source']}\n[dim]{e['url']}[/]", e["claim"],
                  f"[bold]{rel}[/]" if rel.startswith("MATCHES") else rel, e["quality"])
    console.print(t)
    console.print(f"\n[bold]Verdict:[/] {res['verdict']}")
    console.print("\n[bold]Policy:[/]")
    for p in res["policy"]:
        console.print(f"  • {p}")
    return 0


# --------------------------------------------------------------------------- cleanup / optimize
def cmd_cleanup_audit(a) -> int:
    from qn85ctl.management.optimization import audit

    with _ctx() as ctx:
        apps, pkgs = _load_inventory(ctx, reason="cleanup audit")
        res = audit(apps, pkgs, _protected(ctx, apps))
        no_protect = not ctx.config.protected_apps
    if a.json:
        _print_json({k: v for k, v in res.items() if k != "classified"})
        return 0
    ui.header("CLEANUP AUDIT")
    t = ui.table("Application", "Status", "Uses", "Size MiB", "Removable")
    for r in res["user_apps"]:
        t.add_row(r["title"], r["status"], str(r["use_count"]), str(r["size_mib"]), "yes" if r["removable"] else "no")
    console.print(t)
    if no_protect:
        ui.warn("No protected apps configured — `qn85ctl config protect <app>` for the apps you use.")
    console.print(f"\nSystem components: {res['package_entries']} package entries (installed, not processes)")
    console.print(f"  Protected (core / unknown purpose): {res['protected_entries']}")
    t = ui.table("Category (inferred)", "Entries")
    for k, v in res["categories"].items():
        t.add_row(k, str(v))
    console.print(t)
    console.print("  Unused candidates: [yellow]not verifiable[/] — no process or usage data for system packages")
    console.print("  Removable candidates: [yellow]require review[/] — see `qn85ctl cleanup plan`")
    console.print("\n[green]No changes have been made.[/]")
    return 0


def _print_recs(recs) -> None:
    for i, r in enumerate(recs, 1):
        console.print(f"\n[bold]{i}. {r.component}[/]  [dim]confidence: {r.confidence}[/]")
        for label, val in (("Action", r.action), ("Evidence", r.evidence), ("Running", r.running),
                           ("Storage", r.storage_benefit), ("Memory", r.memory_benefit),
                           ("Performance", r.performance_benefit), ("Risks", r.risks), ("Reversible", r.reversibility)):
            console.print(f"   {label + ':':<12} {val}")
        if r.package_ids:
            console.print(f"   [dim]Packages: {', '.join(r.package_ids)}[/]")


def cmd_cleanup_plan(a) -> int:
    from qn85ctl.management.optimization import recommend

    with _ctx() as ctx:
        apps, pkgs = _load_inventory(ctx, reason="cleanup plan")
        recs = recommend(apps, pkgs, _protected(ctx, apps))
        ctx.store.add_recommendations(ctx.serial, [r.to_dict() for r in recs])
    if getattr(a, "json", False):
        _print_json([r.to_dict() for r in recs])
        return 0
    ui.header("CLEANUP / OPTIMIZATION PLAN")
    console.print("[dim]qn85ctl never disables or removes system packages. Actions below use the TV's own Settings, "
                  "which are supported and reversible.[/]")
    _print_recs(recs)
    console.print("\n[green]No changes have been made.[/]")
    return 0


def cmd_optimize_analyze(a) -> int:
    with Store() as store:
        labels = store.benchmark_labels()
        comp = store.latest_measurement("mem_available_bytes")
    ui.header("OPTIMIZATION ANALYSIS")
    ui.kv("Benchmarks", ", ".join(labels) if labels else "[yellow]none — measure first[/]")
    ui.kv("Companion RAM data", comp["ts"] if comp else "[yellow]none[/]")
    a.json = False
    rc = cmd_cleanup_plan(a)
    if not labels:
        console.print("\n[bold yellow]Next step:[/] record a baseline before changing anything:\n"
                      "  qn85ctl bench run home --runs 5 --label baseline\n"
                      "  qn85ctl bench run app --name <app you use> --runs 5 --label baseline")
    return rc


# --------------------------------------------------------------------------- monitor / companion
def cmd_monitor(a) -> int:
    from qn85ctl.monitor import receiver

    if a.action == "start":
        if st := receiver.read_status():
            ui.warn(f"Already running on {st['host']}:{st['port']} (pid {st['pid']}).")
            return 1
        _firewall_report(indent="")
        cfg = Config.load()
        host = receiver.resolve_bind_host(cfg.last_known_host, a.bind)
        receiver.serve(host, a.port, cfg.selected_serial,
                       log=lambda m: console.print(f"[dim]{time.strftime('%H:%M:%S')}[/] {escape(m)}"))
        return 0
    if a.action == "stop":
        (ui.ok("Stop signal sent.") if receiver.stop() else ui.warn("Receiver is not running."))
        return 0
    if a.action == "status":
        st = receiver.read_status()
        with Store() as store:
            last = store.latest_measurement("mem_available_bytes")
            n = store.conn.execute("SELECT COUNT(*) FROM measurements WHERE metric='mem_available_bytes'").fetchone()[0]
        if st:
            ui.kv("Receiver", f"running on http://{st['host']}:{st['port']} (pid {st['pid']})")
            ui.kv("Token", st["token"] if a.show_token else st["token"][:4] + "…  (--show-token to display)")
        else:
            ui.kv("Receiver", "stopped")
        ui.kv("Samples stored", str(n))
        ui.kv("Last sample", last["ts"] if last else "none")
        return 0
    if a.action == "export":
        with Store() as store:
            rows = [dict(r) for r in store.measurements(None, 1_000_000)]
        p = cfgmod.reports_dir(a.out) / f"measurements-{time.strftime('%Y%m%d-%H%M%S')}.json"
        p.write_text(json.dumps(rows, indent=2))
        ui.ok(f"Exported {len(rows)} measurements to {p}")
        return 0
    return 2


def _find_tizen_cli() -> str | None:
    found = shutil.which("tizen") or shutil.which("tizen.bat")
    if found:
        return found
    for p in (Path.home() / "tizen-studio/tools/ide/bin/tizen", Path("C:/tizen-studio/tools/ide/bin/tizen.bat")):
        if p.exists():
            return str(p)
    return None


def cmd_companion_check(a) -> int:
    ui.header("COMPANION APP — build/install readiness")
    ui.kv("Source (bundled)", f"{COMPANION_SRC} " + ("[green]present[/]" if (COMPANION_SRC / "config.xml").exists()
                                                       else "[red]missing[/]"))
    tizen = _find_tizen_cli()
    ui.kv("Tizen CLI (packaging)", tizen or "[yellow]not found[/] — Tizen Studio CLI, VS Code Tizen extension, or Apps2Samsung")
    cert_dir = Path.home() / "SamsungCertificate"
    certs = list(cert_dir.glob("*/*.p12")) if cert_dir.exists() else []
    ui.kv("Samsung TV certificate", f"{len(certs)} .p12 in {cert_dir}" if certs else
          "[yellow]none found[/] — a Samsung (not generic Tizen) author+distributor certificate with this TV's DUID is required")
    console.print("\nqn85ctl does NOT install the companion automatically. Next: `qn85ctl companion export ./tizen-monitor`, "
                  "then follow docs/companion-app.md.")
    return 0


def cmd_companion_export(a) -> int:
    dest = Path(a.dest).expanduser()
    if dest.exists() and any(dest.iterdir()):
        ui.err(f"{dest} exists and is not empty.")
        return 1
    shutil.copytree(COMPANION_SRC, dest, dirs_exist_ok=True)
    ui.ok(f"Companion app source copied to {dest} — package and sign it as described in its README.md")
    return 0


# --------------------------------------------------------------------------- report
def cmd_report(a) -> int:
    from qn85ctl.management.optimization import audit, recommend
    from qn85ctl.reporting import report as rp
    from qn85ctl.security.root_assessment import assess

    out_dir = cfgmod.reports_dir(getattr(a, "out", None))
    if a.compare:
        with Store() as store:
            labels = store.benchmark_labels()
            missing = [l for l in a.compare if l != "latest" and l not in labels]  # noqa: E741
            if missing or not labels:
                ui.err(f"No benchmark runs for label(s): {', '.join(missing) or 'any'}. Known labels: "
                       f"{', '.join(labels) or 'none'}. Record runs with `qn85ctl bench run <scenario> --label <name>`.")
                return 1
            cmp_ = rp.benchmark_comparison(store, a.compare[0], a.compare[1])
        rep = rp.build({"comparison": cmp_, "limitations": rp.LIMITATIONS})
    else:
        with _ctx() as ctx:
            apps, pkgs = _load_inventory(ctx, reason="report")
            prot = _protected(ctx, apps)
            _snapshot_caps(ctx)
            with console.status("Collecting diagnostics…"):
                diag = _collect_diag(ctx, "all", apps)
            probes = []
            for key in ("probe_shell_meminfo", "probe_shell_df", "probe_app_launcher_s", "probe_appid2pid",
                        "probe_pull_meminfo"):
                if row := ctx.store.latest_probe(key):
                    probes.append({"description": OPERATIONS[key].description, "status": row["status"],
                                   "returncode": row["returncode"], "stdout_excerpt": row["stdout_excerpt"] or "",
                                   "stderr_excerpt": row["stderr_excerpt"] or ""})
            aud = audit(apps, pkgs, prot)
            labels = ctx.store.benchmark_labels()
            sections = {
                "device": _device_section(ctx),
                "capabilities": _features(ctx),
                "probes": probes,
                "diagnostics": [i.to_dict() for i in diag],
                "inventory": {"user_apps": [x.to_dict() | {"raw": None} for x in apps], "package_entries": len(pkgs),
                              "categories": aud["categories"], "classified": aud["classified"]},
                "root": assess(ctx.capabilities(), ctx.firmware().value, ctx.model().value),
                "recommendations": [r.to_dict() for r in recommend(apps, pkgs, prot)],
                "actions": [dict(r) for r in ctx.store.actions(30)],
                "limitations": rp.LIMITATIONS,
            }
            if len(labels) >= 2:
                sections["comparison"] = rp.benchmark_comparison(ctx.store, labels[0], labels[-1])
        rep = rp.build(sections)
    for f in (["json", "markdown"] if a.format == "both" else [a.format]):
        ui.ok(f"Wrote {rp.write(rep, f, out_dir)}")
    return 0


# --------------------------------------------------------------------------- parser
# --------------------------------------------------------------------------- remote control
def _tv_host(ctx: DeviceContext) -> str:
    host = (ctx.device.host if ctx.device else None) or ctx.config.last_known_host
    if not host:
        raise Qn85Error("TV IP unknown — connect first with `qn85ctl connect <TV-IP>`.")
    return host


def cmd_remote_pair(a) -> int:
    from qn85ctl.remote.control import RemoteControl

    with _ctx() as ctx:
        host = _tv_host(ctx)
        console.print(f"Opening the remote-control channel to {host}:8002…")
        console.print("[bold]Look at the TV:[/] if it asks whether to allow [bold]qn85ctl[/], choose [bold]Allow[/] "
                      "(you have ~30 s).")
        rc = RemoteControl(host, ctx.config.remote_token)
        with rc:
            token = rc.connect(wait_s=30)
        if not token:
            ui.warn("Connected, but the TV returned no token; key presses may prompt again next time.")
            return 1
        ctx.config.remote_token = token
        ctx.config.save()
        ctx.store.add_action(ctx.serial, "remote-pair", host, "wss :8002 samsung.remote.control", "paired")
    ui.ok("Paired. The token is stored in your config (hidden). Only navigation keys can ever be sent.")
    console.print("[dim]Undo: `qn85ctl remote unpair`, and on the TV: Settings > General > External Device Manager > "
                  "Device Connection Manager > Device List.[/]")
    return 0


def cmd_remote_status(a) -> int:
    from qn85ctl.remote.control import RemoteControl, RemoteError

    with _ctx() as ctx:
        if not ctx.config.remote_token:
            ui.warn("Not paired. Run `qn85ctl remote pair`.")
            return 1
        try:
            with RemoteControl(_tv_host(ctx), ctx.config.remote_token) as rc:
                rc.connect(wait_s=8)
        except (RemoteError, OSError) as e:
            ui.err(f"Paired, but the channel didn't open: {e}")
            return 1
    ui.ok("Paired and reachable.")
    return 0


def cmd_remote_press(a) -> int:
    from qn85ctl.remote.control import RemoteControl

    with _ctx() as ctx:
        if not ctx.config.remote_token:
            raise Qn85Error("Not paired. Run `qn85ctl remote pair` first.")
        with RemoteControl(_tv_host(ctx), ctx.config.remote_token) as rc:
            rc.connect(wait_s=8)
            for k in a.keys:
                rc.press(k)
                time.sleep(0.4)
        ctx.store.add_action(ctx.serial, "remote-press", ",".join(a.keys), "ms.remote.control", "sent")
    ui.ok("Sent: " + " ".join(a.keys))
    return 0


def cmd_remote_unpair(a) -> int:
    cfg = Config.load()
    cfg.remote_token = None
    cfg.save()
    ui.ok("Forgot the remote-control token. To remove qn85ctl on the TV too: Settings > General > "
          "External Device Manager > Device Connection Manager > Device List.")
    return 0


# --------------------------------------------------------------------------- e2e
def _e2e_apps(ctx: DeviceContext, apps, names: list[str] | None):
    from qn85ctl.inventory.applications import find_apps

    if names:
        picked = []
        for n in names:
            hits = find_apps(apps, n)
            if len(hits) != 1:
                raise Qn85Error(f"--apps {n!r} matches {len(hits)} installed apps; be more specific.")
            picked.append(hits[0])
        return picked
    prot = _protected(ctx, apps)
    picked = [x for x in apps if x.tizen_id in prot or x.package_id in prot]
    return picked or apps


def cmd_e2e_run(a) -> int:
    import dataclasses

    from qn85ctl.discovery.rest import fetch_app_status
    from qn85ctl.e2e.engine import SUITES, Runner, resolve_targets
    from qn85ctl.e2e.live import LiveDriver
    from qn85ctl.e2e.results import save, write_report
    from qn85ctl.e2e.verdict import build_verdict
    from qn85ctl.remote.control import RemoteControl, RemoteError

    cfg = dataclasses.replace(SUITES[a.suite])
    if a.rounds:
        cfg.rounds = max(1, a.rounds)
    if a.pace is not None:
        cfg.pace_s = max(0.0, a.pace)
    with _ctx() as ctx:
        host = _tv_host(ctx)
        rest = ctx.rest_info()
        if rest is None:
            raise Qn85Error("The TV's :8001 endpoint isn't reachable — it's needed to see when apps are on screen.")
        if (rest.power_state or "on").lower() != "on":
            raise Qn85Error(f"The TV reports power state {rest.power_state!r}. Switch it on and re-run.")
        apps, _ = _load_inventory(ctx, snapshot=False)
        chosen = _e2e_apps(ctx, apps, a.apps)
        with console.status("Checking which apps the TV reports status for…"):
            targets, skipped = resolve_targets(chosen, lambda i: fetch_app_status(host, i, timeout=3.0))
            others, _ = resolve_targets([x for x in apps if x not in chosen],
                                        lambda i: fetch_app_status(host, i, timeout=3.0))
        if len(targets) < 1:
            raise Qn85Error("None of the selected apps report their status; nothing to measure.\n" + "\n".join(skipped))
        rc = None
        if not a.no_remote and ctx.config.remote_token:
            try:
                rc = RemoteControl(host, ctx.config.remote_token)
                rc.connect(wait_s=8)
            except (RemoteError, OSError) as e:
                ui.warn(f"Remote control unavailable ({e}); running without Home-key steps.")
                rc = None
        elif not a.no_remote:
            ui.warn("Remote control isn't paired, so Home-key steps are skipped. Pair once: `qn85ctl remote pair`.")
        if len(targets) < 2 and rc is None:
            raise Qn85Error("Without the remote, at least two apps are needed (each launch moves the other off screen).")

        ui.header(f"E2E PERFORMANCE TEST — {a.suite}")
        ui.kv("TV", f"{ctx.model().value} at {host}")
        ui.kv("Apps", ", ".join(t.title for t in targets))
        for s in skipped:
            ui.warn("skipped " + s)
        console.print("\n[bold]This will run on the TV, unattended:[/]")
        for step in cfg.describe(len(targets), rc is not None):
            console.print(f"  • {step}")
        console.print("[dim]Apps will open and close on screen. Nothing is installed, removed or changed. "
                      "Afterwards the TV is restored: Home, apps the test started are closed again (apps you "
                      "already had open are left alone), and an app that was on screen is brought back. "
                      "Ctrl+C stops after the current step and still restores.[/]\n")
        if not sys.stdin.isatty():
            raise Qn85Error("e2e run needs an interactive terminal to confirm the start.")
        answer = ask("Type 'start' to begin: ")
        if (answer or "").strip().lower() != "start":
            ui.warn("Not started." if answer is not None else
                    "Not started: no input could be read from the terminal (stdin closed).")
            if rc:
                rc.close()
            return 3
        runner = Runner(LiveDriver(ctx.client, host, rc), cfg,
                        log=lambda m: console.print(f"[dim]{time.strftime('%H:%M:%S')}[/] {escape(m)}"),
                        known_sticky=set(ctx.config.home_sticky_apps))
        try:
            res = runner.run(targets, extra_watch=others)
        finally:
            if rc:
                rc.close()
        res.skipped = skipped
        if set(res.home_sticky) != set(ctx.config.home_sticky_apps):
            ctx.config.home_sticky_apps = res.home_sticky
            ctx.config.save()
        verdict = build_verdict(res)
        run_id = save(ctx.store, ctx.serial, a.label, res, verdict)
        ctx.store.add_action(ctx.serial, "e2e-run", a.label, f"suite={a.suite}", verdict.grade,
                             f"{len(res.samples)} samples")
        path = write_report(a.label, res, verdict, ctx.model().value, a.out)
    _print_verdict(verdict)
    ui.header("TEARDOWN")
    ui.kv("Result", "[green]TV restored to its starting state[/]" if res.restored
          else "[yellow]not fully restored[/]")
    ui.kv("Steps", res.teardown or "—")
    ui.kv("On screen before test", res.foreground_before or "Home / live TV / HDMI (no app)")
    if res.start_note:
        console.print(f"  [dim]{escape(res.start_note)}[/]")
    ui.kv("Started by the test", ", ".join(res.started_by_test) or "none")
    ui.kv("Closed again", ", ".join(res.closed_by_teardown) or "—")
    if res.left_running:
        ui.warn("Still running (couldn't close): " + ", ".join(res.left_running))
    console.print(f"\nSaved as run #{run_id} (label [bold]{a.label}[/]). Report: {path}")
    return 0 if verdict.grade in {"FAST", "ACCEPTABLE"} else 1


def _print_verdict(v) -> None:
    from qn85ctl.e2e.results import SEV_ICON

    color = {"FAST": "green", "ACCEPTABLE": "green", "SLOW": "yellow", "DEGRADED": "red"}.get(v.grade, "white")
    ui.header("VERDICT")
    console.print(f"[bold {color}]{v.grade}[/] — {v.summary}\n")
    for f in v.findings:
        console.print(f"{SEV_ICON.get(f.severity, '')} [bold]{escape(f.title)}[/] — {escape(f.evidence)}")
        if f.recommendation:
            console.print(f"   → {escape(f.recommendation)} [dim](cause confidence: {f.confidence})[/]")
    m = v.metrics
    console.print()
    for key, label in (("launch_warm_all", "Launch → on screen (warm)"), ("launch_cold_all", "Launch → on screen (cold)"),
                       ("return_home", "Home → app off screen"), ("sdb_rtt", "SDB round trip"),
                       ("rest_rtt", "TV REST round trip"), ("inventory_read", "App inventory read")):
        st = m.get(key)
        ui.kv(label, f"p50 {st['p50']:.0f} ms · p95 {st['p95']:.0f} ms · n={st['n']}" if st else "—")
    if v.playbook:
        ui.header("HOW TO SPEED IT UP")
        for i, step in enumerate(v.playbook, 1):
            console.print(f"{i}. {escape(step)}")
        console.print("[dim]Change one thing, re-run with a new --label, then `qn85ctl e2e compare <before> <after>`.[/]")


def cmd_e2e_plan(a) -> int:
    from qn85ctl.e2e.engine import SUITES

    for name, cfg in SUITES.items():
        ui.header(f"suite: {name}")
        for step in cfg.describe(5, True):
            console.print(f"  • {step}")
    console.print("\n[dim]Apps default to your protected apps (`qn85ctl config protect`). Pair the remote "
                  "(`qn85ctl remote pair`) to include Home-key steps.[/]")
    return 0


def _e2e_latest(store: Store, label: str) -> dict:
    rows = store.e2e_runs(label, limit=1)
    if not rows:
        raise Qn85Error(f"No e2e run with label {label!r}. See `qn85ctl e2e history`.")
    return json.loads(rows[0]["verdict_json"])


def cmd_e2e_show(a) -> int:
    from qn85ctl.e2e.verdict import Finding, Verdict

    with Store() as st:
        rows = st.e2e_runs(a.label, limit=1)
        if not rows:
            raise Qn85Error("No e2e runs yet. Start one with `qn85ctl e2e run`.")
        d = json.loads(rows[0]["verdict_json"])
    console.print(f"[dim]run #{rows[0]['id']} · {rows[0]['ts']} · label {rows[0]['label']} · suite {rows[0]['suite']}[/]")
    _print_verdict(Verdict(d["grade"], d["summary"], [Finding(**f) for f in d["findings"]], d["metrics"],
                           d["playbook"]))
    return 0


def cmd_e2e_history(a) -> int:
    with Store() as st:
        rows = st.e2e_runs(limit=a.limit)
    if not rows:
        console.print("No e2e runs yet.")
        return 0
    _print_table("E2E runs", ["#", "When", "Label", "Suite", "Grade", "Warm p50", "Cold p50", "Home p50"],
             [[str(r["id"]), r["ts"][:19], r["label"], r["suite"], r["grade"],
               *(_p50(json.loads(r["verdict_json"])["metrics"].get(k))
                 for k in ("launch_warm_all", "launch_cold_all", "return_home"))] for r in rows])
    return 0


def _print_table(title: str, cols: list[str], rows: list[list[str]]) -> None:
    t = ui.table(*cols, title=title)
    for r in rows:
        t.add_row(*r)
    console.print(t)


def _p50(st: dict | None) -> str:
    return f"{st['p50']:.0f} ms" if st else "—"


def cmd_e2e_compare(a) -> int:
    with Store() as st:
        before, after = _e2e_latest(st, a.before)["metrics"], _e2e_latest(st, a.after)["metrics"]
    rows = []
    keys = [("launch_warm_all", "Launch warm (all apps)"), ("launch_cold_all", "Launch cold (all apps)"),
            ("return_home", "Home → off screen"), ("sdb_rtt", "SDB round trip"), ("rest_rtt", "REST round trip"),
            ("inventory_read", "Inventory read")]
    for app in sorted(set(before.get("launch_per_app", {})) & set(after.get("launch_per_app", {}))):
        for kind in ("warm", "cold"):
            keys.append((("launch_per_app", app, kind), f"{app} {kind}"))
    for key, label in keys:
        b = before.get(key) if isinstance(key, str) else before[key[0]][key[1]][key[2]]
        c = after.get(key) if isinstance(key, str) else after[key[0]][key[1]][key[2]]
        if not b or not c:
            continue
        delta = c["p50"] - b["p50"]
        pct = delta / b["p50"] * 100 if b["p50"] else 0.0
        noise = max(b["stdev"], c["stdev"])
        sig = b["n"] >= 3 and c["n"] >= 3 and abs(delta) > 2 * noise
        verdict = ("[green]faster[/]" if delta < 0 else "[red]slower[/]") if sig else "[dim]no clear change[/]"
        rows.append([label, f"{b['p50']:.0f}", f"{c['p50']:.0f}", f"{delta:+.0f} ({pct:+.0f}%)", verdict])
    if not rows:
        raise Qn85Error("The two runs have no metrics in common.")
    _print_table(f"E2E compare: {a.before} → {a.after} (p50, ms)", ["Metric", a.before, a.after, "Δ", "Verdict"], rows)
    console.print("[dim]'faster'/'slower' only when both sides have ≥3 samples and |Δ| > 2× the larger stdev.[/]")
    return 0


# --------------------------------------------------------------------------- cast (DLNA)
def _cast_tv_host(a) -> str:
    host = a.tv or Config.load().last_known_host
    if not host:
        raise Qn85Error("TV IP unknown — pass --tv <IP> or connect once with `qn85ctl connect <TV-IP>`.")
    return host


def _cast_local(a, st: Store, tv: str, path: Path, mime: str, title: str) -> int:
    from qn85ctl.cast import dlna
    from qn85ctl.cast.dlna import CastError
    from qn85ctl.cast.server import HelperFileServer, OneFileServer, apple_python, file_size_human
    from qn85ctl.monitor.receiver import resolve_bind_host

    bind = resolve_bind_host(tv, a.bind)
    srv = OneFileServer(path, bind, a.port, mime, log=lambda m: console.print(f"[dim]{escape(m)}[/]")).start()
    via = "qn85ctl"
    try:
        srv.self_check()
    except CastError as blocked:
        srv.close()
        helper = apple_python()
        if helper is None:
            raise
        console.print("[dim]This Python's incoming connections are blocked by the firewall; serving through "
                      f"Apple's {helper} instead.[/]")
        srv = HelperFileServer(path, bind, a.port, mime, interpreter=helper).start()
        try:
            srv.self_check()
        except CastError:
            srv.close()
            raise blocked from None
        via = helper
    with srv:
        ui.kv("Serving", f"{title} ({mime}, {file_size_human(srv.size)}) at {bind}:{srv.port} "
                         f"[dim](this one file only, secret path; via {via})[/]")
        dlna.play(tv, srv.url, mime, title)
        st.add_action(None, "cast", tv, f"dlna play local file ({mime})", "sent")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and srv.tv_fetches(tv) == 0:
            time.sleep(0.3)
        if srv.tv_fetches(tv) == 0:
            ui.err("The TV accepted the command but never fetched the file.")
            return 1
        if dlna.wait_result(tv, 12) == "error":
            ui.err("The TV fetched the file but its player reported an error (format not supported?).")
            return 1
        ui.ok("The TV fetched the file and is showing it full screen.")
        if mime.startswith("image/") and not a.keep_serving:
            time.sleep(2)  # let the TV finish any follow-up range requests
            console.print("[dim]Image delivered; stopped serving (it stays on the TV until you press Back/Home "
                          "or run `qn85ctl cast stop`).[/]")
            return 0
        console.print("Serving until you press [bold]Ctrl+C[/] (videos/audio stream from this computer; "
                      "stopping the server stops playback).")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            console.print()
            ui.ok(f"Stopped serving ({srv.tv_fetches(tv)} request(s) from the TV).")
    return 0


def cmd_cast_show(a) -> int:
    import tempfile
    import urllib.parse

    from qn85ctl.cast import dlna

    tv = _cast_tv_host(a)
    target = a.target
    is_url = urllib.parse.urlsplit(target).scheme in {"http", "https"}
    with Store() as st:
        if not is_url:
            path = Path(target).expanduser()
            mime = dlna.check_mime(a.mime or dlna.guess_file_mime(path.name), str(path))
            return _cast_local(a, st, tv, path, mime, a.title or path.name)

        dlna.check_url(target)
        with console.status("Checking what the URL points to…"):
            mime = dlna.check_mime(a.mime or dlna.probe_url_mime(target), "URL")
        # Images are small: relay them by default (download here, serve over plain LAN http). The TV's own
        # fetch fails for many real-world image links (https + query strings -> ERROR_OCCURRED after ~8 s).
        # Video/audio can be large, so let the TV stream them directly unless --relay is given.
        relay = a.relay or (mime.startswith("image/") and not a.direct)
        if not relay:
            dlna.play(tv, target, mime, a.title or "qn85ctl")
            st.add_action(None, "cast", tv, f"dlna play url ({mime})", "sent")
            with console.status("Waiting for the TV's player…"):
                result = dlna.wait_result(tv)
            if result != "error":
                if result == "playing" or not mime.startswith("image/"):
                    ui.ok(f"The TV is playing it ({mime}).")
                else:
                    ui.ok(f"Sent to the TV ({mime}); no error reported. The TV fetches it directly.")
                return 0
            ui.warn("The TV couldn't load that URL itself (player status ERROR_OCCURRED).")
            if not mime.startswith("image/"):
                console.print("[dim]Try `--relay` to download it here and serve it to the TV.[/]")
                return 1
            console.print("Relaying instead: downloading it to this computer and serving it to the TV…")
        with tempfile.TemporaryDirectory(prefix="qn85ctl-cast-") as tmp:
            with console.status("Downloading…"):
                path = dlna.download(target, tmp, mime)
            return _cast_local(a, st, tv, path, mime, a.title or "qn85ctl")


def cmd_cast_stop(a) -> int:
    from qn85ctl.cast import dlna

    tv = _cast_tv_host(a)
    dlna.stop(tv)
    ui.ok("Stopped the TV's media player.")
    return 0


def cmd_cast_status(a) -> int:
    from qn85ctl.cast import dlna

    s = dlna.status(_cast_tv_host(a))
    ui.kv("Player state", s.state or "unknown")
    ui.kv("Status", s.status or "—")
    ui.kv("Current media", s.current_uri or "—")
    return 0


def _bench_opts(b: argparse.ArgumentParser) -> None:
    b.add_argument("--runs", type=int, default=3)
    b.add_argument("--label", default="baseline", help="group runs, e.g. baseline / after-ads-off")
    b.add_argument("--settle", type=float, default=12.0, help="seconds to wait for a post-run companion sample")
    b.add_argument("--cooldown", type=float, default=0.0, help="seconds to wait between runs")


def build_parser() -> argparse.ArgumentParser:
    from qn85ctl.benchmarking.launch_timer import SCENARIOS
    from qn85ctl.diagnostics.collectors import MANUAL_METRICS
    from qn85ctl.e2e.engine import SUITES as SUITES_E2E
    from qn85ctl.remote.control import SAFE_KEYS

    p = argparse.ArgumentParser(
        prog="qn85ctl",
        description="Diagnostics, benchmarking and safe optimization for Samsung Tizen TVs over SDB. "
                    "Read-only by default.")
    p.add_argument("--version", action="version", version=f"qn85ctl {__version__}")
    p.add_argument("--debug", action="store_true", help="show full tracebacks on errors")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def add(parent, name, fn: Callable, help_: str):
        sp = parent.add_parser(name, help=help_, description=help_)
        sp.set_defaults(fn=fn)
        return sp

    def group(name, help_):
        return sub.add_parser(name, help=help_, description=help_).add_subparsers(dest="sub", required=True, metavar="ACTION")

    add(sub, "doctor", cmd_doctor, "Check environment, connection and capabilities")
    d = add(sub, "devices", cmd_devices, "List attached devices")
    d.add_argument("--select", action="store_true", help="choose and persist the target device")
    c = add(sub, "connect", cmd_connect, "Connect to the TV's sdbd (port 26101 by default)")
    c.add_argument("host", nargs="?", help="TV IP or IP:port (default: last known)")
    c.add_argument("--scan", action="store_true", help="find Samsung TVs on this computer's private /24")
    add(sub, "disconnect", cmd_disconnect, "Disconnect from the TV").add_argument("serial", nargs="?")

    dev = group("device", "Device information")
    add(dev, "info", cmd_device_info, "Model, platform, firmware, power state with provenance").add_argument("--json", action="store_true")
    add(dev, "capabilities", cmd_device_caps, "Raw and interpreted sdbd capabilities").add_argument("--json", action="store_true")
    add(dev, "probe", cmd_device_probe, "Probe harmless read-only operations").add_argument(
        "--recheck", action="store_true", help="re-run cached negative probes")
    add(dev, "duid", cmd_device_duid, "Check DUID retrieval (redacted unless --reveal)").add_argument("--reveal", action="store_true")

    cf = group("config", "Show and change settings")
    add(cf, "show", cmd_config_show, "Show configuration").add_argument("--json", action="store_true")
    cs = add(cf, "set", cmd_config_set, "Record a value the TV can't report, or the sdb path")
    cs.add_argument("key", choices=[*cfgmod.RECORDABLE, "sdb-path"])
    cs.add_argument("value")
    add(cf, "unset", cmd_config_unset, "Clear a recorded value").add_argument(
        "key", choices=[*cfgmod.RECORDABLE, "sdb-path", "device"])
    add(cf, "protect", cmd_config_protect, "Mark apps you use as protected").add_argument("apps", nargs="+")
    add(cf, "unprotect", cmd_config_unprotect, "Remove apps from the protected list").add_argument("apps", nargs="+")

    add(sub, "inventory", cmd_inventory, "Inventory summary + change detection")

    apps = group("apps", "Applications")
    al = add(apps, "list", cmd_apps_list, "User applications")
    al.add_argument("--detailed", action="store_true")
    al.add_argument("--json", action="store_true")
    ap = add(apps, "packages", cmd_apps_packages, "All package entries with inferred category")
    ap.add_argument("--category")
    ap.add_argument("--json", action="store_true")
    add(apps, "search", cmd_apps_search, "Search apps and packages").add_argument("query")
    ai = add(apps, "info", cmd_apps_info, "Details of one app/package")
    ai.add_argument("app_id")
    ai.add_argument("--json", action="store_true")
    la = add(apps, "launch", cmd_apps_launch, "Launch an app (validated against inventory)")
    la.add_argument("app_id", nargs="?")
    la.add_argument("--name")
    b = add(apps, "benchmark", cmd_apps_benchmark, "Benchmark an app launch")
    b.add_argument("app_id", nargs="?")
    b.add_argument("--name")
    b.add_argument("--responsive", action="store_true", help="also time first response to the remote")
    _bench_opts(b)
    add(apps, "stop", cmd_apps_stop, "Stop an app (disabled: unverified on retail firmware)").add_argument("app_id")
    add(apps, "uninstall", cmd_apps_uninstall, "Show an uninstall plan (execution disabled: unverified)").add_argument("app_id")

    bench = group("bench", "Benchmark scenarios")
    br = add(bench, "run", cmd_bench_run, "Run a scenario")
    br.add_argument("scenario", choices=list(SCENARIOS))
    br.add_argument("--input", help="input name for hdmi-switch (e.g. PS5)")
    br.add_argument("--name", help="app name for the app scenario (e.g. MEGOGO)")
    br.add_argument("--responsive", action="store_true", help="(app) also time first response to the remote")
    _bench_opts(br)
    add(bench, "list", cmd_bench_list, "List scenarios and recorded labels")
    bh = add(bench, "history", cmd_bench_history, "Show stored benchmark runs")
    bh.add_argument("--label")
    bh.add_argument("--limit", type=int, default=50)

    dg = add(sub, "diagnostics", cmd_diagnostics, "Capability-aware diagnostics")
    dg.add_argument("area", nargs="?", choices=["memory", "cpu", "storage", "network", "performance", "record"])
    dg.add_argument("--json", action="store_true")
    dg.add_argument("--metric", choices=list(MANUAL_METRICS), help="(with 'record') manual Device Care metric")
    dg.add_argument("--value", type=float, help="(with 'record') value")
    dg.add_argument("--note")

    r = add(sub, "root", cmd_root, "Root feasibility (read-only; never executes exploits)")
    r.add_argument("action", choices=["assess", "compatibility", "status"])
    r.add_argument("--json", action="store_true")

    cl = group("cleanup", "Cleanup audit/plan (no changes)")
    add(cl, "audit", cmd_cleanup_audit, "Audit apps and components").add_argument("--json", action="store_true")
    add(cl, "plan", cmd_cleanup_plan, "Evidence-based recommendation plan").add_argument("--json", action="store_true")
    op = group("optimize", "Optimization analysis")
    add(op, "analyze", cmd_optimize_analyze, "Analyze and recommend (no changes)")
    orp = add(op, "report", cmd_report, "Write the optimization report")
    orp.add_argument("--format", choices=["json", "markdown", "both"], default="both")
    orp.add_argument("--out", help="output directory (default: ~/.qn85ctl/reports or $QN85CTL_REPORTS)")
    orp.set_defaults(compare=None)

    rm = group("remote", "TV remote-control channel (navigation keys only) for unattended tests")
    add(rm, "pair", cmd_remote_pair, "Pair with the TV (accept the prompt on the TV once)")
    add(rm, "status", cmd_remote_status, "Check pairing and reachability")
    rpk = add(rm, "press", cmd_remote_press, "Send navigation key(s), e.g. KEY_HOME")
    rpk.add_argument("keys", nargs="+", choices=sorted(SAFE_KEYS), metavar="KEY",
                     help="one of: " + ", ".join(sorted(SAFE_KEYS)))
    add(rm, "unpair", cmd_remote_unpair, "Forget the stored pairing token")

    e2 = group("e2e", "Unattended end-to-end performance tests on the real TV, with a verdict")
    er = add(e2, "run", cmd_e2e_run, "Run a suite on the TV (asks you to type 'start')")
    er.add_argument("--suite", choices=list(SUITES_E2E), default="standard",
                    help="smoke (~1 min), standard (~5 min), soak (~20 min, detects slow-down over use)")
    er.add_argument("--label", default="baseline", help="name this run, e.g. baseline / after-restart")
    er.add_argument("--apps", nargs="+", help="app names (default: your protected apps)")
    er.add_argument("--rounds", type=int, help="override the suite's number of rounds")
    er.add_argument("--pace", type=float, help="seconds between actions (default 2)")
    er.add_argument("--no-remote", action="store_true", help="don't use the remote-control channel")
    er.add_argument("--out", help="report directory")
    add(e2, "plan", cmd_e2e_plan, "Show what each suite does (runs nothing)")
    add(e2, "show", cmd_e2e_show, "Show the verdict of the latest run").add_argument("--label")
    add(e2, "history", cmd_e2e_history, "List e2e runs").add_argument("--limit", type=int, default=20)
    ec = add(e2, "compare", cmd_e2e_compare, "Compare the latest runs of two labels")
    ec.add_argument("before")
    ec.add_argument("after")

    ca = group("cast", "Show an image/video/audio on the TV full screen (DLNA, port 9197)")
    csh = add(ca, "show", cmd_cast_show, "Cast a local file or an http(s) URL")
    csh.add_argument("target", help="path to a local file, or an http(s) URL of an image/video/audio")
    csh.add_argument("--mime", help="media type if it can't be detected, e.g. image/jpeg or video/mp4")
    csh.add_argument("--title", help="title shown by the TV player")
    csh.add_argument("--tv", help="TV IP (default: last known)")
    csh.add_argument("--port", type=int, default=0, help="(local files) port to serve on (default: random)")
    csh.add_argument("--bind", help="(local files) this computer's LAN IP (default: auto)")
    csh.add_argument("--keep-serving", action="store_true", help="(images) keep serving until Ctrl+C")
    csh.add_argument("--relay", action="store_true",
                     help="(URLs) download here and serve to the TV (default for images)")
    csh.add_argument("--direct", action="store_true",
                     help="(URLs) let the TV fetch the URL itself (default for video/audio)")
    add(ca, "stop", cmd_cast_stop, "Stop the TV's media player").add_argument("--tv")
    add(ca, "status", cmd_cast_status, "What the TV's media player is doing").add_argument("--tv")

    mo = add(sub, "monitor", cmd_monitor, "Companion measurement receiver")
    mo.add_argument("action", choices=["start", "stop", "status", "export"])
    mo.add_argument("--port", type=int, default=8765)
    mo.add_argument("--bind", help="private LAN IP to bind (default: auto)")
    mo.add_argument("--show-token", action="store_true")
    mo.add_argument("--out", help="(export) output directory")

    cp = group("companion", "Companion Tizen app (RAM/CPU via official API)")
    add(cp, "check", cmd_companion_check, "Check build/install prerequisites")
    add(cp, "export", cmd_companion_export, "Copy the companion app source to a folder").add_argument("dest")

    rp_ = add(sub, "report", cmd_report, "Generate JSON/Markdown reports")
    rp_.add_argument("--format", choices=["json", "markdown", "both"], default="both")
    rp_.add_argument("--out", help="output directory (default: ~/.qn85ctl/reports or $QN85CTL_REPORTS)")
    rp_.add_argument("--compare", nargs=2, metavar=("BASELINE", "LATEST"),
                     help="compare benchmark labels ('latest' = newest label)")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "fn", None) is cmd_diagnostics and args.area == "record":
        if args.metric is None or args.value is None:
            parser.error("diagnostics record requires --metric and --value")
        args.fn = cmd_diag_record
    try:
        return args.fn(args) or 0
    except SafetyAbortError as e:
        ui.warn(str(e))
        return 3
    except Qn85Error as e:
        if args.debug:
            raise
        ui.err(str(e))
        return 2
    except KeyboardInterrupt:
        ui.warn("Interrupted.")
        return 130
    except Exception as e:  # noqa: BLE001 — last-resort handler, keeps output readable
        if args.debug:
            raise
        from qn85ctl.core.hostcheck import LOCAL_NETWORK_HINT, is_host_unreachable

        if is_host_unreachable(e):
            ui.err(LOCAL_NETWORK_HINT)
            return 2
        ui.err(f"Unexpected error: {type(e).__name__}: {e}")
        console.print(f"[dim]Re-run with --debug for a traceback and report it at {ISSUES_URL}[/]")
        return 1
