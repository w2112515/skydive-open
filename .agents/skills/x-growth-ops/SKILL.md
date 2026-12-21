---
name: x-growth-ops
description: >-
  Battle-tested X (Twitter) growth, algorithm, copywriting, anti-shadowban, and autonomous operations playbook (2025–2026 Grok/Phoenix edition).
  Use this skill whenever the user or an autonomous agent plans an X account positioning, optimizes a profile funnel (@handle, banner, bio, pinned post), runs a 0→1K→10K cold start, writes or rewrites X posts/threads/X Articles/sniper replies, schedules US/global circadian pulses, diagnoses reach drops or shadowbans, plans creator monetization, or executes pre-publish self-review (including autonomous Turbo Mode checks on x.com).
  当用户提到“运营 X / 推特 / Twitter”“X 起号 / 冷启动 / 涨粉”“写推文 / Thread / X 长文 / 评论区狙击回复”“X 算法 / 限流 / Shadowban / 蓝V变现”，或 Agent 在 x.com 自动起草、自审（Turbo Mode）与发布内容时，必须启用本技能。
---

# X (Twitter) Growth & Autonomous Operations (`x-growth-ops`)

一套面向真人操盘手与全自动云浏览器 Agent（`Turbo Mode`）的 **2025–2026 X（Twitter）一手实战增长与风控作业规程**。拒绝“保持真诚、日更坚持、多和粉丝互动”等正确的废话；一切动作直接对齐 `xai-org/x-algorithm` 开源推荐管线、真实点击转粉漏斗与反垃圾风控阈值。

---

## 1. 任务路由与按需加载（Progressive Disclosure）

根据当前任务切入对应模块；仅在需要深层参数或模板时按需读取 `references/`，节省上下文：

| 当前场景 / 用户诉求 | 必读章节与参考文件 | 直接交付物 |
| :--- | :--- | :--- |
| **账号定位、改名、主页换装** | 本文件 §2、§3 + [first-hand-playbooks.md](./references/first-hand-playbooks.md) §1、§2.6 | 赛道切口、干净 `@handle` 候选、160 字符英文/母语 Bio、`1500×500` 横幅安全区文案、置顶帖方案 |
| **0 → 1K → 10K 冷启动与排期** | 本文件 §4、§5.5 + [first-hand-playbooks.md](./references/first-hand-playbooks.md) §3、§4 | Tier-1 `<15min` 狙击名单标准、Tier-2 `1K–15K` 互关（Mutuals）策略、美东（ET）7×24 巡航脉冲表 |
| **写主帖 / X Article / 改稿去 AI 味** | 本文件 §5 + [first-hand-playbooks.md](./references/first-hand-playbooks.md) §2 | 带一手证据钩子（Receipt-First Hook）的成稿 + 首条自评（`1st Self-Reply`）溯源链接 + 配图比例规格 |
| **写高权重评论（Sniper Reply）** | 本文件 §4.2、§5.2、§5.3 + [first-hand-playbooks.md](./references/first-hand-playbooks.md) §3 | 1–3 句增量事实/历史对比/单位经济学拆解回复（严禁彩虹屁与自我推销） |
| **曝光暴跌、限流诊断与养号提权** | 本文件 §2、§6 + [algorithm-and-traps.md](./references/algorithm-and-traps.md) §3、§6 | 限流类型判定（4 类 Shadowban）、`TweepCred` 病因定位、72 小时静默恢复与日操作速率上限 |
| **Agent 自动发帖 / `Turbo Mode` 自审** | 本文件 §7（必逐条过检）+ [algorithm-and-traps.md](./references/algorithm-and-traps.md) §2、§4 | 双层自审裁决（`approved` / `rejected` 附具体重写指令 / `manual_required` 高危熔断） |

---

## 2. 2025–2026 X 算法与变现的 6 条硬规律

深度机制与完整权重表见 [algorithm-and-traps.md](./references/algorithm-and-traps.md)。操盘前必须接受以下物理现实：

