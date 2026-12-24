# 01 — `yikart/AiToEarn` & `dreammis/social-auto-upload` 源码级拆解与 Skydive `v1.6` 综合方案

> 撰写角色：`neon-aitoearn`（对应看板任务 `#13` / `#28`）  
> 基线约束：[AGENTS.md](../../../AGENTS.md) 10 条铁律、[docs/direction.md](../../direction.md)（零 CDP / 零 Playwright / 零 DOM 注入 / 单机 SQLite WAL / 零落盘流式媒体管道 / 全球官方 API + 国内 Camoufox 物理键鼠 / 零依赖膨胀）  
> 协同对齐：本报告第 7 节数据模型与接口提案已注明与同批调研文档 `02-postiz-cleanroom-scheduler-spec.md`（`publish_groups` / `publish_nodes`）及 `04-mobbin-linear-ux-spec.md`（5 空间工作台）的统一收敛点，供 `v16-architect` 合成 `docs/plans/v1.6-growth-ops-os.md`。

---

## 1. 仓库元数据与开源协议审计

| 维度 | `yikart/AiToEarn` | `dreammis/social-auto-upload` |
| --- | --- | --- |
| 本地克隆路径（gitignored） | `.state/teardown-repos/aitoearn-slice/AiToEarn` | `.state/teardown-repos/aitoearn-slice/social-auto-upload` |
| 实测 Commit HEAD | `625d43846ee5e1315e1177f166c9084540d075ee`（`feat: readme特别感谢表格样式优化`） | `ea113097bd14956975129f0008ecccd221d02218`（`Merge pull request #314 from huiguyy/docs/fill-only-routing`） |
| 根许可证 | `MIT License`（`LICENSE`, `Copyright (c) 2025 AiToEarn`） | `MIT License`（`LICENSE`, `Copyright (c) 2023 dreammis`） |
| **高危许可证例外 / 闭源耦合** | **`skills/aitoearn/SKILL.md` 第 4 行明确标注 `license: Proprietary`**；且国内小红书/抖音互动及发布强依赖闭源 Chrome 插件 `window.AIToEarnPlugin`（无开源源码）与托管中继 `aitoearn.cn` | Bilibili 上传器脱离浏览器转调外部 Rust CLI `biliup`（涉及 B 站私有/TV 端上传协议，违反 Skydive 不逆向国内私有协议红线） |
| 技术栈与体量 | **10 容器重栈**（`docker-compose.yml`：`mongodb`、`mongodb-rs-init`、`redis`、`rustfs`、`aitoearn-init`、`rustfs-init`、`aitoearn-ai`、`aitoearn-server`、`aitoearn-web`、`nginx`）；`aitoearn-web` `package.json` 含 **112 个 dependencies + 33 个 devDependencies**；`aitoearn-server` **56 个 deps**；`aitoearn-ai` **49 个 deps** | 单体 Python + Flask (`sau_backend.py`) + Patchright/Playwright + Chromium CDP/DOM + `stealth.min.js` + 本地 SQLite（明文存 Cookie 与本地大视频文件） |
| 结论定性 | **取其状态机/数据建模/草稿记忆/校验分层/MCP 契约思想**；严禁搬运其 5GB 微服务栈、Chrome 插件注入逻辑，且 **严禁复制 `skills/aitoearn/SKILL.md`（Proprietary）正文** | **取其血泪实测的平台 UI 顺序、字数/标签/封面/定时硬限制**，翻译进 Skydive 纯视觉 `src/sky/site_packs/*.json`；严禁采用其 Playwright/CDP/Cookie 明文存储/视频囤积引擎 |

---

## 2. `AiToEarn` 后端源码深度拆解（`project/aitoearn-backend`）

### 2.1 发布任务状态机与调度器（全仓最有价值的资产）

1. **11 态 `PublishStatus` 枚举**（`libs/mongodb/src/enums/publish.enum.ts:6-18`）：
   - `Failed(-1)`、`WaitingForPublish(0)`、`Published(1)`、`Publishing(2)`、`WaitingForUpdate(3)`、`Updating(4)`、`UpdatedFailed(5)`、`Queued(6)`、`PlatformScheduled(7)`、`WaitingForUserAction(8)`、`Canceled(9)`。
   - 配套来源审计 `PublishRecordSource`（`publish.enum.ts:26-34`）：`publish | task_link | offline_qr | web | api | internal | mcp`，以及链接解析状态 `PublishRecordLinkStatus`（`pending | ready | failed`）。
2. **多账号幂等记录 `PublishRecord`**（`libs/mongodb/src/schemas/publish-record.schema.ts`）：
   - 以 `(userId, flowId, accountId, accountType)` 唯一部分索引保证一次多账号扇出（fan-out）绝不重复创建子任务。
   - 关键跟踪字段：`platformWorkId`、`uniqueId`（`${accountType}_${platformWorkId}`）、`workLink`、`linkStatus`、`linkMeta`、`errorData`（含 `type/code/message/originalData`）、`pendingMediaJobs`、`pendingUpdate`。
3. **CAS 守卫与补偿回滚 `PublishStateService`**（`apps/aitoearn-server/src/core/channels/publish/tasks/publish-state.service.ts`）：
   - 每次状态跃迁均走 `updateByIdAndStatuses(taskId, allowedStatuses, update)` 乐观锁守卫，覆盖全生命周期方法：
     - 入队/启动：`markCreated` (`L40`)、`markQueued` (`L49`)、`markPublishingRetryQueued` (`L59`)、`markQueuedAsPublishing` (`L83`)、`markPublishingProgress` (`L99`)；
     - 终态/悬停：`markCreatedPublished` (`L69`)、`markPlatformScheduled` (`L129`)、`markWaitingForUserAction` (`L153`)、`markPublished` (`L203`，支持 TikTok `publishId -> finalPostId` 二次补齐合并)、`markFailed` (`L349`)、`markCanceled` (`L445`)；
     - 重试/更新：`markFailedAsWaitingForPublish` (`L382`)、`markFailedAsPublishing` (`L399`)、`markWaitingForUpdate` (`L476`)、`markUpdating` (`L497`)、`markUpdated` (`L503`)、`markUpdatedFailed` (`L547`)；
     - 队列投递失败补偿：`restoreQueuedToWaiting` (`L567`)、`restorePublishingToWaiting` (`L573`)、`restoreRetryStateToFailed` (`L415`)、`restoreWaitingForUpdate` (`L584`)。
