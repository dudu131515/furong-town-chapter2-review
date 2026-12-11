"""适配器基类。"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from ..config import Config
from ..http import HttpClient
from ..pipeline import Pipeline
from ..storage import Store


@dataclass
class CrawlStats:
    platform: str
    task: str
    requests: int = 0
    failures: int = 0
    items: int = 0
    new_items: int = 0
    duplicates: int = 0
    status: str = "ok"
    note: str = ""

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class Adapter:
    platform = "base"
    ua = "mobile"

    def __init__(self, cfg: Config, http: HttpClient, store: Store,
                 pipeline: Pipeline, logger: logging.Logger):
        self.cfg = cfg
        self.http = http
        self.store = store
        self.pipeline = pipeline
        self.log = logger

    def run(self, *, resume: bool = True, max_pages: int = 0) -> CrawlStats:
        raise NotImplementedError
