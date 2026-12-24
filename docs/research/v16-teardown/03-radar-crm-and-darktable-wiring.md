# Skydive v1.6 信号雷达、轻量 CRM 与暗表全链路接线蓝图

> **编写方**：`neon-crm-radar`（Gemini 4 Neon）
> **交付路径**：`docs/research/v16-teardown/03-radar-crm-and-darktable-wiring.md`
> **审计基线**：本地仓库 `c:\Users\wpcl1314\Documents\work\skydivedsh` 源码实核 + `nl-hostdzire-hath` 生产实例 `:8775`（`/opt/skydive-open/.state/v15_muse.db` 与 `.tenants_v15/`）只读取证 + 外部开源信号雷达 / 社交收件箱 / CRM 源码拆解。
> **许可证合规防火墙（Clean-Room Firewall）**：所有源码级引用严格限定于 **MIT / Apache-2.0** 仓库（`donebyai-team/RedoraAI` [MIT]、`nirholas/XActions` [Apache-2.0]、`Prem95/socialautonomies` [MIT]、`tahabakri/x-reputation-monitor` [MIT]、`chatwoot/chatwoot` [MIT 开源核心]）；对 **AGPL-3.0**（`twentyhq/twenty`、`EthanC/Bluebird`）及 **无显式 LICENSE 文件**（`ivucicev/redsignal`）仓库严格执行黑盒洁净室概念借鉴，**零行代码/SQL/CSS 拷贝**。

---

## 执行摘要：我们在 NL `:8775` 上发现的真实出血点与暗表全景

在只读审计 `nl-hostdzire-hath` 线上运行中的 `:8775`（`--db .state/v15_muse.db --tenants-dir .tenants_v15 --max-active-slots 1`）与仓库核心文件后，我们定位到一个极其清晰的现实：**Skydive v1.4/v1.5 已经写出了大量高质量的底座算法与数据表，但在运行期主干上全部“悬空未接线”，同时现有 `pulse_24x7` 巡航正在以 100% 失败率空烧 Token**：

1. **生产级铁证（`v15_muse.db` 实时全表审计）**：
   - **巡航 `41/41` 已结束任务 `0%` 成功率**（40 `failed` + 1 `blocked`，另有 Task `#76` 正在跑）：最初 9 轮 `x_49ec`（`@lineitemnotes`）巡航（`#38–#46`，Missions `#6/#7`）全军覆没后，截至 `2026-12-23` 已累计跑满 **42 次巡航任务**，其中 **`35/41` 撞死在 `terminal_status:max_steps`（硬编码 `max_steps_per_pulse=15`）**，累计空烧 **`2,107,185` input tokens（缓存命中 `1,540,992` + 新计费输入 `566,193`）+ `162,407` output tokens + `3,577.3s`（近 1 小时）云桌面时长**，**`reflex_steps = 0`、`leads = 0`、`interaction_ledger` 仅 4 条且 `metrics_json = '{}'` 全部停在 `submitted`**！
   - **登录页入口配置死锁**：`.tenants_v15/default/profiles/x_49ec/profile.json` 的 `start_url` 永远停留在 `connect_account()`（`src/sky/workspace.py:3297`）写入的 `"https://x.com/i/flow/login"`，而 `complete_account_login()`（`src/sky/workspace.py:3335-3351`）从未把它改回 `https://x.com/home`！导致每一次冷启动巡航（如 `#4`, `#43`, `#49`, `#57`, `#62`）都先弹 `"See what's happening"` 登录框，再白白花掉 **5–14 步** 尝试 `type_secret`（`no_credential_bound_to_profile`）或狂按 `Esc` 关弹窗，等终于滚到时间流时已耗尽 `15` 步直接 `failed`。
   - **Turbo 自审“幽灵 URL”死循环（Tasks `#26` & `#28`）**：`orchestrator.py:3026-3035` 在点击 `"More menu (three dots) at top-right of the post"` 时，因目标描述里包含 `"post"` 触发 `_is_outbound_sensitive_target`（`orchestrator.py:1820`），并把前一步留在 `last_typed_draft` 里的导航 URL（`https://x.com/roronojuan/status/...`）当作 `proposed_text` 送给 `review_outbound_with_turbo()`，后者 `workspace.py:3984-3999` 立刻以“主帖含外链”连拒 **15 次（Task `#26`）与 20 次（Task `#28`）** 直到爆步！
   - **`rules_md` 已被静默截断在 4,000 字符**：NL 线上 `.tenants_v15/default/memory/workspace_prefs.json` 中 `rules_md` 实测长度正好为 **`4000`**，尾部停在 `"(separate fr"` 被硬刀切半（`workspace.py:3765`）；更致命的是，真正进规划器的 `TenantMemoryStore.format_planner_context()`（`campaign.py:253`）又把它二次腰斩至 **`persona[:800]`**，而 `review_outbound_with_turbo()`（`workspace.py:4058`）截断在 **`rules_md[:1600]`**，导致 Day-2/Day-3 排期档案与红线规则根本进不了大脑！
   - **裸奔机房 IP 零告警**：`x_49ec` 在 `profile.json` 中 `"proxy": null`、在 `account_roster` 中 `"proxy_group": "direct"`、`"timezone_id": "America/New_York"`，却跑在荷兰机房直连（`nl-hostdzire-hath`）上，`egress.py:144-145` 遇到空 `proxy` 直接静默返回 `{"mode": "direct", "aligned": True}`，导致 `x.com` For You 流里甚至开始出现荷兰语 `Nederland` 推文（Task `#71` 步骤日志铁证）！
   - **5 大暗表与未接线核心函数**（全仓库仅在 `mcp_server.py` 或单测里被调用，主循环 `0` 调用）：
     - `store.upsert_lead()`（`tasks.py:3622`）→ **`leads` 表永远 0 行**；
     - `commander.score_buying_intent()` / `batch_score_buying_intent()`（`commander.py:183, 325`）→ **`scheduler.py` / `orchestrator.py` 0 调用**；
     - `media_router.plan_verification_schedule()`（`media_router.py:978`）、`classify_creator_manage_ocr()`（`media_router.py:1123`）、`store.update_interaction_verification()`（`tasks.py:3029`）→ **全 `src/sky/` 0 调用**，`interaction_ledger.metrics_json` 永远是 `{}`；
     - `checkin.MorningCheckinCoordinator`（`checkin.py:528`）→ `/checkin/<batch_token>` 虽已挂进 `gateway.py:263, 638`，但 `/` 工作台前端 `workspace_ui.py` 与 `workspace.py` 完全没有入口按钮与批次生成 API；
     - `missions` 巡航没有结构化 `pulse_runs` 战报表（`SitRep`），且 `workspace.py:1460-1477` (`_friendly_pulses`) 不返回失败率、最近一次 `failure_reason`、`leads_captured` 或 `timezone_id`，用户打开 `/` 看到的 3 条巡航全亮绿色开关，完全不知道已经连续失败 41 次。

---

## 第一部分：外部开源信号雷达 / 社交收件箱 / 轻量 CRM 源码深度拆解

### 1.1 调研仓库清单与许可证隔离审计

全部样本克隆至 `.state/teardown-repos/crm-slice/`（已 gitignore），严格按许可证分流审查：

| 仓库 | 语言/栈 | 许可证 | 审计级别 | 核心可借鉴机制 |
| :--- | :--- | :--- | :--- | :--- |
| **`donebyai-team/RedoraAI`** | Go + Postgres + Redis | **MIT** | 源码级拆解 | 两阶段模型级联打分（轻模型初筛 → ≥90 强模型复核）、`isValidPost` 0-Token 硬过滤、Redis 原子日限额+失败回滚、账号年龄门禁（`<14d` 禁自动评论）、`5m` 随机桶排程、评论→+5m 预热 DM 联动 |
| **`nirholas/XActions`** | Node.js + SQLite | **Apache-2.0** | 源码级拆解 | `earlyReplyRadar`（头部大V/X List 监听 + 互动增速 `velocity` 排序 + 首个基线周期静默不误报）、`leadFinder`（`niche × intentPhrases` + 竞品平替词查询分片 + 作者级去重与文本归一化去重）、`followerCRM`（SQLite WAL 联系人打分与自动标签规则）、`accountHealthMonitor`（五维账号健康分） |
| **`tahabakri/x-reputation-monitor`** | TypeScript + Cloudflare D1 | **MIT** | 源码级拆解 | `since_id` 游标失败不前进（防丢漏）、`caseExists` 幂等落库、单周期 `MAX_ALERTS_PER_RUN` 突发限流折叠、`ApplyUpdate` 不可变状态转移 + 操作人审计轨迹 |
| **`Prem95/socialautonomies`** | TypeScript + Prisma | **MIT** | 源码级拆解 | `basicFilter` 覆盖 `POSTED / POSTING / PENDING` 全生命周期状态防并发重复回复、`tweetFilterService` 5 条一批 LLM 质量评分 + 黑名单分类过滤 |
| **`chatwoot/chatwoot`** | Ruby + Vue + PG | **MIT (开源核心)** | 源码级拆解 | `Conversation` 四态收件箱（`open / pending / snoozed / resolved`）、`snoozed_until` 延后唤醒、`bot_handoff!` 人机无冲突接管、`waiting_since` SLA 追踪 |
| **`ivucicev/redsignal`** | Python + FastAPI + SQLite | **无 LICENSE 文件** | **严格洁净室（仅读文档概念）** | 单机 SQLite 轻量化管道思路：`New → Reviewing → Replied → Converted → Skipped` 五态流转、定时活跃时段窗（Schedule Window）、Webhook 投递重试日志 |
| **`twentyhq/twenty`** | TypeScript + React | **AGPL-3.0** | **严格洁净室（仅看 UX 交互架构）** | `ViewBar` 顶栏视图切换（列表/看板共用统一 Filter+Sort）、`RecordBoard` 阶段列拖拽与 SSE 订阅刷新概念（**零代码/样式引用**） |

