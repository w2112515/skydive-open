# v1.6 深度拆解（切片 02）：Clean-Room 内容编排、线程延迟首评、黄金时间槽队列与 Agent 接口架构规范

> **作者**：`neon-postiz`（Gemini 4 Neon）
> **状态**：v1.6 架构蓝图研究（Clean-Room 规范，未修改 `src/`）
> **关联基线**：[AGENTS.md](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/AGENTS.md)、[direction.md](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/docs/direction.md)、[x-growth-ops/SKILL.md](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/.agents/skills/x-growth-ops/SKILL.md)、[tasks.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/tasks.py)、[scheduler.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/scheduler.py)、[media_router.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/media_router.py)、[workspace.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/workspace.py)、[mcp_server.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/mcp_server.py)

---

## 0. 合规防火墙声明与调研样本矩阵

### 0.1 严格 AGPL-3.0 Clean-Room 隔离声明
- 所有外部调研仓库均仅克隆于已被 `.gitignore` 忽略的 `.state/teardown-repos/postiz-slice/` 目录，严禁进入 Git 跟踪或生产代码树。
- 针对 **`gitroomhq/postiz-app`（AGPL-3.0）** 执行严格 Clean-Room 架构研究：仅在概念层面拆解其产品工作流、失败恢复状态机、时间槽算法语义与 Agent 交互模型；**本文档及后续任何 `src/` 实现中绝不复制、改写或直译其任何一行源码、正则表达式、SQL/Prisma 语法、DTO 定义或 CSS 样式**。
- 同步引入 4 个宽松许可（Apache-2.0 / MIT）的社媒队列与调度开源仓库进行横向对照，以验证在无 Temporal 重集群约束下，单机 SQLite WAL + 异步队列如何实现同等甚至更高的发布幂等性与用户体验。

### 0.2 调研样本与许可对比表

| 仓库 | 许可 | 技术栈与定位 | 核心可借鉴架构概念 | 核心短板 / 与 Skydive 差异 |
| :--- | :---: | :--- | :--- | :--- |
| **`gitroomhq/postiz-app`**（44.2k★） | **AGPL-3.0**（严格 Clean-Room） | NestJS + PostgreSQL + Temporal + Mastra MCP（30+ 渠道） | 链式父子帖 + 单节点延迟自评；`Arm → Witness → Finalize` 三阶段防双发握手；未确认态（Unconfirmed）绝不盲重发；`postingTimes` 轮询找空档；按渠道动态拉取规则与 JSON Schema；MCP Apps 内联交互卡片 | 强依赖 OAuth 官方 API、Temporal 集群与 Redis；不覆盖国内围墙花园（小红书/抖音/视频号）；无主帖外链软拦截预警；其 MCP 侧暴露了 27 个细粒度工具导致 Agent 频繁串行查表 |
| **`coollabsio/shoutrrr`**（579★） | **Apache-2.0** | Laravel + React + SQL 队列 + MCP | **段落级智能分片** + **逐段持久化远端 ID 断点续传**（线程中途崩溃只补发剩余段）；**单咽喉预检（Single-Choke Precheck）** 统一拦截 UI/API/定时/MCP 四个入口；**滚动 10 空档（Count-Based Runway）+ DST 正确墙钟解析**；**24h 幂等键 + 10m 租约回收**；发布状态向父帖汇总（`published` / `partial` / `failed`） | 仍面向纯 API 平台，且其 MCP 服务器暴露 53 个工具（过于碎片化，需聚合收敛） |
| **`clawnify/OpenPost`**（14★） | **MIT** | Preact + Hono + D1/SQLite | **乐观锁抢占（CAS 递增 `attempts`）防并发双发**；区分 `published` / `processing`（已受理待平台转码）/ `failed` 三态；独立 `recheck` 阶梯轮询（`60s → 120s → 300s → 900s → 1800s`）避免在 Web 请求内死等；前后端共享单一平台能力真相表 | 不支持线程与延迟自评；依赖云托管外部队列回调 |
| **`CodesbyFebin/Open-Post`**（6★） | **MIT** | 单进程 Node + SQLite WAL（零 Redis/Temporal） | 极简单进程轮询调度器 + `inFlight` 内存护栏 + 指数退避重试 + 渠道级增量去重（已成功渠道在重试时直接跳过）；常青（Evergreen）选题按使用次数最少的轮换填槽 | 缺少线程父子链、缺少崩溃后未确认态恢复保护、无字符加权计量 |
| **`ShadowSlayer03/Post4U`**（124★） | **MIT** | FastAPI + APScheduler + MongoDB | 多平台分发时仅将失败平台列表传入下一次延迟重试任务，避免成功平台重复投递 | 仅纯内存参数传递失败列表、无数据库级幂等锁、无线程与首评建模 |

---

## 1. Clean-Room 产品与状态机拆解：四大核心难题

以下分析完全采用抽象架构语言与概念状态机，总结行业最佳实践并指出其在 Skydive 零 CDP 视觉引擎上的真实适配约束。

### 1.1 线程（Thread）与延迟自评（Delayed 1st Self-Reply）编排与防双发幂等性

#### 问题本质
在 2025–2026 的 X 算法（`Phoenix`）及 LinkedIn/Reddit/小红书流量机制下，**高转化内容不再是一条孤立文本，而是一个有序依赖图（Ordered Chain）**：
- **节点 0（主帖 / Root）**：0 外链（X/小红书等防外链降权）、附带高清图表/原生视频或长文主体；
- **节点 1..K（线程正文续写）**：可选的即时连发线程段（如 X/Threads 的 `#2..#N`，每段可带独立配图）；
- **节点 K+1（延迟溯源首评 / Auto-Plug Self-Reply）**：在主帖（或线程末段）真正落地并拿到平台真实状态链接/ID 后，延迟 `+60s` / `+180s`（或按热度阈值触发）自动挂上第一条自评（放置 SEC EDGAR / Wayback / 官网溯源外链或引导置顶）。

#### Clean-Room 行业状态机对比
综合拆解 `postiz-app`（Temporal 耐久工作流）与 `shoutrrr` / `OpenPost`（SQL 事务队列）后，可提炼出防止**“主帖已发出去却被误判失败，重试导致主页出现两条一模一样主帖”**的 **五条黄金工程法则**：

1. **链式模型（Group + Batch + Parent Pointer + Delay）**：
   - 一次跨平台多渠道发布产生一个 **批次号（`batch_id`）**，便于编辑一条内容时联动加载同批次其他账号的定制版本；
   - 单个账号的一组主帖 + 线程 + 自评共享一个 **内容组号（`group_id`）**，通过顺序号（`seq_index`）与前驱节点外键（`parent_item_id`）构成单链表，每个非根节点携带独立的 **`delay_seconds`**（支持秒级/分钟级延迟，以及可选随机抖动）；
   - **关键行为分叉**：不同平台对子节点的语义不同——在 X 上子节点是回复上一节点的连续线程（`reply_to = prev_node_id`）；在 LinkedIn / Reddit / 小红书 / 视频号上，子节点通常是挂在根节点下方的顶层评论（`reply_to = root_node_id`），且 LinkedIn 评论不支持带图（必须纯文本）。

2. **绝不对不可逆发布动作开启底层盲目自动重试**：
   - `postiz-app` 与 `shoutrrr` 殊途同归：对实际执行“发帖/发评”的 Worker 任务将底层队列自动重试次数严格设为 **`1`**（禁止队列框架自动重放）。所有重试决策必须收归上层状态机，基于精确错误分类与已落盘进度执行。

