"""游记/旅游攻略：先百度检索发现，再抓取公开文章正文。

只采集允许公开访问的百家号、百度经验、搜狐、网易、新浪等页面；
不登录、不破解、不抓取需要付费或登录的内容。
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ..http import BlockedError
from ..models import ReviewItem
from ..search import BaiduSearch
from ..utils import clean_text, md5_short, now_str, parse_date
from .base import Adapter, CrawlStats

BOILERPLATE = re.compile(
    r"^(百度一下|百度首页|登录|注册|搜索|复制|关注|分享|收藏|点赞|评论|展开全文|"
    r"阅读全文|责任编辑|免责声明|本文为.*?观点|原标题|来源：|编辑：|举报|"
    r"上一篇|下一篇|相关推荐|热门推荐|猜你喜欢|扫二维码|下载客户端|手机看|"
    r"打开.*?APP|京ICP|Copyright|©).*$"
)
SELECTORS = [
    "div#article", "div.article-content", "div.work-content", "div#mp-editor",
    "div.post_body", "div.article", "article", "div.content", "div.main-content",
    "div#ssr-content", "div.text", "div.detail-content",
]


def _pick_node(soup: BeautifulSoup):
    """在候选容器里选“段落文本最多”的一个，避免误选导航/推荐位。"""
    best, best_score = None, 0
    for sel in SELECTORS:
        for node in soup.select(sel):
            ps = node.find_all("p")
            p_len = sum(len(p.get_text(strip=True)) for p in ps)
            score = p_len + min(len(node.get_text(strip=True)), 3000) * 0.2
            if score > best_score:
                best, best_score = node, score
    # 兜底：全页段落最多的 div
    if best is None or best_score < 200:
        for div in soup.find_all("div"):
            ps = div.find_all("p", recursive=False)
            p_len = sum(len(p.get_text(strip=True)) for p in ps)
            if p_len > best_score:
                best, best_score = div, p_len
    return best


def extract_article(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside"]):
        tag.decompose()

    title = ""
    h1 = soup.find("h1")
    if h1:
        title = h1.get_text(" ", strip=True)
    if not title:
        og = soup.find("meta", attrs={"property": "og:title"})
        if og and og.get("content"):
            title = og["content"].strip()
    if not title and soup.title:
        title = re.sub(r"[_\-|].*$", "", soup.title.get_text(strip=True))

    full_text = soup.get_text("\n", strip=True)
    meta_date = ""
    for attrs in ({"property": "article:published_time"}, {"name": "publishdate"},
                  {"name": "pubdate"}, {"itemprop": "datePublished"}):
        node = soup.find("meta", attrs=attrs)
        if node and node.get("content"):
            meta_date = node["content"]
            break
    date = parse_date(meta_date)
    if not date:
        m = re.search(r"(20\d{2}[-/年]\d{1,2}[-/月]\d{1,2})", full_text[:3000])
        if m:
            date = parse_date(m.group(1))

    author = ""
    for sel in ["span.author-name", "a.author-name", "div.author-name", "span.name",
                "a.name", "div.user-name", "span.user-name", "span.author"]:
        node = soup.select_one(sel)
        if node and node.get_text(strip=True) and len(node.get_text(strip=True)) < 30:
            author = node.get_text(" ", strip=True)
            break
    if not author:
        meta_author = soup.find("meta", attrs={"name": "author"})
        if meta_author and meta_author.get("content"):
            author = meta_author["content"]

    node = _pick_node(soup)
    paragraphs: list[str] = []
    if node is not None:
        for p in node.find_all(["p", "h2", "h3", "li"]):
            text = clean_text(p.get_text(" ", strip=True))
            if len(text) < 8 or BOILERPLATE.match(text):
                continue
            if title and text == title:
                continue
            if text not in paragraphs:
                paragraphs.append(text)
        body = "\n".join(paragraphs)
        if len(body) < max(200, len(node.get_text(strip=True)) * 0.5):
            body = clean_text(node.get_text("\n", strip=True))
    else:
        body = clean_text(full_text)

    body = "\n".join(line for line in body.splitlines()
                     if line.strip() and not BOILERPLATE.match(line.strip()))
    images = len(node.find_all("img")) if node is not None else 0
    return {"title": clean_text(title), "body": body, "date": date,
            "author": clean_text(author), "images": images}


class ArticleAdapter(Adapter):
    platform = "游记攻略"
    ua = "desktop"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.search = BaiduSearch(self.cfg, self.http)
        self.queries = list(self.cfg.get("article_queries", []) or [])
        self.domains = list(self.cfg.get("article_domains", []) or [])

    def _discover(self, per_query: int = 6) -> list[tuple[str, str]]:
        hits: list[tuple[str, str]] = []
        seen: set[str] = set()
        for url in (self.cfg.get("article_seed_urls", []) or []):
            if url not in seen:
                seen.add(url)
                hits.append(("种子URL", url))
        for q in self.queries:
            try:
                found = self.search.search(q, limit=per_query, domains=self.domains)
            except Exception as exc:  # noqa: BLE001
                self.log.warning("[游记攻略] 检索失败 %s: %s", q, exc)
                continue
            for hit in found:
                if hit.url in seen:
                    continue
                seen.add(hit.url)
                hits.append((q, hit.url))
        return hits

    def run(self, *, resume: bool = True, max_pages: int = 0) -> CrawlStats:
        task = "articles"
        stats = CrawlStats(platform=self.platform, task=task)
        run_id = self.store.start_run(self.platform, task)
        hits = self._discover()
        limit = max_pages * 6 if max_pages else len(hits)
        saved = 0
        for idx, (q, url) in enumerate(hits[:limit], 1):
            if resume and self.store.source_url_exists(url):
                continue
            try:
                result = self.http.get(url, platform=self.platform, task=task, page=idx,
                                       ua=self.ua if "baidu" not in url else "desktop",
                                       note=f"检索词：{q}")
                stats.requests += 1
                art = extract_article(result.text)
                body = art["body"]
                mentions = (body + art["title"]).count("芙蓉镇")
                if len(body) < 150 or mentions < 1:
                    self.log.info("[游记攻略] 跳过（正文%s字/不相关）：%s", len(body), art["title"][:40])
                    continue
                if re.search(r"怎么查看|操作步骤|软件下载|安装教程", art["title"]):
                    self.log.info("[游记攻略] 跳过（操作教程非游记）：%s", art["title"][:40])
                    continue
                if re.search(r"余位|跟团|纯玩|报价|特价|旅行社|报名", art["title"]):
                    self.log.info("[游记攻略] 跳过（旅行社广告）：%s", art["title"][:40])
                    continue
                if "芙蓉镇" not in art["title"] and re.search(r"恩施|张家界|凤凰", art["title"]):
                    self.log.info("[游记攻略] 跳过（主题为其他目的地）：%s", art["title"][:40])
                    continue
                if mentions < 2 and "芙蓉镇" not in art["title"]:
                    self.log.info("[游记攻略] 跳过（仅顺带提及芙蓉镇）：%s", art["title"][:40])
                    continue
                if "芙蓉镇" not in art["title"] and mentions < 3:
                    self.log.info("[游记攻略] 跳过（主题非芙蓉镇）：%s", art["title"][:40])
                    continue
                if len(body) > 8000 and mentions < 5:
                    self.log.info("[游记攻略] 跳过（泛化榜单/仅提及）：%s", art["title"][:40])
                    continue
                dtype = "旅游攻略" if re.search(r"攻略|路线|指南|怎么玩|一日游", art["title"]) else "游记"
                item = ReviewItem(
                    platform=self.platform,
                    data_type=dtype,
                    scenic_name="芙蓉镇",
                    product_name=art["title"],
                    title=art["title"],
                    body=body,
                    publish_date=art["date"],
                    rating=None,
                    rating_scale="",
                    author=art["author"],
                    source_url=result.url,
                    source_locator="文章正文",
                    external_id=f"ART-{md5_short(result.url, 12)}",
                    images=art["images"],
                    source_is_poi=False,
                    raw_payload={"title": art["title"], "url": result.url, "query": q},
                    fetched_at=now_str(),
                )
                rid, is_new = self.pipeline.ingest(item)
                stats.items += 1
                if rid:
                    saved += 1
                if is_new:
                    stats.new_items += 1
                self.log.info("[游记攻略] %s (%s 字) %s", art["title"][:40], len(body), q)
            except BlockedError as exc:
                stats.failures += 1
                self.log.warning("[游记攻略] 拦截 %s: %s", url, exc.reason)
            except Exception as exc:  # noqa: BLE001
                stats.failures += 1
                self.log.warning("[游记攻略] 失败 %s: %s", url, exc)

        stats.status = "ok"
        stats.note = f"发现 {len(hits)} 个候选，采集 {stats.items} 篇"
        self.store.set_state(platform=self.platform, task=task, cursor_page=1, total_pages=1,
                             total_items=len(hits), items_saved=saved, status="done",
                             note=stats.note)
        self.store.finish_run(run_id, requests=stats.requests, failures=stats.failures,
                              items=stats.items, new_items=stats.new_items, duplicates=0,
                              status=stats.status, note=stats.note)
        return stats