> **关键红线声明（`AGENTS.md` 铁律 #1）**：`XActions` 浏览器脚本通过注入 `window.fetch` / `XMLHttpRequest` 拦截 X GraphQL 与 `document.execCommand('insertText')` 实现读写；`RedoraAI` 依赖 Reddit OAuth API；**Skydive 绝不采用任何 DOM/JS 注入或 CDP 钩子**，仅吸收它们在**观察名单分层、意图评分、去重冷却锁、人机阈值与 CRM 状态机**上的控制平面设计，感知与执行 100% 走 Skydive 纯视觉 + X11 剪贴板 + XTEST 物理键鼠。

---

### 1.2 四大核心机制横向拆解

#### ① 观察名单分层架构（Watchlists：Tier-1 / Tier-2 / Tier-3）

综合 `XActions/browser/earlyReplyRadar.js:59-72, 415-429`、`XActions/browser/leadFinder.js:55-78, 309-334`、`RedoraAI/backend/agents/redora/reddit_tracker.go:314-391` 与 `.agents/skills/x-growth-ops/SKILL.md` §4.2，顶级实战增长雷达不扫混乱的 `For You` 推荐流，而是把巡航目标严格拆为 **三层靶向观察名单（`radar_watchlists`）**：

| 层级 | 目标对象与特征 | 业务目的（对齐 `x-growth-ops`） | 刷新节律与新鲜度窗 | 排序/筛选指标 |
| :--- | :--- | :--- | :--- | :--- |
| **Tier-1 头部狙击窗** | `10–15` 个行业大V（`100K–1M+`）或专属 X List URL（借鉴 `earlyReplyRadar.js:415-419` 合并单个 List 巡检，1 次打开覆全名单） | 抢占 **`<15 分钟`** 首屏前排曝光，借大V流量池给主页导流 | 活跃时段 `15–25m` 巡检；`max_age_min = 20`（超 30m 放弃狙击） | 借鉴 `earlyReplyRadar.js:421-425` 增速公式：$V = \frac{\text{likes} + 2\cdot\text{reposts} + 2\cdot\text{quotes} + 1.5\cdot\text{replies}}{\max(1, \text{age\_min})}$；优先原帖、跳过转推 |
| **Tier-2 同温层互关池** | `30–50` 个 `1K–15K`（至 `80K`）高活跃垂直同行/分析师/工程师（如 `@kylepoyar`, `@OnlyCFO`, `@simonw`） | 触发**作者回评（`+75.0` 权重）**并积累 `30–80` 个垂直蓝V **Mutuals**，校准 `SimClusters` | 活跃时段 `45–90m` 巡检；`max_age_min = 120`；优先选 `replies < 15` 尚未拥挤的帖子 | 借鉴 `followerCRM.js:258-298` 联系人权重（`is_follower & is_following` 互关状态 + 互动活跃度），把“已回评过我”的账号自动晋升为 `warm_peer` |
| **Tier-3 买方意图/竞品关键词雷达** | 痛点句式 + 竞品平替词 + 赛道词（借鉴 `leadFinder.js:58-66, 326-332` `chunkOr` 拼接 `OR` 检索串，如 `("alternative to" OR "switching from" OR "pricing hike") SaaS -filter:retweets lang:en`） | 直接捕获有预算/有迁移痛点的买方线索或一手情报素材（10-Q / 涨价取证） | 活跃时段 `60–120m` 巡检；`since_days <= 3`（X 用 `&f=live` 最新 tab，Reddit 用 `SortByNEW`） | `RedoraAI` `R1+R2+R3` 联合门禁 + 负向噪声词表（排除 `hiring / giveaway / i built / pure_news / pure_venting`） |

> **关键教训（直接解释 NL `:8775` 的空转根源）**：NL 线上的 Mission `#5` 让 AI 打开 `https://x.com/home` 刷 `For You`，结果 Task `#50` 和 `#71` 刷了 15 步全是 SpaceX、NASA、广告和荷兰语热搜，根本看不到目标名单 `@kylepoyar / @OnlyCFO / @simonw`！改用 **1 个私有 X List URL（`https://x.com/i/lists/<id>`）+ 1 个保存的搜索 URL（`https://x.com/search?q=...&f=live`）** 作为 `pulse_24x7` 的确定性 `boot_url`，步骤数立刻从 `15+` 步压减到 `4–6` 步。

#### ② 去重锁与冷却锁（Deduplication & Cooldown Locks）

拆解 5 个仓库后，成熟系统必须具备 **四级去重/防骚扰锁**，任何一层缺失都会酿成封号或公关灾难：

1. **实体级永久幂等锁（Post / Thread Deduplication）**：
   - `RedoraAI`（`000013_create_leads.up.sql:25`）用 `UNIQUE(project_id, post_id)`；`x-reputation-monitor`（`db.ts:114`）用 `INSERT OR IGNORE INTO cases(id)` + `since_id` 游标仅在落库成功后推进（`monitor.ts:128-148`）。
   - `socialautonomies`（`auto-engage-service.ts:124-138`）的关键细节：**去重集合必须同时覆盖 `POSTED`、`POSTING`、`PENDING` 三种进行中与已发送状态**（仅排除 `FAILED`/`REJECTED`），防止并发 Worker 对同一条推文下发双回复！
   - Skydive 已有 `leads` 表的 `UNIQUE(tenant_id, site, target_key)`（`tasks.py:349`）与 `interaction_ledger` 的 `check_target_claimed()`（`tasks.py:3163`），但**缺少对 `queued/running` 待发回复任务的预占检查**，必须在创建回复任务时立即写入 `live_status='scheduled'` 占坑。
2. **作者级冷却锁（Author Cooldown Lock — 防止追着同一作者刷屏）**：
   - `XActions/leadFinder.js:386-400` 的 `dedupeLeads()` 按 `byAuthor` 折叠同一作者多条推文只留最高分；`RedoraAI`（`lead_interactions.go:65-81`）的 `IsInteractionExists` 按 `(project_id, type, from_user, to_user)` 查询是否已触达过该作者！
   - **Skydive 现存缺口**：`interaction_ledger` 只有 `target_key`（帖子级），**没有 `author_handle` 列与作者级冷却窗**！同一账号在 7 天内给同一大V/同行连发 5 条回复会被对方直接 Mute（`-74.0` 惩罚）。必须在 `interaction_ledger` 新增 `author_handle` 列，并实施 **同账号对同作者冷却：Tier-1 头部号 `>=24h`（每周 `<=2` 次）、Tier-2 同行 `>=48h`（除非对方先回评我触发对话接力）、Tier-3 买方 `>=14d`（单线索只触达 1 次）**。
3. **语义/文本指纹去重（Copy-Paste & 3-Gram Anti-Spam）**：
   - `XActions/leadFinder.js:376-383` 对抓取文本去 URL/去 `@#` 归一化防营销矩阵刷屏干扰线索池；Skydive `orchestrator.py:4252` 已有 `is_duplicate_reply_3gram(typed_str, sent_replies)`，但需要把 **待审核队列（`reply_drafted`）里的草稿** 也纳入 `sent_replies` 集合，防止同一次巡航产出 3 条句式雷同的草稿。
4. **首个基线周期静默（Baseline Pass Suppression）**：
   - 借鉴 `XActions/earlyReplyRadar.js:395, 454` 与 `x-reputation-monitor/src/monitor.ts:83`（`firstRunLookbackMs`）：新建观察名单的第 1 次巡航只建基线（标记旧帖或限制回溯 `<=2h`），严禁把 7 天前的老帖一股脑灌爆收件箱和 Webhook。

#### ③ 人机协同 vs 全自动置信度阈值（HITL vs Auto-Pilot Confidence Gates）

从 `RedoraAI`（`reddit_tracker.go:406-427, 535-699, 734-736`）、`socialautonomies`（`tweet-filter-service.ts:41-45, 109-113`）、`x-reputation-monitor`（`classify.ts:32-47`）和 `Chatwoot`（`conversation.rb:190-199`）提炼出行业最佳实践——**绝不采用非黑即白的“全自动/全手动”二元开关，而是四区间分级路由 + 账号成熟度硬熔断**：

