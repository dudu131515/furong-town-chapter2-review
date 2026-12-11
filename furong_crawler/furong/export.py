"""CSV / Excel / JSONL 导出。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config import Config
from .storage import Store

COLUMN_MAP = {
    "record_id": "记录ID",
    "platform": "平台",
    "data_type": "数据类型",
    "scenic_name": "景区/产品",
    "product_name": "产品名称",
    "title": "评论标题",
    "body": "完整正文",
    "scoped_body": "芙蓉镇相关正文",
    "publish_date": "评论日期",
    "year": "年份",
    "rating": "评分",
    "rating_scale": "评分制",
    "author": "作者/昵称",
    "source_url": "来源URL",
    "source_locator": "页面定位",
    "collected_at": "采集时间",
    "body_len": "正文长度",
    "relevance": "相关性",
    "scope": "景区判定",
    "matched_keywords": "命中关键词",
    "quality_flags": "质量标记",
    "is_duplicate": "是否重复",
    "duplicate_of": "重复于",
    "raw_id": "原始记录ID",
    "external_id": "平台内ID",
    "text_hash": "文本哈希",
    "simhash": "SimHash",
    "is_relevant": "是否相关",
}


def _df(store: Store, sql: str) -> pd.DataFrame:
    rows = [dict(r) for r in store.query(sql)]
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    for col in df.columns:
        if col in ("simhash", "is_duplicate", "is_relevant", "year", "rating", "images"):
            continue
        df[col] = df[col].astype(object).where(df[col].notna(), "")
    return df


def _rename(df: pd.DataFrame) -> pd.DataFrame:
    return df.rename(columns={k: v for k, v in COLUMN_MAP.items() if k in df.columns})


def summaries(store: Store) -> dict[str, pd.DataFrame]:
    platform = _df(store, """
        SELECT platform,
               COUNT(*) AS 采集记录,
               SUM(CASE WHEN is_duplicate=0 THEN 1 ELSE 0 END) AS 去重后,
               SUM(CASE WHEN is_duplicate=0 AND is_relevant=1 THEN 1 ELSE 0 END) AS 有效记录,
               SUM(CASE WHEN is_duplicate=0 AND is_relevant=1 AND body_len>=100 THEN 1 ELSE 0 END) AS 完整正文,
               ROUND(AVG(body_len),1) AS 平均正文长度,
               MIN(NULLIF(publish_date,'')) AS 最早日期,
               MAX(NULLIF(publish_date,'')) AS 最晚日期
        FROM reviews GROUP BY platform ORDER BY 采集记录 DESC
    """)
    year = _df(store, """
        SELECT COALESCE(CAST(year AS TEXT),'缺失') AS 年份,
               COUNT(*) AS 去重后, SUM(is_relevant) AS 有效记录
        FROM reviews WHERE is_duplicate=0 GROUP BY 年份 ORDER BY 年份
    """)
    dtype = _df(store, """
        SELECT data_type AS 数据类型, COUNT(*) AS 去重后,
               SUM(is_relevant) AS 有效记录, ROUND(AVG(body_len),1) AS 平均长度
        FROM reviews WHERE is_duplicate=0 GROUP BY data_type ORDER BY 去重后 DESC
    """)
    scope = _df(store, """
        SELECT scope AS 景区判定, COUNT(*) AS 去重后
        FROM reviews WHERE is_duplicate=0 GROUP BY scope ORDER BY 去重后 DESC
    """)
    return {"platform": platform, "year": year, "data_type": dtype, "scope": scope}


def quality_flags(store: Store) -> pd.DataFrame:
    rows = [dict(r) for r in store.query(
        "SELECT quality_flags, is_duplicate FROM reviews WHERE is_duplicate=0")]
    counter: Counter[str] = Counter()
    for r in rows:
        for flag in str(r["quality_flags"] or "").split(";"):
            if flag:
                counter[flag] += 1
    total = len(rows)
    data = [{"质量问题": k, "记录数": v, "占比": f"{v / total:.1%}" if total else "0%"}
            for k, v in counter.most_common()]
    return pd.DataFrame(data)


def export_all(cfg: Config, store: Store, logger,
               date_from: str | None = None, date_to: str | None = None) -> dict[str, str]:
    cfg.export_dir.mkdir(parents=True, exist_ok=True)
    all_df = _df(store, "SELECT * FROM reviews ORDER BY platform, publish_date DESC, body_len DESC")
    valid = all_df[(all_df["is_duplicate"] == 0) & (all_df["is_relevant"] == 1)] if not all_df.empty else all_df
    dups = all_df[all_df["is_duplicate"] == 1] if not all_df.empty else all_df

    paths: dict[str, str] = {}
    all_out = cfg.export_dir / "cleaned_all.csv"
    _rename(all_df).to_csv(all_out, index=False, encoding="utf-8-sig")
    paths["cleaned_all"] = str(all_out)

    valid_out = cfg.export_dir / "valid_analysis.csv"
    _rename(valid).to_csv(valid_out, index=False, encoding="utf-8-sig")
    paths["valid"] = str(valid_out)

    recent = valid[valid["year"].fillna(0).astype(int) >= 2024] if not valid.empty else valid
    recent_out = cfg.export_dir / "valid_2024_2026.csv"
    _rename(recent).to_csv(recent_out, index=False, encoding="utf-8-sig")
    paths["valid_recent"] = str(recent_out)

    filtered = valid
    if not valid.empty and (date_from or date_to):
        dates = valid["publish_date"].fillna("")
        filtered = valid.copy()
        if date_from:
            filtered = filtered[filtered["publish_date"].fillna("") >= date_from]
        if date_to:
            filtered = filtered[filtered["publish_date"].fillna("") <= date_to]
        out_filtered = cfg.export_dir / "valid_filtered.csv"
        _rename(filtered).to_csv(out_filtered, index=False, encoding="utf-8-sig")
        paths["valid_filtered"] = str(out_filtered)

    dup_out = cfg.export_dir / "duplicates.csv"
    _rename(dups).to_csv(dup_out, index=False, encoding="utf-8-sig")
    paths["duplicates"] = str(dup_out)

    # 原始条目
    raw_rows = [dict(r) for r in store.query(
        "SELECT id, platform, data_type, source_key, url, fetched_at, payload FROM raw_items")]
    jsonl = cfg.export_dir / "raw_items.jsonl"
    with jsonl.open("w", encoding="utf-8") as f:
        for r in raw_rows:
            payload = r.pop("payload")
            try:
                r["payload"] = json.loads(payload) if payload else None
            except json.JSONDecodeError:
                r["payload"] = payload
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    paths["raw_items"] = str(jsonl)

    # Excel
    xlsx = cfg.export_dir / "芙蓉镇旅游数据_清洗.xlsx"
    sums = summaries(store)
    flags = quality_flags(store)
    note = pd.DataFrame({
        "字段": ["数据版本", "导出时间", "有效口径", "重复口径", "说明"],
        "内容": [
            "furong_crawler v1.0",
            pd.Timestamp.now(tz="Asia/Shanghai").strftime("%Y-%m-%d %H:%M:%S"),
            "is_duplicate=0 且 is_relevant=1（限定芙蓉镇/联游中的芙蓉镇部分）",
            "精确文本哈希 + SimHash 近似去重（汉明距离≤3，正文≥40字）",
            "原始数据见 data/furong.db 的 raw_items/raw_pages；本文件为清洗后数据",
        ],
    })
    with pd.ExcelWriter(xlsx, engine="openpyxl") as writer:
        note.to_excel(writer, sheet_name="说明", index=False)
        _rename(valid).to_excel(writer, sheet_name="有效数据", index=False)
        _rename(recent).to_excel(writer, sheet_name="2024-2026", index=False)
        if date_from or date_to:
            _rename(filtered).to_excel(writer, sheet_name="日期筛选", index=False)
        _rename(all_df).to_excel(writer, sheet_name="全部清洗记录", index=False)
        _rename(dups).to_excel(writer, sheet_name="重复记录", index=False)
        sums["platform"].to_excel(writer, sheet_name="平台统计", index=False)
        sums["year"].to_excel(writer, sheet_name="年份分布", index=False)
        sums["data_type"].to_excel(writer, sheet_name="数据类型", index=False)
        sums["scope"].to_excel(writer, sheet_name="景区判定", index=False)
        flags.to_excel(writer, sheet_name="质量问题", index=False)
        wb = writer.book
        for ws in wb.worksheets:
            ws.freeze_panes = "A2"
            if ws.max_row > 1:
                ws.auto_filter.ref = ws.dimensions
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="2F5597")
                cell.alignment = Alignment(horizontal="center", vertical="center")
            for i, col in enumerate(ws.columns, 1):
                width = min(max(len(str(c.value or "")) for c in list(col)[:200]) + 2, 60)
                ws.column_dimensions[get_column_letter(i)].width = max(width, 10)
            if ws.title in ("有效数据", "全部清洗记录"):
                for row in ws.iter_rows(min_row=2):
                    for cell in row:
                        cell.alignment = Alignment(vertical="top", wrap_text=False)
    paths["excel"] = str(xlsx)

    # 汇总表
    for key, df in sums.items():
        p = cfg.export_dir / f"summary_{key}.csv"
        df.to_csv(p, index=False, encoding="utf-8-sig")
        paths[f"summary_{key}"] = str(p)
    flags.to_csv(cfg.export_dir / "quality_flags.csv", index=False, encoding="utf-8-sig")

    metrics = {
        "records": int(len(all_df)),
        "unique": int((all_df["is_duplicate"] == 0).sum()) if not all_df.empty else 0,
        "valid": int(len(valid)),
        "valid_2024_2026": int(len(recent)),
        "valid_filtered": int(len(filtered)),
        "date_from": date_from or "",
        "date_to": date_to or "",
        "duplicates": int(len(dups)),
        "exported_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds"),
    }
    (cfg.export_dir / "export_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("导出完成：%s", metrics)
    return paths
