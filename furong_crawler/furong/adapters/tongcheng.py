"""同程旅行：公开景点点评接口（m.ly.com wlfrontend/wxapi/SceneryCommentList.html）。

该接口是移动端详情页自身使用的公开 JSON 接口，返回 dpList、pageInfo。
点评正文为全文；平台只给“好评/中评/差评”标签，没有逐条星级，因此评分留空并在质量报告中说明。
"""
from __future__ import annotations

import json
import time

from ..http import BlockedError
from ..models import ReviewItem
from ..utils import clean_text, now_str, parse_date
from .base import Adapter, CrawlStats
from .qunar import classify_type


class TongchengAdapter(Adapter):
    platform = "同程"
    ua = "mobile"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        t = self.cfg.get("targets.tongcheng", {}) or {}
        self.scenery_id = str(t.get("scenery_id", "229"))
        self.api = str(t.get("comment_api", "https://m.ly.com/wlfrontend/wxapi/SceneryCommentList.html"))
        self.page_size = int(t.get("page_size", 20))

    def run(self, *, resume: bool = True, max_pages: int = 0) -> CrawlStats:
        task = f"scenery:{self.scenery_id}"
        stats = CrawlStats(platform=self.platform, task=task)
        state = self.store.get_state(self.platform, task) if resume else None
        if state and state.get("status") == "done" and not max_pages:
            self.log.info("[同程] %s 已完成，跳过", task)
            stats.status = "skipped"
            return stats

        cursor = int(state["cursor_page"]) if state and state.get("status") != "done" else 0
        total_pages = int(state["total_pages"]) if state else 0
        saved = int(state["items_saved"]) if state else 0
        total_items = int(state["total_items"]) if state else 0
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
                data: dict = {}
                result = None
                for _ in range(2):
                    result = self.http.get(
                        self.api, platform=self.platform, task=task, page=page,
                        params={"sceneryId": self.scenery_id, "userId": 0, "type": 0,
                                "flag": 1, "page": page, "pageSize": self.page_size},
                        ua=self.ua, note=f"公开点评第{page}页",
                        headers={"Accept": "application/json, text/plain, */*",
                                 "Referer": f"https://m.ly.com/scenery_1/detail/?sceneryId={self.scenery_id}"},
                    )
                    stats.requests += 1
                    try:
                        data = json.loads(result.text)
                    except json.JSONDecodeError:
                        data = {}
                    if data.get("dpList"):
                        break
                    time.sleep(2.5)

                info = data.get("pageInfo") or {}
                total_items = int(info.get("totalCount") or total_items or 0)
                total_pages = int(info.get("totalPage") or total_pages or 0)
                if page == 1 and total_items:
                    total_pages = max(total_pages, (total_items + self.page_size - 1) // self.page_size)
                items = data.get("dpList") or []
                for idx, c in enumerate(items, 1):
                    body = clean_text(c.get("dpContent") or "")
                    if len(body) < 5:
                        continue
                    item = ReviewItem(
                        platform=self.platform,
                        data_type=classify_type("", body),
                        scenic_name="芙蓉镇",
                        product_name="芙蓉镇景区门票（同程 sceneryId=229）",
                        body=body,
                        publish_date=parse_date(c.get("dpDate")),
                        rating=None,
                        rating_scale="",
                        author=clean_text(c.get("dpUserName") or ""),
                        source_url=result.url if result else self.api,
                        source_locator=f"第{page}页第{idx}条（dpId={c.get('dpId')}）",
                        external_id=str(c.get("dpId") or ""),
                        images=len(c.get("dpImgUrl") or []),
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
                self.log.info("[同程] p%s/%s 条数=%s 累计=%s", page, total_pages or "?",
                              len(items), saved)
                if total_pages and page >= total_pages:
                    break
                if not items:
                    break
                page += 1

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
        except Exception as exc:  # noqa: BLE001
            stats.status = "error"
            stats.failures += 1
            stats.note = f"{type(exc).__name__}: {exc}"
            self.log.exception("[同程] 运行异常")
        finally:
            self.store.finish_run(run_id, requests=stats.requests, failures=stats.failures,
                                  items=stats.items, new_items=stats.new_items, duplicates=0,
                                  status=stats.status, note=stats.note)
        return stats