4. **双定时扫描器 `PublishScheduler`**（`apps/aitoearn-server/src/core/channels/publish/scheduler/publish.scheduler.ts`）：
   - `loadTasksEnteringScheduleWindow`（`L24-L55`，`@Cron(CronExpression.EVERY_30_SECONDS)`）：每 30 秒拉取进入平台 `scheduleWindow`（默认 `DEFAULT_SCHEDULE_WINDOW_MS = 24h`, `L10`）的 `WaitingForPublish` 任务，先 `markQueued` 再投递延迟队列；入队失败立即 `restoreQueuedToWaiting`。
   - 分钟级超时清扫（`L65`，`@Cron(CronExpression.EVERY_MINUTE)`）：扫描卡在 `Publishing` 超 30 分钟的僵尸任务，若此前已通过 `checkpointPlatformWorkId` 落下平台 ID，则走 `finalize()/verify()` 收敛而非盲目重发。
5. **5 种完成策略 `CompletionStrategy`**（`apps/aitoearn-server/src/core/channels/publish/tasks/publish-task.service.ts:15,84,98,120,212,243,309`）：
   - `Sync`、`Polling`、`MediaFinalize`、`Webhook`、`UserHandoff`（典型如抖音扫码发布返回 `shareId / schema / shortLink / expiresAt`，停留在 `WaitingForUserAction` 等人扫码并双步轮询）。
   - 在重试之前先调用 `checkpointPlatformWorkId` (`L84`) 持久化远端草稿/作品 ID，防止网络抖动导致重复发帖；最多 3 次重试，遇不可重试鉴权错误自动将账号标为 `ABNORMAL`。
6. **三阶段快失败预检 `PublishFlowService`**（`apps/aitoearn-server/src/core/channels/publish/flows/publish-flow.service.ts`）：
   - 单个 `flowId` 扇出共享 `content` + 单账号 `overrides` + 辨别联合 `option`。在产生任何副作用前依次执行：① 通用字数/话题上限校验 → ② 平台 `provider.validate()` → ③ 服务端媒体探测（`image-size`/`ffprobe`）及同批次 `PublishMediaPreparationCache` 缓存复用。
7. **临时流式媒体封装 `MediaService.withUploadSource`**（`apps/aitoearn-server/src/core/channels/media/media.service.ts`）：
   - 拉取远端 URL 至临时目录、`finally` 块销毁，理念与 Skydive [media_router.py](../../../src/sky/media_router.py) 的 `EphemeralBrowserPipe` 同源；**但 AiToEarn 缺少 Skydive 已具备的 SSRF IP 固定校验、150MB 上限、同平台 SHA-256 去重锁以及无损元数据剥离**。

```mermaid
stateDiagram-v2
    [*] --> WaitingForPublish: createFlow (3-stage preflight)
    WaitingForPublish --> Queued: 30s cron enters scheduleWindow
    Queued --> WaitingForPublish: enqueue error rollback
    Queued --> Publishing: worker claims (CAS)
    Publishing --> PlatformScheduled: platform holds schedule
    Publishing --> WaitingForUserAction: UserHandoff (QR scan)
    Publishing --> Publishing: retry <= 3 (checkpointPlatformWorkId)
    Publishing --> Published: Sync / Polling / MediaFinalize / Webhook
    Publishing --> Failed: fatal or retries exhausted
    WaitingForUserAction --> Published: user confirmed
    WaitingForUserAction --> Canceled: expired / canceled
    Failed --> WaitingForPublish: manual retry / reschedule
    Failed --> Publishing: immediate retry
    Published --> WaitingForUpdate: edit metadata requested
    WaitingForUpdate --> Updating: worker claims
    Updating --> Published: markUpdated
    Updating --> UpdatedFailed: update error
```

### 2.2 `draft-box`、`agent-assets` 素材库与 AI 草稿风格记忆

- **三层资产抽象**：
  - `Asset`（底层存储元数据与 `expiresAt` TTL 索引）；
  - `MaterialGroup`（草稿夹，含 `platforms` 限定与 `isDefault` 默认保护）；
  - `Material`（可复用草稿卡：`libs/mongodb/src/schemas/material.schema.ts`，含 `mediaList`、`coverUrl`、`topics`、`useCount`、`maxUseCount`、`autoDeleteMedia`、`generationParams`）。
- **防矩阵撞库与自动抽帧**（`apps/aitoearn-server/src/core/content/material.service.ts`）：
  - `ensureVideoCover` (`L28`)：视频入草稿时自动截取 `t=2s` 首帧作封面；
  - `optimalInGroup` (`L130`)：优先挑选组内 `useCount` 最低的素材；
  - `transferToGroup` (`L151`)：跨组 `move | copy`；
  - `addUseCount` (`L190-L200`)：达到 `maxUseCount` 后自动下架/剪枝，防止多账号重复分发同一文案导致风控降权。
- **双轨 Prompt 严格隔离 + 风格记忆蒸馏**（极佳设计）：
  - `apps/aitoearn-ai/src/core/draft-generation/draft-generation-planner.service.ts`（364 行）：严格将 **视觉生成 Prompt**（保留原语言/画面要求，剥离 CTA/Hashtag/文案规则）与 **社媒正文 Prompt**（剥离“不要二维码/不要 Logo”等视觉负向约束）彻底拆开，避免大模型把视频提示词污染到发布正文。
  - `apps/aitoearn-ai/src/core/draft-generation/draft-generation-memory.service.ts`（155 行）：从近 90 天 / 最多 25 条样本自动蒸馏 ≤ 20 条短句稳定偏好（剔除一次性促销活动）存入 `draftGenerationMemories`。