3. **不可逆提交的 `Arm → Witness → Execute` 三步防重与“未知结果熔断（Unconfirmed）”**：
   - 绝大多数社交平台（X、LinkedIn、小红书、抖音等）**不提供服务端幂等键（Idempotency-Key）**。一旦请求发出后在等响应时发生超时、进程 OOM 或浏览器崩溃，系统根本无法凭本地异常判断对方是否已落库。
   - 行业成熟做法分为两路：
     - **A. 支持只读反查的平台（如 Reddit 提交列表、或 Skydive 的零 CDP 浏览器打开个人主页最新一条核验）**：在真正点击提交前先落盘 **`armed_at` 意图标记与正文指纹**；若进程中断，恢复阶段先执行**只读核验**（检查个人主页在 `armed_at - 60s` 之后是否已出现同指纹帖子），找到则直接回填 `release_url` 并推进到下一子节点，**绝不二次发帖**；
     - **B. 无法低成本反查的纯 API 场景**：在发送前由状态机先持久化 `attempting → confirmed` 见证状态；若执行阶段无响应超时，直接转入 **`unconfirmed`（待人工核实）终态**并告警“平台可能已发布，请先核查账号再决定是否重发”，严禁后台巡检把该帖自动拉回队列重发。

4. **逐节点落盘 Checkpoint + 部分失败断点续跑（Partial Resume）**：
   - 每次主帖（`seq=0`）一旦发布成功并拿到真实 URL/ID，**立刻独立提交数据库事务**（记录 `status = published`、`release_id`、`release_url`、`published_at`），再进入后续通知、Webhook 或子节点延迟等待；
   - 当主帖成功但延迟自评（`seq=1`）撞上 429 限流、登录失效或人机验证（CAPTCHA）时：
     - 整组（Group）状态聚合为 **`partial_published`（主帖已活，后续节点待恢复）**；
     - 主帖节点保持不可变 `published` 终态；
     - 操作员点击“重试”或解除救急验证后，调度器只跳过所有 `published` 节点，读取主帖已固化的 `release_url` / `release_id`，**精确从失败的子节点继续执行**。

5. **跨节点延迟与占位符回填（Deferred Reference Interpolation）**：
   - 某些工作流允许在 A 平台自评或 B 平台交叉分发中引用主帖落地后的真实链接（类似 `{{root.release_url}}`），因此文本渲染与动态链接替换必须发生在**该子节点即将执行前**而非草稿创建时。
   - **重要工程警示（针对 Skydive 零 CDP 云浏览器）**：在 Temporal 里 `sleep(60s)` 几乎零成本，但在 Skydive 的 `Camoufox` 容器集群里，**绝对不能让一个活跃云浏览器槽位白白空转休眠 3 分钟等待延迟自评！**
     - 短延迟（如 `≤ 45s` 且当前活跃槽位充裕，或复用 `Workspace` 热租约 `warm_lease`）：可在同一 `Camoufox` 会话内直接自然浏览/停留数秒后进入刚发布的主帖详情页发首评（且免去一次冷启动）；
     - 中长延迟（`> 45s`，如 `+60s`、`+180s`、`+15m` 溯源首评）：主帖完成并拿到真实 `release_url` 后，立刻释放浏览器槽位并向 `tasks` 写入一条带 **`not_before_ts = now + delay_s + jitter`** 的轻量续跑子任务，待到点后再唤醒工位直达 `release_url` 补发首评，实现 **0 槽位空转占用**。

#### 双轨发布失败恢复状态机图

```mermaid
stateDiagram-v2
    [*] --> draft: 保存草稿
    draft --> queued: 排期 / 加入下一空档 / 立即发布
    queued --> precheck_blocked: 发布前单咽喉预检失败
    precheck_blocked --> draft: 修正文案或媒体
    queued --> dispatching: 调度器原子抢占 (CAS)

    state dispatching {
        [*] --> media_staging: 直链校验 / EphemeralPipe 去元数据
        media_staging --> armed: 写入意图指纹 armed_at
        armed --> executing: DirectAPI 或 Camoufox 物理执行
        executing --> processing_async: 平台返回异步转码中 (TikTok/视频号等)
        processing_async --> processing_async: 阶梯只读轮询 (15s->30s->60s->300s)
        executing --> awaiting_rescue: 命中验证码/登录态失效 (冰封槽位)
        awaiting_rescue --> executing: 人工短链解决后恢复
    }

    dispatching --> unconfirmed: 执行超时/进程中断且反查未决
    unconfirmed --> published: 人工/只读主页巡检确认已上线
    unconfirmed --> queued: 确认未上线后显式重新排入

    dispatching --> published: 本节点拿到真实 release_url (落盘锁定)
    dispatching --> retry_wait: 可重试错误 (429/5xx/短暂风控)
    retry_wait --> dispatching: 冷却到期 (not_before_ts)
    dispatching --> failed: 不可重试错误 / 超过最大次数

    published --> child_waiting: 存在后续线程或延迟首评节点
    child_waiting --> queued: 触发下一子节点 (携带 parent release_url + delay_s)
    published --> [*]: 整组所有节点均 published (组态=published)
    failed --> [*]: 若主帖已活则组态=partial, 否则=failed
```

---

### 1.2 黄金时间槽队列（Evergreen / Natural Time Slots）与时区日历

#### 行业两种主流实现与各自陷阱
通过对比 `postiz-app` 与 `shoutrrr` / `Open-Post` 的槽位算法，可以清晰看到一个极易踩中的工程大坑——**夏令时（DST）偏移漂移**：

1. **UTC 分钟数静态存储的陷阱（`postiz-app` 早期/现行做法）**：
   - 将每个渠道的习惯发布时间存为“距离 UTC 零点的分钟数数组”（例如 `[{time: 120}, {time: 400}, {time: 700}]`），前端用当前浏览器的 `utcOffset()` 折算存入。
   - **致命缺陷**：① 无法按星期几（Weekday）差异化设置（例如 `x-growth-ops` 明确要求北美主力发帖锁死 **周二至周四**，周末大幅减量）；② 一旦进入北美夏令时切换（EST `UTC-5` ↔ EDT `UTC-4`），固定 UTC 分钟数会导致原本设定的 `08:45 ET` 整体漂移 1 小时；③ 固定整点准秒发布（`08:45:00`）在强风控平台易形成机器节律指纹。

2. **墙钟（Wall-Clock）+ IANA 时区 + 计数型滚动跑道（`shoutrrr` 最佳范式）**：
   - 将时间槽按 **`(weekday 0..6, local_hour 0..23, local_minute 0..59)`** 存储，并绑定明确的 **IANA 时区名（`America/New_York`、`Asia/Shanghai` 等）**；
   - 解析“下一可用空档”时，按天在目标时区下构造本地时间再转 UTC，天然 **100% DST 正确**；
   - 采用**计数型滚动跑道（Count-Based Runway，如永远展示未来 10 个空闲槽位，硬上限向后扫描 90 天）**，避免每周只发 2 帖的账号在固定 7 天视图里几乎看不到空槽；
   - **已占用判定升级**：为支持拟人随机抖动（`±jitter_m`），不能仅用 `scheduled_at == exact_slot_utc` 精确秒级相等判重（因为一旦槽位加了 `+7m` 抖动，精确相等会失效导致同一槽位被重复分配两次！）。正确做法是在内容组行上显式记录 **`slot_key = "<profile>:<YYYY-MM-DD>:<slot_id>"`** 并建立局部唯一索引，既保证了“一个槽位只装一条内容”，又允许真实触发时间戳 `scheduled_at = slot_wall_utc + random_jitter_s` 保持自然人类抖动。

