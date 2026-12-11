"""去哪儿：公开景点点评接口（touch.piao.qunar.com）。

页面把评论数据放在 window.context.data 中，服务端渲染，无需登录、无签名。
每页固定 10 条，total 给出总数；翻页参数 pageNum 为公开分页。
"""
from __future__ import annotations

import json
import math
import re
import time

from ..http import BlockedError
from ..models import ReviewItem
from ..utils import clean_text, now_str, parse_date
from .base import Adapter, CrawlStats


def match_json_object(text: str, start: int) -> str | None:
    """从 start 处的 '{' 开始做括号配对，返回完整 JSON 文本。"""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def parse_qunar(html: str) -> dict:
    m = re.search(r"window\.context\s*=", html)
    if not m:
        return {}
    di = html.find('"data"', m.end())
    if di < 0:
        return {}
    vs = html.find("{", di)
    raw = match_json_object(html, vs)
    if not raw:
        return {}
    try:
        outer = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    data = outer.get("data") or {}
    return {
        "total": data.get("total") or 0,
        "avg_score": data.get("commentAvgScore"),
        "comments": data.get("commentList") or [],
    }


def classify_type(ticket: str, body: str) -> str:
    from ..relevance import classify_data_type
    return classify_data_type("去哪儿", body)


class QunarAdapter(Adapter):
    platform = "去哪儿"
    ua = "mobile"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        t = self.cfg.get("targets.qunar", {}) or {}
        self.sight_id = str(t.get("sight_id", "3821446453"))
        self.api = str(t.get("comment_api", "https://touch.piao.qunar.com/touch/getCommentsAndTravelTips.htm"))
        self.page_size = int(t.get("page_size", 10))

    def run(self, *, resume: bool = True, max_pages: int = 0) -> CrawlStats:
        task = f"sight:{self.sight_id}"
        stats = CrawlStats(platform=self.platform, task=task)
        state = self.store.get_state(self.platform, task) if resume else None
        if state and state.get("status") == "done" and not max_pages:
            self.log.info("[去哪儿] %s 已完成，跳过", task)
            stats.status = "skipped"
            return stats

        cursor = int(state["cursor_page"]) if state and state.get("status") != "done" else 0
        total_pages = int(state["total_pages"]) if state else 0
        saved = int(state["items_saved"]) if state else 0
        total_items = int(state["total_items"]) if state else 0

        run_id = self.store.start_run(self.platform, task)
        page = cursor + 1
        new_items = 0
        limited = False
        try:
            while True:
                if max_pages and page > max_pages:
                    stats.note = f"达到 max_pages={max_pages}"
                    limited = True
                    break
                if total_pages and page > total_pages:
                    break
                result = None
                parsed: dict = {}
                for attempt in range(2):
                    result = self.http.get(
                        self.api, platform=self.platform, task=task, page=page,
                        params={"sightId": self.sight_id, "pageSize": self.page_size,
                                "pageNum": page, "fromType": "SIGHT"},
                        ua=self.ua, note=f"公开点评第{page}页",
                    )
                    stats.requests += 1
                    parsed = parse_qunar(result.text)
                    if parsed.get("comments"):
                        break
                    time.sleep(2.5)
                if result is None:
                    break

                if page == 1 or not total_pages:
                    total_items = int(parsed.get("total") or total_items or 0)
                    if total_items:
                        total_pages = math.ceil(total_items / self.page_size)
                    self.store.set_state(platform=self.platform, task=task, cursor_page=page - 1,
                                         total_pages=total_pages, total_items=total_items,
                                         items_saved=saved, status="running",
                                         note=f"平均分 {parsed.get('avg_score')}")

                comments = parsed.get("comments") or []
                for idx, c in enumerate(comments, 1):
                    body = clean_text(c.get("content") or "")
                    if len(body) < 5:
                        continue
                    ticket = clean_text(c.get("ticketName") or "")
                    item = ReviewItem(
                        platform=self.platform,
                        data_type=classify_type(ticket, body),
                        scenic_name="芙蓉镇",
                        product_name=ticket or "芙蓉镇景区（去哪儿 POI 12128）",
                        title=clean_text(c.get("title") or ""),
                        body=body,
                        publish_date=parse_date(c.get("date")),
                        rating=float(c["score"]) if c.get("score") not in (None, "") else None,
                        rating_scale="5",
                        author=clean_text(c.get("author") or c.get("userNickName") or ""),
                        source_url=result.url,
                        source_locator=f"第{page}页第{idx}条（commentId={c.get('commentId')}）",
                        external_id=str(c.get("commentId") or ""),
                        images=len(c.get("imgs") or []),
                        source_is_poi=True,
                        raw_payload=c,
                        fetched_at=now_str(),
                    )
                    rid, is_new = self.pipeline.ingest(item)
                    stats.items += 1
                    if rid:
                        saved += 1
                    if is_new:
                        new_items += 1
                        stats.new_items += 1
                self.store.set_state(platform=self.platform, task=task, cursor_page=page,
                                     total_pages=total_pages, total_items=total_items,
                                     items_saved=saved, status="running",
                                     note=f"最近一页 {len(comments)} 条")
                self.log.info("[去哪儿] p%s/%s 条数=%s 累计=%s", page, total_pages or "?",
                              len(comments), saved)
                if not comments and total_pages and page >= total_pages:
                    break
                if total_pages and page >= total_pages:
                    break
                page += 1
                if not total_pages and not comments:
                    break

            self.store.set_state(platform=self.platform, task=task, cursor_page=page - 1,
                                 total_pages=total_pages, total_items=total_items,
                                 items_saved=saved,
                                 status="partial" if limited else "done",
                                 note=stats.note or "完成")
            stats.status = "partial" if limited else "ok"
        except BlockedError as exc:
            stats.status = "blocked"
            stats.failures += 1
            stats.note = f"被平台拦截：{exc.reason}"
            self.store.set_state(platform=self.platform, task=task, cursor_page=page - 1,
                                 total_pages=total_pages, total_items=total_items,
                                 items_saved=saved, status="blocked", note=stats.note)
            self.log.warning("[去哪儿] 拦截：%s", exc)
        except Exception as exc:  # noqa: BLE001 - 记录后继续交付
            stats.status = "error"
            stats.failures += 1
            stats.note = f"{type(exc).__name__}: {exc}"
            self.store.set_state(platform=self.platform, task=task, cursor_page=page - 1,
                                 total_pages=total_pages, total_items=total_items,
                                 items_saved=saved, status="error", note=stats.note)
            self.log.exception("[去哪儿] 运行异常")
        finally:
            self.store.finish_run(run_id, requests=stats.requests, failures=stats.failures,
                                  items=stats.items, new_items=stats.new_items, duplicates=0,
                                  status=stats.status, note=stats.note)
        return stats