### 2.3 账号分组、凭证健康度与限流配额

- **账号组 `AccountGroup`**（`libs/mongodb/src/schemas/account-group.schema.ts`、`apps/aitoearn-server/src/core/channels/accounts/account-group.service.ts`）：每用户唯一默认组（`isDefault` 受删改保护，删除非默认组时自动回迁账号），挂载 `proxyIp`、`countryCode`、`browserConfig`、`rank`。`Account` 缓存冗余统计与 `status`（`NORMAL=1 | ABNORMAL=0`）以及托管中继引用 `relayAccountRef`（`relay/relay-client.service.ts`）。
- **凭证防惊群刷新（极佳设计）**：
  - `apps/aitoearn-server/src/core/channels/accounts/credential-health.scheduler.ts:15-58`：每 10 分钟（`@Cron(CronExpression.EVERY_10_MINUTES)`）游标扫描 `threshold = now + 3600`（1 小时内到期）的凭证批量预刷新。
  - `apps/aitoearn-server/src/core/channels/auth/auth.service.ts:533-600`：单账号并发请求撞上过期时，由 `credentialService.tryRefresh` 抢占刷新锁；未抢到锁的并发调用方在 `5000ms` 内每 `250ms` 轮询等待获胜者结果（`L550-L552`），彻底杜绝 OAuth Refresh Token 并发踩踏失效。
- **限流短板（关键缺陷）**：仅有 API 入口级 `RateLimitGuard` 和事后错误分类器（`apps/aitoearn-server/src/core/channels/utils/platform-error-classifier.util.ts`），**完全没有针对养号阶段（冷启动/预热/成熟）的主动式单账号每日动作预算与昼夜节律配额**。

### 2.4 `Engage` 互动模块真相审计（重大发现：开源仓是空壳）

| 层次 | 源码证据 | 真实状态 |
| --- | --- | --- |
| 后端 REST v2 API | `apps/aitoearn-server/src/core/channels/engagement/engagement.controller.ts:25,48,73`（`GET /comments`、`POST /comments`、`POST /function`）及 `engagement.service.ts:31-102` | 仅包装官方 OAuth 平台的底层原子接口（Twitter / Facebook / Instagram / Threads / YouTube 评论读写与 12 种 `callFunction`），**无线索评分、无买方意图挖掘、无自动回复工作流** |
| **孤儿/死 Schema** | 全仓检索 `EngagementTask` / `EngagementSubTask` / `InteractionRecord` / `ReplyCommentRecord` / `EngagementTaskDistribution`，**仅命中 `libs/mongodb`、`libs/channel-db`、`libs/aitoearn-queue`、`libs/common`** | **0 个 Controller、0 个 Service、0 个 Worker 消费**，纯属开源剥离后残留的空表定义 |
| 国内平台（小红书 / 抖音） | `aitoearn-web/src/store/plugin/plats/xhs/index.ts:40,59-60,77,97-99,131`；`douyin/index.ts:5,47,62,69-70,85,100` | 全靠调用闭源浏览器插件 `window.AIToEarnPlugin.unifiedInteraction` / `xhsRequest('/api/sns/web/v1/comment/post')` / `douyinDirectMessage`；代码中明确注释 **“点赞、收藏、评论：统一使用自动化方案（避免 API 风控）”**，且小红书作品详情抓取注释已移除、抖音评论列表为未实现存根 |

**对 Skydive 的启示**：`AiToEarn` 在国内风控下的演进路线印证了纯 API 私有协议不可持续；但它的解法是**闭源 Chrome 插件 DOM 注入**（高检测风险、触犯 Skydive 零 CDP 红线）。Skydive 坚持 Camoufox + XTEST 物理键鼠 + 昼夜节律 `pulse_24x7` 才是真正合规且可长期存活的架构。

### 2.5 数据回采与快照模型

- `libs/channel-db/src/schemas/channel-account-data-snapshot.schema.ts` 与 `channel-work-data-snapshot.schema.ts` 采用**只追加时间序列快照**设计：`snapshotAt`、`fetchedAt`、`periodStartAt`、`periodEndAt`、归一化 `metrics` 结构（`viewCount / playCount / impressionCount / reachCount / likeCount / collectCount / commentCount / shareCount / saveCount / clickCount / engagementCount / watchTimeSeconds`）+ `rawResponse`，并通过 `analytics.service.ts` 同步最新摘要至 `Account` 冗余字段。
- **空心化警示**：虽在元数据中声明 `PostInsightCrawler` 作为 XHS/抖音/Twitter/TikTok/YouTube/快手数据源，但真实爬虫并未开源，属于其闭源 SaaS 服务。Skydive 应直接复用已有 `media_router.plan_verification_schedule` + `classify_creator_manage_ocr` 补齐真实零 CDP 回采。

---

## 3. `AiToEarn` 前端源码审计（`project/aitoearn-web/src/app/[lng]`）

实际顶层路由共 8 个：`accounts`、`agent-assets`、`ai-social`、`auth`、`chat`、`draft-box`、`tasks-history`、`websit`。

