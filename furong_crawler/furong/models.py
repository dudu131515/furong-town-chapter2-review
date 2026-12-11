"""采集条目的统一模型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ReviewItem:
    platform: str
    data_type: str
    scenic_name: str = "芙蓉镇"
    product_name: str = ""
    title: str = ""
    body: str = ""
    publish_date: str = ""
    rating: float | None = None
    rating_scale: str = "5"
    author: str = ""
    source_url: str = ""
    source_locator: str = ""
    external_id: str = ""
    images: int = 0
    source_is_poi: bool = True
    raw_payload: dict[str, Any] = field(default_factory=dict)
    fetched_at: str = ""

    def key(self) -> str:
        return self.external_id or f"{self.platform}:{self.source_url}:{self.body[:80]}"