| 分数/信号区间 | 评分机制（两阶段级联） | 账号阶段 `cold_start`（Trust `<40` / `<14d`） | 账号阶段 `warming`（Trust `40–69`） | 账号阶段 `trusted`（Trust `>=70`）+ `Turbo Mode ON` |
| :--- | :--- | :--- | :--- | :--- |
| **`< 55`（噪声/不匹配）** | Stage 1 0-Token 正则过滤（招聘/抽奖/纯新闻/纯吐槽）或 `R1∧R2∧R3` 不全 | 直接丢弃，不入 `leads`（只计入 `pulse_runs.posts_dropped`） | 同左 | 同左 |
| **`55 – 74`（弱信号/观察池）** | 命中赛道或 Tier-2 同行，但无显式买方痛点 | 入库 `stage='captured'`，不预写回复，仅作素材收藏 | 同左 | 入库 `stage='captured'`，不自动发送 |
| **`75 – 87`（高意向 / 优质狙击位）** | 轻模型初评 + `evaluate_promo_policy` 版规检测 | **仅入收件箱 `stage='reply_drafted'`**（AI 预拟 1–3 句草稿，等人工 1 键批准） | 入收件箱 `reply_drafted`；可点 1 键批准入队 | 若 `promo_allowed` 匹配且非高危，仍需经过双层复核（见下一行） |
| **`>= 88`（顶级狙击 / 强买方意图）** | 借鉴 `RedoraAI:406-427`：**高分触发二阶强审**（`DeepSeek low` 总编复核 + §7.1 确定性门禁） | **强制人工审批**（借鉴 `RedoraAI:622-664` `IsUserOldEnough`：新号自动降级为 HITL 防封号！） | 仅允许**零外链、零品牌硬广的纯价值回复**走 Turbo；含推广/链接转人工 | **Turbo Mode 自动入队发布**（受每小时/每日速率上限 + 5m 错峰桶约束）+ 推送 `lead_captured` Webhook |
| **高危熔断（任意分数）** | 涉及 `legal/监管荐股`、账号注销/退登、付款、CAPTCHA 或 `all_account_throttled` | **硬熔断 `manual_required`** + 自动暂停该账号自动回复（借鉴 `RedoraAI/comment.go:184-188` `disableAutomation`） | 同左 | 同左 |

#### ④ 轻量 CRM 阶段状态机与收件箱流转（Lightweight CRM Stage Progression）

综合 `RedoraAI`（`NEW → AI_RESPONDED → COMPLETED / NOT_RELEVANT`）、`RedSignal` 概念（`New → Reviewing → Replied → Converted → Skipped`）、`x-reputation-monitor`（`cases.ts:4-57` 不可变状态转移 + 8 步历史审计）以及 `Chatwoot`（`open / pending / snoozed / resolved` + `snoozed_until`），为 Skydive `leads.stage` 定义严谨、简洁、无 B2B 冗余字段的 **7 态 CRM 状态机**：

```mermaid
stateDiagram-v2
    [*] --> captured : 巡航提取 + score_buying_intent >= 55
    captured --> reply_drafted : AI 预拟 Sniper Reply 草稿 (score >= 75 或人工点击起草)
    captured --> dismissed : 人工忽略 / 过期(>72h)自动归档
    reply_drafted --> snoozed : 人工延后 (snoozed_until 到点自动回流)
    snoozed --> reply_drafted : 到点唤醒
    reply_drafted --> replied : 人工1键批准 或 Turbo 自动经 Camoufox 发布成功 (绑定 interaction_id)
    reply_drafted --> dismissed : 人工拒绝 / 版规冲突取消
    replied --> mutual_or_engaged : 后续巡航在 /notifications 检测到对方回评 / 点赞 / 回关
    mutual_or_engaged --> dm_opened : 发起或收到私信对话 (受账号阶段 & 冷却约束)
    dm_opened --> won : 人工标记成交 / 建联成功 / 进私域
    replied --> dismissed : 7天无回应自动沉降 / 人工关闭
    mutual_or_engaged --> won : 直接转化 (订阅/合作/互关达成)
```

- **向后兼容旧数据**：`leads` 表旧默认值 `'new'` 在查询与 UI 层映射等价为 `'captured'`，所有状态变迁统一记录到 `leads.custom_fields_json.stage_history`（保留最近 10 条 `{at, from, to, actor, note}`，借鉴 `x-reputation-monitor/cases.ts:9-14, 55`）。

---

## 第二部分：Skydive 内部代码与 NL `:8775` 线上 `v15_muse.db` 逐行缺陷图谱

### 2.1 NL `:8775` 生产库取证总账（`v15_muse.db`，只读快照 `2026-12-23`）

| 表名 / 资产 | 线上实测现状 | 暴露出的工程断点 |
| :--- | :--- | :--- |
| **`missions`** | `3` 条（`#5` Morning Scout `08–12 ET`、`#6` Midday Flagship `12–18 ET`、`#7` Evening Harvest `19–23 ET`），均 `status='active'`，`max_steps_per_pulse=15`，`pulses_run` 分别为 `11 / 16 / 11`，`cursor_dhash=NULL`，`cursor_summary=NULL` | **从未成功更新过一次游标**（因 `scheduler.py:1264` 仅在 `status == "done"` 时调 `update_mission_cursor`）；`watch_signals_json=NULL` |
| **`tasks` (`mission_id IS NOT NULL`)** | 共 `42` 条（含早期 `#1,#3,#4` 及 `#38–#76`）：**`40 failed` + `1 blocked` + `1 running` = `0 done`（`0%` 成功率）**；其中 `35` 条 `terminal_status:max_steps`，`2` 条 `await_ready_timeout`，`1` 条 `no_credential_bound_to_profile`，`1` 条 `unfocused_typing`，`1` 条 `page_transition_settled`，`1` 条 Google 登录墙 | 累计空烧 **`2.11M` 输入 Token + `162K` 输出 Token + `3,577s` 容器时长**；无结构化 `pulse_runs` 战报，`/` 界面零失败可见性 |
| **`tasks` (`#25–#46` 专项)** | `#25–#37` 为人工对话下发的 `@lineitemnotes` 实操任务（仅 `#27, #31, #34` `done`，`#26, #28` 撞 Turbo 幽灵 URL 循环失败，`#25, #30, #33, #35–#37` 撞 20–24 步上限）；`#38–#46` 为 Missions `#6/#7` 首批 `9/9` 连败巡航 | 证明 **Turbo 误判导航 URL** 与 **巡航任务目标过重 + 步数卡死 15 步 + 错启登录页** 是主因 |
| **`workspace_approvals`** | 共 `88` 行；仅 `#26` 与 `#28` 两个删旧帖任务就刷出 **35 条完全相同的 `Turbo self-review rejected: external URL in main X post`** 垃圾拦截记录 | `orchestrator.py:3034` 把之前留在 `last_typed_draft` 里的推文链接当成了点击 `...` 菜单的拟发正文 |
| **`visual_playbooks`** | 共 `3` 行（全部 `runs=0, hits=0, fallbacks=0`），`intent_sig` 全是 600+ 字符一次性长指令硬编码（如删某条特定推文 ID） | 巡航与日常发帖均未沉淀任何可复用的高频 `visual_skills`（`visual_skills = 0` 行） |
| **`leads`** | **`0` 行** | 彻底暗表；巡航中 Task `#46` 都已经在画面上发现并收藏了高价值线索（`@Defi_Scribbler` AI 定价清单），但完全没落库 |
| **`interaction_ledger`** | 仅 `4` 行（Tasks `#18, #27, #31, #34`），全部 `live_status='submitted'`、`metrics_json='{}'`、`post_group_id=''` | 发完即忘；`T+0 / T+2h / T+24h` 验活与数据回流 0 触发；`#31` 甚至把删帖动作误记成了 `action_kind='reply'` |
| **`account_roster` & `x_49ec/profile.json`** | `1` 行 `x_49ec`，`proxy_group='direct'`、`proxy=null`、`trust_score=15.0`、`device_label=''`、`start_url='https://x.com/i/flow/login'`、`timezone_id='America/New_York'` | 荷兰机房直连跑美东号（Task `#71` 已现荷兰语推文），且冷启动反复弹登录框浪费 5–14 步 |
| **`workspace_prefs.json`** | `brand_voice=334 chars`，**`rules_md=4000 chars`（末尾截断为 `"(separate fr"`）**，`turbo_mode=True` | 4,000 字符上限已爆仓；且下游 `format_planner_context` 再砍至 `800` 字符 |

---

### 2.2 精确到 `file:line` 的断链清单（Broken / Unwired Links Ledger）

