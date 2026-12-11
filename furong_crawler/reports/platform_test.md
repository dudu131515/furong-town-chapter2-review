# 平台实测报告

- 实测时间：2026-12-11T22:02:37.375642+08:00
- 方式：直接请求公开页面/公开接口，带正常浏览器 UA；不使用登录态、验证码识别、代理池或签名破解。

| 平台/入口 | URL | HTTP | 字节 | 可用 | 结论 |
|---|---|---|---|---|---|
| 去哪儿-景点点评接口 | https://touch.piao.qunar.com/touch/getCommentsAndTravelTips.htm?sightId=3821446453&pageSize=10&pageNum=1&fromType=SIGHT | 200 | 25259 | 是 | 公开可访问 |
| 去哪儿-景点页 | https://sight.qunar.com/12128/comment | 200 | 84878 | 是 | 公开可访问 |
| 同程-景点点评接口 | https://m.ly.com/wlfrontend/wxapi/SceneryCommentList.html?sceneryId=229&userId=0&type=0&flag=1&page=1&pageSize=20 | 200 | 22328 | 是 | 公开可访问 |
| 携程-移动点评页 | https://m.ctrip.com/webapp/you/commentWeb/commentList?businessId=17371&businessType=11&poiId=10558754&openapp=5 | 200 | 111969 | 是 | 公开可访问 |
| 携程-酒店详情 | https://mm.ctrip.com/html5/hotel/hoteldetail/2018214.html | 200 | 120844 | 是 | 公开可访问 |
| 百度检索 | https://www.baidu.com/s?wd=%E8%8A%99%E8%93%89%E9%95%87 | 200 | 2351035 | 是 | 公开可访问 |
| 百家号攻略 | https://baijiahao.baidu.com/s?id=1804363098385731694 | 200 | 311134 | 是 | 公开可访问 |
| 马蜂窝 | https://www.mafengwo.cn/poi/5423.html | 202 | 209 | 否 | HTTP 202，209 字节 |
| 携程PC | https://you.ctrip.com/sight/yongshun1446211/17371.html | 200 | 7435 | 否 | 跳转验证页，未绕过 |
| Trip.com | https://www.trip.com/travel-guide/attraction/yongshun-120579/ | 432 | 57 | 否 | HTTP 432，57 字节 |
| Tripadvisor | https://www.tripadvisor.com/ | 403 | 775 | 否 | HTTP 403，775 字节 |
| Klook | https://www.klook.com/zh-CN/ | 403 | 938 | 否 | HTTP 403，938 字节 |

## 技术路线结论

1. **去哪儿**：`touch.piao.qunar.com` 公开点评接口可稳定返回 JSON（景点 3821446453，866 条，10 条/页），正文全文，
   含日期、评分、产品名、commentId，作为主数据源。
2. **同程**：`m.ly.com` 移动端公开 JSON 接口可翻页（景点 229，97 条，20 条/页），正文全文，
   但无逐条星级，作为第二数据源。
3. **携程**：PC 站跳转验证页；移动端评论页自身使用的公开 JSON 接口 `getCommentCollapseList`
   可按页返回 50 条（平台显示 4264 条），匿名翻至第 61 页后返回空；本项目实采 2979 条，
   剩余部分未返回，未伪造。SSR 首屏仅 10 条，仅作校验。
4. **携程酒店**：移动端酒店详情页可读，含 1 条代表性点评、总分与点评总数，用于住宿评价样本。
5. **游记/攻略**：通过百度检索发现百家号、百度经验、搜狐等公开文章，正文可解析，作为攻略/游记数据。
6. **马蜂窝、Trip.com、Tripadvisor、Klook**：分别返回反爬挑战、验证页、403；不绕过，记录为失败原因。
7. **旧项目问题**：V2 只存 ≤120 字摘要（`original` 全空），60 页默认排序以 2015–2019 历史评论为主，
   同一评论跨页重复，页面还混入张家界等联游产品，导致“数量少、重复高、正文不完整、对象混杂”。