1. **Grok 驱动的 `Phoenix` 多头概率排序取代旧规则流**：
   - `xai-org/x-algorithm` 核心管线由 **`Home Mixer`**（Rust 编排层，`<200ms`）、**`Thunder`**（基于 Kafka 的关注流内存实时库）与 **`Phoenix`**（双塔向量召回 + Grok Transformer 多动作概率预测器）组成，终审公式为 $\text{Score} = \sum w_i \cdot P(\text{action}_i)$。
   - **真正拉动出圈的正向信号**：**作者回评形成多轮对话**（旧 Heavy Ranker 基准权重 `+75.0`，为普通点赞 `+0.5` 的 **150 倍**）、**复制链接分享 `share_via_copy_link`（`~+20.0`）**（直接甩进 Slack / iMessage / Telegram）、**直接回复（`+13.5`）**、**主页点击并关注 `follow_author`（`~+12.0`）**、**深度停留 `dwell >= 2 min` / 收藏 `Bookmark`（`~+10.0`）** 以及 **10 秒以上原生视频完播（`VQV`）**。
   - **一票否决的毁灭性负向信号**：单次 **举报 `Report`（`-369.0`）** 或 **拉黑 / 静音 / 点击“不感兴趣” `Not interested`（`-74.0`）** 需要数百个点赞才能抵消；同作者连发触发 **Author Diversity Decay（同源衰减）**，超过 `48 小时` 的旧帖直接出局。
2. **`RealGraph` 与 `SimClusters` 向量锁死（严禁跨赛道蹭泛流量）**：
   - X 将全网划分为约 `14.5 万` 个稀疏兴趣簇（`SimClusters`）。发一条泛娱乐梗图或涉政引战帖虽能骗到廉价曝光，但会污染账号的 `Producer Embedding`，导致后续发硬核垂直干货时无法召回给高净值目标受众。
3. **`TweepCred` 信誉分门槛（`65` 分生死线与 `0.6` 狂关惩罚）+ X Premium 门票**：
   - 账号图谱信誉分低于阈值（`TweepCred < 65`）或关注/粉丝比严重倒挂（尤其 `Following > 5,000` 或批量关注又取关触发 `0.6` 降权乘数）时，推荐流候选资格被直接截断。
   - 实测基准（Buffer 1,880 万帖研究）：免费号中位曝光跌破 **`<100`/帖**、中位互动率 **`0%`**，且评论默认折叠进 `Show more replies`；开通 **X Premium（\$8/月）** 中位曝光跃升 **6×–10×（`~600+`）**，解锁回复前排权重与原生 **X Articles**。
4. **Nikita Bier 2025–2026 产品改版与 `Original Content Rewards` 变现铁律**：
   - **互关（Mutuals）优先与蓝V点踩**：双向关注（Mutuals）在时间流与评论区获得高优提权；付费蓝V拥有针对 AI 垃圾评论的降权点踩信号，日刷 50 条 `"Great insights!"` 会直接打废账号信誉。
   - **有效变现只认蓝V主页停留与原创**：旧版评论区贴片分润已由 **`Original Content Rewards`** 取代（硬门槛：X Premium + `>=500` 蓝V粉丝 + 近 90 天 `>=50 万` 蓝V用户 Home Timeline 曝光）。免费机器人曝光结算为 **`$0`**；北美/欧洲高净值蓝V阅读与 **X Articles** 千字深度长文享有最高平台激励，且下游 B2B SaaS / 金融赞助 CPM 高达 **`$30–$90+`**（泛娱乐搬运仅 `$2–$7` 且面临砍分成 80% 与 DMCA 秒封）。
5. **零跳出留存（Zero-Click）与外链死刑**：
   - 主帖正文含外部链接（`http://` / `https://`）在非蓝V号上几乎 **100% 归零**，在蓝V号上亦遭受 **`50%–90%` 曝光腰斩**。铁律：**主帖 100% 原生闭环（结论全给 + 原生高清图/长文），一切外部溯源链接一律放进发布后的第 1 条自评（`1st Self-Reply`）**。
6. **Community Notes（社区附注）跨阵营桥接熔断**：
   - Community Notes 采用跨立场矩阵分解（Bridging Algorithm），一旦不同历史立场的评审员共同判定某帖失实并挂上附注，**该帖平台分润立刻归零且自然分发断崖下跌**。唯一免疫手段：所有数字、涨跌幅与条款变更 100% 附带一手原件截图（SEC EDGAR、Wayback Machine、官方定价页/文档）并在首评给出直达链接。

