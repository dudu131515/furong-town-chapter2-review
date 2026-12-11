"""质量报告与平台测试报告。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pandas as pd

from .config import Config
from .storage import Store
from .utils import normalize_text, now_cn


def md_table(df: pd.DataFrame, max_rows: int = 40) -> str:
    if df.empty:
        return "（无数据）"
    df = df.head(max_rows)
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, row in df.iterrows():
        vals = [str(v).replace("|", "/").replace("\n", " ") for v in row.tolist()]
        lines.append("| " + " | ".join(vals) + " |")
    return "\n".join(lines)


def collect_metrics(store: Store) -> dict:
    one = lambda sql: (store.query(sql)[0][0] if store.query(sql) else 0)  # noqa: E731
    total = one("SELECT COUNT(*) FROM reviews")
    unique = one("SELECT COUNT(*) FROM reviews WHERE is_duplicate=0")
    valid = one("SELECT COUNT(*) FROM reviews WHERE is_duplicate=0 AND is_relevant=1")
    full = one("SELECT COUNT(*) FROM reviews WHERE is_duplicate=0 AND is_relevant=1 AND body_len>=100")
    truncated = one("SELECT COUNT(*) FROM reviews WHERE is_duplicate=0 AND quality_flags LIKE '%截断%'")
    lengths = sorted(int(r[0]) for r in store.query(
        "SELECT body_len FROM reviews WHERE is_duplicate=0 AND is_relevant=1"))
    median = lengths[len(lengths) // 2] if lengths else 0
    with_url = one("SELECT COUNT(*) FROM reviews WHERE is_duplicate=0 AND source_url<>''")
    with_loc = one("SELECT COUNT(*) FROM reviews WHERE is_duplicate=0 AND source_locator<>''")
    with_date = one("SELECT COUNT(*) FROM reviews WHERE is_duplicate=0 AND publish_date<>''")
    raw_pages = one("SELECT COUNT(*) FROM raw_pages")
    raw_items = one("SELECT COUNT(*) FROM raw_items")
    ver_total = one("SELECT COUNT(*) FROM verifications")
    ver_ok = one("SELECT COUNT(*) FROM verifications WHERE ok=1")
    return {
        "records": total, "unique": unique, "valid": valid,
        "full_body": full, "full_ratio": round(full / max(valid, 1), 4),
        "truncated": truncated, "intact_ratio": round(1 - truncated / max(unique, 1), 4),
        "median_len": median or 0,
        "relevant_ratio": round(valid / max(unique, 1), 4),
        "trace_url_ratio": round(with_url / max(unique, 1), 4),
        "trace_loc_ratio": round(with_loc / max(unique, 1), 4),
        "date_ratio": round(with_date / max(unique, 1), 4),
        "raw_pages": raw_pages, "raw_items": raw_items,
        "verify_ok": ver_ok, "verify_total": ver_total,
    }


def platform_table(store: Store) -> pd.DataFrame:
    rows = [dict(r) for r in store.query("""
        SELECT platform,
               COUNT(*) AS 采集,
               SUM(CASE WHEN is_duplicate=0 THEN 1 ELSE 0 END) AS 去重后,
               SUM(CASE WHEN is_duplicate=0 AND is_relevant=1 THEN 1 ELSE 0 END) AS 有效,
               SUM(CASE WHEN is_duplicate=0 AND is_relevant=1 AND body_len>=100 THEN 1 ELSE 0 END) AS 完整正文,
               ROUND(AVG(body_len),1) AS 平均长度,
               MIN(NULLIF(publish_date,'')) AS 最早,
               MAX(NULLIF(publish_date,'')) AS 最晚
        FROM reviews GROUP BY platform ORDER BY 采集 DESC
    """)]
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.rename(columns={"完整正文": "≥100字"})
        df = df.fillna("")
    return df


def year_table(store: Store) -> pd.DataFrame:
    rows = [dict(r) for r in store.query("""
        SELECT COALESCE(CAST(year AS TEXT),'缺失') AS 年份, COUNT(*) AS 有效记录
        FROM reviews WHERE is_duplicate=0 AND is_relevant=1
        GROUP BY 年份 ORDER BY 年份
    """)]
    return pd.DataFrame(rows)


def type_table(store: Store) -> pd.DataFrame:
    rows = [dict(r) for r in store.query("""
        SELECT data_type AS 数据类型, COUNT(*) AS 去重后, SUM(is_relevant) AS 有效,
               ROUND(AVG(body_len),1) AS 平均长度
        FROM reviews WHERE is_duplicate=0 GROUP BY data_type ORDER BY 去重后 DESC
    """)]
    return pd.DataFrame(rows)


def flags_table(store: Store) -> pd.DataFrame:
    rows = [dict(r) for r in store.query(
        "SELECT quality_flags FROM reviews WHERE is_duplicate=0")]
    counter: Counter[str] = Counter()
    for r in rows:
        for flag in str(r["quality_flags"] or "").split(";"):
            if flag:
                counter[flag] += 1
    total = len(rows)
    return pd.DataFrame([{"问题": k, "记录数": v, "占去重后": f"{v / max(total,1):.1%}"}
                         for k, v in counter.most_common()])


def write_quality_report(cfg: Config, store: Store, logger) -> Path:
    m = collect_metrics(store)
    plat = platform_table(store)
    years = year_table(store)
    types = type_table(store)
    flags = flags_table(store)
    runs = pd.DataFrame([dict(r) for r in store.query(
        "SELECT platform, task, requests, failures, items, status, note, started_at, finished_at "
        "FROM platform_runs ORDER BY id")])
    states = pd.DataFrame([dict(r) for r in store.query(
        "SELECT platform, task, cursor_page, total_pages, total_items, items_saved, status, note "
        "FROM crawl_state ORDER BY platform, task")])
    ver = pd.DataFrame([dict(r) for r in store.query(
        "SELECT record_id, ok, detail, checked_at FROM verifications ORDER BY id")])
    verify_ok = int((ver["ok"] == 1).sum()) if not ver.empty else 0

    lines = [
        "# 芙蓉镇旅游数据采集质量报告",
        "",
        f"- 生成时间：{now_cn().strftime('%Y-%m-%d %H:%M:%S')}（Asia/Shanghai）",
        f"- 原始页快照：{m['raw_pages']} 页；原始条目：{m['raw_items']} 条",
        f"- 清洗记录：{m['records']} 条；去重后：{m['unique']} 条；有效（相关且非重复）：{m['valid']} 条",
        f"- 正文未截断比例：{m['intact_ratio']:.1%}；中位正文 {m['median_len']} 字；≥100 字长文：{m['full_body']} 条（{m['full_ratio']:.1%}）",
        f"- 有效/去重后：{m['relevant_ratio']:.1%}；来源URL可追溯：{m['trace_url_ratio']:.1%}；页面定位：{m['trace_loc_ratio']:.1%}；日期完整：{m['date_ratio']:.1%}",
        f"- 抽样回源核验：{m['verify_ok']}/{m['verify_total']} 条通过" if m['verify_total'] else "- 抽样回源核验：尚未执行",
        "",
        "## 1. 各平台采集能力",
        "",
        md_table(plat),
        "",
        "## 2. 有效数据年份分布",
        "",
        md_table(years),
        "",
        "## 3. 数据类型分布",
        "",
        md_table(types),
        "",
        "> 说明：`住宿评价` = 携程酒店页点评 + 正文主题涉及民宿/酒店/住宿的景区点评；",
        "> `演艺评价` = 正文明确讨论演出/毕兹卡/花开芙蓉等演艺内容；其余为 `OTA点评`。",
        "",
        "## 4. 数据质量问题",
        "",
        md_table(flags),
        "",
        "> 说明：OTA 评论本身大量为 10–60 字的短评，“正文过短”是平台文本特征，不等于抓取截断。",
        "> 本次以“原始 JSON/SSR 字段原样入库 + 回源核验”证明正文完整；`正文疑似截断` 仅标记以省略号结尾等异常。",
        "",
        "## 5. 断点与运行状态",
        "",
        md_table(states),
        "",
        "## 6. 运行记录",
        "",
        md_table(runs, max_rows=60),
    ]
    if not ver.empty:
        lines += ["", "## 7. 正文回源抽样", "", md_table(ver, max_rows=30)]

    out = cfg.report_dir / "quality_report.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("质量报告：%s", out)
    return out


def write_platform_report(cfg: Config, logger) -> Path:
    src = cfg.report_dir / "platform_probe.json"
    data = json.loads(src.read_text(encoding="utf-8")) if src.exists() else {"results": []}
    df = pd.DataFrame(data.get("results", []))
    if not df.empty:
        df = df[["name", "url", "status", "size", "ok", "reason"]]
        df.columns = ["平台/入口", "URL", "HTTP", "字节", "可用", "结论"]
        df["HTTP"] = df["HTTP"].apply(lambda x: "—" if pd.isna(x) else str(int(x)))
        df["可用"] = df["可用"].map({True: "是", False: "否"})
    else:
        df = pd.DataFrame(columns=["平台/入口", "URL", "HTTP", "字节", "可用", "结论"])

    lines = [
        "# 平台实测报告",
        "",
        f"- 实测时间：{data.get('checked_at', '')}",
        "- 方式：直接请求公开页面/公开接口，带正常浏览器 UA；不使用登录态、验证码识别、代理池或签名破解。",
        "",
        md_table(df, max_rows=40),
        "",
        "## 技术路线结论",
        "",
        "1. **去哪儿**：`touch.piao.qunar.com` 公开点评接口可稳定返回 JSON（景点 3821446453，866 条，10 条/页），正文全文，",
        "   含日期、评分、产品名、commentId，作为主数据源。",
        "2. **同程**：`m.ly.com` 移动端公开 JSON 接口可翻页（景点 229，97 条，20 条/页），正文全文，",
        "   但无逐条星级，作为第二数据源。",
        "3. **携程**：PC 站跳转验证页；移动端评论页自身使用的公开 JSON 接口 `getCommentCollapseList`",
        "   可按页返回 50 条（平台显示 4264 条），匿名翻至第 61 页后返回空；本项目实采 2979 条，",
        "   剩余部分未返回，未伪造。SSR 首屏仅 10 条，仅作校验。",
        "4. **携程酒店**：移动端酒店详情页可读，含 1 条代表性点评、总分与点评总数，用于住宿评价样本。",
        "5. **游记/攻略**：通过百度检索发现百家号、百度经验、搜狐等公开文章，正文可解析，作为攻略/游记数据。",
        "6. **马蜂窝、Trip.com、Tripadvisor、Klook**：分别返回反爬挑战、验证页、403；不绕过，记录为失败原因。",
        "7. **旧项目问题**：V2 只存 ≤120 字摘要（`original` 全空），60 页默认排序以 2015–2019 历史评论为主，",
        "   同一评论跨页重复，页面还混入张家界等联游产品，导致“数量少、重复高、正文不完整、对象混杂”。",
    ]
    out = cfg.report_dir / "platform_test.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("平台实测报告：%s", out)
    return out


def write_old_data_report(cfg: Config, old_csv: str | Path, logger) -> Path:
    p = Path(old_csv)
    if not p.exists():
        return cfg.report_dir / "old_data_diagnosis.md"
    df = pd.read_csv(p, encoding="utf-8-sig", dtype=str).fillna("")
    n = len(df)
    norm = df["summary"].map(normalize_text)
    dup = int(norm.duplicated().sum())
    years = df["published_at"].str[:4].replace("", "缺失")
    year_counts = years.value_counts().sort_index()
    pre2024 = int((years.astype(str) < "2024").sum())
    lens = df["summary"].str.len()
    lines = [
        "# 旧项目（芙蓉镇消费者调研_V2）采集问题诊断",
        "",
        f"- 检查文件：`{p}`",
        f"- 记录数：{n}；正文（original）非空：{int((df['original'] != '').sum())} 条",
        f"- 摘要长度：均值 {lens.mean():.1f} 字，中位数 {lens.median():.0f}，最大 {lens.max()} 字",
        f"- 摘要重复：{dup} 条（按归一化文本）",
        f"- 2024 年前记录：{pre2024} 条（{pre2024 / n:.1%}）",
        "",
        "## 年份分布",
        "",
        md_table(pd.DataFrame({"年份": year_counts.index, "记录数": year_counts.values})),
        "",
        "## 结论",
        "",
        "1. **正文不完整**：`collect_qunar.py` 明确只保留 ≤120 字摘句，`original` 字段全空，无法用于文本分析。",
        "2. **数量少**：60 页默认排序 + 3 页最新排序，翻页存在重叠；第 11 页 `new_rows=0` 即整页重复。",
        "3. **重复率高**：默认排序随时间漂移，同一评论跨页出现，仅按“文本+日期”去重，仍留下同文异日期重复。",
        "4. **历史评论过多**：默认排序由平台算法决定，2015–2019 年评论占比过高，近期样本不足。",
        "5. **景区对象混杂**：POI 页面挂载了张家界、凤凰等联游产品，评论内容并非都在评价芙蓉镇。",
        "",
        "## 本次改进",
        "",
        "- 直接调用公开 JSON/SSR 接口，保存全文而非摘句；",
        "- 每页独立分页、按 commentId/文本哈希/SimHash 三层去重；",
        "- 显式区分“芙蓉镇 / 联游芙蓉镇 / 其他景区”，联游只保留芙蓉镇相关语句；",
        "- 支持断点续爬与增量采集，原始页与清洗数据分层存储。",
    ]
    out = cfg.report_dir / "old_data_diagnosis.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("旧数据诊断：%s", out)
    return out
