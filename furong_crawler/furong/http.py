"""HTTP 客户端：按域名限速、指数退避重试、原始快照落盘、访问日志。"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from .config import Config
from .storage import Store
from .utils import now_str, sha256_bytes


class BlockedError(RuntimeError):
    """平台明确返回验证/反爬状态，不再重试，避免对抗。"""

    def __init__(self, status: int, url: str, reason: str):
        super().__init__(f"blocked status={status} reason={reason} url={url}")
        self.status = status
        self.url = url
        self.reason = reason


@dataclass
class FetchResult:
    url: str
    status_code: int
    content: bytes
    text: str
    elapsed: float
    from_retry: int = 0


def setup_logger(log_dir: Path, name: str = "furong") -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")

    fh = logging.FileHandler(log_dir / "crawl.log", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    logger.addHandler(ch)
    return logger


class HttpClient:
    def __init__(self, cfg: Config, store: Store, logger: logging.Logger):
        self.cfg = cfg
        self.store = store
        self.log = logger
        self.session = requests.Session()
        self._last_request: dict[str, float] = {}
        self.access_log = cfg.log_dir / "access.jsonl"
        self.request_count = 0
        self.failure_count = 0

    # ---------- 限速 ----------
    def _wait(self, domain: str) -> None:
        interval = self.cfg.domain_delay(domain)
        last = self._last_request.get(domain, 0.0)
        gap = time.monotonic() - last
        if gap < interval:
            time.sleep(interval - gap + random.uniform(0, 0.3))
        self._last_request[domain] = time.monotonic()

    def _headers(self, ua: str, extra: dict[str, str] | None) -> dict[str, str]:
        headers = {
            "User-Agent": self.cfg.ua(ua),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Connection": "keep-alive",
        }
        if extra:
            headers.update(extra)
        return headers

    def _log_access(self, entry: dict[str, Any]) -> None:
        with self.access_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # ---------- 请求 ----------
    def get(self, url: str, *, platform: str, task: str, page: int = 0,
            params: dict[str, Any] | None = None, headers: dict[str, str] | None = None,
            ua: str = "mobile", snapshot: bool = True, allow_redirects: bool = True,
            note: str = "") -> FetchResult:
        domain = urlparse(url).netloc
        attempts = max(1, self.cfg.retries)
        last_exc: Exception | None = None

        for attempt in range(attempts):
            self._wait(domain)
            started = time.monotonic()
            status = 0
            try:
                resp = self.session.get(url, params=params, headers=self._headers(ua, headers),
                                        timeout=self.cfg.timeout, allow_redirects=allow_redirects)
                status = resp.status_code
                elapsed = time.monotonic() - started
                content = resp.content
                self.request_count += 1

                entry = {
                    "time": now_str(), "platform": platform, "task": task, "page": page,
                    "url": resp.url, "status": status, "bytes": len(content),
                    "elapsed": round(elapsed, 2), "attempt": attempt + 1, "note": note,
                }
                self._log_access(entry)

                # 明确拦截：不复试、不绕过
                if status in (401, 403, 412) or (status in (202, 429) and len(content) < 4096):
                    self.failure_count += 1
                    reason = {
                        401: "需要登录", 403: "访问被拒绝", 412: "反爬挑战",
                        202: "反爬挑战/空响应", 429: "触发频率限制",
                    }.get(status, "拦截")
                    raise BlockedError(status, resp.url, reason)
                if status >= 400:
                    raise requests.HTTPError(f"HTTP {status}")

                if snapshot:
                    self._save_snapshot(platform, task, page, resp.url, content, status, note)
                text = self._decode(resp, content)
                return FetchResult(url=resp.url, status_code=status, content=content,
                                   text=text, elapsed=elapsed, from_retry=attempt)

            except BlockedError:
                raise
            except (requests.RequestException, OSError) as exc:
                self.failure_count += 1
                last_exc = exc
                self.log.warning("%s %s p%s 第%s次失败: %s", platform, task, page, attempt + 1, exc)
                self._log_access({
                    "time": now_str(), "platform": platform, "task": task, "page": page,
                    "url": url, "status": status, "error": type(exc).__name__,
                    "message": str(exc)[:200], "attempt": attempt + 1,
                })
                if attempt + 1 < attempts:
                    time.sleep(self.cfg.get("crawl.backoff", 2.0) ** (attempt + 1) + random.uniform(0, 0.5))

        raise RuntimeError(f"请求失败（{attempts}次）: {url} :: {last_exc}")

    def post_json(self, url: str, *, payload: dict, platform: str, task: str, page: int = 0,
                  headers: dict[str, str] | None = None, ua: str = "mobile",
                  snapshot: bool = True, note: str = "") -> FetchResult:
        """公开 JSON 接口 POST（页面自身使用的接口），同样限速、重试、留快照。"""
        domain = urlparse(url).netloc
        attempts = max(1, self.cfg.retries)
        last_exc: Exception | None = None
        for attempt in range(attempts):
            self._wait(domain)
            started = time.monotonic()
            status = 0
            try:
                resp = self.session.post(url, json=payload, headers=self._headers(ua, headers),
                                         timeout=self.cfg.timeout)
                status = resp.status_code
                elapsed = time.monotonic() - started
                content = resp.content
                self.request_count += 1
                self._log_access({
                    "time": now_str(), "platform": platform, "task": task, "page": page,
                    "url": resp.url, "status": status, "bytes": len(content),
                    "elapsed": round(elapsed, 2), "attempt": attempt + 1, "note": note,
                })
                if status in (401, 403, 412) or (status in (202, 429) and len(content) < 4096):
                    self.failure_count += 1
                    reason = {401: "需要登录", 403: "访问被拒绝", 412: "反爬挑战",
                              202: "反爬挑战/空响应", 429: "触发频率限制"}.get(status, "拦截")
                    raise BlockedError(status, resp.url, reason)
                if status >= 400:
                    raise requests.HTTPError(f"HTTP {status}")
                if snapshot:
                    self._save_snapshot(platform, task, page, resp.url, content, status, note)
                return FetchResult(url=resp.url, status_code=status, content=content,
                                   text=self._decode(resp, content), elapsed=elapsed,
                                   from_retry=attempt)
            except BlockedError:
                raise
            except (requests.RequestException, OSError) as exc:
                self.failure_count += 1
                last_exc = exc
                self.log.warning("%s %s p%s 第%s次失败: %s", platform, task, page, attempt + 1, exc)
                if attempt + 1 < attempts:
                    time.sleep(self.cfg.get("crawl.backoff", 2.0) ** (attempt + 1) + random.uniform(0, 0.5))
        raise RuntimeError(f"POST 失败（{attempts}次）: {url} :: {last_exc}")

    @staticmethod
    def _decode(resp: requests.Response, content: bytes) -> str:
        enc = (resp.encoding or "").lower()
        if enc in ("", "iso-8859-1"):
            enc = "utf-8"
        try:
            return content.decode(enc, "replace")
        except LookupError:
            for candidate in ("utf-8", "gb18030"):
                try:
                    return content.decode(candidate, "replace")
                except UnicodeDecodeError:
                    continue
        return content.decode("utf-8", "replace")

    def _save_snapshot(self, platform: str, task: str, page: int, url: str,
                       content: bytes, status: int, note: str) -> None:
        safe = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", task)[:60]
        outdir = self.cfg.raw_dir / platform / safe
        outdir.mkdir(parents=True, exist_ok=True)
        ext = "json" if content[:1] in (b"{", b"[") else "html"
        path = outdir / f"p{page:04d}_{sha256_bytes(url.encode('utf-8'))[:8]}.{ext}"
        path.write_bytes(content)
        self.store.save_raw_page(
            platform=platform, task=task, page=page, url=url, http_status=status,
            data=content, sha256=sha256_bytes(content), file_path=str(path.relative_to(self.cfg.root)),
            fetched_at=now_str(), note=note,
        )