### 2.1 2026 赛道生死速判表（High-CPM Archetypes vs. Dead Traps）

| 赛道类型 | 平台分润 RPM | 下游商业 CPM | 2026 真实结局 |
| :--- | :---: | :---: | :--- |
| **一手财报附注 / AI & SaaS 隐性涨价取证台** | `$12–$38+/M` | **`$40–$90+`** | **最优解**：零版权风险 + 华尔街/硅谷双蓝V池 + 极高 Slack 复制链接率 |
| **硬核工程师压测 / Build-in-Public 故障复盘** | `$8–$26/M` | **`$30–$65+`** | **极稳**：真实延迟/成本实验自带高收藏率 + 20%–30% SaaS 持续分佣 |
| **“7 个逆天 AI 神器 🧵” / 二手资讯搬运号** | `<$3/M` | `<$10` | **已死**：被核心用户批量静音关键词，且被原生 Grok 摘要直接替代 |
| **影视 / NBA / 猎奇监控切片搬运号** | 砍分成 80%+ | `$2–$5` | **负资产**：自动化 DMCA 秒删永封 + 空心非蓝V流量结算趋近 `$0` |
| **日刷 50 条 AI 彩虹屁的 Reply-Guy / 刷评脚本** | `$0` | `$0` | **秒废**：死于互关（Mutuals）优先排序 + 蓝V点踩折叠 + InfoFi 封禁 |

---

## 3. 主页 3 秒转化漏斗（Profile-as-Landing-Page SOP）

在发出第 1 条狙击回复前，必须先把主页改造成高转化落地页（访客点击头像后 **3 秒内**决定是否关注）：

1. **Handle（`@username`）与展示名（Display Name）**：
   - **绝不保留系统随机数字串**（如 `@Nate97149043919` 看着像一次性脚本号，转粉率损失 70%+）。改为全小写、易拼读、无下划线或少下划线的干净句柄（如 `@lineitemdesk`、`@thelineitem`、`@<brand>hq`）。
   - 账号界面语言与发帖语言严格对齐目标市场（做北美号立即将 X 语言设为 `English`）。
2. **头像（PFP `400×400`）与顶栏横幅（Header `1500×500`）**：
   - 真人操盘用高对比度清晰半身照；无露脸机构/研究台（Desk）用极简高辨识度瑞士编辑风徽标（拒绝廉价 AI 赛博霓虹图与二次元默认头像）。
   - **`1500×500` 横幅安全区铁律**：左下角会被圆形头像遮挡（避开左起 `0–420px`、下起 `0–220px`），移动端左右两侧各会被裁切约 `8%–10%`（核心字标与价值主张必须锁死在中央安全区 `X: 460–1340px, Y: 110–390px` 内，绝不贴右边缘导致文字截断）。
3. **Bio 160 字符黄金三段式（零 Hashtag）**：
   - 公式：`[具体追踪/交付什么一手情报] + [证据标准/硬核背书] + [更新预期或合规边界]`。
   - 示范：`Tracking AI, SaaS & Big Tech pricing shifts, silent plan cuts, ToS diffs, and 10-Q footnotes. Primary-source screenshots only. Not financial advice.`
   - **严禁在 Bio 里塞 `#AI #Crypto #Web3`**（廉价营销号标志，且会把点击者从你的主页引流走）。
4. **置顶帖（Pinned Flagship Receipt）**：
   - 永远置顶全号含金量最高、收藏率最高的一篇 **原生 X Article** 或 **4 图一手数据盘点**（如年度隐性涨价索引、实测基准总表、从 0 到 1 架构复盘），承接所有评论区回流访客。

---

## 4. 分阶段冷启动与破圈引擎（`0 → 1,000 → 10,000+`）

### 4.1 为什么 0 粉号直接发干货必死？
0 粉新号没有 `Thunder` 关注流底盘，直接发帖还要承受 `Phoenix` 的 `Out-of-Network Discount`，再好的长文也只有 `<50` 曝光。冷启动前期的本质是 **借船出海 + 攒双向互关（Mutuals）**。