| # | 断链模块 | 精确源码位置 (`file:line`) | 现存缺陷与运行期症状 |
| :-: | :--- | :--- | :--- |
| **B1** | **巡航步数硬锁 `15` 且默认目标过大** | `src/sky/tasks.py:226` (`max_steps_per_pulse INTEGER NOT NULL DEFAULT 15`)、`tasks.py:1395`、`scheduler.py:518` (`max_steps_run = max(3, int(mission.get("max_steps_per_pulse") or 15))`) | 一次巡航既要开网页、关弹窗、切 Tab、滚 5 屏、又要拟稿过自审发帖，15 步必爆（线上 `35/41` 撞死 `terminal_status:max_steps`）。且 `manage_pulse()`（`workspace.py:4257-4286`）未暴露 `max_steps_per_pulse`、`mission_mode` 参数。 |
| **B2** | **冷启动错开 `/i/flow/login` 浪费 5–14 步** | `src/sky/workspace.py:3297` (`start_url=cat["login_url"]`)、`workspace.py:3335-3351` (`complete_account_login` 未更新 `profile.start_url`)、`scheduler.py:469` (`boot_url = ... or profile.start_url`) | `x_49ec` 登录成功后 `profile.start_url` 永远停在 `https://x.com/i/flow/login`，导致每次巡航冷启动先弹登录框（Tasks `#4,#43,#49,#62`），`inspect_session_health` 因窗口标题已是 `Home / X` 漏检覆盖弹窗，AI 随后狂试 `type_secret` 报错 `no_credential_bound_to_profile`。 |
| **B3** | **无结构化 `pulse_runs` 战报与 `/` UI 错误可见性** | `src/sky/tasks.py:214-236` (`missions` 无失败计数/最近状态)、`scheduler.py:1264-1276`（仅 `done` 更新 cursor，失败零回写）、`workspace.py:1460-1477` (`_friendly_pulses` 仅吐 `pulses_run/status/window_label`)、`workspace_ui.py:3338-3388` | 连续 41 次失败在 `/` 的「自动巡航」页完全显示绿色正常开关；无单次 `SitRep`（步数、抓到几条线索、是否报错、最后原因、一键试跑与一键查看录屏/关键帧）。 |
| **B4** | **`manage_pulse` 默认时区 `Asia/Shanghai` 错配** | `src/sky/workspace.py:4283` (`timezone_id=prof.timezone_id or "Asia/Shanghai"`)、`workspace.py:3290-3298` (`connect_account` 未传 `timezone_id` 沿用 `profiles.py:155` 的 `"America/New_York"`)、`workspace.py:4265`（未接受前端传入 `timezone_id`） | 创建巡航不能在 UI/API 指定 `timezone_id`；若某海外号 `prof.timezone_id` 为空则硬回落 `Asia/Shanghai` 导致美东窗口错位 12 小时；反之国内号若未设时区又继承 `Profile` 默认 `America/New_York`！ |
| **B5** | **巡航→意图评分→`leads` 表完全断链** | `src/sky/tasks.py:3622` (`upsert_lead`)、`src/sky/commander.py:183, 325, 411` (`score_buying_intent`, `batch_score_buying_intent`, `evaluate_promo_policy`)、`src/sky/scheduler.py:1117-1347`、`src/sky/orchestrator.py:1966` | 巡航任务既没有注入 `result_schema` 要求结构化吐出 `candidates[]`，`scheduler.py` 结束时也不对 `result_out["result"]` 调 `score_buying_intent` / `evaluate_promo_policy` / `store.upsert_lead()`，导致 `leads` 表永远是 0 行。 |
| **B6** | **`T+0/T+2h/T+24h` 验活与战果回流完全断链** | `src/sky/media_router.py:978` (`plan_verification_schedule`)、`media_router.py:1123` (`classify_creator_manage_ocr`)、`media_router.py:1165` (`classify_public_forum_probe`)、`tasks.py:3029` (`update_interaction_verification`) | 上述 4 个函数在 `src/sky/` 业务主干里 **0 处调用**！且 `CREATOR_MANAGE_SITES`（`media_router.py:62-71`）**漏掉了 `x.com`**，`classify_creator_manage_ocr`（`media_router.py:1126-1131`）缺少 `reposts/retweets/replies` 字段提取，X 主帖发完后永远停在 `submitted` + `{}`。 |
| **B7** | **Turbo 自审误把导航 URL 当发帖正文（幽灵外链循环）** | `src/sky/orchestrator.py:1820` (`\bpost\b` 匹配 `"More menu ... of post"`)、`orchestrator.py:3027-3035` (`is_social_submit` 允许裸 URL 落入 `proposed_txt`)、`workspace.py:3984-3999` | 点击推文右上角 `...` 菜单或回复图标时，因目标描述含 `"post"`/`"reply"`，把地址栏键入过的 `https://x.com/...` 当作发帖正文，触发外链拦截死循环（Tasks `#26, #28` 实测复现 35 次）。 |
| **B8** | **缺乏账号分阶段日动作限流与作者级冷却锁** | `src/sky/tasks.py:311-329` (`interaction_ledger` 缺 `author_handle`)、`tasks.py:3163-3200` (`check_target_claimed` 仅查帖子级)、`scheduler.py:513-520` / `tasks.py:1541-1600` | 只有底层页面弹 429 时的被动 `CooldownSentinel`，没有主动的 `cold_start / warming / trusted` 分阶段每日发帖/回复/关注/私信硬配额与 `author_handle` 冷却锁。 |
| **B9** | **直连机房 IP / 时区错配零风控告警** | `src/sky/egress.py:144-145`（`proxy` 为空直接返 `aligned: True`）、`src/sky/workspace.py:1453`（`_friendly_account_list` 仅吐 `has_proxy: bool`，无风险级别与直连告警、无在线修改代理/时区接口） | 荷兰机房直连跑 `x.com` 美东号毫无提示，且用户在 `/` 界面无法在线绑定住宅代理或修改 `timezone_id`（只能删号重连）。 |
| **B10** | **`rules_md` 三重静默截断（`4000 → 1600 → 800`）** | `src/sky/workspace.py:3765` (`rules_md[:4000]`)、`src/sky/workspace.py:4058` (`rules_md[:1600]`)、`src/sky/campaign.py:253` (`persona[:800]`)、`src/sky/workspace.py:1844` (`mem_ctx[:600]`) | 线上 `rules_md` 已被切在 `4000` 字，而送进浏览器规划器的又被砍到 `800` 字、送进快通道被砍到 `600` 字，导致长篇运营规则与排期库形同虚设。 |
| **B11** | **`/checkin` 批量扫码中心未接入 `/` 工作台** | `src/sky/gateway.py:263, 638, 996`（仅后端路由与 MCP）、`src/sky/workspace.py` & `src/sky/workspace_ui.py`（0 入口、0 批次创建/预览弹窗） | 账号过期或 `cookie_expires_at <= 36h` 时，用户无法在 `/` 账号空间一键生成设备分组 `/checkin/<batch_token>` 二维码连扫任务。 |

---

## 第三部分：Skydive v1.6 端到端 Python 接线蓝图（Exact Wiring Specification）

> **架构设计原则**：保持 100% 零 CDP / 纯视觉 / 单 SQLite WAL 架构；所有表扩展通过 `TaskStore._migrate_schema()`（`src/sky/tasks.py:667`）增量幂等迁移（`CREATE TABLE IF NOT EXISTS` + `_add_missing_columns`），**零破坏现有 118+ 单测**。

### 3.1 数据层增量 Schema（`src/sky/tasks.py`）

在 `SCHEMA`（`tasks.py:37-456`）与 `_migrate_schema()`（`tasks.py:667-789`）中增量补齐 3 张轻量闭环表 + 3 处列扩展：

```sql
-- 1. 巡航结构化战报历史表（彻底解决 missions 41/41 黑盒无可见性）
CREATE TABLE IF NOT EXISTS pulse_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  mission_id INTEGER NOT NULL,
  task_id INTEGER,
  profile TEXT NOT NULL,
  site TEXT NOT NULL DEFAULT '',
  run_mode TEXT NOT NULL DEFAULT 'radar_scout', -- radar_scout | notifications | verify_metrics | publish_slot | warmup
  status TEXT NOT NULL DEFAULT 'running',       -- running | done | idle_skip | failed | blocked | rate_limited | quota_capped
  steps_used INTEGER NOT NULL DEFAULT 0,
  reflex_steps INTEGER NOT NULL DEFAULT 0,
  posts_scanned INTEGER NOT NULL DEFAULT 0,
  leads_captured INTEGER NOT NULL DEFAULT 0,
  replies_drafted INTEGER NOT NULL DEFAULT 0,
  replies_sent INTEGER NOT NULL DEFAULT 0,
  metrics_updated INTEGER NOT NULL DEFAULT 0,
  failure_reason TEXT NOT NULL DEFAULT '',
  summary_text TEXT NOT NULL DEFAULT '',
  desktop_seconds REAL NOT NULL DEFAULT 0.0,
  billed_tokens INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pulse_runs_mission ON pulse_runs(tenant_id, mission_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_pulse_runs_profile ON pulse_runs(tenant_id, profile, created_at DESC);

-- 2. 三层靶向观察名单表（Tier-1 头部狙击 / Tier-2 同行互关 / Tier-3 意图关键词）
CREATE TABLE IF NOT EXISTS radar_watchlists (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  profile TEXT NOT NULL DEFAULT '',             -- 绑定账号，空串表示租户共享
  site TEXT NOT NULL,
  tier TEXT NOT NULL DEFAULT 'tier2_peer',      -- tier1_sniper | tier2_peer | tier3_keyword
  label TEXT NOT NULL DEFAULT '',
  target_url TEXT NOT NULL DEFAULT '',          -- 如 https://x.com/i/lists/<id> 或 /search?q=...&f=live
  handles_json TEXT NOT NULL DEFAULT '[]',      -- ['@kylepoyar', '@OnlyCFO', ...]
  keywords_json TEXT NOT NULL DEFAULT '[]',     -- ['pricing hike', 'alternative to', ...]
  negative_terms_json TEXT NOT NULL DEFAULT '[]',
  max_age_min INTEGER NOT NULL DEFAULT 30,      -- Tier-1=20, Tier-2=120, Tier-3=1440
  auto_pilot_min_score INTEGER NOT NULL DEFAULT 88,
  baseline_done INTEGER NOT NULL DEFAULT 0,     -- 首轮静默建基线标志（防 7 天老帖轰炸）
  enabled INTEGER NOT NULL DEFAULT 1,
  last_scanned_at REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_watchlists_scope ON radar_watchlists(tenant_id, site, enabled, tier);

-- 3. 帖子双轨验活与数据回流计划表（对接 media_router.plan_verification_schedule）
CREATE TABLE IF NOT EXISTS verification_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  interaction_id INTEGER NOT NULL,
  profile TEXT NOT NULL,
  site TEXT NOT NULL,
  target_url TEXT NOT NULL DEFAULT '',
  stage TEXT NOT NULL,                          -- T+0_inline | T+15m_alt_proxy_probe | T+2h_early_screen | T+24h_piggyback_pulse
  mode TEXT NOT NULL DEFAULT 'creator_manage_ocr', -- creator_manage_ocr | status_page_ocr | same_tenant_alt_proxy
  due_ts REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',       -- pending | running | done | skipped | failed
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(interaction_id, stage)
);
CREATE INDEX IF NOT EXISTS idx_verif_due ON verification_jobs(status, due_ts, tenant_id, profile);
```

