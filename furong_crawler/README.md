# 芙蓉镇多平台旅游数据采集（furong_crawler）

面向湖南省湘西州永顺县芙蓉镇景区及旅游产品的**可运行、可续爬、可复现**的多平台数据采集项目。
本项目只负责采集、清洗、存储与导出；不做文本挖掘，也不编写策划书。

## 1. 交付内容

| 交付物 | 位置 |
|---|---|
| Python 爬虫源码 | `furong/`、`run.py` |
| 依赖清单 | `requirements.txt` |
| 运行配置 | `config.yaml` |
| SQLite 原始库（原始页、原始条目、清洗记录、断点、运行日志） | `data/furong.db` |
| 原始页面快照 | `data/raw/<平台>/<任务>/` |
| 清洗数据 CSV | `data/exports/cleaned_all.csv`、`valid_analysis.csv`、`valid_2024_2026.csv`、`valid_filtered.csv`、`duplicates.csv` |
| 清洗数据 Excel | `data/exports/芙蓉镇旅游数据_清洗.xlsx` |
| 采集日志 | `logs/crawl.log`、`logs/access.jsonl`、`logs/full_run.txt` |
| 质量报告 | `reports/quality_report.md` |
| 平台实测报告 | `reports/platform_test.md` |
| 技术调研 | `reports/technology_review.md` |
| 旧项目诊断 | `reports/old_data_diagnosis.md` |
| 输入资料核验 | `reports/input_inventory.md` |
| 正文回源核验 | `reports/verification.csv` |

## 2. 环境与安装

- Python 3.10+（实测 3.13）
- Windows / macOS / Linux 均可