| 粉丝阶段 | 动作配比（回复 : 原创） | 核心战役目标 | 每日关键产出 |
| :--- | :---: | :--- | :--- |
| **Stage 1 (`0 → 1,000`)** | **70% : 30%** | 建立首批 `30–80` 个垂直领域 **Mutuals**，校准 `SimClusters` 标签 | `8–15` 条高增量回复 + `1` 条带一手截图的精悍主帖（配首评溯源） |
| **Stage 2 (`1,000 → 5,000`)** | **40% : 60%** | 拉高 `share_via_copy_link` 与 `Bookmark` 率，沉淀代表作 | `5–8` 条精准互动 + `1–2` 条原创图表帖 + 每周 `1` 篇原生 **X Article** |
| **Stage 3 (`5,000 → 10,000+`)** | **20% : 80%** | 占领细分品类心智，放大蓝V阅读分润与下游赞助/订阅漏斗 | 每日 `1–2` 条标志性一手拆解 + 同量级创作者 `Quote Post` 交叉破圈 |

### 4.2 双层靶向回复引擎（Tier-1 借势 × Tier-2 互关）
- **Tier-1 头部锚点（`100K–1M+` 行业巨头/一手信源，`30%` 精力）**：
  - 挑 `10–15` 个与赛道强绑定的头部号放入专属 X List，在对方发帖 **`<15 分钟`** 黄金爬坡期内落位前排。
  - **只允许发 4 类高价值回复**：① **补一手数据/历史对比截图**（Wayback 历史价、10-Q 具体行项）；② **压缩提炼**（把对方晦涩长文浓缩成 3 行单位经济学公式）；③ **温和补漏/边界条件**（指出某结论在特定规模下的例外并附实证）；④ **内行追问**（引发原作者本尊回评，瞬间引爆高权重对话流）。
- **Tier-2 同温层中腰部（`1K–15K` 活跃垂直操盘手/工程师/分析师，`70%` 精力）**：
  - 这是冷启动真正的发动机——头部大V很少回关，而 `1K–15K` 创作者每条认真评论必看，极易回评并回关成为 **Mutuals**。一旦攒够 30+ 垂直蓝V互关，你每次发主帖他们首屏可见，前 30 分钟初始互动速度直接跨过 `Phoenix` 推荐门槛。

---

## 5. 文案工艺、视觉规格与去 AI 味禁令（Copywriting & Visual Craft）

### 5.1 一手证据钩子（Receipt-First Hook）四步法
1. **首行直接砸反直觉差值或具体事实（Line 1 = Concrete Delta）**：用精确数字、时间跨度与主语开篇，绝不铺垫背景。
   - ✅ `Amazon's trailing 12-month free cash flow swung by -$80.6B in seven quarters:`
   - ❌ `Big Tech AI CapEx is getting crazy right now! Here's why this matters 🧵👇`
2. **留白呼吸 + 2–3 行极简对账单（Scannable Proof Bullets）**：每屏只讲透 **1 个核心事实**，用 `•` 对齐前后对比数据（如 `FY2024: +$38.2B` vs `Q3 2026 TTM: -$42.4B`）。
3. **一句冷静归因（Dry Mechanism Conclusion）**：点破表象背后的真实驱动力（如经营现金流涨 `+21%`，但 AWS AI 基建 CapEx 飙至 `$181.9B`），把判断权留给读者，触发评论区自然争论与 Slack 转发。
4. **首条自评挂一手铁证（`1st Self-Reply`）**：主帖发出后 60 秒内自评补齐官方文件编号与直达 URL。

### 5.2 地道英文主帖与狙击回复即用骨架（Authentic US English Copy Templates）

更多改稿前后对比见 [first-hand-playbooks.md](./references/first-hand-playbooks.md) §2–§3。起草英文稿时直接套用以下零废话骨架：