| 路由 / 组件 | 值得借鉴的亮点 UX | 臃肿、耦合与反模式（坚决剔除） |
| --- | --- | --- |
| `accounts`（`CalendarTiming` / `PCWeekView` / `CalendarRecord` / `AccountsTopNav`） | ① 月历（FullCalendar）/ 自定义 2 小时槽周历 / 移动列表三视图切换；② 乐观拖拽改期 + 接口报错自动回滚；③ 仅对 `QUEUED / PUB_LOADING` 条目执行 20 秒串行轮询，无空转风暴；④ 空间+账号分组下拉切换 | `accountCore.tsx` 用嵌套 `setTimeout(..., 1000)` 从 URL query 回填 `PublishDialog`，极易竞态；未登录国内账号强制引导下载闭源 `aitoearn-extension.crx` |
| `PublishDialog`（`DesktopPublishContent` / `usePublishDialog` / `usePubParamsVerify`） | ① 左侧可折叠/调宽草稿与素材抽屉，支持拖拽至右侧编辑器（带媒体类型兼容性守卫）；② **两步多账号流**（`step=0` 共享正文素材，`step=1` 逐平台覆写参数）；③ **双层实时校验**：硬阻断 `errParamsMap` vs 软提示 `warningParamsMap`（画幅/时长建议） | 以 `100dvw × 100dvh` 伪页面全屏弹窗 + `disableFocusTrap` 实现，抢焦点且无障碍体验差 |
| `draft-box`（`DraftBoxCore` / `AiBatchGenerateBar`） | 支持按组筛选、批量 AI 生成条、直接拖入排期发布弹窗 | 混入商业推广 `brandPromotion` i18n 命名空间，污染核心创作工作区 |
| `agent-assets` | 按任务产物沉淀多媒体卡片 | **只读陈列馆**，缺少“一键转为草稿 / 加入排期”闭环 |
| `ai-social` | — | 将营销落地页模块（`AgentFeatures`、`EcosystemDiagram`）混编进应用工作区，严重割裂心流 |
| `tasks-history` / `chat/[taskId]` | 实时步骤轨迹、随时终止、乐观收藏/重命名、防抖搜索 + 收藏过滤 | 无统一的右侧常驻实时云浏览器舞台耦合 |

**依赖膨胀实测审计（`project/aitoearn-web/package.json`）**：
- 共 **112 个直接依赖 + 33 个 devDependencies**。
- **幽灵 Ant Design**：仍捆绑 `antd`、`@ant-design/icons`、`@ant-design/nextjs-registry`，但全仓 `src/` 仅剩 **4 处真实 TS/TSX 引用**（1 处 `antd` `Button`：`ScrollButtonContainer/index.tsx:3`；3 处 `@ant-design/icons`：`AccountStatusView.tsx:2`、`SpaceGroupItem.tsx:3`、`ScrollButtonContainer/index.tsx:2`；另 1 处命中仅为 `store/plugin/docs/README.md:373` 文档示例）。
- **重复造轮子**：同时打包 **2 套富文本编辑器**（`lexical` + `@tiptap/*`）与 **3 套拖拽排序库**（`react-dnd` + `@hello-pangea/dnd` + `sortablejs`），外加 `echarts`、`openseadragon`、`html2canvas-pro`、`lottie-react`、`swiper`、`embla-carousel`、`driver.js` 等重包。
- **对 Skydive 的原则**：坚决保持 [src/sky/workspace_ui.py](../../../src/sky/workspace_ui.py) 的零构建轻量原生栈（0 Node、0 npm、0 Redis、0 Mongo），仅汲取其交互心智与状态反馈。

---

## 4. `AiToEarn/skills/` 与服务端 MCP 契约拆解

### 4.1 值得采纳的 35 个开源 `@yikart/nest-mcp` 工具设计模式

经核实后端共有 **35 个 MCP 工具**：
- `apps/aitoearn-server/src/core/channels/mcp/channels.mcp.controller.ts`：**22 个**
- `apps/aitoearn-server/src/core/content/content.mcp.controller.ts`：**10 个**
- `apps/aitoearn-server/src/core/unified-mcp/draft-generation.mcp.controller.ts`：**3 个**

优秀契约特征：
1. **紧凑 YAML 输出**（`toYamlTextResult`）：比冗余 JSON 节省约 30–50% LLM 上下文 Token。
2. **显式副作用标注**：在 tool description 中标明 `"Side Effect: yes."`，便于外层 Agent 做权限/审批门控。
3. **动态平台能力发现**：`listChannelPlatforms` / `getChannelPlatform` 返回字数上限、话题策略与 JSON Schema，消除调用方硬编码 Guessing。
4. **正文 `#话题` 服务端自动解耦**：当目标平台设 `nativeField: true` 时，服务端统一解析并从正文中剥离话题写入原生字段（`parseTopicsFromBody` / `stripTopicsFromBody` / `parseTopicInsertionsFromBody`）。
5. **完整任务控制原语**：`publishNow`、`updatePublishAt`、`cancelTask`、`retryTask`。

### 4.2 必须拒绝的闭源 / 商业推广 / 反模式

- `skills/aitoearn/SKILL.md:4`：**`license: Proprietary`** — 严格只做架构对比，禁止拷贝任何文本。
- `skills/claude-plugin-aitoearn/.mcp.json`：硬编码远程 `https://aitoearn.cn/api/ai/agent/mcp`，混入大量 DramaBox 短剧分销、任务广场 CPS 推广工具。
- `skills/aitoearn/references/browser-operations/guide.md`：暴露底层 Stagehand `browser_act / observe / extract` 原子工具（强 DOM 依赖、每步燃烧大量 Token），且文档自身承认不能充当发布兜底。

> **与 `02-postiz-cleanroom-scheduler-spec.md` 的收敛建议**：不要照搬 35 个碎工具把 LLM Tool Schema 撑爆；Skydive 当前已有 15 个高内聚 `sky_*` 工具（[src/sky/mcp_server.py](../../../src/sky/mcp_server.py)），`v1.6` 只需**新增 2 个多态折叠工具**（`sky_publish_studio` + `sky_publish_ledger`）即可覆盖草稿、预检、黄金槽位、多平台发布/改期/取消/重试与指标回查，同时吸纳 YAML 紧凑回显与 `Side Effect` 标注。

---

## 5. `social-auto-upload` 分平台实测暗坑 vs Skydive `site_packs/` 与 `media_router.py`

