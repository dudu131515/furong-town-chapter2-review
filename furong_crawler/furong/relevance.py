"""景区相关性、联游判定与“只保留芙蓉镇相关语句”的摘取规则。

判定原则
1. 强地方词（芙蓉镇/王村/酉水/吊脚楼/米豆腐/毕兹卡/花开芙蓉/摸泥节等）出现，才视为直接评价芙蓉镇。
2. 同时出现凤凰、张家界等其他目的地，判为“联游芙蓉镇”，并从正文中抽取只含芙蓉镇线索的句子，
   避免把其他景区的体验计入芙蓉镇。
3. 只出现其他景区、且无芙蓉镇线索的评论判为“其他景区”，不进入有效样本。
4. 来自芙蓉镇景区 POI 页、但正文没有明确地名的短评，按“来源可判定”记为芙蓉镇（弱证据），
   单独的 relevance 分值较低，便于质量报告区分。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .utils import clean_text, split_sentences

STRONG_LOCAL = [
    "芙蓉镇", "王村", "挂在瀑布上", "挂在瀑布", "酉水", "土家", "米豆腐", "吊脚楼",
    "毕兹卡", "花开芙蓉", "摸泥节", "溪州", "土司", "刘晓庆", "113号", "瀑布上的古镇",
]
WEAK_LOCAL = [
    "瀑布", "夜景", "古镇", "湘西", "永顺", "门票", "演出", "演艺", "民宿", "客栈",
    "摆手舞", "西兰卡普", "蒿子粑", "刘晓庆米豆腐", "观景台", "石板街",
]
OTHER_PLACES = [
    "凤凰古城", "凤凰县", "去凤凰", "到凤凰", "张家界", "天门山", "袁家界", "武陵源",
    "天子山", "芙蓉洞", "芙蓉园", "大唐芙蓉园", "矮寨", "边城", "梵净山", "黄龙洞",
    "宝峰湖", "十里画廊", "金鞭溪", "猛洞河", "红石林", "坐龙峡", "德夯", "恩施",
    "武隆", "荔波", "西江千户苗寨",
]

_STRONG_RE = re.compile("|".join(map(re.escape, STRONG_LOCAL)))
_WEAK_RE = re.compile("|".join(map(re.escape, WEAK_LOCAL)))
_OTHER_RE = re.compile("|".join(map(re.escape, OTHER_PLACES)))

PERF_MARKERS = ("毕兹卡", "花开芙蓉", "剧场", "情景剧", "歌舞", "演艺", "表演")
LODGING_MARKERS = ("民宿", "客栈", "酒店", "住宿", "住一晚", "住了一晚", "房间", "客房", "入住")


def classify_data_type(platform: str, body: str) -> str:
    """按平台与正文主题给出数据类型，避免把“门票含演出”直接判成演艺评价。"""
    if platform == "携程酒店":
        return "住宿评价"
    if any(k in body for k in LODGING_MARKERS):
        return "住宿评价"
    if any(k in body for k in PERF_MARKERS) or body.count("演出") >= 2:
        return "演艺评价"
    return "OTA点评"


@dataclass
class Relevance:
    scope: str = "不确定"
    is_relevant: bool = False
    score: float = 0.0
    strong_hits: list[str] = field(default_factory=list)
    weak_hits: list[str] = field(default_factory=list)
    other_hits: list[str] = field(default_factory=list)
    scoped_body: str = ""

    def as_dict(self) -> dict:
        return {
            "scope": self.scope,
            "is_relevant": self.is_relevant,
            "relevance": round(self.score, 3),
            "matched_keywords": ",".join(dict.fromkeys(self.strong_hits + self.weak_hits)),
            "scoped_body": self.scoped_body,
        }


def _uniq(seq: list[str]) -> list[str]:
    return list(dict.fromkeys(seq))


def scope_sentences(text: str, require_strong: bool = True) -> str:
    """抽取与芙蓉镇直接相关的句子/分句，剔除同一句中的异地内容。"""
    sentences = split_sentences(text)
    pattern = _STRONG_RE if require_strong else re.compile("|".join(map(re.escape, STRONG_LOCAL + WEAK_LOCAL)))
    keep: list[str] = []
    for sentence in sentences:
        if not pattern.search(sentence):
            continue
        if _OTHER_RE.search(sentence):
            # 同一句里既有芙蓉镇又有凤凰/张家界：按逗号切，只留本地分句
            for clause in re.split(r"(?<=[，,])", sentence):
                clause = clause.strip()
                if clause and pattern.search(clause) and not _OTHER_RE.search(clause):
                    keep.append(clause)
        else:
            keep.append(sentence)
    if not keep and not require_strong:
        clauses = re.split(r"(?<=[，,])", text)
        keep = [c.strip() for c in clauses if c.strip() and _STRONG_RE.search(c)]
    return clean_text("".join(keep))[:1200]


def analyze(text: str, source_is_poi: bool = True) -> Relevance:
    body = clean_text(text)
    if not body:
        return Relevance(scope="不确定")

    strong = _uniq([m.group(0) for m in _STRONG_RE.finditer(body)])
    weak = _uniq([m.group(0) for m in _WEAK_RE.finditer(body)])
    other = _uniq([m.group(0) for m in _OTHER_RE.finditer(body)])
    local_n = sum(body.count(k) for k in STRONG_LOCAL)
    other_n = sum(body.count(k) for k in OTHER_PLACES)
    # 芙蓉镇被反复提及、异地仅顺带一提：仍按“芙蓉镇”而非“联游”处理
    focused_local = strong and other and local_n >= 4 * max(other_n, 1)

    if strong and other and not focused_local:
        scope = "联游芙蓉镇"
    elif strong:
        scope = "芙蓉镇"
    elif other:
        scope = "其他景区"
    elif source_is_poi:
        scope = "芙蓉镇"
    else:
        scope = "不确定"

    relevant = scope in {"芙蓉镇", "联游芙蓉镇"}
    # 仅靠来源判定、正文无地名的记录给低分，避免与明确提及芙蓉镇的评论混为一谈
    if scope == "芙蓉镇" and not strong:
        score = 0.45 if len(body) >= 20 else 0.3
    else:
        score = 0.55 + min(len(strong), 4) * 0.08 + min(len(weak), 4) * 0.03
        if len(body) >= 120:
            score += 0.05
        score = min(score, 0.99)
    if not relevant:
        score = min(score, 0.2)

    scoped = ""
    if scope == "联游芙蓉镇":
        scoped = scope_sentences(body, require_strong=True)
        if len(scoped) < 15:
            scoped = scope_sentences(body, require_strong=False) or body[:300]
    elif scope == "芙蓉镇":
        scoped = body

    return Relevance(scope=scope, is_relevant=relevant, score=score,
                     strong_hits=strong, weak_hits=weak, other_hits=other,
                     scoped_body=scoped)