3. **Skydive 专属增强：错峰 + 抖动 + 作息护栏三层叠加**：
   - **账号级黄金时间槽模板**：按平台与目标市场预设一键模板：
     - `x_us_east_growth`（`America/New_York`）：周二–周四 `08:45` / `12:30` / `19:15`，周一 `12:30` / `19:15`，周五 `09:00` / `13:00`，周六日仅保留 `11:00`（可选关闭），每槽默认人类抖动 `jitter_min = 12`（即 `±12m` 截断高斯/三角分布）；
     - `cn_evening_prime`（`Asia/Shanghai`）：小红书/抖音/视频号 `12:15`、`18:30`、`21:00`（`±15m` 抖动）；
   - **多号矩阵自动反齐射**：当同一租户给 5 个同平台账号同时点击“加入下一空档”时，槽位分配器自动附加跨号错峰约束（同租户×同站点任意两条排期内容至少间隔 `min_site_gap_s = 180s..600s`），彻底杜绝矩阵同秒齐射触发团伙风控；
   - **重复/常青（Evergreen）安全防“连发机枪”保护**：借鉴 `postiz-app` 的 `reanchorInterval` 思想——若一条循环/常青内容因机器停机错过了超过 2 小时（`REANCHOR_GRACE_S = 7200`）的历史触发锚点，重启后**绝不补发过去漏掉的所有周期**，而是直接滚算至下一个未来合法周期；普通一次性排期内容若过期超过可容忍窗口（如 `missed_after_s = 7200`），则标记为 `missed` 由人工确认改期，防止在半夜凌晨 3 点补发早盘财报帖。

---

### 1.3 全平台发前护栏（Guardrails）、精准字数计量与实时预览架构

#### 为什么必须做“单咽喉统一预检（Single-Choke Precheck）”？
我们在 `@lineitemnotes` 实测中出现过 **59 次 Turbo 自审拦截**，根源之一是：文案起草、表单提交、后台定时任务和 MCP 调用之间缺乏一套**前后端与多入口共享的确定性预检规则引擎**——在 Composer 里没亮红灯，结果冷启动了一个 Camoufox 容器、跑了 10 步点击打字、花了几千 Token，直到点击 `Post` 前一刻才被 `review_outbound_with_turbo` 拦截（主帖含外链、混入中文、超字数、缺图等）。

借鉴 `shoutrrr`（`PublishPrecheck` + `PostReadiness`）与 `OpenPost`（`shared/platforms.ts` 单真相表）以及 `postiz-app`（`validatePosts` + `twitter-text` 加权计数），Skydive 必须将所有平台规则收敛为一个**纯 Python 零外部依赖的单真相模块（如 `src/sky/publish_guardrails.py`）**，同时驱动：
1. 前端 Composer 的**实时徽章/红绿灯与模拟预览**（毫秒级校验 API 或同构规则下发）；
2. `enqueue / schedule / publish_now` 写接口的**入队门禁**（硬错误拒收，返回可修复的结构化诊断；软警告允许显式 `acknowledge_warnings` 或一键自动拆分到首评）；
3. `SkyServiceEngine` 真正拉起 `Camoufox` 容器或调 `DirectPlatformPublisher` 前的**零 Token 最后防线**（0 容器、0 LLM Token 拦截注定失败的投稿）。

#### 多平台核心计量与护栏规范矩阵

| 平台 (`site`) | 标题 / 正文计量口径 | 字符上限 | 媒体硬约束与推荐比例 | 外链与风控专项护栏 | 线程 / 首评语义 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`x.com`（免费号）** | **X Weighted Length v3**：ASCII/拉丁 `=1`，CJK/全角/Emoji `=2`，任意有效 URL 固定计 **`23`** | 主帖/每段 **`280`** 加权字符 | 单帖最多 **4 图** 或 **1 视频** 或 **1 GIF**（严禁图/视频/GIF 混装）；单图免裁切窗 **`3:4`–`2:1`**（黄金图表 `4:5` / `1:1` / `16:9`）；视频比例 **`1:3`–`3:1`**、时长 `<=140s`、体积 `<=512MB` | **主帖外链强警告/默认拦截**（提示一键“移入 `+60s` 溯源首评”）；`#hashtag >= 2` 警告；`$CASHTAG > 1` 报错；AI 禁词/残留碎片/语种纯净校验（直通 `x-growth-ops §7.1`） | 节点 `#2..#N` 为连发线程（`reply_to = prev`）；可指定最后或首个自评带 `delay_s`（如 `+60s`） |
| **`x.com`（Premium / Article）** | 普通长帖同 Weighted Length；Article 为长文块计数 | 长帖 **`4,000`**（Premium 最高 25,000，常规策略锁 4,000）；Article **`100,000`** | Article 仅支持图片（封面 + 正文插图），不支持视频；草稿态 Article 不允许挂回复子节点 | 长帖同样触发主帖外链警告；Article 允许文内引链但仍提醒核查一手口径 | 支持主帖 + 延迟首评；Article 仅发布后可挂首评 |
| **`reddit.com`** | Unicode 字符数（`len(str)`） | 标题 **`300`**（必填）；正文自帖 **`40,000`**（API 常用安全阈值 `10,000`） | `media` 帖仅 1 个文件（或多图 Gallery）；视频需封面缩略图；`self`/`link`/`media` 三选一由目标 `r/<sub>` 规则决定 | 必填 `subreddit`（规范化去掉前导 `/r/`）；检测 `flair` 必填要求；**硬防营销自吹**（命中 `evaluate_promo_policy` 给出红灯警告） | 子节点均为挂在主帖下的首评（`reply_to = root`，如补源码/测试细节） |
| **`linkedin.com`** | UTF-16 / Unicode 字符数（转义字符不计超长但需提前留余量） | 正文 **`3,000`**；评论 **`1,250`** | 视频限 **1** 个（且不可混图）；图片最多 **9–20** 张（PDF 轮播须 `>=2` 图无视频）；**评论严禁带图** | 主帖含外链触发软降权提示（建议移入 `+60s` 首评）；纯文本含首链接时可选自动预览卡 | 线程段自动折叠或仅首节点为主帖，后续节点转为**纯文本首评**（`reply_to = root`） |
| **`xiaohongshu.com`（小红书）** | 标题按字符数（中英文均计 1，实测平台限制 20 字）；正文按字符数 | 标题 **`<= 20`**（必填）；正文 **`<= 1,000`** | 图文 **`1–18`** 张（建议 `3:4` 竖图 `1080×1440` 或 `1:1`，**必须有图或视频，严禁纯文本**）；视频限 1 个（建议 `9:16` 或 `3:4`） | **严禁导流外链/微信号/二维码**（硬拦截，防止直接封号）；违禁极限词预警；触发 `EphemeralBrowserPipe` 同平台原片 SHA-256 唯一锁 | 节点 `#1` 为**作者置顶首评**（延迟 `+60s..+180s` 补充讨论引导/攻略补充，严禁留外链） |
| **`channels.weixin.qq.com`（视频号）** | 短标题与描述分别计数 | **短标题 `6–16` 字（黄金 `7–15` 字，不含特殊符号）**；正文描述 **`<= 1,000`** | **必须含 1 个原生视频**（MP4/H.264，竖屏 `9:16` 或横屏 `16:9`），封面必选 | 短标题禁标点/Emoji 违规字符；禁站外导流链接；同平台原片 SHA-256 唯一锁 | 子节点为视频发出后作者补充首评（引导互动/挂载合集说明） |
| **`douyin.com`（抖音）** | 标题与作品描述分离计数 | 标题 **`<= 30`**；正文描述 **`<= 1,000`**（含 `#话题 <= 5`） | 必须含视频（1 个）或图文（`2–35` 张）；严禁图视频混传 | 禁站外网址/导流联系方式；同平台原片 SHA-256 唯一锁 | 作者首评延迟 `+60s` 补互动问题 |