> `social-auto-upload` 实际包含 17 个 uploader 目录：`alipay`、`baijiahao`、`bilibili`、`dayu`、`douyin`、`hupu`、`ks`、`meta`、`tencent`、`tk`、`wechat`、`weibo`、`xhs`、`xiaohongshu`、`xueqiu`、`youtube`、`zhihu`。**完全没有 X (Twitter) 支持，也完全没有首评/延时自评（auto-plug）机制。**

以下逐平台将真实源码踩坑与 Skydive 现有 7 个站点包（`src/sky/site_packs/*.json`）对照：

| 平台 | `social-auto-upload` 源码实测暗坑与行号证据 | Skydive 现有站点包缺口 | 建议补入 `site_packs/*.json` / `media_router.py` 的规则 |
| --- | --- | --- | --- |
| **小红书** (`xiaohongshu.com`) | `uploader/xiaohongshu_uploader/main.py`：`target=video` / `target=image` 双 URL；标题硬限 `[:20]`；`#话题` ≤10 个，等待 `#creator-editor-topic-container .item` (`L448-L452`) 否则退格删裸词；`span.d-text` 存在 `pointer-events:none`（物理 XTEST 天然绕过）；封面弹窗默认「截取封面」→ 需切「上传封面」→ 等裁剪渲染 4s →「确定」；可选「添加内容类型声明」→「来源转载」 (`L470-L515`)；定时需 `>=2h`（`base_video.py:25` `MIN_SCHEDULE_LEAD_TIME`）；成功 URL `**/publish/success?**` (`L26`)。旧版 `xhs_uploader` 调 `window._webmsxyw` JS 签名（严禁借鉴） | [xiaohongshu.com.json](../../../src/sky/site_packs/xiaohongshu.com.json) 已覆盖 10 话题 / 5s 等待 / 2h 提前量 / 定时按钮文案变化 / 禁外链；**缺**：`title<=20`、封面 tab 切换、「来源转载」声明、`publish/success` 终态视觉锚点 | 增补 `max_title_len: 20`、`cover_tab_switch: ["截取封面","上传封面"]`、`reprint_declaration_flow`、`success_url_hint: "/publish/success"` |
| **抖音** (`douyin.com`) | `uploader/douyin_uploader/main.py`：兼容 `version_1`（`content/publish`）与 `version_2`（`content/post/video`，传完约 40s 挂载表单）；视频标题 `<=30`、图文标题 `<=20` / ≤35 图 / 正文 ≤1000 + BGM 抽屉；**严格顺序**：清 `.shepherd-element` / `mention-wrapper` 浮层 (`L687,L823,L1075`) →「自主声明」(`L482-L669`，含「内容由AI生成」) →「添加合集」(`L698-L709`) **先于**「设置封面」（否则 Semi portal 卡住遮挡合集下拉）；封面弹窗左侧 `+` 为 AI 参考图诱饵框，右侧 `.semi-upload-drag-area-main-text` (`L877-L882`) 才是真上传；等「完成」解除禁用态 + 二次确认；`uc_verification_component` (`L52`) 仅认完整鼠标事件链（XTEST 天然满足）；发帖中途可弹短信 2FA「获取验证码」(`L1081`) | [douyin.com.json](../../../src/sky/site_packs/douyin.com.json) 已覆盖 `重新上传` 徽标、先正文后话题、Escape+Blur 关浮层、左诱饵/右主拖拽区；**缺**：`title` 30/20 上限、**自主声明→合集→封面** 强制顺序、`shepherd` 新手引导遮罩清理、`完成` 禁用等待与二次确认、短信 2FA 转救急 | 增补 `max_video_title_len: 30`、`max_note_title_len: 20`、`max_note_images: 35`、`form_step_order: ["clear_overlays","declaration","collection","cover"]`、`sms_2fa_triggers_rescue: true` |
| **微信视频号** (`channels.weixin.qq.com`) | `uploader/tencent_uploader/main.py`：表单位于 `micro/content/post/create` iframe (`L616`)；传完偶发「切换视频号」(`.changeAccount-dialog`, `L696-L699`) 遮挡编辑框，需点「取消」/Esc；实时检测管理员扫码「实名验证」弹窗 (`L531-L548`)；传完 100% 且「发表」可点前禁止选合集/标签；`format_str_for_short_title` (`L97`) 严格 7–15 字白名单字符（仅字母数字与 `《》“”:+?%°`）；双封面（横 4:3 + 竖 3:4）；「视频标注」（`含AI生成内容`）独立于「声明原创」(`L792-L794`)；上传失败重试必须有界（`max_retries=3`, `L811`，点「删除」`L861` 后重传，防死循环） | [channels.weixin.qq.com.json](../../../src/sky/site_packs/channels.weixin.qq.com.json) 已覆盖禁直开 `/post/create`、7–15 短标题、传完 100% 再填元数据；**缺**：`切换视频号` 弹窗关闭、`实名验证` 触发 Skydive 救急短链、双封面比例、视频标注 vs 原创区分、重试上限 3、精确允许符号集 | 增补 `dismiss_switch_account_dialog: true`、`realname_qr_triggers_rescue: true`、`dual_cover_ratios: ["4:3","3:4"]`、`ai_label_separate_from_original: true`、`max_upload_retries: 3`、`short_title_allowed_punct: "《》“”:+?%°"` |
| **B 站** (`bilibili.com`) | `uploader/bilibili_uploader/runtime.py:15-43` 放弃浏览器，下载并调用外部 Rust CLI `biliup`（私有/TV 协议，Skydive 禁用）。参考 AiToEarn 官方 OAuth2 约束：`title<=79`、`body<=249`、`tags` 总长 `<=199`、分区 `tid`、自制/转载 | [bilibili.com.json](../../../src/sky/site_packs/bilibili.com.json) 已覆盖标签回车胶囊、二级分区、上传 100%、自制/转载；**缺**：标题/标签长度与定时提前量 | 增补 `max_title_len: 80`、`max_tags: 10`、`max_tags_total_len: 199`、`min_schedule_lead_hours: 2` |
| **TikTok** (`tiktok.com`) | `uploader/tk_uploader/main_chrome.py`：兼容 `iframe[data-tt="Upload_index_iframe"]` 或顶层 `div.upload-container` (`L163,L302`)；强制英文（US）界面保证锚点稳定；正文为 Draft.js `div.public-DraftEditor-content` (`L201`)；定时分钟按 **5 分钟档位取整** (`int(minute/5)`, `L124`)；可能弹 `Allow` 确认窗 (`L90-L91`)；发后跳转 `/tiktokstudio/content` (`L264`) | [tiktok.com.json](../../../src/sky/site_packs/tiktok.com.json) 已覆盖 100% + 版权预检 + 联想标签 + Direct Post vs Draft；**缺**：5 分钟定时取整、`Allow` 弹窗、Draft.js 粘贴提示、发布后管理页回跳确认 | 增补 `schedule_minute_bucket: 5`、`confirm_allow_modal: true`、`success_url_hint: "/tiktokstudio/content"`、`use_clipboard_for_draftjs_editor: true` |
| **YouTube** (`youtube.com`) | **`uploader/youtube_uploader/main.py:4-9` 重大发现**：未经 Google 合规审计的个人/小团队 Data API OAuth 项目上传视频会被**强制锁定为 `private`**，无法公开！因此 **Skydive 必须保留 `publisher_mode="browser"` 回退**。另有：`#` 触发 `tp-yt-iron-dropdown` (`L120`) 遮挡 `Next`；必选 `not made for kids` (`L276`)；Tags 藏在 `Show more`（逗号分隔 `<=500` 字符, `L285`）；必须在进度显示 Processing/Checks/Finished 后再点 `#done-button` (`L309`) 并抓取 `youtu.be` / `watch?v=` 链接 (`L315`) | [youtube.com.json](../../../src/sky/site_packs/youtube.com.json) 已覆盖剪贴板粘贴、无弹窗禁 Esc、非儿童单选、Checks 步骤；**缺**：`Show more` 标签上限 500、未审计 API 私密锁提示、保存播放列表弹窗关闭守卫、传完 100% 前禁关浏览器、发后链接抽取 | 增补 `tags_max_chars: 500`、`unaudited_api_locks_private: true`、`require_upload_finished_before_close: true`、`capture_publish_link_patterns: ["youtu.be/","watch?v="]` |
| **快手** (`kuaishou.com`) | `uploader/ks_uploader/main.py`：`react-joyride` 新手引导与 `react-joyride__spotlight` 遮罩 (`L458-L487`) 会拦截点击且传完可能复现；最多 3 个话题；AntD 二次确认弹窗「确认发布」；成功跳转 `article/manage/video?status=2&from=publish` (`L26-L29`) | [kuaishou.com.json](../../../src/sky/site_packs/kuaishou.com.json) 已覆盖封面就绪 +「确认发布」二次弹窗；**缺**：Joyride 遮罩清理、3 话题上限、成功页 URL | 增补 `dismiss_joyride_overlay: true`、`max_hashtags: 3`、`success_url_hint: "article/manage/video?status=2"` |
| **X (Twitter)** (`x.com`) | `social-auto-upload` **完全无支持**；`AiToEarn` 仅走付费官方 API v2（280 字、4 图 / 1 GIF / 1 视频 ≤140s / 512MB、分片 1MiB、`reply_to_tweet_id` / `quote_tweet_id` / `poll` / `made_with_ai` / `alt_text`），无延时自评工作流 | **缺失！** `src/sky/site_packs/` 目录下尚无 `x.com.json` | **新建 `src/sky/site_packs/x.com.json`**：主帖禁放外链（外链一键下沉至 `+60s` 延时首评）、Weighted Length v3（URL=23，中日韩/Emoji=2，普通 280 / Premium 长帖 4000）、≤4 图或 1 视频、发布后跳转主页采集真实 tweet URL 作为子回复锚点 |
| **加分借鉴：微博 / 知乎** | `uploader/weibo_uploader/main.py`：上传封面弹层 (`L453-L464`) 隐藏主表单直至裁剪完成；双井号 `#topic#`；必选二创 + `含AI生成内容` (`L347`)；DOM 常驻隐藏成功模板，必须核验**可见**「再发一条视频」按钮。**`uploader/zhihu_uploader/video.py:184,245,260` 绝佳工程规范**：点提交前先写本地 `submission_unknown` 预提交日志，若崩溃或超时未能确认新作品 URL，绝不盲目重发（避免双发！） | Skydive [media_router.py](../../../src/sky/media_router.py) 暂无通用提交前意图锁与 `submission_unknown` 语义 | 直接在 `v1.6` 发布引擎引入 `armed_at_ts` 预提交锁 + `unconfirmed` / `submission_unknown` 挂起态（与 `02-postiz-cleanroom-scheduler-spec.md` 完全同频） |

