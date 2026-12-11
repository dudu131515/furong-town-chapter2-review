#!/usr/bin/env python
"""芙蓉镇多平台旅游数据采集 —— 命令行入口。

用法示例：
  python run.py init
  python run.py probe
  python run.py crawl --platform all --max-pages 0
  python run.py crawl --platform qunar --max-pages 2      # 小样本试跑
  python run.py export
  python run.py report
  python run.py verify --sample 20
  python run.py status
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

import pandas as pd

from furong.adapters import ADAPTERS
from furong.adapters.probe import run_probes
from furong.config import Config
from furong.export import export_all
from furong.http import HttpClient, setup_logger
from furong.pipeline import Pipeline
from furong.report import (write_old_data_report, write_platform_report,
                           write_quality_report)
from furong.storage import Store
from furong.utils import normalize_text, now_str

OLD_CSV = (Path(__file__).resolve().parent.parent
           / "芙蓉镇消费者调研_V2" / "02_原始数据" / "去哪儿批次.csv")


def build(cfg: Config):
    cfg.ensure_dirs()
    store = Store(cfg.db_path)
    store.init_schema()
    logger = setup_logger(cfg.log_dir)
    http = HttpClient(cfg, store, logger)
    pipeline = Pipeline(cfg, store, logger)
    return store, logger, http, pipeline


def cmd_init(args) -> int:
    cfg = Config.load(args.config)
    store, logger, _, _ = build(cfg)
    print(f"数据库已初始化：{cfg.db_path}")
    print(f"日志目录：{cfg.log_dir}")
    print(f"数据目录：{cfg.raw_dir}")
    store.close()
    return 0


def cmd_search(args) -> int:
    cfg = Config.load(args.config)
    store, logger, http, _ = build(cfg)
    from furong.search import BaiduSearch
    search = BaiduSearch(cfg, http)
    hits = search.search(args.keyword, limit=args.limit)
    if not hits:
        print("未检索到公开结果（可能触发检索限流，稍后重试）")
    for i, hit in enumerate(hits, 1):
        print(f"{i}. {hit.title}\n   {hit.url}")
    store.close()
    return 0


def cmd_probe(args) -> int:
    cfg = Config.load(args.config)
    store, logger, _, _ = build(cfg)
    results = run_probes(cfg, store, logger)
    ok = sum(1 for r in results if r["ok"])
    print(f"实测 {len(results)} 个入口，可用 {ok} 个；详见 reports/platform_test.md")
    store.close()
    return 0


def cmd_crawl(args) -> int:
    cfg = Config.load(args.config)
    if args.delay:
        cfg.raw["crawl"]["delay"] = float(args.delay)
    store, logger, http, pipeline = build(cfg)

    names = list(ADAPTERS) if args.platform == "all" else args.platform.split(",")
    summary = []
    for name in names:
        name = name.strip()
        if name not in ADAPTERS:
            print(f"未知平台：{name}", file=sys.stderr)
            continue
        adapter = ADAPTERS[name](cfg, http, store, pipeline, logger)
        logger.info("===== 开始 %s =====", name)
        try:
            stats = adapter.run(resume=not args.no_resume, max_pages=args.max_pages)
            summary.append(stats.as_dict())
            logger.info("===== 结束 %s：%s =====", name, stats.status)
        except KeyboardInterrupt:
            logger.warning("用户中断 %s，已保存分页断点，可重新运行续爬", name)
            summary.append({"platform": name, "status": "interrupted"})
            break
        except Exception as exc:  # noqa: BLE001
            logger.exception("适配器 %s 异常", name)
            summary.append({"platform": name, "status": "error", "note": str(exc)})

    dedupe = pipeline.rebuild_dedupe()
    out = cfg.report_dir / "crawl_summary.json"
    out.write_text(json.dumps({"finished_at": now_str(), "adapters": summary, "dedupe": dedupe},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"adapters": summary, "dedupe": dedupe}, ensure_ascii=False, indent=2))
    store.close()
    return 0


def cmd_export(args) -> int:
    cfg = Config.load(args.config)
    store, logger, _, pipeline = build(cfg)
    pipeline.reclassify_ota()
    pipeline.recompute_analysis()
    paths = export_all(cfg, store, logger, args.date_from, args.date_to)
    print(json.dumps(paths, ensure_ascii=False, indent=2))
    store.close()
    return 0


def cmd_report(args) -> int:
    cfg = Config.load(args.config)
    store, logger, _, _ = build(cfg)
    q = write_quality_report(cfg, store, logger)
    p = write_platform_report(cfg, logger)
    old = write_old_data_report(cfg, args.old_csv or OLD_CSV, logger)
    print(f"质量报告：{q}")
    print(f"平台报告：{p}")
    print(f"旧数据诊断：{old}")
    store.close()
    return 0


def _verify_ctrip(record: dict, cfg: Config, http: HttpClient) -> tuple[bool, str]:
    """携程正文核验：按其公开 JSON 接口重取对应页，按 commentId 比对。"""
    t = cfg.get("targets.ctrip", {}) or {}
    page_size = int(t.get("page_size", 50))
    try:
        page = int(re.search(r"第(\d+)页", record["source_locator"]).group(1))
    except (AttributeError, TypeError):
        page = 1
    api = str(t.get("comment_api", "https://m.ctrip.com/restapi/soa2/13444/json/getCommentCollapseList"))
    arg = {"poiId": int(t.get("poi_id", 10558754)), "sourceType": 1,
           "resourceId": int(t.get("business_id", 17371)),
           "resourceType": int(t.get("business_type", 11)), "pageIndex": page,
           "pageSize": page_size, "sortType": 6, "commentTagId": 0,
           "collapseType": 1, "channelType": 7, "videoImageSize": "700_392",
           "starType": 0, "pageType": 1}
    res = http.post_json(api, payload={"contentType": "json", "arg": arg},
                         platform="回源核验", task="verify-ctrip", page=page,
                         ua="mobile", snapshot=False, note=record["record_id"],
                         headers={"Origin": "https://m.ctrip.com"})
    data = json.loads(res.text)
    items = (data.get("result") or {}).get("items") or []
    target = next((x for x in items if str(x.get("commentId")) == str(record["external_id"])), None)
    if target is None:
        return False, f"第{page}页未找到 commentId={record['external_id']}"
    body = normalize_text(record["body"])
    page_body = normalize_text(target.get("content") or "")
    ok = body[:30] in page_body or page_body[:30] in body
    return ok, f"第{page}页 commentId 命中，正文{'一致' if ok else '不一致'}"


def cmd_verify(args) -> int:
    cfg = Config.load(args.config)
    store, logger, http, _ = build(cfg)
    rows = [dict(r) for r in store.query(
        "SELECT * FROM reviews WHERE is_duplicate=0 AND is_relevant=1 AND body_len>=40 "
        "ORDER BY platform, collected_at")]
    if not rows:
        print("没有可核验记录，请先采集")
        store.close()
        return 1

    by_platform: dict[str, list[dict]] = {}
    for r in rows:
        by_platform.setdefault(r["platform"], []).append(r)
    rng = random.Random(42)
    picks: list[dict] = []
    per = max(1, args.sample // max(len(by_platform), 1))
    for plat, items in by_platform.items():
        picks.extend(rng.sample(items, min(per, len(items))))
    picks = picks[: args.sample]

    results = []
    ok_count = 0
    for i, r in enumerate(picks, 1):
        body = normalize_text(r["body"])
        probe_text = body[:30]
        try:
            if r["platform"] == "携程":
                ok, detail = _verify_ctrip(r, cfg, http)
            else:
                res = http.get(r["source_url"], platform="回源核验", task="verify", page=i,
                               ua="desktop" if r["platform"] == "游记攻略" else "mobile",
                               snapshot=False, note=r["record_id"])
                page_text = (res.text.replace("\\n", "\n").replace('\\"', '"')
                             .replace("\\u002F", "/").replace("\\/", "/"))
                page_norm = normalize_text(page_text)
                found = probe_text in page_norm
                if not found:
                    found = any(body[j:j + 24] in page_norm for j in range(0, min(len(body), 200), 40))
                ok = bool(found)
                detail = f"HTTP {res.status_code}，正文{'匹配' if ok else '未匹配'}"
        except Exception as exc:  # noqa: BLE001
            ok = False
            detail = f"回源失败：{type(exc).__name__}: {str(exc)[:100]}"
        store.add_verification(r["record_id"], ok, detail)
        ok_count += 1 if ok else 0
        results.append({"record_id": r["record_id"], "platform": r["platform"],
                        "ok": ok, "detail": detail, "source_url": r["source_url"]})
        logger.info("[核验] %s %s %s", r["record_id"], "OK" if ok else "FAIL", detail)

    out = cfg.report_dir / "verification.csv"
    pd.DataFrame(results).to_csv(out, index=False, encoding="utf-8-sig")
    print(f"抽样 {len(results)} 条，通过 {ok_count} 条（{ok_count / max(len(results),1):.1%}）；详见 {out}")
    store.close()
    return 0


def cmd_status(args) -> int:
    cfg = Config.load(args.config)
    store, _, _, _ = build(cfg)
    states = [dict(r) for r in store.query(
        "SELECT platform, task, cursor_page, total_pages, total_items, items_saved, status, updated_at "
        "FROM crawl_state ORDER BY platform, task")]
    print(pd.DataFrame(states).to_string(index=False) if states else "暂无断点")
    counts = [dict(r) for r in store.query(
        "SELECT platform, COUNT(*) AS total, SUM(is_duplicate=0) AS unique_n, "
        "SUM(is_duplicate=0 AND is_relevant=1) AS valid FROM reviews GROUP BY platform")]
    print()
    print(pd.DataFrame(counts).to_string(index=False) if counts else "暂无数据")
    store.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="芙蓉镇多平台旅游数据采集")
    ap.add_argument("--config", default=None, help="配置文件路径")
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="初始化数据库与目录").set_defaults(func=cmd_init)
    s = sub.add_parser("search", help="按关键词检索公开游记/攻略入口")
    s.add_argument("--keyword", required=True)
    s.add_argument("--limit", type=int, default=10)
    s.set_defaults(func=cmd_search)
    sub.add_parser("probe", help="实测各平台公开入口").set_defaults(func=cmd_probe)

    p = sub.add_parser("crawl", help="运行采集")
    p.add_argument("--platform", default="all",
                   help="all 或逗号分隔：qunar,tongcheng,ctrip,ctrip_hotel,article")
    p.add_argument("--max-pages", type=int, default=0, help="每个平台最多页数（0=不限）")
    p.add_argument("--delay", type=float, default=0, help="覆盖默认请求间隔（秒）")
    p.add_argument("--no-resume", action="store_true", help="忽略断点，从第1页重跑")
    p.set_defaults(func=cmd_crawl)

    e = sub.add_parser("export", help="导出 CSV/Excel")
    e.add_argument("--date-from", default=None, help="只导出该日期之后的有效记录（YYYY-MM-DD）")
    e.add_argument("--date-to", default=None, help="只导出该日期之前的有效记录（YYYY-MM-DD）")
    e.set_defaults(func=cmd_export)
    r = sub.add_parser("report", help="生成质量/平台/旧数据报告")
    r.add_argument("--old-csv", default=None, help="旧项目批次 CSV 路径")
    r.set_defaults(func=cmd_report)
    v = sub.add_parser("verify", help="抽样回源核验正文")
    v.add_argument("--sample", type=int, default=20)
    v.set_defaults(func=cmd_verify)
    sub.add_parser("status", help="查看断点与数量").set_defaults(func=cmd_status)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