#### 交叉发布变体（Cross-Posting Variations）数据模型
借鉴 `shoutrrr`（Base Draft + Per-Target Override）与 `OpenPost`（`channel_content` 继承 `posts.content`）的极简范式，避免 `postiz-app` 中每次改稿都要在前端维护“全局 vs 内部独立副本”两套复杂同步状态：
- **基础稿（Canonical Base Draft）**：保存共享的正文段落数组、默认媒体列表与默认首评；
- **按账号覆盖层（Per-Profile Override）**：每个目标账号的 `publish_items` 默认继承基础稿，一旦用户或 AI 针对 X / Reddit / 小红书 做了差异化改写（如 X 精简到 260 字符 + 首评放链接；小红书补 18 字标题 + 3:4 封面；LinkedIn 展开为 1,200 字长观察），仅在该账号记录上写入 `override_segments_json` 与 `platform_settings_json`；
- **跨账号正交人设校验**：结合 Skydive 已有的 `account_roster.voice_card_json`（五轴正交声卡），同一租户向同平台多个账号批量排期时，预检层检查文本相似度（如 Jaccard / MinHash `> 0.72` 发出同质化警告），防止多号矩阵发完全一致的文案撞 `SSCD` / 重复垃圾检测。

---

### 1.4 Agent / MCP 接口收敛：破解“27/53 个碎片工具”反模式

#### 行业反模式实证
在深度拆解 `postiz-app` 与 `shoutrrr` 的 MCP 实现时，发现了一个共同痛点：
- **`postiz-app` 的 MCP 服务（`tool.list.ts`）暴露了 27 个工具**：Agent 要发一条带图定时帖，必须按顺序调 `integrationListTool` → `integrationSchema` → `integrationTriggerTool`（查 subreddit/flair ID）→ `uploadFromUrlTool` → `mediaStatusTool`（反复轮询）→ `findSlot` → `integrationSchedulePostTool` → 若要改时间再调 `postDateTool` → 查数据再调 `postsListTool` + `postAnalyticsTool`。单次意图往往消耗 **6–10 轮 LLM 往返**，且 27 个工具的 JSON Schema 在每轮对话里白白吃掉数千 Prompt Token！
- **`shoutrrr` 的 MCP 服务（`ShoutrrrServer.php`）更是膨胀到了 53 个工具**，虽然它在单工具安全设计上非常优秀（**`idempotency_key` 防重放**、**写前返回完整 `readiness` 诊断块**、**不可逆动作要求 `confirm=true`**、**防评论区 Prompt Injection 警示**），但 53 个工具对通用编码 Agent（Claude Code / Codex / Cursor / DSH）来说认知负荷过高。

#### Skydive 精炼 MCP 设计原则（仅新增 2 个高杠杆复合工具，总工具数保持精简）
Skydive 当前 `src/sky/mcp_server.py` 已有 15 个高杠杆任务级工具。为了将“完整内容排期、线程与延迟首评、黄金时间槽、发前预检与战果查询”无缝暴露给外部 AI Agent，**绝不新增 15–20 个增删改查碎工具**，而是收敛为 **2 个正交复合工具**（遵循 `action` 多态路由 + 服务端预检闭合 + 幂等键 + 零轮询阻塞）：

1. **`sky_publish_studio`**（内容编排、预检、入槽与管理合一）：
   - `action = "inspect_context"`：**1 次调用**返回当前租户的所有可用账号、各账号绑定平台的能力上限/规则摘要、当前黄金时间槽配置与**未来 5 个推荐空闲槽位**、以及当日已用动作配额（直接替代 `postiz` 的 4 次前置查询！）；
   - `action = "preflight"`：传入草稿（主帖 + 线程 + 延迟首评 + 媒体 URL/本地附件 + 目标账号列表），**0 副作用、0 容器、0 LLM Token** 立即返回精确的 `readiness`（字符加权长度、外链警告、自动拆评建议、媒体比例/去重锁检查、是否需要人工确认）；
   - `action = "compose_and_schedule"`：**1 次原子调用**完成草稿创建 + 预检 + 媒体校验 + 排期（支持 `mode = "draft" | "next_slot" | "schedule_at" | "publish_now"`，可选 `auto_split_outlink_to_first_reply = true` 自动把主帖 URL 抽进 `+60s` 首评），强制接受 `idempotency_key`（24h 防重试双发）；当 `mode = "publish_now"` 时，可配合 `wait_seconds` 复用 Skydive 现有的服务端阻塞等待，快路径一次返回真实 `release_url` 或 `rescue_url`；
   - `action = "mutate"`：按 `group_id` 更新未发布稿件的内容/附件/时间/状态、触发局部重试（`retry_failed_nodes`，永不重发已上线主帖）或取消/删除；
   - `action = "slots_config"`：读取或更新某账号/平台的周期黄金时间槽与人类抖动配置。

2. **`sky_publish_ledger`**（队列日历视图、状态追踪与 T+2h/T+24h 战果拉取合一）：
   - `action = "calendar"`：按日期范围与状态（`draft | scheduled | publishing | partial | published | unconfirmed | missed | failed`）返回精简的组视图 + 子节点链状态；
   - `action = "detail"`：返回单条 `group_id` 的完整发布时间线、每个节点的 `release_url`、`live_status`、错误码及关联云浏览器任务 `task_id`（支持一键挂到工作台右侧 Live Stage 回看关键帧）；
   - `action = "performance"`：汇总指定账号/时间窗内已发内容的 `T+0 / T+2h / T+24h` 实测数据（`views / likes / bookmarks / replies / live_status`）与异常/高表现（Winner）标记，直接供外部 Agent 决定下一轮复盘或裂变续写。

---

## 2. Skydive 原生架构规范：原子发帖 + 线程延迟首评 + 智能时间槽队列

本节面向 Skydive 现有代码基线（[tasks.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/tasks.py)、[scheduler.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/scheduler.py)、[media_router.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/media_router.py)、[workspace.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/workspace.py)），给出可直接落地的 Clean-Room 技术规范。

### 2.1 双轨执行引擎统一抽象（Zero-CDP Camoufox × Official Direct API）

