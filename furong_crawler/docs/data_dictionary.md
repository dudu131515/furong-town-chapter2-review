# 数据字典

数据库：`data/furong.db`（SQLite 3）

## 1. `reviews` — 清洗后记录（主表）

| 字段 | 类型 | 说明 |
|---|---|---|
| `record_id` | TEXT PK | 记录唯一 ID，格式 `QN-XXXXXXXXXX` / `TC-` / `CT-` / `CTH-` / `ART-` |
| `platform` | TEXT | 去哪儿 / 同程 / 携程 / 携程酒店 / 游记攻略 |
| `data_type` | TEXT | OTA点评 / 住宿评价 / 演艺评价 / 游记 / 旅游攻略。住宿评价含酒店页点评与正文主题涉及住宿的景区点评 |
| `scenic_name` | TEXT | 景区名，固定“芙蓉镇” |
| `product_name` | TEXT | 具体产品、门票或文章标题 |
| `title` | TEXT | 评论标题（无则为空） |
| `body` | TEXT | **完整正文**（未截断） |
| `body_len` | INTEGER | 正文字符数 |
| `scoped_body` | TEXT | 联游评论中仅保留芙蓉镇相关语句；单景区评论同 `body` |
| `publish_date` | TEXT | 评论/文章日期 `YYYY-MM-DD` |
| `year` | INTEGER | 年份，便于分组 |
| `rating` | REAL | 评分；同程无逐条星级时为空 |
| `rating_scale` | TEXT | 评分制（5 分制） |
| `author` | TEXT | 用户昵称/作者 |
| `source_url` | TEXT | 来源页 URL（可回溯） |
| `source_locator` | TEXT | 页内定位：页码 + 序号 + commentId |
| `external_id` | TEXT | 平台内 ID（commentId/dpId/酒店点评 id） |
| `images` | INTEGER | 图片数 |
| `collected_at` | TEXT | 采集时间（ISO 8601，东八区） |
| `text_hash` | TEXT | 归一化正文 SHA-1 |
| `simhash` | TEXT | 64 位 SimHash（字符串） |
| `relevance` | REAL | 芙蓉镇相关性 0–1 |
| `is_relevant` | INTEGER | 1=有效相关；0=其他景区/不确定 |
| `scope` | TEXT | 芙蓉镇 / 联游芙蓉镇 / 其他景区 / 不确定 |
| `matched_keywords` | TEXT | 命中的地方词 |
| `quality_flags` | TEXT | 分号分隔的质量标记 |
| `is_duplicate` | INTEGER | 1=重复记录 |
| `duplicate_of` | TEXT | 保留记录的 `record_id` |
| `raw_id` | INTEGER | 指向 `raw_items.id` |

## 2. `raw_pages` — 原始页面快照

| 字段 | 说明 |
|---|---|
| `platform` / `task` / `page` | 平台、任务、页码 |
| `url` | 实际请求 URL |
| `http_status` / `bytes` | HTTP 状态与字节数 |
| `sha256` | 内容 SHA-256，可校验未篡改 |
| `file_path` | 快照相对路径 |
| `fetched_at` | 抓取时间 |
| `note` | 备注（如“公开点评第3页”） |

## 3. `raw_items` — 原始条目

| 字段 | 说明 |
|---|---|
| `platform` / `data_type` / `source_key` | 平台、类型、平台内唯一键 |
| `url` | 来源 URL |
| `fetched_at` | 抓取时间 |
| `payload` | 原始 JSON（评论对象全文） |

## 4. `crawl_state` — 断点

| 字段 | 说明 |
|---|---|
| `platform` / `task` | 平台与任务（如 `sight:3821446453`） |
| `cursor_page` | 已完成页 |
| `total_pages` / `total_items` | 平台声明的总页数/总条数 |
| `items_saved` | 累计落库条数 |
| `status` | pending/running/partial/done/blocked/error |
| `updated_at` / `note` | 更新时间与备注 |

## 5. `platform_runs` / `platform_probe` / `verifications`

- `platform_runs`：每次运行的请求数、失败数、入库数、状态。
- `platform_probe`：`probe` 命令的实测结果（HTTP、字节、是否可用、结论）。
- `verifications`：`verify` 命令的抽样回源结果（是否匹配、详情）。

## 6. 常用查询

```sql
-- 各平台有效数据量
SELECT platform, COUNT(*) FROM reviews
WHERE is_duplicate=0 AND is_relevant=1 GROUP BY platform;

-- 2024–2026 年、正文≥100字的有效记录
SELECT * FROM reviews
WHERE is_duplicate=0 AND is_relevant=1 AND year BETWEEN 2024 AND 2026 AND body_len>=100;

-- 联游评论中只含芙蓉镇的片段
SELECT record_id, scoped_body FROM reviews
WHERE scope='联游芙蓉镇' AND is_duplicate=0;

-- 查看某条记录的原始 JSON
SELECT r.record_id, i.payload FROM reviews r JOIN raw_items i ON r.raw_id=i.id
WHERE r.record_id='QN-XXXXXXXXXX';
```
