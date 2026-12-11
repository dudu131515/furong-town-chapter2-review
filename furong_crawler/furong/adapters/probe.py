"""平台可达性实测：记录公开入口的真实状态，不绕过验证/登录。"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass

import requests

from ..config import Config
from ..storage import Store
from ..utils import now_cn


@dataclass
class ProbeResult:
    name: str
    url: str
    status: int | None
    size: int
    ok: bool
    reason: str
    seconds: float

    def as_dict(self) -> dict:
        return self.__dict__.copy()


ACCESSIBLE = [
    ("去哪儿-景点点评接口", "https://touch.piao.qunar.com/touch/getCommentsAndTravelTips.htm?sightId=3821446453&pageSize=10&pageNum=1&fromType=SIGHT", "手机UA"),
    ("去哪儿-景点页", "https://sight.qunar.com/12128/comment", "桌面UA"),
    ("同程-景点点评接口", "https://m.ly.com/wlfrontend/wxapi/SceneryCommentList.html?sceneryId=229&userId=0&type=0&flag=1&page=1&pageSize=20", "手机UA"),
    ("携程-移动点评页", "https://m.ctrip.com/webapp/you/commentWeb/commentList?businessId=17371&businessType=11&poiId=10558754&openapp=5", "手机UA"),
    ("携程-酒店详情", "https://mm.ctrip.com/html5/hotel/hoteldetail/2018214.html", "手机UA"),
    ("百度检索", "https://www.baidu.com/s?wd=%E8%8A%99%E8%93%89%E9%95%87", "桌面UA"),
    ("百家号攻略", "https://baijiahao.baidu.com/s?id=1804363098385731694", "桌面UA"),
]


def run_probes(cfg: Config, store: Store, logger) -> list[dict]:
    results: list[dict] = []
    headers_desktop = {"User-Agent": cfg.ua("desktop"), "Accept-Language": "zh-CN,zh;q=0.9"}
    headers_mobile = {"User-Agent": cfg.ua("mobile"), "Accept-Language": "zh-CN,zh;q=0.9"}

    jobs = [(n, u, "手机UA") for n, u, _ in ACCESSIBLE] + \
           [(p["name"], p["url"], "桌面UA") for p in (cfg.get("blocked_probes", []) or [])]

    for name, url, ua in jobs:
        headers = headers_mobile if ua == "手机UA" else headers_desktop
        result: ProbeResult | None = None
        for attempt in range(2):
            started = time.monotonic()
            try:
                r = requests.get(url, headers=headers, timeout=20, allow_redirects=True)
                elapsed = time.monotonic() - started
                ok = r.status_code == 200 and len(r.content) > 5000
                if r.status_code == 200 and len(r.content) <= 5000 and "验证" in r.text:
                    ok = False
                reason = "公开可访问" if ok else f"HTTP {r.status_code}，{len(r.content)} 字节"
                if "验证" in r.text[:6000] or "verify" in r.url:
                    reason = "跳转验证页，未绕过"
                    ok = False
                result = ProbeResult(name, url, r.status_code, len(r.content), ok, reason, elapsed)
                break
            except requests.RequestException as exc:
                elapsed = time.monotonic() - started
                result = ProbeResult(name, url, None, 0, False,
                                     f"网络层失败（TLS/超时）：{type(exc).__name__}", elapsed)
                time.sleep(2)
        assert result is not None
        results.append(result.as_dict())
        store.add_probe(name=result.name, url=result.url, status_code=result.status,
                        size=result.size, ok=result.ok, reason=result.reason)
        logger.info("[实测] %s status=%s bytes=%s ok=%s %s", result.name, result.status,
                    result.size, result.ok, result.reason)
        time.sleep(1.5)

    out = cfg.report_dir / "platform_probe.json"
    out.write_text(json.dumps({"checked_at": now_cn().isoformat(), "results": results},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    return results
