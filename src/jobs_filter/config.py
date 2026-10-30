from __future__ import annotations

import tomllib
from dataclasses import fields
from pathlib import Path
from typing import Any

from .http import HostPolicy, PoliteClient

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "config.toml"


def load_config(path: Path | None = None) -> dict[str, Any]:
    with open(path or DEFAULT_CONFIG, "rb") as f:
        return tomllib.load(f)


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