```bash
cd furong_crawler
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## 3. 快速开始

```bash
python run.py init                 # 初始化 SQLite 与目录
python run.py probe                # 实测各平台公开入口（生成 reports/platform_test.md）
python run.py search --keyword 芙蓉镇   # 按关键词检索公开游记/攻略入口
python run.py crawl --platform all # 全量采集（默认断点续爬）
python run.py export               # 导出 CSV/Excel
python run.py export --date-from 2024-01-01 --date-to 2026-12-31   # 按日期筛选导出
python run.py report               # 生成质量/平台/旧数据报告
python run.py verify --sample 20   # 抽样回源，核对正文是否与网页一致
python run.py status               # 查看断点与各平台数量
```

小样本试跑：

```bash
python run.py crawl --platform qunar --max-pages 2
python run.py crawl --platform qunar --max-pages 2 --no-resume   # 忽略断点重跑
```

中断后继续：直接再次执行 `python run.py crawl --platform all`。每个平台、每个任务的分页游标保存在
`crawl_state` 表中，已写入的 `commentId` 不会重复计数。

## 4. 采集平台与技术路线（实测结论）

| 平台 | 入口 | 实测结果 | 采用策略 |
|---|---|---|---|
| 去哪儿 | `touch.piao.qunar.com/touch/getCommentsAndTravelTips.htm` | 200，公开 JSON，866 条，10 条/页 | 主数据源，87 页全量翻页，实采 866 条 |
| 同程 | `m.ly.com/wlfrontend/wxapi/SceneryCommentList.html` | 200，公开 JSON，97 条，20 条/页 | 第二数据源，实采 96 条 |
| 携程 | `m.ctrip.com/restapi/soa2/13444/json/getCommentCollapseList` | 200，公开 JSON，4,264 条，50 条/页；匿名翻至第 61 页后返回空 | 页面自身使用的公开接口，实采 2,979 条 |
| 携程酒店 | `mm.ctrip.com/html5/hotel/hoteldetail/<id>.html` | 200，含代表性点评、总分、点评总数 | 6 家芙蓉镇民宿/客栈，6 条住宿评价 |
| 游记/攻略 | 百度检索 → 百家号等 | 200，正文可解析；检索会限流 | 种子 URL + 关键词检索，实采 34 篇（26 篇有效） |
| 马蜂窝 | `www.mafengwo.cn` | 202/空响应反爬挑战 | 不绕过，记录失败原因 |
| Trip.com | `www.trip.com/travel-guide/...` | 432 拦截 | 不绕过，记录失败原因 |
| Tripadvisor | `www.tripadvisor.com` | 403 | 不绕过，记录失败原因 |
| Klook | `www.klook.com` | 403 | 不绕过，记录失败原因 |

原则：**只用公开页面、公开接口与授权数据源；不登录、不识别验证码、不使用代理池/签名破解、不绕过访问限制。**
请求按域名限速（默认 2 秒/次，可配置），失败指数退避重试 3 次，触发 403/412/429 立即停止该平台。

## 5. 模块结构

```
furong_crawler/
├── run.py                    # CLI：init/probe/crawl/export/report/verify/status
├── config.yaml               # 目标 ID、关键词、限速、质量阈值
├── furong/
│   ├── config.py             # 配置加载（相对路径解析）
│   ├── http.py               # 限速、重试、快照、访问日志、拦截识别
│   ├── storage.py            # SQLite：raw_pages/raw_items/reviews/crawl_state/runs
│   ├── pipeline.py           # 字段统一、质量标记、精确+SimHash 去重
│   ├── relevance.py          # 芙蓉镇/联游/其他景区判定，联游语句抽取
│   ├── search.py             # 百度检索发现（游记、酒店）
│   ├── export.py             # CSV/Excel/JSONL 导出
│   ├── report.py             # 质量、平台、旧数据报告
│   └── adapters/             # 去哪儿/同程/携程/携程酒店/游记攻略
└── data/ logs/ reports/
```

## 6. 数据模型

`reviews`（清洗记录）关键字段：

- `record_id`：平台前缀 + 哈希，全局唯一
- `platform`、`data_type`：平台；OTA点评 / 住宿评价 / 演艺评价 / 游记 / 旅游攻略
- `product_name`：景区/产品名
- `title`、`body`、`scoped_body`：标题、**完整正文**、联游评论中仅芙蓉镇相关语句
- `publish_date`、`year`、`rating`
- `source_url`、`source_locator`：原页 URL 与页码/评论 ID 定位
- `collected_at`：采集时间
- `text_hash`、`simhash`、`is_duplicate`、`duplicate_of`
- `relevance`、`is_relevant`、`scope`、`matched_keywords`、`quality_flags`

`raw_pages` 保存每页 HTTP 状态、字节数、SHA-256 与快照路径；`raw_items` 保存原始 JSON；
`crawl_state` 保存断点；`platform_runs` 保存每次运行请求数/失败数/新增数。

## 7. 清洗与质量控制规则

1. **完整正文**：直接取接口 JSON/SSR 中的 `content`/`dpContent`/`reviewBody`，不做 120 字截断。
2. **精确去重**：归一化文本（去空白/标点/大小写）SHA-1 相同即判重，保留正文最长者。
3. **近似去重**：正文 ≥40 字才做 SimHash，汉明距离 ≤3 判重，避免短评误合并。
4. **相关性**：强地方词（芙蓉镇、王村、酉水、吊脚楼、米豆腐、毕兹卡、花开芙蓉、摸泥节等）
   与异地景区词（凤凰古城、张家界、天门山等）共同决定 `scope`：
   - `芙蓉镇`：只出现芙蓉镇线索；
   - `联游芙蓉镇`：同时出现其他目的地，抽取仅含芙蓉镇线索的句子到 `scoped_body`；
   - `其他景区`：只出现其他景区，不计入有效样本；
   - `不确定`：无地名且非景区 POI 来源。
5. **质量标记**：正文过短、疑似截断、日期缺失、评分缺失、联游混杂、其他景区、景区不明确、无来源 URL。
6. **回源核验**：`verify` 抽样重新请求来源页，检查正文片段是否仍能在页面中找到。

## 8. 已知限制

- 携程 PC 站与部分平台有验证/反爬；本项目不绕过。携程移动端公开 JSON 接口可翻至第 61 页（约 3,050 条），
  再往后返回空，因此实际采集 2,979 条（平台显示总数 4,264 条），差额未伪造。
- 马蜂窝、Trip.com、Tripadvisor、Klook 在当前网络环境下被拦截，报告记录为失败原因，不伪造数据。
- 同程接口不返回逐条星级，`rating` 留空，质量报告中单独说明。
- 平台评论总数与可公开翻页数可能不一致，采集数量以实际入库、去重后为准。
- 所有数据仅用于研究/竞赛分析；使用时请遵守各平台服务条款与 robots 约定。

## 9. 本次实采结果（2026-12-11）

| 指标 | 结果 |
|---|---|
| 原始页快照 / 原始条目 | 244 页 / 3,986 条 |
| 清洗记录 | 3,981 条 |
| 去重后 | 3,841 条（精确重复 139、近似重复 1） |
| 有效（芙蓉镇/联游且非重复） | 3,696 条（占去重后 96.2%） |
| 2024–2026 有效记录 | 2,491 条（占 67.4%，另有 `valid_2024_2026.csv`） |
| 正文未截断 | 98.5%；中位正文 32 字；≥100 字长文 458 条 |
| 来源可追溯 | URL 100%、页面定位 100%、日期 99.8% |
| 回源抽样核验 | 38/38 通过（正文与来源页一致） |

平台构成：携程 2,979 条（去重 2,940、有效 2,833）、去哪儿 866 条（775/738）、
同程 96 条（94/93）、携程酒店 6 条、游记攻略 34 条（26 条有效，含 13 篇游记、13 篇攻略）。
数据类型：OTA点评 3,269、住宿主题 308、演艺主题 238、游记 13、旅游攻略 13（去重后）。

年份结构：2024–2026 年 2,491 条（67.4%），2023 年 215 条，2020–2022 年 393 条，
2015–2019 年 525 条。携程公开接口按默认排序由新到旧，近期样本占比高；联游评论 136 条，
均已抽取 `scoped_body`，只保留芙蓉镇相关语句；“其他景区”145 条不计入有效样本。

## 10. 复现步骤

```bash
python run.py init
python run.py probe
python run.py crawl --platform all
python run.py export
python run.py report
python run.py verify --sample 20
```

运行结果（各平台数量、年份分布、完整正文比例等）见 `reports/quality_report.md` 与
`reports/platform_test.md`。