Skydive 的核心壁垒在于**全球/国内双轨零留存分发**（[direction.md](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/docs/direction.md) & [media_router.py](file:///c:/Users/wpcl1314/Documents/work/skydivedsh/src/sky/media_router.py)），而 `account_roster.publisher_mode` 已预留 `auto | direct_api | browser` 字段。新编排器将每个节点（主帖 / 线程段 / 延迟首评）统一路由到以下两条轨道之一，并共享同一套状态机与幂等护栏：

| 维度 | 轨道 A：`DirectPlatformPublisher`（官方 API 零容器轨） | 轨道 B：`Camoufox + EphemeralBrowserPipe`（零 CDP 纯视觉真浏览器轨） |
| :--- | :--- | :--- |
| **适用场景** | `GLOBAL_API_CAPABLE_SITES`（`x.com`、`linkedin.com`、`tiktok.com`、`youtube.com`、`instagram.com`）且该账号绑定了有效 OAuth Token（`publisher_mode != 'browser'`） | ① 所有国内围墙花园（`xiaohongshu.com`、`douyin.com`、`channels.weixin.qq.com`、`bilibili.com` 等）；② 无官方 API Token 的海外纯网页托管账号（如 `@lineitemnotes` 当前在 `Camoufox` 上运行）；③ 需使用官方 API 不开放能力的场景（如带复杂原生排版/无付费 X API 额度的账号） |
| **媒体流转** | `media_url` 直传或官方分片上传，**0 字节视频落宿主机盘、0 容器启动** | `EphemeralBrowserPipe.lease(...)` 流式拉取（SSRF 固定 IP、150MB 上限）→ 校验 `interaction_ledger` 同平台原片 SHA-256 唯一锁 → 无损去元数据（0 重编码）→ 拷入容器挂载 `/workspace/media/` → 验活后 `finally` 100% 物理删除 |
| **节点依赖与延迟自评** | 节点 0 返回 `release_id` & `release_url` 后落盘；子节点直接创建带 `not_before_ts = now + delay_s + jitter` 的轻量调度项，调用回复接口（如 X `in_reply_to_tweet_id`、LinkedIn `socialActions/{urn}/comments`） | 节点 0 由 `SkyServiceEngine` 派发浏览器任务，发完后通过 `read_clipboard()` + OCR 双重取证拿到真实 `release_url` 并落盘；<br>• 若 `delay_s <= 45` 且允许复用租约：在当前热会话自然停留后直达 `release_url` 发首评；<br>• 若 `delay_s > 45`：立刻释放浏览器槽位（0 内存空转），写入带 `not_before_ts` 的子节点任务，到点后唤醒工位直接 `start_url = parent.release_url` 补发首评 |
| **未知结果防双发恢复** | 采用 `Arm → Execute → Unconfirmed`：对无服务端幂等键的 API，发前记录 `armed_at`；超时不重发，转 `unconfirmed`（或对支持只读列举的平台先拉取最新帖做指纹对账） | **视觉只读对账优势**：若浏览器在点击 `Post` 之后崩溃或超时，重启恢复时调度器先发一条**只读核验子动作**（打开作者主页检查顶部最新一条帖子的前 40 字符与时间戳是否匹配 `content_fingerprint`）；命中则直接提取 `release_url` 转 `published`，未命中且未超过期窗口才允许重发 |
| **人机验证 / 风控处理** | HTTP 429 按 `Retry-After` + 抖动转 `retry_wait`；401 刷新 Token 重试 1 次；永久拒绝（403/400/duplicate）直接终态 `failed` | 命中 CAPTCHA / 扫码 / 2FA → 立即走现有 `RescueCoordinator` 冰封槽位（3 分钟自动刷盘归零内存）并推送一次性救急短链；遇短暂频率提示走 `defer_task_for_cooldown` 释放槽位冷却重排 |
| **自审安全门禁** | 入队前必过确定性预检 + 可选 `Turbo` 语义审校；绝不触碰删除账号/支付 | 入队前先过同一确定性预检（将 59 次拦截前移到 0 Token 阶段！）；浏览器内点击提交前仍保留 `review_outbound_with_turbo` 与 `check_destructive_click_veto` 视觉终审双保险 |

---

### 2.2 Clean-Room SQLite WAL 数据表设计（对接 `src/sky/tasks.py`）

为保持 Skydive 零外部中间件（单机 SQLite WAL，无 Redis、无 Temporal）的极简高密度优势，建议在 `src/sky/tasks.py` 的 `SCHEMA` 中新增 5 张轻量规范化表，并与现有的 `tasks`、`account_roster`、`interaction_ledger` 无缝外键/逻辑衔接：

#### 1. `publish_slot_rules`（账号级周期黄金时间槽模板）
存储每个 `(tenant_id, profile)` 的自然墙钟发布节律，支持按星期配置与 DST 无损换算：
- `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`)
- `tenant_id` (`TEXT NOT NULL DEFAULT 'default'`)
- `profile` (`TEXT NOT NULL`) — 对应 `account_roster.profile`（或 `__site__:<site>` 作为平台默认模板）
- `site` (`TEXT NOT NULL DEFAULT ''`)
- `timezone_id` (`TEXT NOT NULL DEFAULT 'UTC'`) — 严格 IANA 时区名（如 `America/New_York`、`Asia/Shanghai`），与账号代理出口时区强关联
- `weekday` (`INTEGER NOT NULL`) — `0=Mon .. 6=Sun`（ISO 星期语义，便于工作日/周末隔离）
- `hour` (`INTEGER NOT NULL`) — `0..23`（目标时区墙钟小时）
- `minute` (`INTEGER NOT NULL`) — `0..59`（目标时区墙钟分钟）
- `jitter_minutes` (`INTEGER NOT NULL DEFAULT 12`) — 人类随机抖动半宽（`±jitter_minutes`），实际落点采用截断三角分布向中心微聚
- `enabled` (`INTEGER NOT NULL DEFAULT 1`)
- `created_at` / `updated_at` (`TEXT NOT NULL`)
- **唯一索引**：`UNIQUE(tenant_id, profile, weekday, hour, minute)`

#### 2. `publish_groups`（单账号的一组原子内容：主帖 + 线程 + 延迟首评）
代表用户在日历/队列中看到的一张内容卡片（若跨 3 个账号分发，则共享同一 `batch_id`，生成 3 条独立 `publish_groups`，彼此成败完全隔离）：
- `group_id` (`TEXT PRIMARY KEY`) — 如 `pg_<16hex>`
- `tenant_id` (`TEXT NOT NULL DEFAULT 'default'`)
- `batch_id` (`TEXT NOT NULL DEFAULT ''`) — 跨账号同源发布的关联批次号
- `profile` (`TEXT NOT NULL`)
- `site` (`TEXT NOT NULL`)
- `publisher_route` (`TEXT NOT NULL DEFAULT 'auto'`) — `auto | direct_api | browser`
- `status` (`TEXT NOT NULL DEFAULT 'draft'`) — 聚合状态：`draft | scheduled | publishing | waiting_child | awaiting_rescue | partial | published | unconfirmed | missed | failed | cancelled`
- `title` (`TEXT NOT NULL DEFAULT ''`) — 小红书/Reddit/视频号/X Article 标题
- `platform_settings_json` (`TEXT NOT NULL DEFAULT '{}'`) — 平台专属配置（如 Reddit `subreddit`/`flair`/`post_kind`、X `post_type`/`who_can_reply`、小红书话题标签、视频号短标题等）
- `scheduled_at_ts` (`REAL`) — 实际执行 UTC 时间戳（含抖动）
- `slot_key` (`TEXT NOT NULL DEFAULT ''`) — 若通过“加入下一空档”排入，记录 `<profile>:<YYYY-MM-DD>:<rule_id>` 用于防同槽冲突
- `timezone_id` (`TEXT NOT NULL DEFAULT 'UTC'`) — 排期当时展示用 IANA 时区
- `repeat_interval_days` (`INTEGER`) — 可选常青循环间隔天数（`NULL` 为一次性）
- `repeat_anchor_ts` (`REAL`) — 循环锚点，用于防停机后补发风暴的滚算基准
- `evergreen_pool` (`INTEGER NOT NULL DEFAULT 0`) — 是否标记为可循环常青素材
- `auto_split_outlinks` (`INTEGER NOT NULL DEFAULT 1`) — 是否开启主帖外链自动沉降首评策略
- `preflight_json` (`TEXT NOT NULL DEFAULT '{}'`) — 最近一次预检结果快照（字符计数、警告、阻断项）
- `source` (`TEXT NOT NULL DEFAULT 'workspace'`) — `workspace | chat | mcp | api | autopilot | canvas`
- `thread_id` (`INTEGER`) — 可选关联 `workspace_threads.id`，点击卡片直通会话上下文
- `last_error` (`TEXT NOT NULL DEFAULT ''`)
- `published_at_ts` (`REAL`)
- `created_at` / `updated_at` (`TEXT NOT NULL`)
- `deleted_at` (`TEXT`)
- **关键索引**：
  - `idx_pub_groups_due ON publish_groups(status, scheduled_at_ts)`（调度器毫秒扫到期组）
  - `idx_pub_groups_tenant_cal ON publish_groups(tenant_id, deleted_at, scheduled_at_ts)`（日历与队列流查询）
  - `idx_pub_groups_slot ON publish_groups(tenant_id, slot_key) WHERE slot_key != '' AND deleted_at IS NULL AND status IN ('scheduled', 'publishing', 'waiting_child')`（部分唯一逻辑防并发抢同一时间槽）