同时对已有 3 张表通过 `_add_missing_columns()` 增量加列：
- **`missions`**：新增 `mission_mode TEXT NOT NULL DEFAULT 'radar_scout'`、`watchlist_id INTEGER`、`consecutive_failures INTEGER NOT NULL DEFAULT 0`、`last_status TEXT NOT NULL DEFAULT ''`、`last_error TEXT NOT NULL DEFAULT ''`、`last_run_at TEXT NOT NULL DEFAULT ''`；并将默认 `max_steps_per_pulse` 从 `15` 升级为 **`28`**（`tasks.py:226, 1395`）。
- **`interaction_ledger`**：新增 `author_handle TEXT NOT NULL DEFAULT ''`、`lead_id INTEGER`、`verified_at TEXT NOT NULL DEFAULT ''`（支撑作者级冷却锁与 CRM 线索双向关联）。
- **`account_roster`**：新增 `account_tier TEXT NOT NULL DEFAULT 'cold_start'`（`cold_start | warming | trusted`）、`egress_risk_json TEXT NOT NULL DEFAULT '{}'`、`daily_limits_json TEXT NOT NULL DEFAULT '{}'`。

---

### 3.2 修复 `pulse_24x7` `9/9`（现已 `41/41`）连败的 5 点外科手术

#### 手术 1：修复 `start_url` 永远停留在 `/i/flow/login` 的登录死锁
- **位置**：`src/sky/workspace.py:42-58`（`PLATFORM_CATALOG`）与 `workspace.py:3335-3351`（`complete_account_login`）+ `scheduler.py:469`。
- **修复**：
  1. 在 `PLATFORM_CATALOG` 为每个平台补齐 `"home_url"`（如 `"x.com": {"login_url": "https://x.com/i/flow/login", "home_url": "https://x.com/home"}`、`"reddit.com": {"home_url": "https://www.reddit.com/"}`、`"xiaohongshu.com": {"home_url": "https://www.xiaohongshu.com/explore"}`）。
  2. 在 `complete_account_login()`（`workspace.py:3343` 后）加载 `prof = self.profile_store.load(target_name, tenant_id=tenant_id)`，若 `prof.start_url` 包含 `/login` 或 `/i/flow/login`，立即覆写为 `cat["home_url"]` 并 `profile_store.save()`！
  3. **存量自愈兜底（关键）**：在 `scheduler.py:469` 启动 `mission` 任务计算 `boot_url` 时，如果 `boot_url` 是 `/i/flow/login` 或 `/login` 且 `roster.stage == 'active'`，自动替换为 `watchlist.target_url` 或平台 `home_url`（从目标文本中解析出首选 URL 如 `https://x.com/notifications` / `https://x.com/home` 优先作为 `boot_url`）——**直接消除 NL 线上 `x_49ec` 每轮冷启动弹登录框浪费 5–14 步的顽疾**！

#### 手术 2：默认步数升级 + 确定性任务切片 + `SessionHealthSentinel` 补盲
- **位置**：`src/sky/tasks.py:226, 1395`、`src/sky/scheduler.py:514-518`、`src/sky/skills.py:228-234`。
- **修复**：
  1. `max_steps_per_pulse` 默认值从 `15` 提升至 **`28`**（`radar_scout` 推荐 `24`，`publish_slot` 推荐 `30`，`verify_metrics` 推荐 `12`），并对 `missions` 表存量 `max_steps_per_pulse == 15` 在升级配置或 UI 编辑时允许调整至 `24–35`。
  2. 拆分复合巡航目标：禁止单次 15 步巡航同时干“查通知 + 回评 + 读记忆 + 上传图发主帖 + 补首评”五件事！用 `mission_mode` 拆成原子脉冲：
     - `radar_scout`（扫 1 个 X List / 搜索 URL 抽结构化候选帖 → 退出落库 `leads`）；
     - `notifications`（只看 `/notifications`，抽真实人类互动/回评更新 CRM `mutual_or_engaged` 并回复）；
     - `verify_metrics`（顺路或轻量读已发帖状态与 5 项互动指标回写 `interaction_ledger`）；
     - `publish_slot`（由内容排期队列触发的确定性发布+首评，不混在闲逛巡航里）。
  3. 在 `skills.py:228-234`（`_LOGGED_OUT_WALL_RE`）补充 `"see what'?s happening"`、`"sign in to x"`、`"create account"`，且在 `inspect_session_health` 优先检测屏幕中央登录模态框，避免被底层残留窗口标题 `"Home / X"` 骗过。

#### 手术 3：修复 `manage_pulse` 默认时区 `Asia/Shanghai` Bug
- **位置**：`src/sky/workspace.py:4257-4286`、`src/sky/workspace.py:3262-3333`。
- **修复**：新增确定性区域时区映射 helper `_default_timezone_for_site(site: str) -> str`：
  - `CN_WALLED_GARDEN_SITES`（`xiaohongshu.com`, `douyin.com`, `channels.weixin.qq.com`, `bilibili.com`, `kuaishou.com`, `weibo.com`, `zhihu.com`）→ `"Asia/Shanghai"`；
  - `GLOBAL` 站点（`x.com`, `reddit.com`, `linkedin.com`, `tiktok.com`, `youtube.com`, `instagram.com`）→ `"America/New_York"`。
  - `connect_account()`（`workspace.py:3290`）显式传入 `timezone_id=payload_tz or _default_timezone_for_site(norm_site)`。
  - `manage_pulse()`（`workspace.py:4283`）改为：
    ```python
    eff_tz = str(payload.get("timezone_id") or prof.timezone_id or _default_timezone_for_site(site)).strip()
    max_steps = max(12, min(45, int(payload.get("max_steps_per_pulse") or 28)))
    ```
  - 同时支持 `action="update"` 与 `action="run_now"`（立即触发一轮试跑而不破坏既有排期游标），让操作者在 `/` 页面一键“立即试跑一轮”。

#### 手术 4：修复 Turbo 自审“幽灵导航 URL 死循环”（Tasks `#26/#28`）
- **位置**：`src/sky/orchestrator.py:1805-1844, 3025-3048`、`src/sky/workspace.py:3983-3999`。
- **修复**：
  1. 在 `orchestrator.py:1805` 的非提交白名单中新增菜单/导航触发器排除：`(?:more\s+(?:menu|options)|three[\s-]?dots|⋯|\.\.\.|overflow\s+menu|context\s+menu|reply\s+icon|speech[\s-]?bubble)`——点击推文右上角 `...` 图标或打开回复弹窗图标绝不是 `outbound_submit`！
  2. 在 `orchestrator.py:3034` **彻底禁止** `last_typed_draft` 为裸 URL（`^https?://\S+$`）且来源于地址栏导航（`address_bar_armed`）时回填为 `proposed_text`：在 `orchestrator.py:4287` 键入地址栏 URL 时**不写入 `last_typed_draft`**。
  3. 在 `orchestrator.py:3078-3101` 为同一步同类 `auto_turbo` 拦截增加连续熔断计数器（同一 `rej_core` 连续触发 `>=3` 次时强制停止循环或切 `manual_required`），杜绝 20 连撞烧光 Token。

#### 手术 5：结构化 `pulse_runs` 战报写入 + 连续失败退避熔断 + `/` UI 全量透出
- **位置**：`src/sky/scheduler.py:515-526, 1264-1365`、`src/sky/workspace.py:1460-1477`。
- **修复**：
  1. 在 `scheduler.py` 执行 `mission` 任务入口创建 `pulse_run_id = self.store.start_pulse_run(...)`；无论 `done`、`idle_skip`、`failed`、`blocked` 还是异常，在 `finally` / 完成路径**强制调用 `self.store.finish_pulse_run(...)`**，并同步回写 `missions.last_status`、`missions.last_error`、`missions.last_run_at` 和 `missions.consecutive_failures`（成功归 0，失败 +1）。
  2. **连续失败防烧钱熔断**：当 `consecutive_failures >= 3` 时，`missions.next_wake_at` 自动叠加指数退避（`3x` 间隔）；当 `consecutive_failures >= 5` 时自动暂停 `status='paused'` 并写入 `events` + 推送 Webhook 告警，**绝不出现 NL 线上连续 41 次盲目空烧 210 万 Token 的事故**！
  3. 升级 `workspace.py:1460` `_friendly_pulses(tenant_id)` 返回：`timezone_id`、`max_steps_per_pulse`、`mission_mode`、`last_status`、`last_error`、`last_run_at`、`consecutive_failures`、`recent_runs`（最近 5 条 `pulse_runs` 战报，含 `task_id`、步数、抓取线索数、Token 消耗与可一键打开的回放入口）。

---

### 3.3 巡航 → 结构化提取 → 意图评分 → `leads` 落库 → Sniper Reply 闭环接线

这是彻底点亮暗表 `leads` 与 `commander.score_buying_intent` / `evaluate_promo_policy` 的核心数据管道：

