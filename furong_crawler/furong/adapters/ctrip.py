"""携程：移动端公开点评 JSON 接口（getCommentCollapseList）。

PC 站 you.ctrip.com 会跳转 verify.ctrip.com；移动端评论页首屏只 SSR 10 条，
但其自身使用的公开 JSON 接口 `/restapi/soa2/13444/json/getCommentCollapseList`
可按页返回 50 条，无需登录、无签名。接口请求体为页面 JS 中的公开参数：
`{"contentType":"json","arg":{poiId, resourceId, resourceType, pageIndex, pageSize, ...}}`。
"""
from __future__ import annotations

import json
import math

from ..http import BlockedError
from ..models import ReviewItem
from ..relevance import classify_data_type
from ..utils import clean_text, now_str, parse_date
from .base import Adapter, CrawlStats


def parse_ctrip_items(text: str) -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    result = data.get("result") or {}
    return {"items": result.get("items") or [],
            "total": int(result.get("totalCount") or 0),
            "collapse": int(result.get("totalCollapseCount") or 0)}


class CtripAdapter(Adapter):
    platform = "携程"
    ua = "mobile"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        t = self.cfg.get("targets.ctrip", {}) or {}
        self.business_id = int(t.get("business_id", 17371))
        self.business_type = int(t.get("business_type", 11))
        self.poi_id = int(t.get("poi_id", 10558754))
        self.api = str(t.get("comment_api",
                             "https://m.ctrip.com/restapi/soa2/13444/json/getCommentCollapseList"))
        self.page_size = int(t.get("page_size", 50))

    def _payload(self, page: int) -> dict:
        arg = {
            "poiId": self.poi_id, "sourceType": 1, "resourceId": self.business_id,
            "resourceType": self.business_type, "pageIndex": page,
            "pageSize": self.page_size, "sortType": 6, "commentTagId": 0,
            "collapseType": 1, "channelType": 7, "videoImageSize": "700_392",
            "starType": 0, "pageType": 1,
        }
        return {"contentType": "json", "arg": arg}

    def run(self, *, resume: bool = True, max_pages: int = 0) -> CrawlStats:
        task = f"sight:{self.business_id}"
        stats = CrawlStats(platform=self.platform, task=task)
        state = self.store.get_state(self.platform, task) if resume else None
        if state and state.get("status") == "done" and not max_pages:
            stats.status = "skipped"
            return stats

        cursor = int(state["cursor_page"]) if state and state.get("status") != "done" else 0
        total_pages = int(state["total_pages"]) if state else 0
        total_items = int(state["total_items"]) if state else 0
        saved = int(state["items_saved"]) if state else 0
        run_id = self.store.start_run(self.platform, task)
        page = cursor + 1
        limited = False
        try:
            while True:
                if max_pages and page > max_pages:
                    stats.note = f"达到 max_pages={max_pages}"
                    limited = True
                    break
                if total_pages and page > total_pages:
                    break
                result = self.http.post_json(
                    self.api, payload=self._payload(page), platform=self.platform,
                    task=task, page=page, ua=self.ua, note=f"公开点评第{page}页",
                    headers={"Accept": "application/json, text/plain, */*",
                             "Origin": "https://m.ctrip.com",
                             "Referer": "https://m.ctrip.com/webapp/you/commentWeb/commentList"
                                        f"?businessId={self.business_id}&businessType={self.business_type}"
                                        f"&poiId={self.poi_id}&openapp=5"},
                )
                stats.requests += 1
                parsed = parse_ctrip_items(result.text)
                items = parsed.get("items") or []
                if page == 1 or not total_pages:
                    total_items = parsed.get("total") or total_items
                    total_pages = math.ceil(total_items / self.page_size) if total_items else 0
                    self.store.set_state(platform=self.platform, task=task, cursor_page=page - 1,
                                         total_pages=total_pages, total_items=total_items,
                                         items_saved=saved, status="running",
                                         note=f"平台总点评 {total_items}")
                for idx, c in enumerate(items, 1):
                    body = clean_text(c.get("content") or "")
                    if len(body) < 5:
                        continue
                    score = c.get("score")
                    try:
                        rating = float(score) if score not in (None, "", 0, "0") else None
                    except (TypeError, ValueError):
                        rating = None
                    item = ReviewItem(
                        platform=self.platform,
                        data_type=classify_data_type(self.platform, body),
                        scenic_name="芙蓉镇",
                        product_name="芙蓉镇景区（携程 POI 17371）",
                        title=clean_text(c.get("setTitle") or c.get("outerTitle") or ""),
                        body=body,
                        publish_date=parse_date(c.get("publishTime")),
                        rating=rating,
                        rating_scale="5",
                        author=clean_text((c.get("userInfo") or {}).get("userNick") or ""),
                        source_url=result.url,
                        source_locator=f"第{page}页第{idx}条（commentId={c.get('commentId')}）",
                        external_id=str(c.get("commentId") or ""),
                        images=len(c.get("images") or []),
                        source_is_poi=True,
                        raw_payload=c,
                        fetched_at=now_str(),
                    )
                    rid, is_new = self.pipeline.ingest(item)
                    stats.items += 1
                    if rid:
                        saved += 1
                    if is_new:
                        stats.new_items += 1
                self.store.set_state(platform=self.platform, task=task, cursor_page=page,
                                     total_pages=total_pages, total_items=total_items,
                                     items_saved=saved, status="running",
                                     note=f"最近一页 {len(items)} 条")
                self.log.info("[携程] p%s/%s 条数=%s 累计=%s", page, total_pages or "?",
                              len(items), saved)
                if not items:
                    break
                if total_pages and page >= total_pages:
                    break
                page += 1

            self.store.set_state(platform=self.platform, task=task, cursor_page=page - 1,
                                 total_pages=total_pages, total_items=total_items,
                                 items_saved=saved, status="partial" if limited else "done",
                                 note=stats.note or "完成")
            stats.status = "partial" if limited else "ok"
        except BlockedError as exc:
            stats.status = "blocked"
            stats.failures += 1
            stats.note = f"被平台拦截：{exc.reason}"
            self.store.set_state(platform=self.platform, task=task, cursor_page=page - 1,
                                 total_pages=total_pages, total_items=total_items,
                                 items_saved=saved, status="blocked", note=stats.note)
            self.log.warning("[携程] 拦截：%s", exc)
        except Exception as exc:  # noqa: BLE001
            stats.status = "error"
            stats.failures += 1
            stats.note = f"{type(exc).__name__}: {exc}"
            self.store.set_state(platform=self.platform, task=task, cursor_page=page - 1,
                                 total_pages=total_pages, total_items=total_items,
                                 items_saved=saved, status="error", note=stats.note)
            self.log.exception("[携程] 运行异常")
        finally:
            self.store.finish_run(run_id, requests=stats.requests, failures=stats.failures,
                                  items=stats.items, new_items=stats.new_items, duplicates=0,
                                  status=stats.status, note=stats.note)
        return stats