#### 3. `publish_nodes`（有序链节点：主帖 `seq=0` / 线程段 `seq=1..K` / 延迟自评）
每个节点拥有独立的执行生命周期、断点结果和重试计数器，**主帖永不因自评失败而被覆盖或重发**：
- `node_id` (`TEXT PRIMARY KEY`) — 如 `pn_<16hex>`
- `group_id` (`TEXT NOT NULL`) — 归属 `publish_groups.group_id`
- `tenant_id` (`TEXT NOT NULL DEFAULT 'default'`)
- `seq_index` (`INTEGER NOT NULL`) — `0` 为根节点（主帖），`1..N` 为后续节点
- `node_kind` (`TEXT NOT NULL DEFAULT 'root'`) — `root | thread_part | delayed_self_reply`
- `reply_anchor` (`TEXT NOT NULL DEFAULT 'prev'`) — `none`（根节点）| `prev`（回复上一节点，如 X 线程）| `root`（回复根节点，如 LinkedIn/Reddit/小红书首评）
- `parent_node_id` (`TEXT`) — 逻辑前驱节点 ID
- `delay_s` (`INTEGER NOT NULL DEFAULT 0`) — 前驱节点 `published` 后需等待的延迟秒数（如首评默认 `60` 或 `180`）
- `delay_jitter_s` (`INTEGER NOT NULL DEFAULT 15`) — 子节点延迟随机抖动（如 `+60s ± 15s`，防机械固定 60.0s 特征）
- `content_text` (`TEXT NOT NULL DEFAULT ''`) — 纯文本内容（保留换行，支持延迟渲染占位符 `{{root.release_url}}`）
- `media_json` (`TEXT NOT NULL DEFAULT '[]'`) — 节点专属附件列表 `[{media_id?, url?, local_path?, mime?, width?, height?, duration_s?, alt?, thumbnail_url?, sha256?}]`
- `content_fingerprint` (`TEXT NOT NULL DEFAULT ''`) — 规范化正文+媒体摘要 SHA-256，用于崩溃后只读主页反查对账
- `status` (`TEXT NOT NULL DEFAULT 'pending'`) — `pending | waiting_parent | waiting_delay | queued | armed | publishing | processing_async | awaiting_rescue | retry_wait | published | unconfirmed | failed | skipped`
- `not_before_ts` (`REAL NOT NULL DEFAULT 0`) — 延迟/冷却解锁时间戳
- `attempts` (`INTEGER NOT NULL DEFAULT 0`) — 乐观锁 CAS 版本号 + 重试计数
- `max_attempts` (`INTEGER NOT NULL DEFAULT 3`)
- `armed_at_ts` (`REAL`) — 不可逆提交前写入的意图时间戳（防未知结果双发）
- `task_id` (`INTEGER`) — 关联 `tasks.id`（浏览器轨运行时指向具体 Camoufox 任务，支持右侧 Live Stage 实时接管与回看）
- `interaction_id` (`INTEGER`) — 关联 `interaction_ledger.id`（自动接通 `T+0 / T+2h / T+24h` 验活与战果指标拉取！）
- `provider_pending_json` (`TEXT NOT NULL DEFAULT '{}'`) — 异步转码/分片上传中间句柄（如媒体 ID、已上传状态、轮询次数）
- `release_id` (`TEXT NOT NULL DEFAULT ''`) — 平台真实帖子/评论 ID
- `release_url` (`TEXT NOT NULL DEFAULT ''`) — 经剪贴板/API 核验的真实 URL
- `error_kind` (`TEXT NOT NULL DEFAULT ''`) — `validation | auth_expired | rate_limited | captcha_rescue | duplicate | network | server_error | timeout_unconfirmed`
- `error_message` (`TEXT NOT NULL DEFAULT ''`)
- `published_at_ts` (`REAL`)
- `created_at` / `updated_at` (`TEXT NOT NULL`)
- **关键索引**：
  - `UNIQUE(group_id, seq_index)`
  - `idx_pub_nodes_ready ON publish_nodes(status, not_before_ts)`
  - `idx_pub_nodes_task ON publish_nodes(task_id)`

#### 4. `publish_idempotency_keys`（API / MCP 写操作 24h 幂等表）
借鉴 `shoutrrr` 的租约幂等设计，彻底消除 AI Agent 网络超时重放或前端双击导致重复建单/重复排期：
- `scope` (`TEXT NOT NULL`) — `<tenant_id>:<route_or_tool>`
- `idem_key` (`TEXT NOT NULL`) — 客户端/Agent 传入的幂等键
- `request_hash` (`TEXT NOT NULL`) — 规范化参数（排序键 + 附件内容 SHA-256）的哈希；若同一 `idem_key` 参数不同直接返回 `409 Conflict`
- `state` (`TEXT NOT NULL DEFAULT 'in_flight'`) — `in_flight | completed`
- `response_status` (`INTEGER`)
- `response_json` (`TEXT`)
- `lease_expires_at` (`REAL NOT NULL`) — 10 分钟处理中租约，防止进程崩溃把键永久锁死
- `expires_at` (`REAL NOT NULL`) — 24 小时后自动清理
- **主键**：`PRIMARY KEY(scope, idem_key)`

#### 5. `publish_attempts_log`（节点级执行审计日志）
记录每次尝试的起止时间、轨道（`direct_api` / `browser`）、HTTP 状态或浏览器步数、错误分类与截断摘要，便于工作台详情抽屉展示清晰的发布时间线而不膨胀 `publish_nodes` 主行。

---

### 2.3 核心算法规范

#### 算法 A：黄金时间槽解析器（`resolve_next_open_slots`）
输入：`(tenant_id, profile, site, count=10, min_lead_s=120, min_site_gap_s=180, horizon_days=90)`
1. 加载该 `(tenant_id, profile)` 启用的 `publish_slot_rules`；若为空则回退至 `__site__:<site>` 默认模板，仍为空则使用内置平台默认作息（如 `x.com` → 美东 `America/New_York` 周二–周四 `08:45/12:30/19:15`、周一/五 `12:30/19:15`）。
2. 读取该账号未来 90 天内所有未删除且状态处于 `('scheduled', 'publishing', 'waiting_child')` 的 `publish_groups.slot_key` 集合 `occupied_slot_keys`，以及**同租户同站点所有账号**的已排期 `scheduled_at_ts` 列表 `site_busy_ts`。
3. 以 `now_utc` 转换为规则绑定的 `ZoneInfo(timezone_id)` 当前日期 `local_today`，按 `day_offset = 0 .. horizon_days - 1` 递增扫描：
   - 筛选 `rule.weekday == local_date.weekday()` 的规则并按 `(hour, minute)` 升序遍历；
   - 构造带时区墙钟时间 `local_dt = datetime(y, m, d, rule.hour, rule.minute, tzinfo=ZoneInfo(timezone_id))`，自动正确处理 DST 跳变（若遇春季不存在的幽灵时刻则顺延 60m，秋季重叠时刻取 `fold=0`）；
   - 转为 UTC 时间戳 `base_utc_ts = local_dt.timestamp()`；
   - 若 `base_utc_ts <= now_utc + min_lead_s`，跳过；
   - 计算槽位键 `slot_key = f"{profile}:{local_date.isoformat()}:{rule.id}"`，若在 `occupied_slot_keys` 中则跳过；
   - **应用拟人抖动**：在 `[-jitter_s, +jitter_s]` 间采用三角分布采样 `jitter = random.triangular(-j, j, 0)`，得到 `candidate_ts = max(now_utc + min_lead_s, base_utc_ts + jitter)`；
   - **跨号错峰防齐射**：若同租户同站点存在任意已排期内容满足 `abs(candidate_ts - other_ts) < min_site_gap_s`，在允许的抖动窗内微调避让（例如向远离冲突的方向推移 `min_site_gap_s + uniform(30, 90)`），确保同平台百号矩阵绝不同秒发车；
   - 收集到 `count` 个可用空档立即提前终止扫描并返回（含 `slot_key`、`base_local_iso`、`scheduled_at_ts`、`jitter_s`、`timezone_id`）。

