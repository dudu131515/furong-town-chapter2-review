"""百度检索：用于发现游记/攻略与酒店页面，只解析公开搜索结果。"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from .config import Config
from .http import HttpClient


@dataclass
class SearchHit:
    title: str
    url: str


class BaiduSearch:
    def __init__(self, cfg: Config, http: HttpClient):
        self.cfg = cfg
        self.http = http

    def _resolve(self, href: str) -> str:
        if not href:
            return ""
        if "baidu.com/link" not in href:
            return href
        try:
            resp = requests.get(href, headers={"User-Agent": self.cfg.ua("desktop")},
                                timeout=15, allow_redirects=False)
            loc = resp.headers.get("Location")
            if loc:
                return loc
        except requests.RequestException:
            pass
        try:
            resp = requests.get(href, headers={"User-Agent": self.cfg.ua("desktop")},
                                timeout=20, allow_redirects=True, stream=True)
            final = resp.url
            resp.close()
            return final
        except requests.RequestException:
            return ""

    def search(self, query: str, *, limit: int = 10, domains: list[str] | None = None) -> list[SearchHit]:
        hits = self._search_desktop(query, limit, domains)
        if hits:
            return hits
        return self._search_mobile(query, limit, domains)

    def _collect(self, soup: BeautifulSoup, limit: int, domains: list[str] | None) -> list[SearchHit]:
        hits: list[SearchHit] = []
        seen: set[str] = set()
        anchors = []
        for h3 in soup.select("h3"):
            a = h3.find("a")
            if a and a.get("href"):
                anchors.append((h3.get_text(" ", strip=True), a))
        if not anchors:
            for a in soup.find_all("a"):
                text = a.get_text(" ", strip=True)
                if len(text) > 12 and a.get("href", "").startswith("http"):
                    anchors.append((text, a))
        for title, a in anchors:
            url = self._resolve(a["href"])
            if not url or url in seen:
                continue
            host = urlparse(url).netloc
            if domains and not any(host == d or host.endswith("." + d) for d in domains):
                continue
            seen.add(url)
            hits.append(SearchHit(title=title, url=url))
            if len(hits) >= limit:
                break
            time.sleep(0.6)
        return hits

    def _search_desktop(self, query: str, limit: int, domains: list[str] | None) -> list[SearchHit]:
        try:
            result = self.http.get(
                "https://www.baidu.com/s", platform="百度检索", task=query, page=1,
                params={"wd": query, "rn": max(10, limit)}, ua="desktop",
                note=f"关键词检索：{query}",
            )
            return self._collect(BeautifulSoup(result.text, "lxml"), limit, domains)
        except Exception:
            return []

    def _search_mobile(self, query: str, limit: int, domains: list[str] | None) -> list[SearchHit]:
        """桌面端被限流时回退移动端检索；翻两页，仍只解析公开结果。"""
        hits: list[SearchHit] = []
        seen: set[str] = set()
        for pn in (0, 10):
            try:
                r = requests.get("https://m.baidu.com/s",
                                 params={"word": query, "pn": pn},
                                 headers={"User-Agent": self.cfg.ua("mobile"),
                                          "Accept-Language": "zh-CN,zh;q=0.9"},
                                 timeout=20)
            except requests.RequestException:
                break
            if r.status_code != 200:
                break
            for hit in self._collect(BeautifulSoup(r.text, "lxml"), limit, domains):
                if hit.url not in seen:
                    seen.add(hit.url)
                    hits.append(hit)
                if len(hits) >= limit:
                    return hits
            time.sleep(1.5)
        return hits
