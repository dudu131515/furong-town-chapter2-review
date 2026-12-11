"""携程酒店（住宿评价）：移动端酒店详情页的公开点评摘要。

酒店详情页每次 SSR 会带 1 条“exposedComment”（平台展示的代表性点评），
并给出总点评数与各项评分。完整点评列表需要 App/登录态，未做绕过。
通过百度检索发现芙蓉镇景区内外的民宿/酒店，逐店采集公开可见的住宿点评。
"""
from __future__ import annotations

import re

from ..http import BlockedError
from ..models import ReviewItem
from ..search import BaiduSearch
from ..utils import clean_text, now_str
from .base import Adapter, CrawlStats

HOTEL_ID_RE = re.compile(r"(?:hoteldetail|/hotels)/(\d+)")
HOTEL_QUERIES = [
    "芙蓉镇 民宿 携程 点评",
    "芙蓉镇 酒店 住宿 推荐 携程",
    "芙蓉镇 瀑布 民宿 预订",
]


def parse_hotel(html: str) -> dict:
    out: dict = {}
    m = re.search(r'exposedComment\\":\{\\"comment\\":\{\\"id\\":(\d+),\\"content\\":\\"(.*?)\\",'
                  r'\\"userInfo\\":\{.*?\\"nickName\\":\\"(.*?)\\"\}', html, re.S)
    if m:
        out["id"] = m.group(1)
        out["content"] = m.group(2)
        out["author"] = m.group(3)
    r = re.search(r'commentRating\\":\{\\"ratingAll\\":\\"([\d.]+)\\"', html)
    if r:
        out["rating"] = r.group(1)
    t = re.search(r'totalComment\\":(\d+)', html)
    if t:
        out["total"] = int(t.group(1))
    d = re.search(r'<meta name="description" content="携程旅行为您提供(.+?)预订', html)
    if d:
        out["hotel_name"] = d.group(1)
    else:
        title = re.search(r"<title>(.*?)</title>", html, re.S)
        if title:
            out["hotel_name"] = re.sub(r"预订.*$", "", title.group(1)).strip()
    addr = re.search(r'hotelPositionInfo\\":\{\\"address\\":\\"(.*?)\\"', html)
    if addr:
        out["address"] = addr.group(1)
    return out


class CtripHotelAdapter(Adapter):
    platform = "携程酒店"
    ua = "mobile"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.hotel_ids = [str(x) for x in (self.cfg.get("targets.ctrip_hotels", []) or [])]
        self.search = BaiduSearch(self.cfg, self.http)

    def _discover(self, max_hotels: int = 12) -> list[str]:
        seen = list(dict.fromkeys(self.hotel_ids))
        for q in HOTEL_QUERIES:
            if len(seen) >= max_hotels:
                break
            try:
                hits = self.search.search(q, limit=10, domains=["ctrip.com"])
            except Exception as exc:  # noqa: BLE001
                self.log.warning("[携程酒店] 检索失败 %s: %s", q, exc)
                continue
            for hit in hits:
                m = HOTEL_ID_RE.search(hit.url)
                if m and m.group(1) not in seen:
                    seen.append(m.group(1))
                if len(seen) >= max_hotels:
                    break
        return seen[:max_hotels]

    def run(self, *, resume: bool = True, max_pages: int = 0) -> CrawlStats:
        task = "hotels"
        stats = CrawlStats(platform=self.platform, task=task)
        ids = self._discover(max_hotels=max_pages or 12)
        self.log.info("[携程酒店] 待采集酒店 %s 家: %s", len(ids), ids)
        saved = 0
        for hid in ids:
            one = f"hotel:{hid}"
            state = self.store.get_state(self.platform, one) if resume else None
            if state and state.get("status") == "done":
                continue
            url = f"https://mm.ctrip.com/html5/hotel/hoteldetail/{hid}.html"
            run_id = self.store.start_run(self.platform, one)
            try:
                result = self.http.get(url, platform=self.platform, task=one, page=1,
                                       ua=self.ua, note=f"酒店 {hid} 详情页")
                stats.requests += 1
                data = parse_hotel(result.text)
                if not data.get("content"):
                    raise ValueError("页面未包含公开点评摘要")
                hotel_name = clean_text(data.get("hotel_name") or f"芙蓉镇酒店 {hid}")
                item = ReviewItem(
                    platform=self.platform,
                    data_type="住宿评价",
                    scenic_name="芙蓉镇",
                    product_name=f"{hotel_name}（hotelId={hid}）",
                    body=clean_text(data["content"]),
                    publish_date="",
                    rating=float(data["rating"]) if data.get("rating") else None,
                    rating_scale="5",
                    author=clean_text(data.get("author") or ""),
                    source_url=result.url,
                    source_locator=f"酒店详情页 representative comment（id={data.get('id')}）",
                    external_id=str(data.get("id") or ""),
                    source_is_poi=True,
                    raw_payload=data,
                    fetched_at=now_str(),
                )
                rid, is_new = self.pipeline.ingest(item)
                stats.items += 1
                if rid:
                    saved += 1
                if is_new:
                    stats.new_items += 1
                self.store.set_state(platform=self.platform, task=one, cursor_page=1,
                                     total_pages=1, total_items=int(data.get("total") or 1),
                                     items_saved=saved, status="done",
                                     note=f"{hotel_name} 公开1条/共{data.get('total')}条")
                self.store.finish_run(run_id, requests=1, failures=0, items=1,
                                      new_items=1, duplicates=0, status="ok", note=hotel_name)
            except BlockedError as exc:
                stats.failures += 1
                self.store.set_state(platform=self.platform, task=one, cursor_page=0,
                                     total_pages=1, total_items=0, items_saved=saved,
                                     status="blocked", note=exc.reason)
                self.store.finish_run(run_id, requests=1, failures=1, items=0,
                                      new_items=0, duplicates=0, status="blocked",
                                      note=exc.reason)
            except Exception as exc:  # noqa: BLE001
                stats.failures += 1
                self.store.set_state(platform=self.platform, task=one, cursor_page=0,
                                     total_pages=1, total_items=0, items_saved=saved,
                                     status="error", note=f"{type(exc).__name__}: {exc}")
                self.store.finish_run(run_id, requests=1, failures=1, items=0,
                                      new_items=0, duplicates=0, status="error",
                                      note=str(exc)[:200])
                self.log.warning("[携程酒店] %s 失败: %s", hid, exc)
        stats.status = "ok"
        stats.note = f"采集 {len(ids)} 家酒店"
        return stats
