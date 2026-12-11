"""通用文本、日期、哈希与相似度工具。"""
from __future__ import annotations

import hashlib
import html as html_lib
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Iterable

CN_TZ = timezone(timedelta(hours=8))

_SPACE_RE = re.compile(r"\s+")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")

# 中文/英文/数字切分，用于 simhash
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z]+|\d+")

DATE_PATTERNS = [
    re.compile(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})"),
    re.compile(r"(20\d{2})年(\d{1,2})月(\d{1,2})日"),
    re.compile(r"(20\d{2})年(\d{1,2})月"),
    re.compile(r"/Date\((\d{10,13})(?:[+-]\d{4})?\)/"),
]


def now_cn() -> datetime:
    return datetime.now(CN_TZ)


def now_str() -> str:
    return now_cn().isoformat(timespec="seconds")


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", raw)
    text = html_lib.unescape(text)
    return clean_text(text)


def clean_text(raw: str) -> str:
    if not raw:
        return ""
    text = unicodedata.normalize("NFKC", raw)
    text = _ZERO_WIDTH_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_text(raw: str) -> str:
    """用于哈希/去重的归一化：去空白、标点、大小写差异。"""
    text = clean_text(raw).lower()
    text = re.sub(r"[\s\u3000]+", "", text)
    text = re.sub(r"[，。！？、；：“”‘’（）【】《》,.!?;:\"'()\[\]<>~—…·\-_/\\|]+", "", text)
    return text


def text_hash(raw: str) -> str:
    return hashlib.sha1(normalize_text(raw).encode("utf-8")).hexdigest()


def md5_short(raw: str, n: int = 12) -> str:
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:n]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def truncate(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def tokens(text: str) -> list[str]:
    """中文用 2-gram，英文/数字用整词，作为 simhash 特征。"""
    out: list[str] = []
    for chunk in _TOKEN_RE.findall(text):
        if re.fullmatch(r"[\u4e00-\u9fff]+", chunk):
            if len(chunk) == 1:
                out.append(chunk)
            else:
                out.extend(chunk[i:i + 2] for i in range(len(chunk) - 1))
        else:
            out.append(chunk.lower())
    return out


def simhash64(text: str) -> int:
    vec = [0] * 64
    counts: dict[str, int] = {}
    for tok in tokens(text):
        counts[tok] = counts.get(tok, 0) + 1
    for tok, weight in counts.items():
        h = int(hashlib.md5(tok.encode("utf-8")).hexdigest()[:16], 16)
        for i in range(64):
            vec[i] += weight if (h >> i) & 1 else -weight
    value = 0
    for i in range(64):
        if vec[i] > 0:
            value |= 1 << i
    return value


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def parse_date(value: str | int | float | None) -> str:
    """把多种日期写法统一成 YYYY-MM-DD；无法解析返回空串。"""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, CN_TZ).date().isoformat()
        except (OSError, ValueError):
            return ""
    text = str(value).strip()
    if not text:
        return ""
    for pat in DATE_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        groups = m.groups()
        try:
            if pat is DATE_PATTERNS[3]:
                ts = float(groups[0])
                if ts > 1e12:
                    ts /= 1000.0
                return datetime.fromtimestamp(ts, CN_TZ).date().isoformat()
            year = int(groups[0])
            month = int(groups[1])
            day = int(groups[2]) if len(groups) > 2 else 1
            return datetime(year, month, day, tzinfo=CN_TZ).date().isoformat()
        except (ValueError, OSError):
            continue
    return ""


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])\s*", text)
    return [p.strip() for p in parts if p.strip()]


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def chunked(items: Iterable, size: int):
    buf = []
    for item in items:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf
