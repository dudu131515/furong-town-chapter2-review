# 技术调研：开源方案与本次技术路线

调研时间：2026-12-11。仅参考公开仓库的架构与思路，未复制其代码；所有站点访问均以本项目实测为准。

## 1. 参考的开源项目/文档

| 项目/文档 | 可复用点 | 局限与本次取舍 |
|---|---|---|
| [Hsuant/LifeLens](https://github.com/Hsuant/LifeLens) | 多平台（携程/去哪儿/马蜂窝/美团）统一“列表→详情→评论”流水线、集中配置、按平台拆分 adapter | 依赖各平台页面结构，反爬变化快；本项目吸收其“adapter + pipeline + 配置”分层，但改为 SQLite 落库与断点状态 |
| [Yiuman/quaScrapy](https://github.com/Yiuman/quaScrapy) | 去哪儿景区与景区评论的 Scrapy 实现 | 旧版页面/接口；本次实测去哪儿移动端公开 JSON 更稳定，遂用 requests + JSON 解析 |
| [0xHJK/mafengwo-crawlers](https://github.com/0xHJK/mafengwo-crawlers) | 马蜂窝分布式爬虫、Docker 编排、断点思路 | 需要分布式与较高请求量；马蜂窝当前对本机返回 202 反爬挑战，合规前提下不强行采集 |
| [Apify Qunar Hotel Reviews Scraper](https://apify.com/factden/qunar-hotel-reviews-scraper/api/python) | 酒店评论采集的产品化接口与字段设计 | 属第三方付费 Actor；本项目不采购，改用携程酒店公开 SSR 摘要 + 景区评论中的住宿主题 |
| [Scrapy + Playwright 实践](https://github.com/scrapoxy/scraping-workshop) | 动态渲染、Playwright 与 Scrapy 集成方式 | 浏览器方案资源开销大、易触发风控；仅在 SSR/JSON 不可用时才考虑，本次未启用 |
| [Booking 评论 Scrapy 反爬实践](https://www.volcengine.com/article/4015503) | 下载延迟、会话 Cookie、真实请求入口定位 | 本项目坚持 2 秒级限速、不伪造登录态；触发 202/403/412 即停止 |

## 2. 候选技术栈对比

| 方案 | 优点 | 缺点 | 本次是否采用 |
|---|---|---|---|
| requests + BeautifulSoup/lxml | 轻量、可控、易做限速/重试/快照 | 需自己处理分页与解析 | **采用**：目标数据在公开 JSON/SSR 中，无需浏览器 |
| Scrapy | 调度、去重、管道成熟 | 框架重、调试成本高；对少量目标收益有限 | 未采用；借鉴其“管道/去重”思想 |
| Playwright/Selenium | 可渲染动态页 | 依赖浏览器、速度慢、易触发验证；资源占用大 | 未采用；避免为绕过限制而升级对抗 |
| 第三方数据 API/Actor | 省事、字段稳定 | 付费、授权与数据范围受限 | 未采用；本次要求公开、可追溯、低成本 |

## 3. 实测驱动的最终路线

1. **去哪儿**：`touch.piao.qunar.com` 公开点评接口返回 `window.context` JSON，含 866 条、全文、日期、评分、产品名、commentId；
   按 `pageNum` 翻 87 页，作为主数据源。
2. **同程**：`m.ly.com` 移动端 `SceneryCommentList.html` 公开 JSON，97 条、20 条/页，作为第二数据源。
3. **携程**：PC 跳转 `verify.ctrip.com`；移动端评论页 SSR 仅 10 条，但页面自身使用的公开 JSON 接口
   `restapi/soa2/13444/json/getCommentCollapseList` 可按页返回 50 条，实采 2,979 条（匿名翻页至第 61 页后返回空）；
4. **携程酒店**：移动端酒店详情页 SSR 含 1 条代表性点评与总分，采集 6 家芙蓉镇民宿/客栈。
5. **游记/攻略**：百度检索 + 已确认的公开种子 URL，抓取百家号等正文；检索限流时以种子补齐。
6. **马蜂窝/Trip.com/Tripadvisor/Klook**：202/432/403，记录失败原因，不绕过。
7. **存储与质量**：SQLite 分层（raw_pages/raw_items/reviews/crawl_state），
   精确哈希 + SimHash 去重，相关性/联游判定，回源抽样核验。

## 4. 与旧项目的关键差异

| 维度 | 旧项目 V2 | 本项目 |
|---|---|---|
| 正文 | 只存 ≤120 字摘要，`original` 全空 | 接口字段原样入库，正文未截断比例 98.4% |
| 分页 | 60 页 + 最新 3 页，存在重叠 | 87 页全量 + 游标断点，重复可解释 |
| 去重 | 文本+日期 | commentId + 文本哈希 + SimHash 三层 |
| 景区对象 | 未区分联游/其他景区 | `scope` 四分类 + `scoped_body` 摘句 |
| 存储 | CSV + 单表 SQLite | 原始页/原始条目/清洗记录分层 + 运行记录 |
| 核验 | 人工抽查 | `verify` 自动回源，38/38 通过 |

## 5. 结论

本次数据以**公开 JSON/SSR 接口**为主，不采用浏览器渲染与反爬对抗；在保证合规与可追溯的前提下，
以去哪儿、携程为主，同程/携程酒店/游记攻略为辅，形成 3,981 条原始记录、3,696 条有效记录的可持续采集管线。
