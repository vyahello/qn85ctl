"""Terminal rendering helpers built on rich."""

from __future__ import annotations

from rich.console import Console
from rich.table import Table

console = Console(highlight=False)

_STATUS_STYLE = {
    "AVAILABLE": "green", "SUPPORTED": "green", "CONNECTED": "green", "VERIFIED": "green",
    "ADVERTISED": "yellow", "EMPTY_RESULT": "yellow", "UNKNOWN": "yellow", "TIMEOUT": "yellow",
    "UNAVAILABLE": "red", "UNSUPPORTED": "red", "PERMISSION_DENIED": "red", "DISCONNECTED": "red",
}
_PROV_STYLE = {
    "measured:sdb": "green", "measured:tizen-api": "green", "measured:tv-rest": "green", "measured:host": "cyan",
    "manual": "magenta", "recorded": "yellow", "inferred": "yellow", "unavailable": "red",
}


def status(s: str) -> str:
    return f"[{_STATUS_STYLE.get(s, 'white')}]{s}[/]"


def prov(p: str) -> str:
    return f"[{_PROV_STYLE.get(p, 'white')}]{p}[/]"


def header(title: str) -> None:
    console.print(f"\n[bold]{title}[/bold]\n[dim]{'=' * len(title)}[/dim]")


def kv(label: str, value: str, width: int = 22) -> None:
    console.print(f"  {label + ':':<{width}} {value}")


def table(*cols: str, title: str | None = None) -> Table:
    t = Table(title=title, show_lines=False, header_style="bold", title_justify="left")
    for c in cols:
        t.add_column(c, overflow="fold")
    return t


def value_str(v: dict) -> str:
    if v["value"] is None:
        val = "[dim]—[/]"
    else:
        val = f"{v['value']}{(' ' + v['unit']) if v.get('unit') else ''}"
    return f"{val}  {prov(v['provenance'])}"


def ok(msg: str) -> None:
    console.print(f"[green]✓[/] {msg}")


def warn(msg: str) -> None:
    console.print(f"[yellow]![/] {msg}")


def err(msg: str) -> None:
    console.print(f"[red]✗[/] {msg}")