```mermaid
flowchart LR
    A["pulse_24x7 定时唤醒<br/>(scheduler.py:369)"] --> B["日配额 & 时区门禁<br/>check_account_daily_quota()"]
    B -->|通过| C["打开 Watchlist 目标页<br/>(X List / Search / Subreddit)"]
    C --> D["orchestrator.run_task()<br/>注入 RADAR_EXTRACT_SCHEMA"]
    D --> E["输出结构化 candidates[]<br/>(含剪贴板/OCR 核验 URL)"]
    E --> F["pipeline.ingest_radar_candidates()<br/>(scheduler.py 结束钩子)"]
    F --> G["Stage 1+2 评分<br/>commander.batch_score_buying_intent()<br/>+ evaluate_promo_policy()"]
    G --> H["作者级+帖子级去重锁<br/>check_target_claimed + author_cooldown"]
    H -->|score >= 55| I["store.upsert_lead()<br/>+ 预拟 Sniper Reply 草稿"]
    I --> J{"路由裁决<br/>(account_tier × score × Turbo)"}
    J -->|"cold_start 或 75<=score<88"| K["stage='reply_drafted'<br/>进 `/` 线索收件箱 1 键批准"]
    J -->|"trusted + Turbo + score>=88<br/>+ 通过 §7 双层自审"| L["自动排入 5m 错峰队列<br/>Camoufox 发送 -> stage='replied'"]
    J -->|"高危/限流/合规风险"| M["manual_required 挂起"]
```

#### 精确 Python 接线设计（5 步落地）

1. **在 `tasks.py:1579-1586`（`trigger_due_missions`）自动注入 `result_schema` 与 `params_json`**：
   当 `mission.mission_mode == "radar_scout"`（或目标包含 `Scout / Harvest / 线索 / 巡检`）时，入队任务自动挂载只读 `result_schema`（不破坏原有任务调用）：
   ```python
   RADAR_CANDIDATES_SCHEMA = {
       "type": "object",
       "properties": {
           "candidates": {
               "type": "array",
               "items": {
                   "type": "object",
                   "properties": {
                       "source_url": {"type": "string"},
                       "author_handle": {"type": "string"},
                       "title": {"type": "string"},
                       "snippet": {"type": "string"},
                       "age_minutes": {"type": "integer"},
                       "likes": {"type": "integer"},
                       "replies": {"type": "integer"},
                       "reposts": {"type": "integer"},
                       "community_rules": {"type": "string"},
                       "suggested_reply": {"type": "string"},
                   },
               },
           },
           "notifications_engaged": {
               "type": "array",
               "items": {
                   "type": "object",
                   "properties": {
                       "author_handle": {"type": "string"},
                       "source_url": {"type": "string"},
                       "event_kind": {"type": "string"},  # reply | follow | like | dm
                       "text": {"type": "string"},
                   },
               },
           },
           "summary": {"type": "string"},
       },
   }
   ```
   并在 `params_json` 写入 `{"start_url": watchlist.target_url, "watchlist_id": watchlist.id, "mission_mode": mission.mission_mode}`，使 `scheduler.py:469` 直接冷启动落到目标 List / 搜索页。
2. **新增纯视觉 OCR 兜底提取器（防止模型未显式按 schema 填完就提前结束）**：
   在 `orchestrator.py` 的 `done` 路径与 `scheduler.py:1264` 完成钩子中，除了读取 `result_out.get("result")["candidates"]`，若 `candidates` 为空但 `history` 里有 `clipboard_history` 复制出的帖子链接 + `step.action.note`（参考 NL 线上 Task `#46` S13 的真实日志：`note="Scribbler (@Defi_Scribbler) post: 18 AI creator programs..."`），由纯 Python 确定性正则从中提取兜底候选条目，确保零浪费。
3. **新增统一入库管线 `ingest_radar_candidates(...)`（建议新建 `src/sky/radar.py` 并在 `scheduler.py:1277` 调用）**：
   - **Step A（过滤自产 & 重复）**：跳过 `author_handle == own_handle`；对每条 `source_url` 计算 `target_key = canonical_interaction_target_key(site, source_url)`；若 `store.check_target_claimed(..., fleet_dedup=True)` 或 `leads` 中已处于 `replied / dismissed / won` 则跳过。
   - **Step B（意图打分 + 版规门禁）**：调用 `commander.batch_score_buying_intent(posts, target_keywords=wl.keywords, negative_terms=wl.negative_terms, decision_provider=decision_prov)` + 对每条调 `commander.evaluate_promo_policy(post.community_rules, site=site)`。对 Tier-1/Tier-2 名单命中者，赋予保底相关性加权（`+25` 避免纯干货讨论帖因缺买方词被误杀为 `0` 分，用 `custom_fields.signal_type = "tier1_sniper" | "tier2_peer" | "tier3_buyer_intent"` 区分）。
   - **Step C（预拟 Sniper Reply 草稿）**：对于 `intent_score >= 75` 且 `suggested_reply` 为空的候选，调用单次轻量文本 LLM（`DeepSeekPlanner` `effort="off"`, `max_tokens=320`，注入 `brand_voice + rules_md` 与 `x-growth-ops` §5.2/§5.3 禁词表）生成 1–3 句增量事实回复，并过 `commander.enforce_reply_promo_gate()` + §7.1 确定性硬检（零中文[英文号]、零主帖外链、零 `#hashtag`、零 AI 套话、与 `interaction_ledger` 近期 30 条 3-gram 去重）。
   - **Step D（落库 `store.upsert_lead()`）**：
     ```python
     saved = store.upsert_lead(
         tenant_id=tenant_id,
         site=site_val,
         source_url=cand["source_url"],
         target_key=t_key,
         author_handle=cand["author_handle"],
         title=cand["title"],
         snippet=cand["snippet"],
         intent_score=scored["intent_score"],
         promo_allowed=promo["promo_allowed"],
         stage="reply_drafted" if draft_reply else "captured",
         actor_origin="AGENT",
         assigned_profile=prof_name,
         custom_fields={
             "signal_type": sig_type,
             "watchlist_id": wl_id,
             "reasons": scored["reasons"],
             "draft_reply": draft_reply,
             "velocity": cand.get("velocity", 0.0),
             "age_minutes": cand.get("age_minutes"),
             "pulse_run_id": pulse_run_id,
             "stage_history": [{"at": _now(), "to": "reply_drafted" if draft_reply else "captured", "actor": "pulse_radar"}],
         },
         webhook_url=self.memory_store.get_webhook_url(tenant_id),
     )
     ```
   - **Step E（Turbo 自动发送 vs 1-Click Inbox 批准）**：
     - 若 `account_tier == 'trusted'` 且 `ws.is_turbo_mode(tenant_id)` 且 `scored["intent_score"] >= wl.auto_pilot_min_score`（默认 `88`）且作者冷却锁 + 日动作配额均通过：调用 `enqueue_lead_reply_task(store, lead, delay_s=random_5m_bucket)` 自动排入 `tasks`（带 `not_before_ts` 错峰，并在 `interaction_ledger` 立即预占 `live_status='scheduled'` 防并发重发）；
     - 否则留在 `leads`（`stage='reply_drafted'`），等待操作者在 `/` 线索收件箱中点 **「批准并发送」**（可原地微调文案后调用 `POST /api/v1/workspace/leads/<id>/approve` → 立即下发 Camoufox 任务并在右侧 `Live Computer` 实时观看发布！）。
4. **CRM 阶段自动晋升（`replied → mutual_or_engaged`）**：
   当 `notifications` 巡航捕获到 `notifications_engaged` 列表时，按 `author_handle` 反查 `leads` 中 `stage='replied'` 的记录，自动推进为 `stage='mutual_or_engaged'`，并在 `custom_fields.engagement_events` 追加对方回评/回关证据。

---

### 3.4 `T+0 / T+2h / T+24h` 双轨验活与战果数据回流接线

彻底激活 `media_router.py:978-1184` 与 `tasks.py:3029`（`update_interaction_verification`），实现 **零额外冷启动浪费（尽量搭巡航顺风车）** 的战果闭环：

#### 1. 补齐 `src/sky/media_router.py` 两处缺失
- **`CREATOR_MANAGE_SITES`（`media_router.py:62-71`）**：加入 `"x.com"` 与 `"linkedin.com"`，并将 `plan_verification_schedule()`（`media_router.py:978-1071`）升级为支持 3 阶段策略：
  - `T+0_inline`（发布任务收尾当下，顺手读取剪贴板真 URL + 画面状态确认，0 额外启动）；
  - `T+2h_early_screen`（`delay_s=7200`，针对 `single / canary / ab_probe` 主帖：检测早期曝光、互动与是否被折叠/限流；若 2h 内存在同一账号的巡航，直接搭便车执行）；
  - `T+24h_piggyback_pulse`（`delay_s=86400`，所有主帖与高优回复：次日巡航顺路回采最终 24h 战果，标记高表现 `Winner`）。
- **`classify_creator_manage_ocr()`（`media_router.py:1123-1143`）**：补齐 X / Reddit / 抖音 / 小红书全字段解析：
  - 在 `metrics` 字典中新增：
    - `"replies"`: `_extract_metric_value(raw, ("回复", "评论", "留言", "replies", "reply", "comments", "comment"))`
    - `"reposts"`: `_extract_metric_value(raw, ("转发", "转推", "分享", "reposts", "repost", "retweets", "retweet", "shares", "share"))`
    - `"views"` 增加 `"impressions"`, `"impression"` 关键词，且兼容 X 详情页格式 `"1,139 Views"`、`"2.4K Views"`、`12 Likes`、`5 Bookmarks`（如 NL Task `#28` 日志里已出现 `"1,139 Views"`）；
  - `_LIVE_CONFIRMED_RE` 增加 X 状态特征（`views|reposts|quotes|bookmarks|likes` 任意两项并存且不含 `"post is unavailable"` / `"this post was deleted"` / `"account is suspended"`）；
  - `_SHADOW_REJECTED_RE` 增加 `"this post is unavailable"`、`"post was deleted"`、`"violated the x rules"`、`"show probable spam"`。