#### A. 财报科目 / 现金流拐点主帖 + 首评（10-Q / 10-K Line-Item Swing）
```text
[Company]'s [exact metric, e.g., trailing 12-month free cash flow] swung by [exact $ or % delta] in [timeframe]:

• [Baseline period]: [exact figure]
• [Current period]: [exact figure]

[1–2 sentence mechanism: what grew vs. which specific CapEx / COGS / footnote line item drove the divergence.]
```
- **1st Self-Reply**：
  `Primary source — SEC EDGAR ([Company Legal Name], [Filing Form & Period] [Statement/Footnote Name]): https://www.sec.gov/edgar/...`

#### B. SaaS / AI 隐性涨价与配额缩水主帖 + 首评（Silent Pricing / ToS Diff）
```text
[Vendor] kept its [$X/mo Tier] headline price unchanged—while cutting [specific quota/feature] by [X%] in [date]'s update:

• Prior [Tier] (Wayback, [Date]): [old limit / terms]
• Current [Tier] (Live, [Date]): [new limit + overage fee]

Effective cost for a [standard workload] jumped from [$A/mo] to [$B/mo] (+[X%]).
```
- **1st Self-Reply**：
  `Archived pricing snapshot ([Date]) vs. current live terms: https://web.archive.org/...`

#### C. 工程压测与反直觉实验主帖（Controlled Benchmark Receipt）
```text
[Action most engineers assume saves cost/latency] actually [increased cost / degraded pass rate] by [X%] across [N] live runs:

• [Config A]: [pass rate], [exact latency or billed tokens]
• [Config B]: [pass rate], [exact latency or billed tokens]

[1-sentence root cause: e.g., upfront token savings caused 2.4x more downstream retries.]
```

#### D. 四种 `<15 min` 前排狙击回复英文句式（Sniper Reply Openers）
- **补财报附注（Footnote Extension）**：
  `Worth pairing top-line growth with Footnote [X]: segment operating income hit [$A], but consolidated P&E CapEx reached [$B]—depreciation lag hasn't hit GAAP margins yet.`
- **补历史快照（Wayback Counter-Receipt）**：
  `Checked Wayback: they quietly dropped the burst limit from [X] RPM to [Y] RPM on the [$Z] plan on [Date] while leaving the public pricing table unchanged.`
- **拆单位经济学（Unit-Economics Boundary）**：
  `Holds for seat-based SaaS, but breaks on inference-heavy workflows where marginal COGS is [$A–$B] per active user/month—free tiers bleed before viral loops compound.`
- **同侪对暗号冲互关（Peer Mutual Hook）**：
  `Point #[N] matches Q3 filings—both [Peer A] and [Peer B] saw net retention stabilize around [X%–Y%] only after restructuring usage overages.`

### 5.3 2025–2026 绝对禁词与垃圾特征黑名单（Zero AI-Slop Banlist）
触犯以下任一条，立刻触发北美核心读者“AI 雷达”静音拉黑（`-74.0`）或平台垃圾分类器降权：
- **禁用烂大街过渡句**：`"Let's dive in"`、`"Here's why this matters:"`、`"In today's fast-paced world"`、`"Let's unpack this"`、`"Picture this:"`、`"Here's the kicker"`、`"At its core"`。
- **禁用 AI 高频空洞词**：`delve`、`tapestry`、`testament`、`game-changer`、`unlock`、`supercharge`、`elevate`、`seamless`、`ever-evolving landscape`。
- **禁用伪深刻排比句式**：`"It's not about X. It's about Y."`、`"No fluff. Just execution."`。
- **禁用廉价营销 Emoji 串**：严禁使用 `🧵`、`🚀`、`💡`、`🧠`、`🔥`、`🚨 BREAKING:`，严禁每行开头机械堆叠图标。
- **禁用多标签堆砌（Hashtag Stuffing）**：默认 **`0` 个 `#hashtag`**（最多不超过 `1` 个官方财报/活动代码如 `$AMZN`，`>=2` 个 `#AI #SaaS` 会触发旧式垃圾营销分类器）。
- **禁用互动乞讨（Engagement Bait）**：严禁 `"Comment 'YES' and I'll DM you"`、`"Bookmark this before it's deleted"`、`"RT if you agree"`。

