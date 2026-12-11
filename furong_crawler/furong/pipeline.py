"""清洗管线：统一字段、相关性判定、质量标记、精确/近似去重。"""
from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from typing import Any

from .config import Config
from .models import ReviewItem
from .relevance import analyze, classify_data_type
from .storage import Store
from .utils import (clean_text, hamming, now_str, parse_date, simhash64,
                    text_hash)

PREFIX = {"去哪儿": "QN", "同程": "TC", "携程": "CT", "携程酒店": "CTH", "游记攻略": "ART"}
PLATFORM_PRIORITY = {"去哪儿": 0, "同程": 1, "携程": 2, "携程酒店": 3, "游记攻略": 4}


class Pipeline:
    def __init__(self, cfg: Config, store: Store, logger: logging.Logger):
        self.cfg = cfg
        self.store = store
        self.log = logger
        self.min_body = int(cfg.get("quality.min_body_len", 50))
        self.full_body = int(cfg.get("quality.full_body_len", 100))
        self.max_hamming = int(cfg.get("quality.near_dup_hamming", 3))

    # ---------- 单条入库 ----------
    def ingest(self, item: ReviewItem) -> tuple[str, bool]:
        body = clean_text(item.body)
        title = clean_text(item.title)
        if len(body) < 5 and len(title) < 5:
            return "", False

        publish = parse_date(item.publish_date)
        rel = analyze(body or title, source_is_poi=item.source_is_poi)
        flags = self._quality_flags(body, publish, item.rating, rel.scope, item.source_url)

        prefix = PREFIX.get(item.platform, "OT")
        digest = hashlib.sha1(
            f"{item.platform}|{item.external_id or item.source_url}|{text_hash(body or title)}".encode("utf-8")
        ).hexdigest()[:10].upper()
        record_id = f"{prefix}-{digest}"
        is_new = not self.store.record_exists(record_id)

        raw_id = self.store.save_raw_item(
            platform=item.platform, data_type=item.data_type,
            source_key=item.external_id or f"{item.source_url}#{digest}",
            url=item.source_url,
            payload={"item": item.raw_payload or body, "fetched_at": item.fetched_at or now_str(),
                     "locator": item.source_locator, "title": title},
            fetched_at=item.fetched_at or now_str(),
        )

        rec = {
            "record_id": record_id,
            "platform": item.platform,
            "data_type": item.data_type,
            "scenic_name": item.scenic_name,
            "product_name": clean_text(item.product_name),
            "title": title,
            "body": body,
            "body_len": len(body),
            "scoped_body": rel.scoped_body,
            "publish_date": publish,
            "year": int(publish[:4]) if publish else None,
            "rating": item.rating,
            "rating_scale": item.rating_scale,
            "author": clean_text(item.author),
            "source_url": item.source_url,
            "source_locator": item.source_locator,
            "external_id": item.external_id,
            "images": item.images,
            "collected_at": item.fetched_at or now_str(),
            "text_hash": text_hash(body or title),
            "simhash": str(simhash64(body or title)),
            "relevance": rel.score,
            "is_relevant": 1 if rel.is_relevant else 0,
            "scope": rel.scope,
            "matched_keywords": rel.as_dict()["matched_keywords"],
            "quality_flags": ";".join(flags),
            "raw_id": raw_id,
        }
        self.store.upsert_review(rec)
        return record_id, is_new

    def _quality_flags(self, body: str, publish: str, rating: float | None,
                       scope: str, url: str) -> list[str]:
        flags: list[str] = []
        if len(body) < self.min_body:
            flags.append("正文过短")
        if body and (body.endswith(("...", "…", "更多")) or
                     (len(body) < self.min_body and body.endswith(("，", ",", "、")))):
            flags.append("正文疑似截断")
        if not publish:
            flags.append("日期缺失")
        if rating is None:
            flags.append("评分缺失")
        if scope == "联游芙蓉镇":
            flags.append("联游混杂")
        elif scope == "其他景区":
            flags.append("其他景区")
        elif scope == "不确定":
            flags.append("景区不明确")
        if not url:
            flags.append("无来源URL")
        return flags

    # ---------- 去重 ----------
    def rebuild_dedupe(self) -> dict[str, int]:
        rows = [dict(r) for r in self.store.all_reviews()]
        self.store.conn.execute("UPDATE reviews SET is_duplicate=0, duplicate_of=NULL")
        self.store.commit()

        canonical: dict[str, dict] = {}
        exact_dups = 0
        # 1) 精确去重
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            groups[r["text_hash"]].append(r)
        for h, group in groups.items():
            best = self._pick(group)
            canonical[h] = best
            for r in group:
                if r["record_id"] != best["record_id"]:
                    self.store.update_dedupe(r["record_id"], 1, best["record_id"])
                    exact_dups += 1
        self.store.commit()

        # 2) 近似去重（仅对 >=40 字、且尚未判重的记录）
        #    先按正文长度降序处理，保证“长正文优先保留”，短文本只做精确去重。
        survivors = [r for h, r in canonical.items() if len(r["body"] or "") >= 40]
        survivors.sort(key=lambda r: (-(r["body_len"] or 0), PLATFORM_PRIORITY.get(r["platform"], 9)))
        buckets: dict[tuple[int, int], list[dict]] = defaultdict(list)
        near_dups = 0
        for r in survivors:
            sh = int(r["simhash"])
            matched = None
            for shift in (0, 16, 32, 48):
                for cand in buckets.get((shift, (sh >> shift) & 0xFFFF), []):
                    if hamming(int(cand["simhash"]), sh) <= self.max_hamming:
                        matched = cand
                        break
                if matched:
                    break
            if matched:
                self.store.update_dedupe(r["record_id"], 1, matched["record_id"])
                near_dups += 1
                continue
            for shift in (0, 16, 32, 48):
                buckets[(shift, (sh >> shift) & 0xFFFF)].append(r)
        self.store.commit()
        self.reclassify_ota()
        self.log.info("去重完成：精确重复 %s，近似重复 %s，原始 %s", exact_dups, near_dups, len(rows))
        return {"exact": exact_dups, "near": near_dups, "total": len(rows)}

    def reclassify_ota(self) -> int:
        """按正文统一 OTA 数据类型，修正“门票含演出”被误判为演艺评价的问题。"""
        rows = [dict(r) for r in self.store.query(
            "SELECT record_id, platform, body, data_type FROM reviews "
            "WHERE platform IN ('去哪儿','同程','携程')")]
        changed = 0
        for r in rows:
            new = classify_data_type(r["platform"], r["body"] or "")
            if new != r["data_type"]:
                self.store.update_data_type(r["record_id"], new)
                changed += 1
        self.store.commit()
        return changed

    def recompute_analysis(self) -> int:
        """变更相关性规则后，对既有记录整体重算 scope / 联游片段 / 质量标记。"""
        rows = [dict(r) for r in self.store.query("SELECT * FROM reviews")]
        changed = 0
        for r in rows:
            source_is_poi = r["platform"] in ("去哪儿", "同程", "携程", "携程酒店")
            rel = analyze(r["body"] or "", source_is_poi=source_is_poi)
            flags = self._quality_flags(r["body"] or "", r["publish_date"] or "",
                                        r["rating"], rel.scope, r["source_url"] or "")
            new_flags = ";".join(flags)
            if (rel.scope != r["scope"] or rel.is_relevant != r["is_relevant"]
                    or new_flags != (r["quality_flags"] or "")
                    or rel.scoped_body != (r["scoped_body"] or "")):
                self.store.update_analysis(
                    r["record_id"], relevance=rel.score,
                    is_relevant=1 if rel.is_relevant else 0, scope=rel.scope,
                    matched_keywords=rel.as_dict()["matched_keywords"],
                    scoped_body=rel.scoped_body, quality_flags=new_flags)
                changed += 1
        self.store.commit()
        self.log.info("相关性重算：%s 条更新", changed)
        return changed

    @staticmethod
    def _pick(group: list[dict]) -> dict:
        return max(group, key=lambda r: (
            r["body_len"] or 0,
            -PLATFORM_PRIORITY.get(r["platform"], 9),
            r["publish_date"] or "9999",
        ))
