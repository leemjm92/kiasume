from __future__ import annotations

import tomllib
from dataclasses import fields
from pathlib import Path
from typing import Any

from .http import HostPolicy, PoliteClient

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "config.toml"
LOCAL_CONFIG = ROOT / "config.local.toml"  # gitignored: who the admin is, this machine's URL


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Tables merge key by key; anything else (lists included) is replaced."""
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: Path | None = None) -> dict[str, Any]:
    """config.toml, or `path`; the default one gets config.local.toml merged over it."""
    cfg = _read_toml(path or DEFAULT_CONFIG)
    if path is None and LOCAL_CONFIG.exists():
        cfg = _merge(cfg, _read_toml(LOCAL_CONFIG))
    return cfg


def _read_toml(path: Path) -> dict[str, Any]:
    # utf-8-sig: Windows editors may start the file with a byte-order mark, which TOML rejects.
    return tomllib.loads(path.read_text(encoding="utf-8-sig"))


def _policy(base: HostPolicy, raw: dict[str, Any]) -> HostPolicy:
    known = {f.name for f in fields(HostPolicy)}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"unknown rate_limit keys: {sorted(unknown)}")
    return HostPolicy(**{**base.__dict__, **raw})


def build_client(cfg: dict[str, Any]) -> PoliteClient:
    rl = dict(cfg.get("rate_limit", {}))
    hosts = rl.pop("hosts", {})
    timeout = rl.pop("timeout_s", 20.0)
    default = _policy(HostPolicy(), rl)
    return PoliteClient(
        user_agent=cfg["run"]["user_agent"],
        default_policy=default,
        host_policies={host: _policy(default, raw) for host, raw in hosts.items()},
        timeout_s=timeout,
    )


def resolve(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else ROOT / p