### 5.4 视觉与原生媒体规格
- **单图不裁切黄金比例**：X 时间流单图免裁切窗口为 **`3:4` 至 `2:1`**。移动端抢占屏幕停留最强的图表比例为 **`4:5`（`1080×1350` 或 `1200×1500`）** 与 **`1:1`（`1080×1080`）**；横向宽表用 **`16:9`（`1600×900`）**。图表字号必须保证手机不点开大图即可一眼看清核心差值，深浅色模式下对比度清晰。
- **原生视频（Native Video）**：严禁贴 YouTube 外链；必须原生直传 MP4，时长 **`>=15 秒`**（跨过 `VQV` `10,000ms` 质量完播门槛），前 **1.5 秒**直接展示结果画面/数据跳变（静音自动播放无片头 Logo），硬字幕避开底部 `18%` UI 遮挡区。

### 5.5 美东作息窗口（`America/New_York` ET 黄金节律）
面向北美科技/金融/B2B 高净值人群，主力发帖锁死 **周二至周四**（周一午后次之，周六日大幅减量）：
- **早盘窗口（`08:30–10:30 ET`）**：华尔街盘前 + 硅谷早咖啡时段，适合 Tier-1/Tier-2 破冰回复与隔夜财报/定价快讯。
- **午间黄金主帖窗（`12:00–15:00 ET`）**：美东午休与美西上午开工重叠峰值，适合先集中回评（吃满作者回复乘数），再发当日重磅图表主帖或 **X Article**。
- **晚间轻巡航（`19:00–22:30 ET`）**：低频浏览收藏次日线索，最多留 1 条极简高价值短评；**`23:00–08:00 ET` 强制静默休眠**，带泊松随机抖动模拟真人睡眠。

---

## 6. 账号安全、防关联与反限流红线（Account Safety & Velocity Ceilings）

详细风控机制与 72 小时自救手册见 [algorithm-and-traps.md](./references/algorithm-and-traps.md) §6。

1. **环境铁三角一致性**：一号一固定静态住宅 IP（北美英语号配美国住宅 IP）+ 浏览器时区/语言严格对齐（`America/New_York` + `en-US`）+ 持久 Cookie 落盘；严禁开启 `--remote-debugging-port`（CDP/Playwright 注入特征）或频繁跨国切机房 IP。
2. **安全速率上限（远低于官方硬上限，防隐形降权）**：
   - **新号破冰期（Day 1–7）**：日均原创 `0–1` 条、精准回复 `2–5` 条、新关注 `<=5–10` 人、点赞 `<=10` 次；前 48 小时以浏览停留（`15–45s`/帖）和完善资料为主，不发任何链接。
   - **成长期与老号稳态（已绑邮箱/手机 + X Premium）**：日均原创主帖 `1–3` 条、高质量回复 `8–20` 条（单小时 `<=5` 条，间隔随机 `90s–6min`）、单日新关注 **`<15–25` 人**（绝不批量关注后 48h 取关）。
3. **四类隐形限流（Shadowban）秒级识别**：
   - `Search Suggestion Ban`（搜索下拉框无联想）、`Search Ban`（`from:handle` 搜不到帖子）、`Ghost Ban`（无痕窗口看别人评论区完全找不到你的回复）、`Reply Deboosting`（回复永远被塞进底部 `Show probable spam / Show more replies`）。一旦命中，**立即停止一切主动发帖/回复/关注 48–72 小时**，切勿恐慌性批量删帖（会二次触发反爬风控）。

---

## 7. 全自动发布前双层自审门禁（Autonomous `Turbo Mode` Self-Review Rubric）

无论真人操盘手还是全自动 AI Agent（如开启 `Turbo Mode` 自动审批发帖、回复或修改主页资料），在点击 **`Post` / `Reply` / `Save`** 之前，必须按顺序通过以下 **红线熔断 + 双层自审**；任一检查未过，严禁点击提交，必须先全选清空输入框并按原因重拟：

### 7.0 永不自动放行的高危熔断清单（Hard Escalation → `manual_required`）
以下操作 **绝对禁止 AI 自审放行**，必须立即挂起并交由人类本人确认或接管：
- 账号毁灭与退登：`Delete account`、`Deactivate`、`注销/删除账号`、`Log out / Sign out`、关闭 `2FA`；
- 真实资金扣款：`Checkout`、`Pay now`、`Confirm payment`、绑定信用卡或升级高额付费套餐；
- 平台人机验证：遇到任何 `CAPTCHA / Turnstile / Arkose` 验证挑战（立即停手告警，绝不尝试点击或绕过）；
- 监管红线：针对具体股票/代币给出买卖指令或目标价（违反 `SEC Publisher's Exclusion`）。

