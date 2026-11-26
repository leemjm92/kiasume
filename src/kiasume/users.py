"""Profiles: who is using kiasume, their password, their files and what they search for.

Postings are one shared pool. Each user has their own ranking of it (against their own
profile.md), their own marks, resume, applications and Claude sessions, under
data/users/<id>/. The admin (super user) is the first user. An admin who started from the
single-user setup keeps their search terms and title filters in config.toml; an admin created on a
fresh install ("own_search") goes through onboarding like everyone else, and theirs live in their
settings, as everyone else's do:

    {"queries": [...],          # MyCareersFuture, public service Workday and LinkedIn search terms
     "title_include": [...],    # keywords a title must contain (on every source, so the other
                                #   users' search results don't all land in their queue)
     "title_exclude": [...],    # keywords that drop a title anywhere
     "companies": [{"ats", "slug", "name"}],  # extra company boards
     "onboarded": bool,
     "own_search": bool}         # the admin only: search from these settings, not config.toml

A posting is fetched if any user's filters keep it; each user ranks and sees only what their
own filters keep. LinkedIn rounds take turns between users' search terms.

Passwords are hashed with scrypt (salted); logins are HMAC-signed cookies that stop working
when the password changes. The admin's password is set from the command line only.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import re
import secrets
import shutil
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import resolve
from .store import Store

SESSION_DAYS = 30
_SCRYPT = {"n": 2**15, "r": 8, "p": 1}
ATS_FAMILY = {"greenhouse": "ats", "lever": "ats", "ashby": "ats"}


# -- passwords and sessions -------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, dklen=32, maxmem=2**26, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, n, r, p, salt, key = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             dklen=32, maxmem=2**26)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got.hex(), key)


def check_new_password(password: str) -> None:
    if len(password) < 8:
        raise ValueError("use at least 8 characters")


def _secret(cfg: dict[str, Any]) -> bytes:
    path = data_dir(cfg) / "secret.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(32))
        path.chmod(0o600)
    return path.read_bytes()


def session_token(cfg: dict[str, Any], user: sqlite3.Row) -> str:
    issued = str(int(time.time()))
    msg = f"{user['id']}.{issued}.{user['pw_changed_at']}"
    sig = hmac.new(_secret(cfg), msg.encode(), "sha256").hexdigest()
    return f"{user['id']}.{issued}.{sig}"


def session_user(cfg: dict[str, Any], store: Store, token: str | None) -> sqlite3.Row | None:
    """The user a login cookie belongs to; None if forged, expired or the password changed since."""
    try:
        user_id, issued, sig = (token or "").rsplit(".", 2)
        if time.time() - int(issued) > SESSION_DAYS * 86400:
            return None
    except ValueError:
        return None
    user = store.user(user_id)
    if user is None or not user["pw_hash"]:
        return None
    want = hmac.new(_secret(cfg), f"{user_id}.{issued}.{user['pw_changed_at']}".encode(), "sha256").hexdigest()
    return user if hmac.compare_digest(want, sig) else None


def new_invite(store: Store, created_by: str, days: int = 7) -> str:
    token = secrets.token_urlsafe(24)
    expires = (datetime.now(UTC) + timedelta(days=days)).isoformat(timespec="seconds")
    store.add_invite(hashlib.sha256(token.encode()).hexdigest(), created_by, expires)
    return token


def invite_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "user"


# -- files ------------------------------------------------------------------------------------

def data_dir(cfg: dict[str, Any]) -> Path:
    return resolve(cfg["run"].get("db_path", "data/jobs.db")).parent


def user_dir(cfg: dict[str, Any], user_id: str) -> Path:
    return data_dir(cfg) / "users" / user_id


def admin_id(cfg: dict[str, Any]) -> str:
    return cfg.get("users", {}).get("admin", "admin")


def for_user(cfg: dict[str, Any], user_id: str) -> dict[str, Any]:
    """The config as one user sees it: their resume, photo, profile and application folder."""
    out = copy.deepcopy(cfg)
    d = user_dir(cfg, user_id)
    out["user"] = {"id": user_id, "dir": str(d)}
    out.setdefault("applications", {}).update(resume=str(d / "resume.json"), photo=str(d / "resume-photo.png"))
    out.setdefault("classifier", {})["profile"] = str(d / "profile.md")
    return out


# -- what each user searches for and keeps -----------------------------------------------------------

def keyword_pattern(word: str) -> str:
    """A plain keyword as a title regex: whole word at the start, any ending ("analy" -> analyst)."""
    return r"\b" + re.escape(word.strip())


def title_rules(cfg: dict[str, Any], user: sqlite3.Row, source: str) -> tuple[list[str], list[str]]:
    """(include, exclude) title regexes for one user on one source (ats covers the company boards)."""
    source = ATS_FAMILY.get(source, source)
    src_filters = cfg.get("sources", {}).get(source, {}).get("filters", {})
    if config_search(user):
        return (list(src_filters.get("title_include", [])),
                [*cfg.get("filters", {}).get("title_exclude", []), *src_filters.get("title_exclude", [])])
    s = json.loads(user["settings"] or "{}")
    include = [keyword_pattern(k) for k in s.get("title_include", []) if k.strip()]
    exclude = [keyword_pattern(k) for k in s.get("title_exclude", []) if k.strip()]
    return include, exclude


def _compile(patterns: list[str]) -> re.Pattern[str] | None:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I) if patterns else None


def title_ok(include: re.Pattern[str] | None, exclude: re.Pattern[str] | None, title: str) -> str | None:
    """None if the title is kept, else why not."""
    if exclude and (m := exclude.search(title)):
        return f"title excludes {m.group(0)!r}"
    if include and not include.search(title):
        return "title matches no include pattern"
    return None


def compiled_title_rules(cfg: dict[str, Any], store: Store, source: str) -> dict[str, tuple[Any, Any]] | None:
    """None before there are any users: config.toml's own title filters apply."""
    return {u["id"]: tuple(_compile(x) for x in title_rules(cfg, u, source)) for u in onboarded(store)} or None