---

## 6. 对抗式 `xHigh` 综合裁决：吸收精华 vs 剔除糟粕

| 维度 | ✅ 吸收精华（符合 MIT / 零 CDP / 单机极简） | ❌ 坚决剔除（膨胀 / 反模式 / 违背红线） |
| --- | --- | --- |
| **状态机与防双发** | `AiToEarn` 11 态思想 + CAS 乐观锁 + `checkpointPlatformWorkId` + 30 分钟超时对账 + 知乎 `submission_unknown` 预提交日志 | 无状态裸跑队列、失败直接无脑重发主帖导致矩阵账号重复刷屏 |
| **调度与预检** | `PublishScheduler` 30s 窗口拉取 + `PublishFlowService` 三阶段快失败预检 + `PublishDialog` 硬阻断 vs 软警告双层提示 | MongoDB ReplicaSet + Redis + BullMQ 跨进程调度重栈 |
| **资产与防撞库** | `Material` 的 `useCount / maxUseCount` 自动防复用烧号、`ensureVideoCover` 首帧抽图、`DraftGenerationPlannerService` 视觉/正文双 Prompt 隔离、`DraftGenerationMemoryService` ≤20 条偏好蒸馏 | RustFS / S3 对象存储常驻 + `sau_backend.py` 本地永久囤积 160MB+ 视频（坚持 Skydive `EphemeralBrowserPipe` 零落盘） |
| **凭证与限流** | `CredentialService` 刷新锁 + 5s/250ms 等待防惊群；10 分钟预过期巡检；**补齐**主动式冷启动/预热/成熟日配额预算 | 仅靠事后 429 错误分类、缺少主动式昼夜节律动作预算；明文存 Cookie 进业务表 |
| **执行与互动** | `social-auto-upload` 全部真实平台表单顺序/字数/遮罩/双封面/实名弹窗规律，翻译为纯视觉 `site_packs/*.json`；YouTube 未审计 API 自动切 `browser` 模式 | Playwright/Patchright + CDP + `stealth.min.js`、`window.AIToEarnPlugin` 闭源插件 DOM 注入、小红书 `_webmsxyw` / B 站 `biliup` 私有协议逆向 |
| **前端与工具** | `CalendarTiming` 20s 增量轮询与乐观改期回滚、`PublishDialog` 共享→逐平台覆写两步流、MCP 紧凑 YAML + `Side Effect` 标注 + 动态能力发现 | `antd` 幽灵依赖 + 双富文本 + 三拖拽库（112 deps）、`ai-social` 营销页面混编、`aitoearn.cn` CPS 短剧推广、35 个碎片化 MCP 工具、`SKILL.md (Proprietary)` |