#### 算法 B：发前确定性预检与自动修补建议（`preflight_publish_group`）
在 UI 输入、入队 API、定时分发前、MCP 调用四个入口**全部走同一个纯函数**，输出标准 `ReadinessReport`：
```json
{
  "publishable": false,
  "hard_blockers": [
    {
      "node_seq": 0,
      "code": "x_weighted_length_exceeded",
      "measured": 312,
      "limit": 280,
      "message": "主帖加权长度 312/280（含 1 个链接计 23 字符），请精简或拆分到线程 #2"
    }
  ],
  "warnings": [
    {
      "node_seq": 0,
      "code": "main_post_outlink_reach_penalty",
      "detected_urls": ["https://www.sec.gov/edgar/..."],
      "auto_fix_action": "move_url_to_delayed_self_reply",
      "suggested_delay_s": 60,
      "message": "X 主帖含外链会导致 50%–90% 曝光腰斩，建议一键移入 +60s 溯源首评"
    }
  ],
  "node_metrics": [
    {
      "seq_index": 0,
      "unit": "x_weighted_v3",
      "length": 244,
      "limit": 280,
      "media_count": 1,
      "media_limit": 4,
      "aspect_ok": true
    }
  ],
  "policy_checks": {
    "language_purity": "pass",
    "zero_stray_fragment": "pass",
    "zero_leaks": "pass",
    "anti_spam_banlist": "pass",
    "same_platform_video_lock": "pass",
    "daily_velocity_quota": {"used": 1, "limit": 3, "stage": "cold_start"}
  }
}
```

**预检核心规则清单**：
1. **精准计量器**：
   - `x.com`：实现纯 Python 版 X Weighted Length v3 算法（不依赖 Node `twitter-text`）：先用 RFC 规范 URL 识别器把每条 `http(s)://...` 与合法裸域名替换为固定权重 **`23`**，其余按码点区间计权（`U+0000..U+10FF`、`U+2000..U+200D`、`U+2010..U+201F`、`U+2032..U+2037` 计权重 `1`，CJK 汉字/全角标点/Emoji 簇计权重 `2`），同时支持 Premium 账号（从 `account_roster` 标志位读取）放宽至 `4,000`；
   - `xiaohongshu.com`：强制标题 `1..20` 字、正文 `<= 1,000` 字、至少 `1` 个图片或视频；
   - `channels.weixin.qq.com`：强制短标题 `6..16` 字（推荐 `7–15` 且无违规符号）、必须包含视频；
   - `reddit.com`：强制 `subreddit` 非空、标题 `1..300` 字；
   - `linkedin.com`：正文 `<= 3,000` 字、首评禁止附带任何媒体。
2. **外链与合规双闸门**：
   - 对 `x.com`（普通帖，非 Article）：若主帖（`seq_index == 0`）检测到 `https?://`：
     - 当工作区规则启用“主帖零外链”（`x-growth-ops` 规则）或开启 `auto_split_outlinks` 时：UI 渲染醒目琥珀色预警徽章 + **一键「将链接移入 +60s 溯源首评」按钮**；若仍强行点排期且未显式确认忽略，按策略阻断为 `main_post_outlink_blocked`（彻底根除 `@lineitemnotes` 进浏览器才被 Turbo 拦 59 次的浪费！）；
   - 对 `xiaohongshu.com` / `douyin.com` / `channels.weixin.qq.com`：主帖或首评含站外跳转链接/微信导流关键词直接标为 `hard_blocker`；
   - 统一接入 `workspace.py` 的 Layer 1 确定性检查（残字碎片 `<=2` 字符、模板占位符 `{{...}}` / `sk-` 密钥泄漏、纯英文工作区混入中文字符、AI 套话与垃圾 Hashtag 堆砌）。
3. **媒体尺寸、比例与去重检查**：
   - 校验单节点媒体数量上限、禁止图片与视频/GIF 混装；
   - 读取已上传媒体宽高与时长，校验 X 图表免裁切推荐窗（`3:4`–`2:1`，超出给软提示）与视频硬比例（`1:3`–`3:1`）及视频时长上限；
   - 对国内围墙花园轨道，提前查询 `TaskStore.check_same_platform_video_used(tenant_id, site, sha256, exclude_profile=profile)`，在保存排期时就拦截同平台原片重复投递。

#### 算法 C：与 `SkyServiceEngine`（`src/sky/scheduler.py`）的无缝协同调度循环
在 `SkyServiceEngine._dispatch_loop()` 的 2 秒维护节拍中新增 `self._tick_publish_scheduler(now)`（无需额外进程、无需 Redis/Temporal）：

1. **到期主帖原子抢占（CAS + 防过期补发风暴）**：
   - 扫描 `publish_groups` 中 `status='scheduled' AND scheduled_at_ts <= now`：
     - 若 `now - scheduled_at_ts > missed_after_s`（默认 7200s）：
       - 一次性帖：原子 CAS 标为 `missed` 并发送通知，绝不在半夜乱补发；
       - 循环常青帖（`repeat_interval_days > 0`）：直接按 `repeat_anchor_ts` 向前滚算至下一个未来合法周期（防重启机枪连发）；
     - 正常到期窗口内：运行 `preflight_publish_group` 最后兜底检查（若账号已停用/退登/媒体缺失直接置 `failed` 落库，0 容器消耗）；通过后原子 CAS 将 `group.status → 'publishing'`，根节点 `node[0].status → 'queued'`。
2. **子节点延迟推进与热租约/冷唤醒双模分派**：
   - 扫描 `publish_nodes` 中 `status IN ('queued', 'waiting_delay', 'retry_wait') AND not_before_ts <= now`：
     - **节点 `seq > 0` 依赖校验**：确认 `parent_node.status == 'published'` 且已拿到 `parent_release_url`（或 `parent_release_id`）；若前驱为 `failed`/`unconfirmed` 则将当前节点标为 `skipped` 防止孤儿回复无的放矢；
     - **占位符渲染**：将 `content_text` 中的 `{{root.release_url}}` / `{{parent.release_url}}` 替换为已落盘的真实 URL；
     - **原子抢占**：`UPDATE publish_nodes SET status='armed', armed_at_ts=?, attempts=attempts+1 WHERE node_id=? AND status IN (...) AND attempts=?`（严格乐观锁防多线程并发双发）；
     - **双轨派发**：
       - **API 轨**：在独立轻量工作线程调用 `DirectPlatformPublisher`（支持分片上传与异步状态轮询，状态返回 `processing_async` 时释放线程并设置 `not_before_ts = now + poll_delay`，绝不占用阻塞线程，也不扣减重试配额）；
       - **零 CDP 浏览器轨**：编译结构化发布目标单并通过 `store.enqueue(...)` 写入 `tasks`（带 `params_json = {publish_group_id, publish_node_id, node_kind, start_url, exact_copy, media_urls, local_media_paths, parent_release_url}`），将 `task_id` 写回 `publish_nodes.task_id`。
         - **浏览器轨防重复注入**：针对 `node_kind == 'delayed_self_reply'`，直接将 `boot_url = parent.release_url`，让 `Camoufox` 一步直达刚发出的主帖详情页评论区，无需翻主页找帖子（步数由 15 步压缩至 4–6 步，VSCR 命中后可降至 `<5,000` Token！）。
         - **热租约快速首评优化**：若 `node[0]` 发布完成时发现 `node[1]` 存在且 `delay_s <= 45`，`SkyServiceEngine` 可通过现有 `attach_warm_lease` 机制把当前热 `Camoufox` 租约保活移交给 `node[1]`（中间以自然浏览/短暂停顿度过 `delay_s`），实现零冷启动连贯补首评；若 `delay_s > 45`，立即释放槽位释放内存，待 `not_before_ts` 到点再独立唤醒。