#### 2. 精确接入发布→排验→顺风车执行→回写四步链
1. **发布落账同时排验（`orchestrator.py:1966-1996` + `scheduler.py:1192-1206`）**：
   - 修复 `_persist_task_interaction_if_needed()`（`orchestrator.py:1981-1982`）：若目标包含 `delete / remove / 删除`（如 Task `#31` 删旧回复），**不记作 `action_kind='reply'`**（应记为 `action_kind='delete'` 且不排验活）！
   - 当 `action_kind in ("post", "reply")` 且 `eff_url` 有效时，记录 `iid = store.record_interaction(..., author_handle=..., lead_id=...)` 后，立即调用：
     ```python
     sched = plan_verification_schedule(site_val, role=str(task.get("role") or "single"))
     store.schedule_verification_jobs(
         tenant_id=tenant_id,
         interaction_id=iid,
         profile=prof_name,
         site=site_val,
         target_url=eff_url,
         checks=sched["checks"],
     )
     ```
   - `T+0_inline` 当场对当前末帧 `pil_img` 跑一次 `classify_creator_manage_ocr(ocr_text)`，若确认已上线立即调用 `store.update_interaction_verification(iid, live_status="published", metrics=t0_metrics, target_url=eff_url, tenant_id=tenant_id)`。
2. **顺风车（Piggyback）优先 + 独立轻量兜底（`scheduler.py:366-378` & `scheduler.py:1264`）**：
   - **顺风车路径（0 额外冷启动）**：任意账号在 `scheduler.py:_execute_claimed_task` 结束准备释放 `lease` 前（`scheduler.py:1244` 处，此时 Camoufox 已经是热会话且登录态就绪！），查询 `due_jobs = self.store.claim_due_verification_jobs(tenant_id, prof_name, limit=2)`。对每个到期的 `verification_job`：
     - 若为 `public_forum_same_tenant_alt_proxy`（如 Reddit/linux.do 公共帖）且存在同租户备用代理，先走 0 容器 HTTP 探针 + `classify_public_forum_probe()`；
     - 若为 `x.com` / `xiaohongshu.com` / 创作者后台，直接在当前热 `lease.desk` 上用 `Ctrl+L` 打开 `job.target_url`（或创作者作品管理页），等页面落稳后截取原生帧跑 `ocr_text_for_verification(pil)` + `classify_creator_manage_ocr()`（必要时辅以 1 次 `effort="off"` 轻量读数校验），把 `views / likes / replies / bookmarks / reposts` 与 `live_status` 写回 `store.update_interaction_verification(job.interaction_id, ...)`，整个顺风车耗时仅 **`4–6 秒`、`0` 额外冷启动**！
   - **超时兜底路径**：在 `scheduler.py:_dispatch_loop()`（`scheduler.py:369` 紧随 `trigger_due_missions(now)` 后）每 60 秒扫描逾期超过 `20 分钟` 仍未搭上顺风车的 `verification_jobs`，为该账号自动入队 1 个 `max_steps=8` 的轻量 `verify_metrics` 任务，确保 `T+2h` 与 `T+24h` 100% 按时闭合。
3. **高表现 Winner 自动标注**：
   回写 `metrics_json` 时自动计算 `engagement_rate = (likes + replies*3 + bookmarks*4 + reposts*2) / max(1, views)` 与 `is_winner`（相对本账号近 20 帖中位数 `>= 2.0x` 且 `views >= 300` 或 `bookmarks >= 5`），在 `/` 战报流里亮起 `高表现` 标签并透出「按此钩子裂变」按钮。

---

### 3.5 分阶段日动作速率守卫、代理/时区风险检测、`rules_md` 扩容与 `/checkin` 接线

#### A. 分阶段日动作速率守卫（Daily Circadian Rate-Limit Guardrails）

直接对齐 `.agents/skills/x-growth-ops/SKILL.md` §4.1 & §6.2 与 `RedoraAI`（`reddit_tracker.go:528-728`）双时间窗（每小时 + 每日按账号本地时区归零）限流，新增 `check_and_reserve_daily_quota(store, tenant_id, profile, site, action_kind, tz_id)` 并在 `tasks.py:1579`（巡航唤醒）、`orchestrator.py:3057`（外发门禁前）及 `workspace.py`（排期发布前）三点强制校验：

| 账号阶段 (`account_tier`) | 判定标准（接入 `classify_day0_account_tier`） | 每日主帖上限 (`post`) | 每日回复上限 (`reply`) | 单小时回复上限 | 每日新关注 (`follow`) | 每日私信 (`dm`) | 最小间隔 & 外链策略 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`cold_start`**（破冰期） | Day 1–7 或 `trust_score < 40` 且非老号 | **`1`** | **`5`** | **`2`** | **`8`** | **`0`**（禁冷私信） | 回复间隔 `>=180s`；主帖与回复均禁推广外链（仅允许自己主帖的 `1st Self-Reply` 放一手信源链接） |
| **`warming`**（成长期） | Day 8–21 或 `40 <= trust_score < 70` | **`2`** | **`12`** | **`4`** | **`15`** | **`3`**（仅限已互动） | 回复间隔 `>=120s`；需先通过 `evaluate_promo_policy` |
| **`trusted`**（稳态/老号） | `trust_score >= 70`（或 Day-0 识别 `followers>=500` / `karma>=300`） | **`3`** | **`20`** | **`5`** | **`20`** | **`8`** | 回复间隔 `>=90s`；允许 `Turbo Mode` 自动放行高置信回复 |

- **实时配额透出**：在 `workspace.py:1418` (`_friendly_account_list`) 中实时聚合 `interaction_ledger` 当日（按账号 `timezone_id` 零点切分）动作数，输出：
  `"daily_quota": {"used": 2, "limit": 6, "breakdown": {"post": 1, "reply": 1, "follow": 0}, "tier": "cold_start"}`。

#### B. 代理 / 时区错配风控检测器（Proxy & Timezone Risk Detector）

针对 NL `:8775` 上 `x_49ec` 用荷兰机房直连跑美东 `x.com` 的致命隐患：

1. **升级 `src/sky/egress.py:133-165`**：新增无副作用的 `assess_account_egress_risk(profile, site, *, host_egress=None) -> dict[str, Any]`：
   - **Critical / Amber 风险规则**：
     - **`direct_datacenter_on_high_risk_global`**（**`severity: "high"`**）：当 `not profile.proxy`（或 `proxy_group == "direct"`）且 `site` 属于高风控海外平台（`x.com`, `reddit.com`, `linkedin.com`, `tiktok.com`, `instagram.com`）→ 给出明确告警：`直连机房 IP · 强烈建议绑定静态住宅代理`；
     - **`timezone_egress_mismatch`**（**`severity: "high"`**）：当已查得出口 IP 时区（或宿主机公网 IP 时区，如 `Europe/Amsterdam`）与 `profile.timezone_id`（如 `America/New_York`）UTC 偏移差 `>= 2h` → 告警：`出口时区 (Europe/Amsterdam) 与账号时区 (America/New_York) 不一致`；
     - **`region_pool_mismatch`**（**`severity: "high"`**）：当 `infer_region_pool(site) == "CN"` 却配置了海外 `America/*` 时区，或 `GLOBAL` 站点配了 `Asia/Shanghai` 出口。
   - **修复 `preflight_egress_gate()`（`egress.py:144-145`）**：当 `not profile.proxy` 时，不再谎称 `"aligned": True`，而是返回 `{"mode": "direct", "aligned": False, "risk_level": "high" if is_high_risk_site else "low", "warnings": [...]}`（保留非阻断以兼容本地开发与已有单测，但在 `events` 与 `account_roster.egress_risk_json` 落盘真实风险！）。
2. **新增账号在线配置修改 API（`workspace.py` + `gateway.py`）**：
   - 新增 `POST /api/v1/workspace/accounts/update` → `ws.update_account(tenant_id, account_id, proxy=..., timezone_id=..., device_label=..., account_tier=..., notes=...)`：
     - 立即更新 `profile.json`（含 `proxy`、`timezone_id`、`locale`）与 `account_roster`（`proxy_group`, `device_label`, `account_tier`）；
     - 若传入了新 `proxy`，可选立即触发一次 `preflight_egress_gate(prof)` 验活并自动对齐时区/国家，把结果写回 `egress_risk_json`；
     - 返回更新后的 `accounts` 列表（包含 `egress_risk`、`timezone_id`、`cookie_status`、`daily_quota`）。

#### C. `rules_md` `4,000 → 16,000` 字符全链路扩容（修复三重静默截断）

目前全链路存在 **4 处不一致的硬截断**，必须一次性同步对齐，否则只改一处依然会丢内容：

