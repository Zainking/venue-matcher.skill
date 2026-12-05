---
name: venue-matcher
description: 为论文或研究 idea 寻找匹配的投稿地点（会议 + 期刊）并判定贡献强度能到哪个档位。按用户硬约束构建候选池（CCF A/B/C 期刊 + A/B 会议、排除 CCF-C 会议；SCI 口径为中科院 1-3 区，SJR 打底 + 逐刊 web 查询校正），经官网 CFP 深查、子领域命中比对、范文三重比对（scope/写法/贡献强度）两道闸口后，按范文对标产出分社区档位结论，输出 Markdown 投稿匹配报告。当用户提到"找投稿会议/期刊、投稿地点、venue 匹配、选刊、投哪里、这个能投什么档次/什么级别"时使用。
---

# Venue Matcher

为论文/idea 匹配投稿地点**并判定贡献强度档位**。核心方法论：**CFP + 子领域命中 + 范文的三重比对**，以范文对标定档。

> **判档硬规则（2026-12-05 用户指令，防复发）**：**主题命中只决定"能不能投"（闸口一）；范文对标 + 影响峰值才决定"配不配中"（闸口二）。** 禁止仅凭 scope/topics 命中就断言某 A 会。档位由论文**最强贡献的影响峰值**决定，不由短板决定——真正出彩的贡献（对人的影响或对学术界的影响足够大）可撑起高档；短板只记为风险点，不作为降级理由。纠正虚高的抓手是严格核实撑档贡献确为影响级别且有实证支撑，而非机械卡短板。档位是相对某学术共同体的属性，按 venue 分社区给出，不做单一全局标签。判档唯一标准见 `references/tier-calibration.md`。
> **独立性（用户硬指令）**：本 skill 独立给出投稿档位纠正，目标是比 idea generation 的评级更准。不读取、不引用、不修改 idea generation（daily-research-ideas）的评级或流程；它评它的，本 skill 评本 skill 的；不与上游评级对齐，也不介入 idea 是否入选等生成决策。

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

### Stage 4 — 范文检索与三重比对（闸口二，兼定档）
- 在命中子领域下取该 venue **最近 2-3 届 proceedings**（期刊近 1-2 年），选 3-5 篇范文；记录 URL + 抓取日期，找不到高度相似范文时如实说明、不硬凑
- 三重比对：
  1. **scope**：范文主题 ↔ CFP topics ↔ 我们论文的重叠度
  2. **写法**：范文结构与论证方式（可衔接 paper-aesthetics 归纳）
  3. **贡献强度**：按 `references/tier-calibration.md` §2.1 的五维（D1 贡献类型 / D2 机制解释 / D3 人的落点 / D4 证据与识别 / D5 谱系增量）逐项对比范文
- 找出论文的**影响峰值**（最强的一条贡献，落到"对人的 lived-state 改变 P(Δ)×ΔS"或"对学术界理解的推进"之一，且有实证支撑），判断它在该 venue 范文核心贡献中的位置。"场景真实/数据量大/主题命中"不是影响级证据，不得作为撑档理由
- 档位结论三档制（**唯一标准见 `references/tier-calibration.md`**）：`达到`（影响峰值达到/超过范文核心贡献→首选，短板记为风险点不降级）/ `接近`（影响峰值接近但略弱，1-2 项可补→备选，写明补什么）/ `有差距`（**无任何贡献的影响峰值达到范文核心贡献**，最强的也只是现象/规模/场景→降级淘汰）
- 结论必须**具体到影响证据**（例："撑档贡献使人均等待 241s→440s，n=61k；CSCW 范文核心贡献是概念建构/人的经验，本条只到增量测量"），禁止空泛判断；短板只写进风险点，不写成降级理由
- **分社区判档**：对每个深查 venue 单独给档（同一 idea 在 CSCW 是 C、在 TR-C 是 B 属正常），写入报告"分社区档位表"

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