def visible_to(cfg: dict[str, Any], user: sqlite3.Row):
    """A predicate on job rows: does this user's title filter keep it?"""
    cache: dict[str, tuple[Any, Any]] = {}

    def check(row: Any) -> bool:
        src = ATS_FAMILY.get(row["source"], row["source"])
        if src not in cache:
            cache[src] = tuple(_compile(x) for x in title_rules(cfg, user, src))
        return title_ok(*cache[src], row["title"] or "") is None
    return check


def config_search(user: sqlite3.Row) -> bool:
    """The admin from the single-user setup: their search terms and title filters are config.toml's."""
    return bool(user["is_admin"]) and not json.loads(user["settings"] or "{}").get("own_search")


def onboarded(store: Store) -> list[sqlite3.Row]:
    """Users whose search setup counts for fetching (a config.toml admin always does)."""
    return [u for u in store.users() if config_search(u) or json.loads(u["settings"] or "{}").get("onboarded")]


def user_queries(cfg: dict[str, Any], store: Store, source: str) -> dict[str, list[str]]:
    """Each user's search terms for a keyword source (mcf, workday, linkedin), the admin's from config
    (before there are users: config's, under "")."""
    out = {"": list(cfg.get("sources", {}).get(source, {}).get("queries", []))} if not store.users() else {}
    for u in onboarded(store):
        if config_search(u):
            out[u["id"]] = list(cfg.get("sources", {}).get(source, {}).get("queries", []))
        else:
            out[u["id"]] = [q for q in json.loads(u["settings"] or "{}").get("queries", []) if q.strip()]
    return out


def source_config(cfg: dict[str, Any], store: Store, source: str) -> dict[str, Any]:
    """A source's config with every user's search terms (and company boards) merged in."""
    src = copy.deepcopy(cfg.get("sources", {}).get(source, {}))
    if source in ("mcf", "workday", "linkedin"):
        src["queries"] = list(dict.fromkeys(q for qs in user_queries(cfg, store, source).values() for q in qs))
    if source == "ats":
        seen = {(c["ats"], c["slug"]) for c in src.get("companies", [])}
        for u in onboarded(store):
            for c in json.loads(u["settings"] or "{}").get("companies", []):
                if (c.get("ats"), c.get("slug")) not in seen and c.get("ats") in ATS_FAMILY:
                    src.setdefault("companies", []).append({k: c[k] for k in ("ats", "slug", "name") if k in c})
                    seen.add((c["ats"], c["slug"]))
    return src


# -- first run with users --------------------------------------------------------------------------

def ensure_admin(cfg: dict[str, Any], store: Store) -> str | None:
    """Create the admin the first time: from the single-user setup if there is one (search terms in
    config.toml), else a fresh admin who goes through onboarding. Returns a summary if it did."""
    if store.users():
        return None
    uid = admin_id(cfg)
    d = user_dir(cfg, uid)
    d.mkdir(parents=True, exist_ok=True)
    acfg = cfg.get("applications", {})
    moved = []
    for src, name in ((resolve(acfg.get("resume", "data/resume.json")), "resume.json"),
                      (resolve(acfg.get("photo", "data/resume-photo.png")), "resume-photo.png"),
                      (data_dir(cfg) / "resume-history", "resume-history"),
                      (data_dir(cfg) / "applications", "applications")):
        if src.exists() and not (d / name).exists() and src.resolve() != (d / name).resolve():
            shutil.move(str(src), d / name)
            moved.append(name)
    profile = resolve(cfg.get("classifier", {}).get("profile", "profile.md"))
    if profile.exists() and not (d / "profile.md").exists():
        shutil.copy2(profile, d / "profile.md")  # the original stays put (it's gitignored)
        moved.append("profile.md (copied)")
    name = uid.title()
    if (d / "resume.json").exists():
        name = json.loads((d / "resume.json").read_text(encoding="utf-8")).get("basics", {}).get("name") or name
    if not (d / "resume.json").exists():  # a fresh install: onboarding in the UI
        store.add_user(uid, name, is_admin=True, settings={"onboarded": False, "own_search": True})
        return f"created admin {uid!r}; log in to the UI to set up your profile"
    store.add_user(uid, name, is_admin=True, settings={"onboarded": True})
    marks, ranks = store.copy_single_user_data(uid)
    return f"created admin {uid!r}: {marks} marks, {ranks} rankings; moved {', '.join(moved) or 'nothing'}"