| 源码位置 (`file:line`) | 现有限制 | v1.6 升级后上限 | 说明 |
| :--- | :---: | :---: | :--- |
| `src/sky/workspace.py:3764-3765` (`update_memory`) | `brand_voice[:2000]`, `rules_md[:4000]` | `brand_voice[:4000]`, **`rules_md[:16000]`** | 彻底容纳完整品牌规程、禁用词表、观察名单与周排期档案，同时在返回体追加 `rules_chars` / `rules_limit: 16000` 供前端展示字数计量器 |
| `src/sky/campaign.py:253` (`format_planner_context`) | `persona[:800]` | **`persona[:4800]`**（带章节优先级：永远优先保留前 `1600` 字硬规则 + 按当前 `site` 过滤命中的章节，总长上限 `4800` 字，既保 KV Cache 前缀稳定又不撑爆上下文） | 解决当前 80% 规则被截断在规划器之外的致命 Bug |
| `src/sky/workspace.py:4058` (`review_outbound_with_turbo`) | `rules_md[:1600]` | **`rules_md[:6000]`**（Deterministic Layer 1 始终扫全量 `16000` 字符，Layer 2 总编审校传入前 `6000` 字） | 确保独立 AI 总编看得见完整合规红线与赛道标准 |
| `src/sky/workspace.py:1844` (`_run_fast_channel`) | `mem_ctx[:600]` | **`mem_ctx[:4000]`** | 快通道写稿与策划直接读到完整人设、禁词表与历史排期，不再失忆 |

#### D. `/checkin` 批量扫码中心与 Cookie TTL 接入 `/` 工作台

`checkin.py`（`MorningCheckinCoordinator` + `scan_profile_cookie_expiry`）和 `gateway.py:263, 638`（`/checkin/<batch_token>`）已经非常完备，只需补齐 3 处接线即完成全闭环：

1. **账号列表自带 Cookie TTL 实时健康度（`workspace.py:1418-1458`）**：
   在 `_friendly_account_list()` 中对每个账号读取 `r.get("cookie_expires_at")`（若为空或超过 6h 未扫，调用只读无锁的 `scan_profile_cookie_expiry()` 计算），返回：
   ```python
   "cookie_ttl_hours": round(rem_s / 3600.0, 1) if rem_s is not None else None,
   "needs_preemptive_refresh": bool(rem_s is not None and rem_s <= 36 * 3600),
   "device_label": str(r.get("device_label") or ""),
   ```
2. **新增工作台 Checkin Hub API（`gateway.py:880` 附近 + `workspace.py`）**：
   - `GET /api/v1/workspace/checkin/summary`：返回所有 `needs_checkin` / `logged_out` / `needs_rescue` / `cookie_ttl_hours <= 36` 的待续命账号列表（按 `device_label` 分组）及当前有效批次。
   - `POST /api/v1/workspace/checkin/batches`：接受可选 `account_ids`（默认勾选全部待续命账号），调用 `self.engine.checkin.create_batches_by_device(tenant_id=tenant_id, accounts=accs)`，返回每台设备的 `{device_label, batch_token, checkin_url, count, expires_at}`，前端在 `/` 账号空间一键弹出 **「批量扫码续命中心」** 弹窗（支持一键复制手机端 `/checkin/<batch_token>` 链接、展示设备分组进度、以及桌面端直接点「开始连扫下一号」调用现有 `/api/checkin/<batch_token>/next` 在弹窗或右侧 Stage 内逐个亮码扫码！）。
3. **扫码续命完成后同步修复 `start_url` 与 Cookie TTL（`scheduler.py:303-324`）**：
   在 `_checkin_deactivate_account()` 成功分支里，不仅把 `stage` 置为 `"active"`，还顺手调用 `scan_profile_cookie_expiry()` 更新 `cookie_expires_at`，并把任何残留 `/login` 的 `profile.start_url` 修正为平台 `home_url`，同时解除被挂起账号的巡航阻塞。

---

## 第四部分：v1.6 工作台新增 / 升级 API 契约汇总（供前端与后端实施对齐）

所有新增工作台路由均挂载在 `/api/v1/workspace/*` 下，严格复用 `gateway.py:164-182` 的 Cookie + `X-Sky-Workspace: 1` CSRF 校验与多租户 `tenant_id` 隔离：

| Method & Path | 对应后端入口 | 核心职责与返回载荷 |
| :--- | :--- | :--- |
| `GET /api/v1/workspace/leads` | `ws.list_leads(ws_tid, query)` | 返回 `leads[]`（含 `intent_score`, `stage`, `signal_type`, `author_handle`, `source_url`, `draft_reply`, `promo_allowed`, `assigned_profile`, `stage_history`）与各阶段计数 |
| `POST /api/v1/workspace/leads/<id>/approve` | `ws.approve_lead_reply(ws_tid, id, edited_reply, send_now)` | 1 键批准（可改字）→ 检查作者冷却锁 & 日配额 → 入队 Camoufox 回复任务 → 预占 `interaction_ledger(scheduled)` → 若 `send_now=true` 自动打开右侧 `Live Computer` |
| `POST /api/v1/workspace/leads/<id>/stage` | `ws.update_lead_stage(ws_tid, id, stage, snooze_hours, note)` | 推进 CRM 状态（`snoozed / mutual_or_engaged / dm_opened / won / dismissed`），记录审计轨迹 |
| `GET /api/v1/workspace/watchlists` & `POST /api/v1/workspace/watchlists` | `ws.list_watchlists` / `ws.manage_watchlist` | 增删改查 Tier-1 / Tier-2 / Tier-3 靶向观察名单（支持 X List URL、大V句柄、买方关键词、负向排除词） |
| `GET /api/v1/workspace/pulses/runs` | `ws.list_pulse_runs(ws_tid, mission_id, limit)` | 返回结构化 `pulse_runs` 战报流（状态、步数、抓到线索、发出回复、失败原因、Token、关联 `task_id`） |
| `POST /api/v1/workspace/pulses`（扩展） | `ws.manage_pulse(ws_tid, body)` | 兼容 `create/pause/resume/stop`，新增 `update`、`run_now`、`timezone_id`、`max_steps_per_pulse`、`mission_mode`、`watchlist_id` |
| `GET /api/v1/workspace/analytics/posts` | `ws.list_post_telemetry(ws_tid, profile, site)` | 返回 `interaction_ledger` 已发主帖/回复与 `verification_jobs` 状态：`live_status`、`views/likes/replies/bookmarks/reposts`、`is_winner`、`next_verify_at` |
| `POST /api/v1/workspace/analytics/posts/<id>/verify` | `ws.trigger_post_verification(ws_tid, id)` | 立即触发单条已发帖子的轻量验活与数据回采 |
| `POST /api/v1/workspace/accounts/update` | `ws.update_account(ws_tid, body)` | 在线编辑代理、时区、`device_label`、`account_tier`，即时返回 `egress_risk` 检测结果与 `daily_quota` |
| `GET /api/v1/workspace/checkin/summary` & `POST /api/v1/workspace/checkin/batches` | `ws.checkin_summary` / `ws.create_checkin_batches` | 汇总临期/掉线账号并一键签发按设备分组的 `/checkin/<batch_token>` 批量连扫链接 |

---

## 第五部分：验收测试与零回归核验清单（交付 `v1.6` 时必跑）

1. **单测门禁（`tests/test_v16_growth_ops_os.py` 必须覆盖以下 9 条确定性闭环用例）**：
   - `test_pulse_start_url_healed_from_login_to_home`：验证 `complete_account_login` 与 `scheduler` 均自动把 `/i/flow/login` 愈合为 `home_url` / `watchlist.target_url`；
   - `test_pulse_runs_sitrep_and_consecutive_failure_circuit_breaker`：验证成功/失败均写 `pulse_runs`，连续 5 次失败自动暂停并暴露 `last_error`；
   - `test_manage_pulse_timezone_defaults_by_region_and_explicit_override`：验证 `x.com` 默认 `America/New_York`、`xiaohongshu.com` 默认 `Asia/Shanghai`，不再强塞 `Asia/Shanghai`；
   - `test_turbo_review_ignores_nav_url_on_more_menu_click`：复现 NL Task `#26/#28` 场景，确认点击 `...` 菜单不再误把地址栏 URL 当主帖外链拦截；
   - `test_radar_pulse_extract_score_upsert_lead_and_1click_approve`：验证 `pulse_24x7` 提取 `candidates[]` → `batch_score_buying_intent` + `evaluate_promo_policy` → `store.upsert_lead()` → 预拟草稿 → 1 键批准入队并校验作者冷却锁；
   - `test_post_verification_schedule_and_piggyback_metrics_update`：验证发帖后自动建 `T+0 / T+2h / T+24h` `verification_jobs`，顺风车 OCR 解析 X/小红书 5 维指标回写 `interaction_ledger.metrics_json` 与 `live_status`；
   - `test_daily_quota_guardrails_cold_start_vs_warming_vs_trusted`：验证三阶每日发帖/回复/关注/私信硬限流与新号禁自动 Turbo；
   - `test_egress_risk_detector_flags_direct_ip_on_x_and_tz_mismatch`：验证荷兰机房直连 `x.com` 输出 `severity='high'` 告警且支持在线绑定代理更新；
   - `test_rules_md_16000_chars_preserved_and_checkin_hub_batches`：验证 `16,000` 字 `rules_md` 完整落盘、`format_planner_context` 不再 800 字腰斩，且 `/api/v1/workspace/checkin/batches` 正确签发设备分组短链。
2. **线上 NL `:8775` 安全验收原则**：升级部署后先对 `x_49ec` 执行 `start_url` 修正、`rules_md` 补全与 Watchlist 配置，再用单轮 `run_now` 干跑验证 `pulse_runs` 首次达成 `done` + `leads` 产生真实结构化记录（严禁在未经确认下向真实 X 账号发垃圾测试帖）。
