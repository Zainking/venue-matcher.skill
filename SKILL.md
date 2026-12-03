---
name: venue-matcher
description: 为论文或研究 idea 寻找匹配的投稿地点（会议 + 期刊）。按用户硬约束构建候选池（CCF A/B/C 期刊 + A/B 会议、排除 CCF-C 会议；SCI 口径为中科院 1-3 区，SJR 打底 + 逐刊 web 查询校正），经官网 CFP 深查、子领域命中比对、范文三重比对（scope/写法/贡献强度）两道闸口后，输出 Markdown 投稿匹配报告。当用户提到"找投稿会议/期刊、投稿地点、venue 匹配、选刊、投哪里"时使用。
---

# Venue Matcher

为论文/idea 匹配投稿地点。核心方法论：**CFP + 子领域命中 + 范文的三重比对**，外加贡献强度校准。

## 硬约束（不得临场修改）

1. CCF：rank A/B/C 的**期刊** + rank A/B 的**会议**。**CCF-C 会议一律排除**（用户硬规则）。
2. SCI：中科院分区 1-3 区口径。落地方式：SJR 打底圈定候选池 + 逐刊 web 查询中科院分区校正。校正失败时必须标注"分区未验证（SJR 口径）"，不得冒充已验证。
3. 深查数量：scope 粗筛后取 **top 15** 进入官网 CFP 深查。
4. 输出形态：**Markdown 报告为主**。
5. 截稿日期规则：
   - 优先展示未来 1-2 个月内的截稿
   - 更远的照常列出，标注"较远"
   - 两周内的标注"较紧"
   - **刚刚截止的不列**

## 工作流（六阶段）

### 输入收集
要求用户提供：标题、摘要、**逐条贡献点清单**（每条一句）、方法类型、关键词、实验证据描述（数据规模、评估方式）。贡献点必须逐条列出——后续命中比对按条进行。

### Stage 1 — 候选池构建
```bash
python3 scripts/build_pool.py --output pool.csv [--sjr-csv <path>]
```
- 调用 `~/.workbuddy/skills/ccf-paper-search/scripts/ccf_paper_search.py venues` 过滤 CCF 目录
- SJR：从 scimagojr.com 下载 CSV（或用 `--sjr-csv` 指定本地文件），按类目含 "Computer Science" 且 quartile ∈ {Q1,Q2,Q3} 过滤
- 合并去重 → `pool.csv`（含 `source` 列标注 ccf/sjr）

### Stage 2 — scope 粗筛 + 官网 CFP 深查
- 用候选池的名称与官方 scope/aims 与论文关键词匹配打分，取 **top 15**
- 逐个访问官网 Call for Papers 页面，提取：topics of interest、接受的贡献类型（empirical/system/survey/position）、截稿日期、页数限制、匿名政策、track 划分
- **反幻觉规则**：所有 venue 信息必须来自官网并记录 URL + 抓取日期；当年 CFP 未发布时标注"基于上一届"，绝不猜测

### Stage 3 — 子领域命中比对（闸口一）
- 论文贡献点**逐条**映射到该 venue 的 CFP topics
- 输出：命中子领域清单 + 未命中贡献点说明
- 一条都命不中 → 淘汰，报告写明淘汰原因供用户复核误杀

### Stage 4 — 范文检索与三重比对（闸口二）
- 在命中子领域下取该 venue **最近 2-3 届 proceedings**，选 3-5 篇范文
- 三重比对：
  1. **scope**：范文主题 ↔ CFP topics ↔ 我们论文的重叠度
  2. **写法**：范文结构与论证方式（可衔接 paper-aesthetics 归纳）
  3. **贡献强度**：范文实验规模/评估深度/claim 强度 vs 我们的证据
- 强度结论必须是"达到 / 接近 / 有差距"三档之一；"有差距"必须**具体到缺什么**（例："范文有跨 3 个数据集的外部验证，我们只有单数据集"），禁止空泛判断
- 强度差距大 → 降级为备选或淘汰，记录原因

### Stage 5 — 投稿匹配报告
按 `templates/report.md` 输出 Markdown：
- 首选/备选排序，每条含：命中 topics、范文链接、截稿日期（按截稿规则标注）、页数、贡献强度差距、风险点
- 每条标注"已验证（官网确认）/ 待验证"
- 附淘汰清单及原因
- 用户对推荐的否决反馈回写 `references/preferences.md`，后续排序尊重用户偏好

## 反幻觉硬规则

1. venue 信息必须有官网来源，记录 URL + 抓取日期
2. 区分"已验证 / 候选（待验证）"两种状态，报告中不得混淆
3. 贡献强度判断必须落到具体证据差距
4. 中科院分区校正以 web 查询结果为准并记录来源；查询失败明确标注"分区未验证（SJR 口径）"
5. 横截面数据（如 proceedings 论文统计）只陈述统计现象，不得推断动态因果叙事

## CLI 参考

```bash
# 构建候选池（CCF 过滤 + SJR 补充池，合并去重）
python3 scripts/build_pool.py --output pool.csv
# 用本地 SJR CSV（从 scimagojr.com/journalrank.php 下载）
python3 scripts/build_pool.py --output pool.csv --sjr-csv scimagojr.csv
# 只构建 CCF 部分，跳过 SJR
python3 scripts/build_pool.py --output pool.csv --no-sjr
```
