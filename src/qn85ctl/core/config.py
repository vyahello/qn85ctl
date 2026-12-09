"""Persistent configuration and data locations.

Data lives in ~/.qn85ctl by default (override with QN85CTL_HOME). Nothing
device-specific is hardcoded: the selected serial is discovered with
`sdb devices`, and values the TV cannot report (e.g. firmware) or personal
preferences (apps you use) are set with `qn85ctl config ...`.
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

MAC_SDB_SERVER_PORT = 26099  # sdb server on the computer — never a TV port
TV_SDBD_PORT = 26101  # sdbd on the television
TV_REST_PORT = 8001  # Samsung TV device-info REST endpoint (read-only, unauthenticated)

# Keys accepted by `qn85ctl config set`. Values the user records because retail SDB can't read them.
RECORDABLE = {
    "firmware": "Firmware version from Settings > Support > About This TV (e.g. T-PTMDEUC-1722.1)",
    "model": "Model code, if `sdb devices` doesn't report it",
}


def home_dir() -> Path:
    root = Path(os.environ.get("QN85CTL_HOME", Path.home() / ".qn85ctl")).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    return root


def db_path() -> Path:
    return home_dir() / "qn85ctl.db"


def transcripts_dir() -> Path:
    p = home_dir() / "transcripts"
    p.mkdir(parents=True, exist_ok=True)
    return p


def reports_dir(override: str | Path | None = None) -> Path:
    raw = override or os.environ.get("QN85CTL_REPORTS") or home_dir() / "reports"
    p = Path(raw).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class Config:
    selected_serial: str | None = None
    last_known_host: str | None = None
    sdb_path: str | None = None
    # User-recorded values the TV cannot report over retail SDB (see RECORDABLE).
    recorded: dict[str, str] = field(default_factory=dict)
    # Tizen app ids of apps you use. Never suggested for removal; used to mark "in use".
    protected_apps: list[str] = field(default_factory=list)
    # Remote-control pairing token from the TV (secret: never printed; chmod 600 file).
    remote_token: str | None = None
    # Learned by e2e: apps the TV keeps reporting as visible behind the Home screen (Tizen ids).
    home_sticky_apps: list[str] = field(default_factory=list)

    @classmethod
    def path(cls) -> Path:
        return home_dir() / "config.json"

    @classmethod
    def load(cls) -> Config:
        p = cls.path()
        if not p.exists():
            return cls()
        try:
            data = json.loads(p.read_text())
            if not isinstance(data, dict):
                raise ValueError("config root is not an object")
        except (ValueError, OSError) as e:
            backup = p.with_suffix(f".corrupt-{int(time.time())}.json")
            p.rename(backup)
            print(f"warning: {p} was unreadable ({e}); moved to {backup.name}, using defaults", file=sys.stderr)
            return cls()
        cfg = cls()
        known = {f.name for f in fields(cls)}
        for k, v in data.items():
            if k in known:
                setattr(cfg, k, v)
        if not isinstance(cfg.recorded, dict):
            cfg.recorded = {}
        if not isinstance(cfg.protected_apps, list):
            cfg.protected_apps = []
        if not isinstance(cfg.home_sticky_apps, list):
            cfg.home_sticky_apps = []
        if not isinstance(cfg.remote_token, str) or not cfg.remote_token:
            cfg.remote_token = None
        else:
            from qn85ctl.core.safety import register_secret

            register_secret(cfg.remote_token)
        return cfg

    def save(self) -> None:
        p = self.path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False))
        tmp.chmod(0o600)
        tmp.replace(p)  # atomic: a crash never leaves a half-written config