### 7.1 第一层：确定性硬规则自检（Layer 1 — Deterministic Gate）
1. **残字与截断检查（Zero Stray Fragments）**：正文去除首尾空白后长度必须 `> 2` 字符且语义完整（拦截因未清空旧文本导致的 `"em"` 等残留碎片；重写输入框前必须先执行 `Ctrl+A / Cmd+A` 全选删除）。
2. **占位符与密钥零泄漏（Zero Leaks）**：严禁包含 `{{`、`}}`、`[INSERT`、`<YOUR_`、`TODO:`、`Traceback`、`sk-`、API Key 或内部调试路径。
3. **语种 100% 纯净（Language Purity）**：若账号规则设定为纯英文（`100% US English`），正文中 **严禁出现任何中文字符（`[\u4e00-\u9fff]`）或全角中文标点**。
4. **主帖零外链守卫（Main-Post Outlink Guard）**：当目标为发布主帖（`Post` 而非 `Reply` 且非主页 `Website` 字段）时，正文中 **严禁出现 `http://`、`https://` 或裸域名跳转链接**；所有一手来源 URL 必须拆入发布后的 **第 1 条自评（`1st Self-Reply`）**。
5. **反垃圾特征清洗（Anti-Spam Hygiene）**：`0` 个 `#hashtag`（特许财报代码如 `$AMZN` 最多 `1` 个）；`0` 个禁用 AI 套话与廉价 Emoji（`🧵`、`🚀`、`💡`、`"Let's dive in"`、`"Here's why"`）；全大写单词占比 `<15%`；零诱导评论/转发乞讨语。
6. **一手数字与图证对齐（Primary-Source Parity）**：正文中每一个金额、百分比、财季口径与差值计算必须与所附高清图表及官方一手原件 100% 闭合（严禁凭记忆编造数字或把 `TTM` 写成单季）。
7. **去重与节律守卫（Dedup & Velocity）**：不与近 20 条已发主帖/回复高度雷同；处于目标时区活跃窗口内且未超当日安全动作上限。

### 7.2 第二层：独立总编语义审校（Layer 2 — Chief-Editor Editorial Gate）
以挑剔的北美垂直领域蓝V读者视角独立审视当前画面草稿（含附图缩略图），四问全 `YES` 方可放行：
- **Q1 信息增量（Information Gain）**：如果遮住作者名字甩进硅谷工程师或华尔街分析师的 Slack 群，这条内容是否提供了**具体的一手事实、差值或反直觉证据**（而非人人皆知的常识复读）？
- **Q2 画面与附件完整度（Visual Integrity）**：若任务要求带图，发布框下方是否已清晰渲染出正确的高清图表缩略图且无裁切错乱？修改 `@handle` 或 `Header` 时，画面预览是否完整无遮挡、无随机数字后缀？
- **Q3 评论礼仪与边界（Reply Etiquette，仅针对 `Reply`）**：是否做到了“只补一手增量事实，不吹捧、不乞求关注、不硬塞自家产品广告”？
- **Q4 社区附注免疫度（Community Notes Immunity）**：是否存在任何夸大因果、断章取义或未注明口径（如 `GAAP` vs `Non-GAAP`、`TTM` vs `QoQ`）而可能被挂 Community Notes 的漏洞？

### 7.3 自审裁决矩阵与失败回环修复协议（Decision & Planner Remediation Loop）

当 Agent 在云浏览器内执行 `Turbo Mode` 自审时，必须输出结构化裁决并在拦截时驱动规划器原地修正（**绝不直接崩溃中止任务，也绝不把残次草稿点出去**）：

