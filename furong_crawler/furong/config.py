"""配置加载：所有相对路径都以项目根目录为基准解析。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    raw: dict[str, Any]
    root: Path = ROOT

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        p = Path(path) if path else ROOT / "config.yaml"
        with p.open(encoding="utf-8") as f:
            return cls(yaml.safe_load(f))

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def path(self, dotted: str) -> Path:
        value = self.get(dotted)
        if value is None:
            raise KeyError(dotted)
        p = Path(value)
        return p if p.is_absolute() else self.root / p

    # 常用目录
    @property
    def db_path(self) -> Path:
        return self.path("paths.db")

    @property
    def raw_dir(self) -> Path:
        return self.path("paths.raw")

    @property
    def export_dir(self) -> Path:
        return self.path("paths.exports")

    @property
    def log_dir(self) -> Path:
        return self.path("paths.logs")

    @property
    def report_dir(self) -> Path:
        return self.path("paths.reports")

    @property
    def delay(self) -> float:
        return float(self.get("crawl.delay", 2.0))

    @property
    def timeout(self) -> int:
        return int(self.get("crawl.timeout", 25))

    @property
    def retries(self) -> int:
        return int(self.get("crawl.retries", 3))

    @property
    def date_from(self) -> str:
        return str(self.get("crawl.date_from", "2024-01-01"))

    def domain_delay(self, domain: str) -> float:
        table = self.get("crawl.domain_delay", {}) or {}
        for key, value in table.items():
            if domain == key or domain.endswith("." + key):
                return float(value)
        return self.delay

    def ua(self, kind: str = "mobile") -> str:
        return str(self.get(f"crawl.user_agents.{kind}"))

    def ensure_dirs(self) -> None:
        for p in (self.raw_dir, self.export_dir, self.log_dir, self.report_dir):
            p.mkdir(parents=True, exist_ok=True)


CFG = Config.load()