---

## 7. Skydive `v1.6` 原生 SQLite、REST API 与 MCP 落地提案

### 7.1 与现有 `src/sky/tasks.py` 及同批调研文档的收敛对齐

经核查 [src/sky/tasks.py](../../../src/sky/tasks.py#L37-L450)，现有 Schema 已具备 `tenants`、`tasks`（含 `not_before_ts` / `campaign_id` / `role`）、`account_roster`（含 `assigned_proxy_id` / `trust_score` / `cookie_expires_at` / `voice_card_json` / `publisher_mode`）、`tenant_proxies`、`missions`、`interaction_ledger`（含 `post_group_id` / `parent_id` / `delay_s` / `live_status` / `metrics_json` / `media_sha256`）、`leads`、`task_artifacts` 及 `workspace_*` 5 表。

**命名统一说明**：本拆解原生推导出的“草稿 + 排期组 + 节点 + 快照 + 风格记忆”能力，推荐在 `v1.6` 最终 Schema 中直接与 `02-postiz-cleanroom-scheduler-spec.md` 收敛为同一组表（避免双套队列）：

```sql
-- 1. 账号分组（吸收 AiToEarn AccountGroup；默认组防误删，挂载默认代理与时区）
CREATE TABLE IF NOT EXISTS account_groups (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  name TEXT NOT NULL,
  is_default INTEGER NOT NULL DEFAULT 0,
  default_proxy_id TEXT NOT NULL DEFAULT '',
  timezone_id TEXT NOT NULL DEFAULT 'UTC',
  region_pool TEXT NOT NULL DEFAULT 'GLOBAL',
  rank INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_account_groups_default
  ON account_groups(tenant_id) WHERE is_default = 1;

-- 2. account_roster 增补主动限流与分组字段（弥补 AiToEarn 无主动配额的短板）
-- ALTER TABLE account_roster ADD COLUMN group_id INTEGER;
-- ALTER TABLE account_roster ADD COLUMN timezone_id TEXT NOT NULL DEFAULT 'UTC';
-- ALTER TABLE account_roster ADD COLUMN warmup_tier TEXT NOT NULL DEFAULT 'cold_start'; -- cold_start|warming|trusted
-- ALTER TABLE account_roster ADD COLUMN daily_post_limit INTEGER NOT NULL DEFAULT 2;
-- ALTER TABLE account_roster ADD COLUMN daily_reply_limit INTEGER NOT NULL DEFAULT 8;
-- ALTER TABLE account_roster ADD COLUMN daily_actions_used INTEGER NOT NULL DEFAULT 0;
-- ALTER TABLE account_roster ADD COLUMN quota_reset_date TEXT NOT NULL DEFAULT '';

-- 3. 轻量草稿与素材引用库（吸收 AiToEarn Material useCount/maxUseCount，零大视频落盘）
CREATE TABLE IF NOT EXISTS content_drafts (
  draft_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  folder TEXT NOT NULL DEFAULT 'default',
  title TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  topics_json TEXT NOT NULL DEFAULT '[]',
  first_comment_text TEXT NOT NULL DEFAULT '',
  first_comment_delay_s INTEGER NOT NULL DEFAULT 60,
  media_refs_json TEXT NOT NULL DEFAULT '[]',       -- 外链 URL 或短命上传句柄，禁长期囤积大视频
  cover_ref TEXT NOT NULL DEFAULT '',
  target_sites_json TEXT NOT NULL DEFAULT '[]',
  platform_overrides_json TEXT NOT NULL DEFAULT '{}',
  source TEXT NOT NULL DEFAULT 'workspace',         -- workspace|mcp|remix|canvas
  use_count INTEGER NOT NULL DEFAULT 0,
  max_use_count INTEGER,                            -- 非空且 use_count>=max_use_count 时阻止复用防撞库
  status TEXT NOT NULL DEFAULT 'draft',             -- draft|ready|archived
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 4. 排期组与节点（建议直接收敛至 02 号文档的 publish_groups + publish_nodes，
--    吸收 AiToEarn flowId 幂等、CAS 状态机、checkpointPlatformWorkId 及知乎 armed_at_ts 预提交锁）
-- 核心附加约束：
--   UNIQUE(tenant_id, flow_id, profile, site)（防多账号扇出重复建单）
--   状态覆盖：draft | scheduled | queued | publishing | waiting_user_action |
--             platform_scheduled | partial | unconfirmed | published | failed | canceled
--   子节点支持 parent_node_id + reply_anchor(prev|root) + delay_s(+60s 溯源首评)
--   错误分类字段：error_category, error_code, error_msg, retryable

-- 5. 只追加作品指标快照（吸收 AiToEarn ChannelWorkDataSnapshot，最新值同步回 interaction_ledger）
CREATE TABLE IF NOT EXISTS work_metrics_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  interaction_id INTEGER,
  publish_group_id TEXT NOT NULL DEFAULT '',
  publish_node_id TEXT NOT NULL DEFAULT '',
  profile TEXT NOT NULL,
  site TEXT NOT NULL,
  platform_work_id TEXT NOT NULL DEFAULT '',
  work_link TEXT NOT NULL DEFAULT '',
  stage TEXT NOT NULL DEFAULT 'T+0',                -- T+0|T+2h|T+24h|manual
  live_status TEXT NOT NULL DEFAULT 'unknown',
  views INTEGER NOT NULL DEFAULT 0,
  likes INTEGER NOT NULL DEFAULT 0,
  bookmarks INTEGER NOT NULL DEFAULT 0,
  comments INTEGER NOT NULL DEFAULT 0,
  reposts INTEGER NOT NULL DEFAULT 0,
  extra_json TEXT NOT NULL DEFAULT '{}',
  fetched_ts REAL NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_work_metrics_target
  ON work_metrics_snapshots(tenant_id, interaction_id, fetched_ts DESC);

-- 6. AI 草稿风格记忆（吸收 AiToEarn DraftGenerationMemory，每账号/租户限 ≤20 条短规则）
CREATE TABLE IF NOT EXISTS draft_style_memories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  profile TEXT NOT NULL DEFAULT '',
  content_type TEXT NOT NULL DEFAULT 'post',        -- post|reply|thread
  preference_text TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'auto',              -- auto|manual
  created_at TEXT NOT NULL
);
```

### 7.2 REST API（扩展 [src/sky/gateway.py](../../../src/sky/gateway.py) `/api/v1/workspace/*`）

延续现有会话 Cookie + `X-Sky-Workspace: 1` CSRF 防护体系：

| 方法与路径 | 能力与来源映射 |
| --- | --- |
| `GET /api/v1/workspace/platforms` | 动态平台能力发现（读取 `site_packs/*.json`：字数、话题上限、定时提前量、是否需媒体、未审计 API 私密锁提示），消除前端硬编码 |
| `GET / POST /api/v1/workspace/drafts` | 草稿夹 CRUD、素材引用、`use_count/max_use_count` 防复用管理、一键 `promote` 到发布预检 |
| `POST /api/v1/workspace/publish/preflight` | 统一三阶段预检（硬阻断 `errors[]` + 软提醒 `warnings[]`，含 X Weighted Length v3、主帖外链一键移至 `+60s` 首评、抖音/小红书/视频号规则） |
| `GET / POST /api/v1/workspace/publish/groups` | 排期列表（周历/队列流，仅对 `queued/publishing` 增量轮询）与多账号扇出创建（`idempotency_key` 防重） |
| `POST /api/v1/workspace/publish/groups/<id>/run` | 单组操作：`publish_now` / `reschedule` / `cancel` / `retry`（`partial` 断点续发绝不重发已上线主帖） |
| `GET / POST /api/v1/workspace/account-groups` | 账号分组 CRUD 与默认代理/时区绑定（默认组不可删） |
| `POST /api/v1/workspace/accounts/<profile>/config` | 调整 `warmup_tier`、`daily_post_limit`、`daily_reply_limit`、`publisher_mode`（如 YouTube 未审计账号切 `browser`）、`timezone_id` |
| `GET /api/v1/workspace/telemetry` | 汇总 `work_metrics_snapshots` `T+0/T+2h/T+24h` 曲线、存活状态及高表现 `Winner` 裂变入口 |

### 7.3 MCP 契约建议（扩展 [src/sky/mcp_server.py](../../../src/sky/mcp_server.py)）

拒绝 `AiToEarn` 35 工具膨胀，采用与 `02-postiz-cleanroom-scheduler-spec.md` 一致的 **双多态折叠工具**，并在描述与返回中吸纳 `AiToEarn` 精华：
1. **`sky_publish_studio`**：动作枚举 `list_platforms | draft_upsert | draft_list | preflight | schedule | publish_now | reschedule | cancel | retry`（含 `[SIDE EFFECT]` 标记、YAML 紧凑摘要可选格式、`idempotency_key` 与 `body` 内 `#话题` 服务端自动解耦）。
2. **`sky_publish_ledger`**：动作枚举 `list_groups | get_group | telemetry | style_memory`（只读优先，返状态、`work_link`、`unconfirmed` 告警、`T+2h/T+24h` 快照与可复用草稿余量）。

### 7.4 立即可落地的低成本高收益补丁顺序

1. **站点包零风险增强**：补齐 [src/sky/site_packs/](../../../src/sky/site_packs/) 缺漏字段并新增 **`x.com.json`**（第 5 节矩阵）。
2. **YouTube `publisher_mode="browser"` 默认保护**：个人/未审计 OAuth 账号默认走 Camoufox 上传，避免 Google API 强锁 `private`。
3. **预提交意图锁**：在发布主动作触发前落库 `armed_at_ts`；超时/崩溃无法回读 URL 时置 `unconfirmed`，绝对杜绝矩阵重发事故。
4. **双层预检 + 主动日配额**：把 `title<=20`、视频号 `7–15` 白名单短标题、X 主帖外链下沉首评、以及账号冷启动日配额前置到统一预检闸口。
