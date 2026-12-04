from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

from .fetcher import Fetcher, PacingConfig
from .platforms.coconala import Coconala
from .platforms.crowdworks import Crowdworks
from .platforms.lancers import Lancers

import sys

if getattr(sys, "frozen", False):  # running as the packaged .exe
    ROOT = Path(sys.executable).resolve().parent  # .env / config.yaml / data/ live next to the exe
    BUNDLE = Path(getattr(sys, "_MEIPASS", ROOT))
else:
    ROOT = BUNDLE = Path(__file__).resolve().parent.parent
PLATFORMS = {"crowdworks": Crowdworks, "lancers": Lancers, "coconala": Coconala}
DEFAULT_UA = "Mozilla/5.0 (compatible; job-alert-bot/1.0)"


def load_config(path: str | Path | None = None) -> dict:
    load_dotenv(ROOT / ".env")
    p = Path(path) if path else ROOT / "config.yaml"
    if not p.exists():
        p = BUNDLE / "config.example.yaml"
    with open(p, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def data_path(name: str = "") -> Path:
    d = ROOT / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d / name if name else d


def normalize_proxy(v: str | None) -> str | None:
    """Accepts http://user:pass@host:port, or the provider format host:port:user:pass."""
    v = (v or "").strip()
    if not v:
        return None
    if "://" in v:
        return v
    parts = v.split(":")
    if len(parts) == 4:
        host, port, user, pw = parts
        return f"http://{user}:{pw}@{host}:{port}"
    return "http://" + v


def proxy_for(name: str, pcfg: dict) -> str | None:
    return normalize_proxy(os.getenv(f"{name.upper()}_PROXY") or pcfg.get("proxy") or os.getenv("PROXY_URL"))


def build(cfg: dict, only: list[str] | None = None):
    data_dir = data_path()
    out = []
    for name, cls in PLATFORMS.items():
        pcfg = (cfg.get("platforms") or {}).get(name) or {}
        if only and name not in only:
            continue
        if not only and not pcfg.get("enabled", True):
            continue
        pacing_cfg = dict(pcfg.get("pacing") or {})
        pacing_cfg.setdefault("quiet_hours", cfg.get("quiet_hours"))
        pacing = PacingConfig(**pacing_cfg)
        bcfg = pcfg.get("browser") or {}
        if bcfg.get("enabled"):
            from .browser import BrowserFetcher

            fetcher = BrowserFetcher(
                name,
                cls.label,
                pacing,
                data_dir / "pacing.json",
                profile_dir=data_dir / f"{name}_browser",
                channel=bcfg.get("channel", "chrome"),
                reminder_minutes=float(bcfg.get("reminder_minutes", 30)),
            )
            out.append((cls(pcfg, cfg), fetcher))
            continue
        fetcher = Fetcher(
            name,
            pacing,
            data_dir / "pacing.json",
            user_agent=pcfg.get("user_agent") or cfg.get("user_agent") or DEFAULT_UA,
            proxy=proxy_for(name, pcfg),
            proxy_fallback_direct=bool(cfg.get("proxy_fallback_direct", True)),
        )
        out.append((cls(pcfg, cfg), fetcher))
    return out, data_dir