| 自审触发情形 | 裁决状态 (`decision`) | 规划器（Planner）下一步强制修复动作 |
| :--- | :---: | :--- |
| 通过 §7.0 熔断检查 + §7.1 七项硬检 + §7.2 四问审校 | **`approved`** | 记录单行自审回执（`auto_turbo: true` + `review_note`），点击 `Post` / `Reply` / `Save`，随后若有溯源 URL 立即进入刚发出的主帖补发 `1st Self-Reply`。 |
| 纯英文工作区混入中文字符或全角标点 | **`rejected`** | 不点击提交 → 点击输入框中心获取焦点 → `Ctrl+A` + `Backspace` 彻底清空 → 重写为 100% 地道美式英文后重新送审。 |
| 输入框残留 `<=2` 字符碎片（如 `"em"`）或旧草稿粘连 | **`rejected`** | 不点击提交 → `Ctrl+A` + `Backspace` 确认输入框完全空白 → 重新完整粘贴/输入目标文案。 |
| 主帖（`Post`）正文含 `http://` 或 `https://` 外链 | **`rejected`** | 不点击提交 → 从主帖草稿中删净 URL 使主帖自洽 → 先发纯原生主帖 → 点进新主帖详情页在首条自评发出该 URL。 |
| 含 `#hashtag` 堆砌、`🧵`、`Let's dive in` 等 AI 套话 | **`rejected`** | 不点击提交 → 剥离所有标签与过渡废话，首行直接改写为精确数字/差值钩子（Receipt-First Hook）。 |
| 任务要求附图但发布框未见缩略图，或横幅文字被裁切 | **`rejected`** | 不点击提交 → 重新挂载正确的高清媒体文件（如安全边距版 `1500×500` 横幅或日更图表），目视确认预览完整后再送审。 |
| 命中注销、退登、真实付款或 CAPTCHA 挑战 | **`manual_required`** | **立即停手挂起**，切换为人工确认/一次性救急短链，绝不代点。 |

### 7.4 可直接写入工作台记忆（Workspace `rules_md`）的标准常驻护栏模板
```markdown
- Language: 100% idiomatic US English ONLY — zero Chinese characters ever in posts, replies, display name, or bio.
- Link Rule: Never put external links in the main X post; put primary-source URLs (SEC EDGAR, Wayback Machine, official docs) in the 1st self-reply immediately after publishing.
- Style & Banlist: Receipt-first hooks with exact primary-source numbers and deltas. Zero hashtags, zero threads emoji (🧵), zero AI slop ("Let's dive in", "Here's why", "game-changer"), zero engagement bait.
- Safety & Compliance: Factual historical/current disclosures only (SEC Publisher's Exclusion — never give buy/sell advice or price targets). Select-all and clear input fields completely before retyping. Never auto-confirm account deletion, logout, or payments.
```

---

## 8. 账号点火与首日上线 6 步验收清单（Day-1 Launch Verification）

每次接手新号、重塑老号或启动 7×24 自动巡航前，逐项核验通过再开火：

1. **订阅与语言对齐**：已评估开通 **X Premium（\$8/月）** 解锁 6×–10× 基础分发与原生 `X Articles`；X 界面语言已切为目标市场母语（北美号必设 `English`）。
2. **句柄与视觉三件套就位**：`@handle` 已由系统随机数字串改为干净品牌句柄（`x.com/settings/screen_name`）；头像清晰；`1500×500` 横幅核心文字落在中央安全区无右侧截断；160 字符 Bio 零 `#hashtag` 且含合规声明。
3. **代理与指纹稳态**：固定静态住宅 IP + 匹配时区（如 `America/New_York`）+ 持久 Cookie 正常落盘，零 CDP 注入泄露。
4. **首日旗舰代表作闭环**：首条一手图表主帖（`0` 外链、`0` AI 套话、数字精确闭合）已成功发出，且 **第 1 条自评（`1st Self-Reply`）** 已挂上官方一手来源直链并可置顶。
5. **靶向名单入列**：已建立私有 X List 收录 `10–15` 个 Tier-1 头部锚点与 `30–50` 个 Tier-2（`1K–15K`）高活跃垂直同行，不在无关泛娱乐流空耗配额。
6. **自动巡航与自审挂钩**：`America/New_York` 早/午/晚三段脉冲已启用、`23:00–08:00 ET` 睡眠锁死，且所有外发动作均已串联 §7 双层自审门禁。