3. **发布完成回执 → 自动挂接验活与战果闭环**：
   - 任一节点进入 `published` 后：
     - 立刻落盘 `release_id`、`release_url`、`published_at_ts`；
     - 自动调用 `store.record_interaction(..., post_group_id=group_id, parent_id=parent_interaction_id, delay_s=node.delay_s, live_status='published', media_sha256=...)` 写入 `interaction_ledger`，并将 `interaction_id` 关联回 `publish_nodes`；
     - 对根节点（`seq=0`）调用 `media_router.plan_verification_schedule(site, role=..., published_ts=...)`，自动排入 `T+2.5h` / `T+24h` 验活与曝光/收藏/回复采集，彻底打通“排期发布 → 验活 → 战果面板”闭环；
     - 若存在下一子节点 `seq + 1`：计算 `unlock_ts = now + next_node.delay_s + uniform(-jitter, +jitter)`，将 `next_node.status` 置为 `waiting_delay`、`not_before_ts = unlock_ts`，同时将 `group.status` 置为 `waiting_child`；
     - 若无后续子节点：重算 `publish_groups` 聚合状态（全 `published` → `published`；部分 `published` + 部分 `failed` → `partial`；全 `failed` → `failed`；存在 `unconfirmed` → `unconfirmed`）。
4. **崩溃/超时后只读对账（Zero-Double-Post Recovery）**：
   - 若某 `publish_nodes` 在 `armed`/`publishing` 态对应的 `tasks` 因 OOM、重启或超时中断，系统**绝不直接将其重置为 `queued` 重发**！
   - 若该节点已在 `armed_at_ts` 之后执行过点击提交动作（或浏览器步骤日志包含 `click` 发送按钮记录）：将其置为 **`unconfirmed`**，并可选触发一条**只读核验任务**（打开作者主页检查顶部最新 3 条帖子 OCR/剪贴板链接是否命中 `content_fingerprint`）；
     - 核验命中 → 自动补填 `release_url` 并晋升为 `published`（同时解锁延迟首评！）；
     - 核验明确未发（或失败发生在点击提交前的预检/上传/登录步骤）→ 安全放行进入 `retry_wait` 重试；
     - 核验本身受阻（登录态失效/网络错误）→ 保持 `unconfirmed` 并在 UI 显示琥珀色警示“请核实平台主页后再决定重试或标记已发布”，**将“重复发帖污染主页”的风险压到绝对零**。

---

### 2.4 与 `v1.6` Web 工作台（`/`）及外部 Agent 的接口契约

#### A. Workspace REST API（挂载于 `src/sky/gateway.py`）
所有写接口均支持可选请求头 `Idempotency-Key`（由 `publish_idempotency_keys` 统一守护）：

| 方法与路径 | 用途 | 关键请求/响应契约 |
| :--- | :--- | :--- |
| `POST /api/v1/workspace/media` | 真实图片/视频上传（供 Composer 拖拽上传） | 接收 multipart 文件（校验 MIME/大小上限、探测像素宽高与视频时长、计算 SHA-256、存租户隔离临时/素材仓），返回 `{media_id, url, sha256, mime, width, height, duration_s, aspect_ratio}` |
| `POST /api/v1/workspace/publish/preflight` | 实时预检（Composer 打字节流调用 & 发送前确认） | 输入草稿组与目标账号，返回完整 `ReadinessReport`（逐段加权字数、外链警告与一键拆首评补丁、媒体/比例/去重锁检查、当日速率水位） |
| `GET /api/v1/workspace/publish/slots?profile=...&count=10` | 获取账号周期时间槽配置与未来 N 个推荐空闲空档 | 返回 `{timezone_id, rules: [...], next_open_slots: [{slot_key, local_label, scheduled_at_ts, jitter_s}]}` |
| `PUT /api/v1/workspace/publish/slots` | 保存账号黄金时间槽模板与抖动参数 | 支持一键应用预设（`x_us_east_growth` / `cn_evening_prime`）或自定义 `(weekday, hour, minute, jitter_minutes)` |
| `POST /api/v1/workspace/publish/groups` | 创建/排期一组内容（支持跨多号生成同 `batch_id` 独立组） | 支持 `mode: "draft" \| "next_slot" \| "schedule_at" \| "publish_now"`、`auto_split_outlinks`、`nodes: [{node_kind, reply_anchor, delay_s, content_text, media}]`；若 `publish_now` 则立刻触发执行并返回关联 `task_id`，前端右侧 Live Computer 自动绑定直播画面 |
| `GET /api/v1/workspace/publish/groups?view=queue\|calendar\|drafts&from=...&to=...` | 拉取队列流 / 周历 / 草稿箱数据 | 返回带子节点进度、聚合状态、真实 `release_url`、验活 `live_status` 与 `metrics_json` 的精简组列表 |
| `PATCH /api/v1/workspace/publish/groups/{group_id}` | 原地更新未发布内容、拖拽改期或切换草稿/排期 | 已 `published` 的节点受后端保护不可改写，防止误覆盖已发历史 |
| `POST /api/v1/workspace/publish/groups/{group_id}/retry` | 断点重试失败子节点（或确认 `unconfirmed` 后重发/标记已发） | 支持 `action: "resume_failed" \| "mark_confirmed_published" \| "force_republish_after_check"`；`resume_failed` **严格跳过所有已 `published` 节点** |
| `DELETE /api/v1/workspace/publish/groups/{group_id}` | 删除草稿或取消尚未执行的排期 | 软删除并取消关联未开始任务，不影响平台已上线帖子 |

#### B. MCP 复合工具最小 Schema 摘要（对接 `src/sky/mcp_server.py`）
- **`sky_publish_studio`**：`{action: "inspect_context" | "preflight" | "compose_and_schedule" | "mutate" | "slots_config", idempotency_key?, profile?, profiles?, mode?, scheduled_at?, auto_split_outlinks?, title?, platform_settings?, nodes?: [{node_kind, reply_anchor, delay_s, content_text, media_urls?}], group_id?, wait_seconds?, confirm?}`
  - 安全防线（借鉴 `shoutrrr`）：对立即公开发布（`mode="publish_now"`）与删除/强推重试动作，若租户未开启 `Turbo Mode`，强制校验 `confirm=true`（或回落生成 Workspace 审批卡），且返回完整 `readiness` 与 `preview` 供人类或主 Agent 审核。
- **`sky_publish_ledger`**：`{action: "calendar" | "detail" | "performance", profile?, site?, status?, from_iso?, to_iso?, group_id?, days?}`

---

## 3. 架构决策摘要与对 `v1.6` 工程落地的直接指导

1. **零外接重基础设施，100% 跑在现有 SQLite WAL + `SkyServiceEngine`**：
   - 通过 `publish_groups` + `publish_nodes` + `publish_slot_rules` + `publish_idempotency_keys` 4 张核心表即可完整复刻超越 `postiz-app`（Temporal + Postgres + Redis）的可靠性，且零新增常驻进程、零空转槽位浪费。
2. **彻底终结“主帖双发”与“进浏览器才被拦截”两大真实线上痛点**：
   - 节点级 Checkpoint + `armed_at_ts` 意图锁 + 浏览器只读主页指纹对账，确保主帖发出后绝不在重试/重启/自评失败时被重复发送；
   - 单咽喉 `preflight_publish_group` 将 X 加权计数、主帖外链警告/一键拆进 `+60s` 首评、中英纯净度、小红书/视频号标题与原片 SHA-256 锁全部前移至 **0 Token / 0 容器** 阶段。
3. **与同组切片（`01`、`03`、`04`）的接口咬合点**：
   - 与切片 01（国内多平台上传与账号风控）：`publish_nodes.media_json` 无缝喂给 `EphemeralBrowserPipe` 无损去元数据与同平台原片锁，预检规则共享国内平台标题/媒体上限；
   - 与切片 03（Radar / CRM / 暗表打通）：每个已发布节点落盘即自动写入 `interaction_ledger`（带上 `post_group_id` 与 `parent_id`）并挂载 `plan_verification_schedule` 验活任务，直接点亮 `T+2h / T+24h` 战果表；
   - 与切片 04（Beyond-Muse UI 交互规范）：`Queue / Calendar / Drafts` 三视图、主帖 + `+60s` 溯源首评编排器、实时字数环与外链预警胶囊、以及点击任意发布项直连右侧 `Live Computer` 实时画面，均与 §2.4 REST 契约 1:1 严丝合缝。
