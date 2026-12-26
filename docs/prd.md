# skydive-open PRD

产品方向见 [direction.md](direction.md)；各版本细节见 [plans/](plans/)；多方协作规矩见 [collaboration.md](collaboration.md)。本文站在整体描述产品现在是什么。

功能状态、现行规则和整体结构核对于：2026-12-21（v1.0–v1.4 核心代码与 Linux 长程基准已收口；v1.5 官方独立 Beyond-Muse 网页工作台、Workspace `Turbo Mode` 双层外发自审门禁、`#24` 净室标尺/三态落稳加固与 **Apex Pure-Vision CUA 引擎**已完成，通过双端 `156/156` 单测全绿 [Apex 基线 `149/149` + `#24` `7` 项] 与荷兰真机 `bench_long.py` [`n=5`] 冷态 `DS` `10/10=100%` [均值 `23,588` 计费 Token]、热态 `VSCR_ADAPT` `5/5=100%` [均值 `12,939` 计费 Token，最优 `5,032`]、全 21 轮真跑 `unfocused_typing == 0` 验收）。

## 谁在用、用来做什么

1. **平台主人 / 自营多账号运营者（第一阶段核心用户：nate）**：直接打开官方独立网页工作台（`/` 与 `/app`），或通过自己的 Agent（DSH / Claude Code / 脚本）管理分布在 X、Reddit、小红书、LinkedIn、linux.do、TikTok 及各类无 API 网页平台的几十上百个隔离工位，既能单人聊天办实事，也能无缝切到多账号矩阵批量发布互动与 7×24 定时巡航养号。
2. **定向邀请用户 / 外部独立开发者与增长团队（SaaS 租户）**：通过管理员签发的邀请令牌直登官方工作台，或挂载本平台的 **MCP Server** / 调用 **HTTP API**，由平台上的**客户专属 AI 运营总管**记住其品牌规矩与账号花名册，通过“1 号先遣探路固化攻略 → 百号错峰低 Token 量产”拿回带真实证据校验的交付结果。
3. **授权救急确认人（主人或租户本人）**：平时完全不盯屏幕；仅在客户自有账号首次扫码登录或突遇人机滑块/2FA 验证时，点开手机群卡片或接口返回的**一次性救急短链**，10 秒手动点过验证后一键交还 AI 续跑。

## 功能全景

### 1. 对外接入、客户专属总管与多租户计量（接单与编排大门）
- **零轮询任务级 MCP Server（`sky_dispatch` 25s 快返、`sky_task_wait` 单任务/整场战役 45s 零 Token 阻塞长轮询、建号、零知识凭据绑定、素材暂存与交付物取回、状态查询、长程使命控制，且 `stdio` 模式内置本地救急 HTTP 守护端口）**：已完成（v1.0）+ 本版增强（v1.3）
- **多租户 REST API、API Key 鉴权、`/api/health` 脱敏与租户公平排队（WFQ）**：已完成（v1.0）
- **带证据锚点的结构化结果交付（`result_schema` + X11 剪贴板真 URL 提取 + OCR 交叉核验防编造）**：已完成（v1.0）
- **租户用量账本与精密操作风 Web 控制台单页（`/console` 亮/暗自适应、WCAG 2.2 AA 对比度、移动端容器查询卡片化）**：已完成（v1.0）
- **按需水合客户专属 Super-Agent 总管（空闲 0 MB 内存；维护客户品牌记忆、板块禁忌与账号×邮箱×代理花名册；支持 `targets` 一对一异构参数表战役拆单）**：已完成（v1.1）
- **Canary-First 先遣探路门禁与 `Tenant×Site×ASN` 偏移对数正态错峰发车器（1 号未跑通固化前 2..N 号零槽位待命，跑通后按人类偏态间隔错峰入场防同秒齐射封号）**：已完成（v1.1）+ 本版增强（v1.2）
- **官方独立 Beyond-Muse 分屏 Super-Agent 工作台（`/` 与 `/app`，对标 Apple HI × Meta Muse × Linear）**：已完成（v1.5）+ 本版增强（2026-12-21）——可折叠四空间导航栏（`对话 / 账号空间 / 自动巡航 / 记忆与偏好`）、独立 `⌘K` 命令面板与零术语连接账号流程；中间三层流式对话（紧凑动态胶囊、嵌入式 Sentinel 安全审批卡 [批准 / 在线改字后按修改执行 / 拒绝 → `0ms` 单行回执]、结构化交付物卡片与中途纠偏/中止）；内置可选 **Workspace `Turbo Mode` 双层独立外发自审门禁**（`review_outbound_with_turbo`：第 1 层确定性拦截残缺碎字/未替换占位符/密钥泄漏/纯英文或 X 主帖禁外链等工作区规则违规，第 2 层独立总编模型结合画面与草稿复核，且对**注销账号 / 退出登录 / 关闭 2FA / 订单支付**强制触发 `manual_required` 硬红线熔断永不自动放行）及 `.agents/skills/x-growth-ops` 实战增长手册；右侧跨轮持久零 CDP `Camoufox` 实时云浏览器（`83px` 原生顶栏安全裁切、免接管直连物理键鼠/中文 IME 双端 FIFO 代理、`wait_ms` 长轮询防闪烁换帧、关键帧时间轴与 `10 分钟` 空闲自动回收）；统一访问门禁联动锁死 `/`、`/console`、`/canvas`、`/api/v1/*` 与 `/mcp`（含 `X-Sky-Workspace: 1` CSRF、`X-Frame-Options` 与 `Referrer-Policy`），达到 WCAG 2.2 AA 对比度（亮色 `≥4.85:1` / 暗色 `≥5.34:1`）并适配 `390×844` 移动端抽屉与单列弹窗。
- **SaaS 自助官网门户与 Stripe / 算力点储值在线自助计费**：以后（v1.6）

### 2. 账号身份资产、站外收码桥与跨系统指纹伪装（资产保险柜）
- **多租户隔离持久化身份目录（`browser_data/` 锁 `--password-store=basic` 保 Cookie 跨容器不丢，`Cache/Code Cache` 挂 `tmpfs` 退房即焚锁死单号磁盘 ~20MB）**：已完成（v1.0）
- **双浏览器引擎与真实 Mac / Windows 指纹伪装（轻量 `Chromium` + `Camoufox/Camoucat` C++ 源码级反指纹内核，在 Linux 容器内原生伪装 macOS / Windows 11 平台、逻辑分辨率与显卡指纹，拔除服务器软渲染标签）**：已完成（v1.1）+ 本版加固（v1.2）
- **单身份原生分辨率保留 + 开窗前 HTTPS/SOCKS5 代理出口与时区强制对齐硬熔断（零 `PySocks` 本地异步桥接）+ 单协程 `asyncio` 代理网关**：已完成（v1.0）+ 本版增强（v1.2）
- **单身份专属媒体进出管线（`media/` 目录，支持带 SSRF 防护 URL/流式预传、多文件一次性安全选入系统文件框，以及浏览器下载持久化回写与 `sky_artifact_get` 交付物取回）**：已完成（v1.0）+ 本版增强（v1.3）
- **宿主机只读邮箱 OTP 收码桥与零知识凭据/TOTP 2FA 盲填保险柜（`MailboxConnector` + `0o600` `CredentialVault`：0 密钥入容器、0 明文进大模型与剪贴板，支持密码与 RFC 6238 6 位动态口令物理盲填）**：已完成（v1.1）+ 本版新增（v1.3）

### 3. 双层槽位池、零内存休眠与双模式脉搏调度（调度中心）
- **双层槽位池（`max_active_slots` 活跃计算槽 + `max_frozen_rescue_slots` `cgroup.freeze` 零 CPU 冰封待救急槽 + 解封后 `_resuming_waiters` 最高优先级抢占回槽）**：已完成（v1.0）
- **预热 `--network=none` 纯图形哑沙箱槽位池（`standby` 预启动 + `:110..:899` 隔离 X11 软链 + 退房 Cookie 持久化回写）**：已完成（v1.0）
- **按需冷启即毁（`on_demand`）与 7×24 脉搏作息巡航（`pulse_24x7`，跨午夜作息窗 + `feed_unchanged_fast_check` 无新帖 2s 零 Token 快退 + 可选 `DecisionProvider` `watch_signals` 123ms 一眼百题筛线索雷达 + `ReflexSurfer` 零 Token 拟人养号）**：已完成（v1.1）
- **超时未激活冰封槽位自动刷盘零内存休眠（冻结满 180 秒无人点开则保存登录态销毁容器释放 100% 物理内存转 `hibernated_rescue`，点开短链 `<1.5s` 热挂载恢复）**：已完成（v1.1）

### 4. 单一极简 Linux X11 云桌面与硬件动力学手眼（执行房间）
- **Linux 纯图形哑沙箱容器（`tini + Xvfb + openbox + 浏览器 + xclip + socat`，0 平台密钥入容器，`chromium-lockdown.json` 封锁逃逸协议与保存密码弹窗；Mac/Win/Linux 装 Docker 皆可运行）**：已完成（v1.0）+ 本版加固（v1.2）
- **XTEST 真物理动力学拟人输入（每账号终身独立生物力学人格 + 双模中文/Emoji/剪贴板双向桥）**：已完成（v1.0）+ 本版增强（v1.2）
- **X11 硬件鼠标光标形态感知（`XFixesGetCursorImage` 0 Token 确认 `ibeam` 输入框真聚焦与 `hand` 可点击态，杜绝未点中盲敲）**：已完成（v1.1）
- **浏览器级 Playwright / CDP / DOM 注入自动化**：**放弃**
- **传统本地桌面客户端 RPA（微信/剪映/金蝶等）与 Win32/Quartz 原生驱动**：**放弃**（100% 聚焦互联网网页工作流，统一 Linux 容器底座）

### 5. 纯血 DeepSeek 伪全双工大脑与 TR-CSA 三层脑微技能自愈引擎（决策核心）
- **VSCR 纯视觉剧本引擎与抗广告漂移黄金轨迹回放（首通事后因果剪枝剥离空点/死区/冗余重焦提炼 `VisualPlaybook`，本地 ROI OCR + 无边框伪影 Sobel Edge-ZNCC 零 Token 回放，动态广告致纵向位移时自动退回 `±120px` `CSSV` 护栏局部 OCR 带宽吸附，带 `result_schema` 自动衔接终点结构化提取）**：已完成（v1.0）+ Apex 升级（2026-12-21）
- **双层攻略固化（`SemanticSOP` + 分辨率分桶 `VisualPlaybook` `<3ms`）、局部失配重入与 SaaS 脱敏公共条件反射池（`__public__`）**：已完成（v1.1–v1.4，租户私有优先、零 PII/零未参数化明文门禁晋升公共池，高频机械步骤局部加速提效、动态弹窗随时交回大脑）
- **TR-CSA 三层脑微技能引擎与全频谱操控闭环（`SiteAtlas` 跨任务缓存前缀 + `GuardedVisualSkill`/`call_skill` + `CSSV` 防误点 + High-DPI `0..1000` 定位 + `hover/double_click/right_click/drag/zoom/await_ready` + `InteractionLedger` 跨天情景记忆与机群防同帖扎堆 + `SessionHealthSentinel` 巡航体检）**：已完成（v1.2）+ 本版增强（v1.3）
- **三环伪全双工流水线与 Apex 四大纯视觉 CUA 支柱（`120ms` 零 PNG BGRA 方差掩码脊髓 + 思考期画面漂移门禁 + 可打断静态屏复合动作链 `actions` [`m≤5`，子动作逐一过安全门禁与焦点门禁，异变 `<120ms` 急刹 `batch_interrupted` 无损落账并保持 100% Append-Only 文本前缀缓存] + 输入前硬焦点与防误触热键门禁 [弹窗抢焦或未证实聚焦前 **0 按键发往 XTEST**，仅在 `refine_text_input_box` 内做有界 `probe_ibeam_input_focus`，实测 21 轮真跑 `unfocused_typing == 0`] + 零尾步空转 `CompletionJudge` [0 Token `[TERMINAL_CUE_DETECTED]` 终点提示 + 未提交草稿/`error_toast` 早退否决 + 提交后 `verify_goal` 兜底回收] + AST 安全白名单 `ptc.py` + 连续受阻才唤醒的 `effort=high` 慢脑任务单修复）**：已完成（v1.0–v1.5 Apex 升级，见 [research/2026-12-apex-cua-grounding-and-harness-synthesis.md](research/2026-12-apex-cua-grounding-and-harness-synthesis.md)）
- **Apex 5 级混合视觉定位路由（`specialist_grounder.py` MoG）与可插拔 `DecisionProvider`（默认 `SKY_GROUNDER_PROVIDER=none` + `SKY_DECISION_PROVIDER=none` 零必选外挂：`TombstoneMemory` 感知哈希死区排斥 → `<8ms` 0-GPU 微图标显著性检测 `detect_salient_ui_controls_in_roi`、宽屏双阶/暗底反相药丸按钮 `local_ocr_snap` 与 `<0.5ms` 零 OCR 浮动标签/右缘图标裁切 `refine_text_input_box` → 可选 SSRF 防护 `ui_tars` / `qwen_vl` / `gta1` `smart_resize(28)` 专家模型自消歧坐标 → 可选 `Gemini Decision 2` / `TypeSafe JEV` [`jev-1.16.0` LTSafe 262K] → DeepSeek `effort="off"` `3×` 标尺 + `[1]..[K]` 微图标锚点 + 红 `✕` 墓碑 `Crop-and-Zoom`）**：已完成（v1.1–v1.5 Apex 升级）

### 6. 按需人工救急与隐私合规护栏（兜底机制）
- **“付款码式”一次性远程可点击救急页与零隐私动力学反哺（防 IM 预览爬虫确认壳、秒级解冻推流、滑块轨迹 `(x,y,dt)` 平滑回放、仅脱敏采集物理鼠标速度/弧度/按压 `dwell_ms`/`devicePixelRatio` [严禁落盘任何键盘/文本明文] 并 70:30 混合校准单号拟人动力学、逃逸快捷键防火墙、取消状态严格保留）**：已完成（v1.0–v1.4）
- **默认零原图落盘隐私保护（全链路统一默认 `privacy_mode="hash"`）**：已完成（v1.0）
- **救急短链主动推送卡片（企业微信 / 飞书 / Telegram Webhook 实时告警）**：已完成（v1.1）

## 核心流程

```mermaid
flowchart TD
  A["客户或外部 Agent 调 MCP / API 下发单号或批量战役"] --> SA["按需水合客户专属总管 (空闲 0MB RAM)<br>加载客户记忆与账号花名册 → 绑定每号独立参数与邮箱收码源"]
  SA --> Gate{"同站点同意图同分辨率桶<br>已有双层攻略 (SOP + Playbook)?"}
  Gate -- "尚无攻略 (批量单自动锁住 2..N 号待命)" --> Canary["派 1 号先遣工位 (Canary) 探路<br>出口预检熔断 → 纯血 DS Low/Off + X11 光标确认 (卡住才升 DS High)"]
  Canary --> OTP{"遇邮箱 OTP 或真人滑块?"}
  OTP -- "邮箱验证码" --> Mail["宿主机 MailboxConnector 5s 安全剥离取码自动填入"] --> Canary
  OTP -- "真人滑块 / 首次扫码" --> Freeze["cgroup.freeze 冰封 (>3min 自动刷盘零内存休眠)<br>企微/飞书/TG 推一次性短链由客户 10s 点过"] --> Canary
  Canary -- "终点剪贴板真 URL + OCR 证据核验通过" --> Compile["事后双层固化器 (剪除废步)<br>产出 SemanticSOP + 分辨率分桶向量化 VisualPlaybook"]
  Compile --> Pacer["Tenant×Site×ASN 泊松错峰发车器<br>按随机人类间隔依次释放 2..N 号工位"]
  Gate -- "已有攻略" --> Pacer
  Pacer --> Reflex["VSCR 零 Token 脊髓反射执行<br>ROI OCR + 向量化边缘匹配 (<3ms) + X11 光标确认"]
  Reflex --> Drift{"偶发 A/B 弹窗或界面漂移?"}
  Drift -- "正常通过 (90%+ 步数)" --> Done["优雅刷盘保留登录态 → 销毁/归还槽位<br>交付带证据包的确定性结果"]
  Drift -- "某步锚点失配" --> Heal["0ms 切 DS Low + SemanticSOP 拍掉干扰<br>重对齐锚点切回零 Token VSCR 跑完剩余步骤"] --> Done
```

**走读**：无论是单号指令还是 10~100 号异构参数战役，系统先毫秒级唤醒该客户的专属记忆拆好一对一参数单；若该网站流程尚无攻略，自动只放 1 号先遣工位下水真跑（邮箱验证码宿主机安全收填，真人滑块往聊天群推 1 张短链卡片请客户点过），跑通验资后事后提炼出“语义 SOP + 同分辨率零 Token 视觉剧本”；随后 2..N 号按真人随机间隔错峰上场，90% 步数零 Token 极速复现，偶发弹窗 1 步拍掉重回轨道，最终笔笔带真凭实据交差。

## 现行规则

1. **零自动化注入与大脑出容器双红线**：严禁开启 CDP / Playwright / WebDriver；云端桌面容器必须以 `--network=none` 纯图形哑沙箱运行且**零平台密钥/邮箱密钥入容器**。
2. **合法自有身份与拒绝黑产红线**：平台仅托管客户合法持有的账号身份与代理；严禁破解/绕过 CAPTCHA（一律走一次性短链由客户本人完成），严禁承接匿名垃圾注册与刷量黑产。
3. **启动前代理硬熔断与同站错峰**：开窗前必须完成代理出口与时区校验（失败直接熔断绝不裸奔）；同租户同站点多账号批量任务必须错峰入场，严禁毫秒级齐射。
4. **先跑通后编译、纯 DeepSeek 开箱可用与证据防幻觉**：严禁事前空想写死长攻略；未配 `TYPESAFE_API_KEY`（默认 `SKY_USE_JEV=0`）必须 100% 正常运行；凡要求返回链接或页面数据的任务，必须经剪贴板或 OCR 交叉核验；邮箱收码必须剥离原始 HTML 防 Prompt Injection。
5. **默认零原图落盘与新接口 `n≥5` 基准门禁**：默认 `privacy_mode="hash"` 不落盘原始截图；`Tool Calls`、多图拼图、`diff_crop_on_stall`、`Files API` 等默认关闭，须过 `scripts/bench_long.py` `n≥5` 不劣于纯 JSON 单图基线才可开启。

## 术语

- **客户专属总管（Tenant Super-Agent）**：每个租户独立拥有、记忆持久化在磁盘（空闲 0 MB 内存）、按事件毫秒级水合的顶层拆单与记忆编排器。
- **云工位 / 身份（Profile & Slot）**：绑定独立持久化 `browser_data/`、`media/`、固化分辨率、Camoufox Mac/Win 指纹画像与住宅代理的 Linux 容器桌面；支持 `active`、`frozen_rescue`（0% CPU）与 `hibernated_rescue`（0 MB RAM）三级弹性状态。
- **先遣工位（Canary）与双层攻略（`SemanticSOP` + `VisualPlaybook`）**：批量新任务中唯一先下水探路的 1 号工位；跑通后同时提炼出供大模型消弹窗的 250 字语义秘籍（`SemanticSOP`）和供本地反射跑的分桶向量化视觉剧本（`VisualPlaybook`）。

## 整体怎么搭的

1. **接单网关、官方独立 Web 工作台、专属总管战役编排与开源无限画布直连桥（`gateway.py` + `workspace.py` + `workspace_ui.py` + `mcp_server.py` + `canvas_bridge.py` + `commander.py` + `campaign.py` + `ui.py`）**：挂载 `/` 与 `/app` 官方 Beyond-Muse 分屏 Super-Agent 工作台（含四空间可折叠导航、统一访问口令/邀请门禁、快慢双通道路由、SSE 流式总线、Sentinel 内嵌审批改字状态机、Workspace `Turbo Mode` 双层外发自审门禁与跨轮持久实时云浏览器），同时 100% 保留 REST API、零轮询 MCP Server（含 `MCP App` `ui://skydive/campaign-canvas`）、防爬虫平滑救急台（`/rescue/<token>`）、早间连扫台（`/checkin/<token>`）、无限画布桥（`/canvas`，支持 Cookie + CSRF 预检）与精密运维控制台（`/console`）。
2. **常驻 WAL 账本与错峰脉搏调度器（`tasks.py` + `scheduler.py`）**：SQLite WAL 统一管理租户公平队列（WFQ）、单账号互斥锁、Canary 先遣门禁、`Tenant×Site×ASN` 错峰节律、跨午夜 `pulse_24x7` 巡航与 `usage_ledger` 计量。
3. **预热哑沙箱池、异步代理桥与只读收码桥（`slot_executor.py` + `proxy.py` + `egress.py` + `mailbox.py` + `notify.py`）**：宿主机跑 `asyncio` HTTP/SOCKS5 代理网关、防注入邮箱 OTP 收码桥与企微/飞书/TG 通知器；容器 `--network=none` 只跑图形与 Chromium/Camoufox（含 `Dockerfile.camoufox` Mac/Win 指纹伪装）。
4. **物理动力学与硬件光标感知桌面层（`desktop.py` + `pixels.py`）**：120ms 零 PNG BGRA 抓帧脊髓、Minimum-Jerk 动力学弧线鼠标、双模中文输入、剪贴板桥与 X11 `XFixes` 光标形态硬件信号。
5. **双层攻略局部重入反射器、Apex 5 级混合定位、纯血 DeepSeek 三环大脑与可插拔 `DecisionProvider`（`playbook.py` + `orchestrator.py` + `planner_deepseek.py` + `grounding.py` + `specialist_grounder.py` + `decision.py` + `ptc.py`）**：Tier-0 零 Token 向量化 + `±120px` 抗广告漂移反射回放 → Tier-1 `DS Low + SemanticSOP` 弹窗补刀后局部重入 → Tier-2 `DS Low/Off` Append-Only >95% 缓存探路、静态屏可打断复合动作链 `actions`、输入前硬焦点防热键门禁、`CompletionJudge` 零尾步判终与 5 级 `MoG` 狙击定位（`TombstoneMemory` + `<8ms` CPU 微图标/暗底药丸 OCR/`refine_text_input_box` + 可选 `ui_tars`/`qwen_vl`/`gta1` & `DecisionProvider` + `3×` 标尺放大）→ Tier-3 `DS High` 卡顿任务单重修。

## 版本地图

| 版本 | 目标 | 状态 | 计划 |
| --- | --- | --- | --- |
| v0 | 单机纯视觉试验原型（Xvfb + XTEST + DeepSeek + 必选 JEV + 常驻任务单 G++ 基准） | 已完成 | 历史记录见 [REVIEW.md](REVIEW.md) |
| v1.0 | SaaS 云桌面与纯血 DeepSeek 百倍全双工底座（去 DOM 旧栈、VSCR 零 Token 剧本、Append-Only 95% 缓存纯血大脑、预热哑沙箱+冰封槽+Camoufox 双核、动力学中文/剪贴板桥、高工艺救急/控制台、零轮询 MCP） | 进行中（代码与两轮监督官终审已完成，待 Linux 真机点火收官） | [plans/v1.0-saas-foundation.md](plans/v1.0-saas-foundation.md) |
| v1.1 | 客户专属按需水合 Super-Agent 战役编排、1 号先遣双层攻略固化（SOP+分桶向量化剧本局部重入）、宿主机安全邮箱 OTP 收码桥、X11 光标硬件感知、Camoufox Mac/Win 指纹伪装、冰封槽 180s 零内存休眠、IM 救急卡片推送与可插拔 `DecisionProvider` | 进行中（已完成首轮 Linux 真机实测，遗留 5 项环境/回放阻断并入 v1.2 清零） | [plans/v1.1-campaign-superagent.md](plans/v1.1-campaign-superagent.md) |
| v1.2 | `TR-CSA` 三层脑微技能引擎（`SiteAtlas` 跨任务缓存前缀 + `GuardedVisualSkill` / `call_skill` + `CSSV` 三模态防误点 + `CooldownSentinel` 限流退避 + 强制终点验资 + 单号生物力学行为熵）与 Linux 真机五大阻断清零 | 进行中（架构方代码与三轮红队终审已收口，待 Linux 真机复跑验收） | [plans/v1.2-trcsa-and-linux-hardening.md](plans/v1.2-trcsa-and-linux-hardening.md) |
| v1.3 | 数字员工完整闭环与全频谱操控加固（全频谱手势/High-DPI 定位/原生 `zoom`/`HOST_FACTS`、宿主机 `CredentialVault` 零知识凭据与 TOTP 2FA 盲填 + 巡航封号/掉线哨兵、多图安全上传 + `await_ready` 视频会合 + `sky_artifact_get` 下载回传、`InteractionLedger` 跨天记忆与防同帖扎堆、Cookie WAL 优雅排空 + 无边框 Openbox + `stdio` MCP 内置救急） | 进行中（架构方代码与四轮红队终审已收口，待 Linux 真机验收） | [plans/v1.3-digital-employee-envelope.md](plans/v1.3-digital-employee-envelope.md) |
| v1.4 | 专属数字军团总管（内置可插拔 `CommanderBackend` [默认 `native_deepseek` + 可选 `DSH/Claude Code`] + 对外 MCP / 含 `ABTestGateNode` 的 `CampaignFlowDAG`）与全球+国内双轨零留存精益闭环（4 大潜伏漏洞与完整 Biba 污点门禁清零 + SQLite 读写分离 + 弹性 `leads` 表、地域分池 `4:1` 代理编组与统一 `credits_ledger` 算力点账本、海外官方 API 直传 vs 国内即发即焚过路、分级双轨原生验活 + 可证伪 `site_packs`、双核 Cookie/经验会话寿命预检与早间按物理手机分组连扫签到台、SaaS `__public__` 公共条件反射池、零隐私救急手部遥测与落点高危按钮视觉熔断） | 已完成核心代码与 Linux 真机长程基准收官（`118/118` 单测全绿，`DS`/`DS_ADAPT`/`VSCR_ADAPT` `5/5`，默认 `VSCR` `4/5=80%`、均值 `23,042` 计费 Token、热态 `run4` 仅 `2,679` 计费 Token；真实社媒 OAuth/创作者后台联调跟随实操推进） | [plans/v1.4-digital-legion-superagent.md](plans/v1.4-digital-legion-superagent.md) |
| v1.5 | 官方独立 Beyond-Muse Super-Agent 网页工作台与 Apex 纯视觉 CUA 升级（`/` & `/app` 四空间可折叠导航 + 跨轮持久零 CDP `Camoufox` 视窗 + `83px` 顶栏裁切 + 免接管直连键鼠/中文 IME + Sentinel 改字审批与 Workspace `Turbo Mode` 双层外发自审门禁 + `.agents/skills/x-growth-ops` 实战技能包 + Apex 5 级 `MoG` 定位/硬焦点防热键门禁/`CompletionJudge`/可打断复合 `actions`/抗漂移 `VSCR` + `#24` 可选坐标标尺/三态落稳/剪贴板保护 + 统一门禁/CSRF + WCAG 2.2 AA + `390×844` 移动端适配） | 已完成（合入主干双端 `156/156` 单测全绿 [Apex 基线 `149/149` + `#24` `7` 项]；荷兰真机 `bench_long.py` `n=5` 冷态 `DS` `10/10=100%` [均值 `23,588` 计费 Token]、热态 `VSCR_ADAPT` `5/5=100%` [均值 `12,939` 计费 Token，热态最优 `5,032`]，全 21 轮真跑 `unfocused_typing == 0`） | [plans/v1.5-muse-web-workspace.md](plans/v1.5-muse-web-workspace.md) |
| v1.6 | **Growth Operations OS**（基于 4 份源码拆解统一升级：`publish_groups`/`publish_nodes` 线程与 `+60s` 延迟首评防双发引擎 + DST 黄金时间槽 + `x.com` 等站点包增强、`pulse_runs` 战报与 5 连败熔断、`watchlists`→意图评分→`leads`→Sniper Reply、`T+0/T+2h/T+24h` 顺风车验活与 `winner_flag`、分阶段日配额/代理风险告警/`rules_md` `16,000` 字扩容、`/checkin` 纯前端 SVG 二维码连扫、双工具 MCP 及 Beyond-Muse 5 空间零 Emoji UI） | 已完成（双端 `190/190` 单测全绿，`inquisitor` R3 `ART 98/100`、`ENG 98/100` `UNCONDITIONAL_PASS`，NL `:8775` 无损升级至 42 表） | [plans/v1.6-growth-ops-os.md](plans/v1.6-growth-ops-os.md) |
| v1.6.1 | **7×24 真机试跑前置止血与降本加固**（`_ws_media`→容器素材导入与用后即焚、主帖真 `release_url` 闭环与空 `parent_url` 硬阻断、`publish_now`/`requeue_stale` 零双发底线、有界 SQLite 只读连接池 + 64MB WAL 上限、Camoufox 缓存清理与非 root `tmpfs`、`workspace` `RLock`/旧租约防漏/日与小时配额对齐、Turbo Layer-2 KV Cache 前缀顺排 + 计费入账 + Fail-Closed、无边框社媒发帖框防误杀、Hi-DPI 免无脑二次放大降本 ~40%、单任务 Token 硬顶、视频流防抖、代理熔断计入 5 连败自动暂停与高风控海外站直连硬熔断） | 已完成（四路 `Neon` 并行落地 + `Carbon` 主架构交叉审查，全仓 `223 passed, 1 skipped, 0 failed` 全绿） | [plans/v1.6.1-pretrial-hardening.md](plans/v1.6.1-pretrial-hardening.md) |
| v1.7 | SaaS 对外官网、平台总后台与 Stripe / 算力点储值双阶自助计费（基于纯 `MIT` 开源无限画布外壳与 v1.6 官方工作台） | 以后 | — |

## 修改记录

| 日期 | 改了什么 | 为什么 | 同意人 |
| --- | --- | --- | --- |
| 2026-12-15 | 首次建立完整 PRD | 基于两轮访谈、回放确认及 A+B 融合方案拍板 | nate |
| 2026-12-15 | 并入三路红队审计百倍优化方案并转入进行中 | 消除 8 项致命隐患并将稳态推理成本与单机托管吞吐提升 >100x | nate |
| 2026-12-16 | 砍除无需求的本地客户端 RPA 与 Win/Mac 原生驱动，聚焦「单一 Linux 容器底座 + Camoufox 伪装 Mac/Win 指纹」，并将 v1.1 战役总管与双层攻略全套优化转入 `进行中` | 主人明确确认“对的，开始优化” | nate |
| 2026-12-16 | 将可选 JEV 槽位泛化升级为可插拔 `DecisionProvider`（支持 `Gemini Decision 2` 零输出词元一图多题安检/验资、巡航百题筛线索雷达与双轴 `choice` 微网格定位，默认仍保持 `none` 纯 DeepSeek 零必选第三方依赖） | 主人提出决策模型通用替换洞察并确认“同意，先开issue，然后开始优化”（#13） | nate |
| 2026-12-16 | 启动 v1.2（`TR-CSA` 三层脑微技能引擎 + 真人行为熵 + Linux 真机五大阻断清零）：将整单线性剧本升维为 `SiteAtlas + GuardedVisualSkill + call_skill`，修复 `Camoucat` `CAMOU_CONFIG_1`/`Profile Missing`、首帧 `abrupt_overlay` 误报、保存密码气泡与无 Schema 免检漏洞 | 结合 `xHigh` 三子代理红队推演与 Linux 真机实测报告，主人确认“按你推荐来优化即可” | nate |
| 2026-12-17 | 启动 v1.3（数字员工完整闭环与全频谱操控加固，`#18`–`#22`）：吸收前沿 Computer-Use 手势/High-DPI/原生 `zoom`/`HOST_FACTS` 升级，并补齐零知识 `CredentialVault`+TOTP 盲填、多图上传+`await_ready`+`sky_artifact_get`、`InteractionLedger` 跨天防撞帖、Cookie WAL 优雅排空与 `stdio` MCP 内置救急四大闭环基石 | 主人追问关键漏项并确认“按你推荐开始完整优化，先派出子代理优化，然后你来思考” | nate |
| 2026-12-17 | 拍板启动 v1.4（专属数字军团总管 `#23`）：完成 13 大系统拆解、11 项 `xHigh` 逆向压测及跨会话源码交叉评审（补齐完整 Biba 污点门禁、地域分池 `4:1` 代理精确分桶、分级验活、双核 Cookie+经验会话寿命与 `ABTestGateNode` 自洽约束），转入 `进行中` | 主人审阅后确认“按你推荐优化一下方案，推送” | nate |
| 2026-12-18 | 将可选 `TypeSafe JEV` 插件槽升级锁定为 `jev-1.16.0`（LTSafe 24 个月稳定承诺 + `262K` 长上下文轨迹防死循环哨兵 + 单次百帖意向批改与完整 `DecisionProvider` 平齐接口，默认仍保持 `none` 零强绑） | 主人确认“同意，都按你推荐，开始执行” | nate |
| 2026-12-18 | 放弃自研无限画布 UI，新增 `canvas_bridge.py` + `sky_canvas_bridge` + `/canvas` + `MCP App`（直连 `MIT` 开源 `Toonflow`/`TapCanvas`/`@xyflow/react`/`Excalidraw` 并回写战果/线索卡片），`v1.5` 改为直接嵌入纯 `MIT` 开源画布外壳 | 主人拍板“按你推荐同意优化” | nate |
| 2026-12-18 | 完成 `v1.4` 五轮 Linux 真机长程基准收官（`adab62f` 全量单测 `118/118` 全绿，默认 `VSCR` `4/5=80%`、均值 `23,042` 计费 Token / `109.9s`、热态 `run3/run4` 命中整链条件反射分别仅耗 `8,047` 与 `2,679` 计费 Token [降本 90.2%]，`unfocused_typing` 降至 5 轮共 3 次，零误触 `Delete Account`），补齐 `check_destructive_click_veto` 落点高危按钮视觉熔断并结项关闭 `#23` | Linux 真机五轮 72 行跑分与全量单测全面达标 | nate |
| 2026-12-20 | 启动 `v1.5` 官方独立 Muse 式 Super-Agent 网页工作台（`/` & `/app`），保留 100% MCP/REST/Canvas/Console/Rescue 兼容并内置访问口令与邀请令牌门禁、快慢双通道路由、对话内 Sentinel 审批改字卡与右侧实时云浏览器接管 | 主人正式拍板 `v1.5` 路线并全权授权独立交付 | nate |
| 2026-12-20 | 完成 `v1.5` Round-19 全面加固与收口：修复 `--dev-no-auth` 动态设密绕过漏洞并统一 `/api/v1/canvas` Cookie+CSRF 鉴权与 HTML 安全头、提升全站对比度至 WCAG 2.2 AA、补齐 `390×844` 移动端抽屉与单列弹窗适配、修复缺失历史帧破损图标并实机跑通「连接新账号 + 自动巡航 + 真机 `Camoufox` `按修改执行` 改稿审批 + 126/126 双端全绿」 | 回应独立评审缺口并完成 `v1.5` 正式收口 | nate（继续 review 并完善指令） |
| 2026-12-21 | 交付 **Apex Pure-Vision CUA 引擎**（`specialist_grounder.py` 5 级 `MoG` 路由 + `<8ms` 0-GPU 微图标与暗底药丸 `local_ocr_snap` + `<0.5ms` `refine_text_input_box` + `TombstoneMemory` 死区排斥 + 输入前硬焦点与防热键门禁 + `CompletionJudge` 零尾步判终 + 可打断复合 `actions` + 抗广告漂移 `VSCR`）与 **Workspace `Turbo Mode` 双层外发自审门禁**（`review_outbound_with_turbo` 注销/登出/关闭 2FA/支付硬红线熔断 + `.agents/skills/x-growth-ops` 增长手册）并与 `#24`（`b342a04` 净室坐标标尺/三态落稳/剪贴板恢复）合流主干，通过双端 `156/156` 单测全绿（Apex 基线 `149/149` + `#24` `7` 项）与荷兰真机 `bench_long.py`（`n=5`）冷态 `DS` `10/10 (100%, 23,588 tok)`、热态 `VSCR_ADAPT` `5/5 (100%, 12,939 tok, 最优 5,032)`、全 21 轮 `unfocused_typing == 0` 实测验收 | 主人拍板全部按推荐方案升级纯视觉定位与外发自审闭环并授权同步主干 | nate |
| 2026-12-24 | 启动 `v1.6` **Growth Operations OS**（并建立 [plans/v1.6-growth-ops-os.md](plans/v1.6-growth-ops-os.md) 统一权威蓝图，原 SaaS 商业官网与 Stripe 自助计费顺延至 `v1.7`）：合成 `AiToEarn`/`social-auto-upload`、`Postiz` 洁净室规范、信号雷达/CRM 暗表接线及 Beyond-Muse 5 空间 UX 规范，冻结唯一 SQLite 增量 Schema、REST/SSE/MCP 契约与四路无冲突并行分工矩阵 | 主人授权启动 `v1.6` Growth Operations OS 以根治巡航连败、发布无队列与暗表断链 | nate |
| 2026-12-24 | 完成 `v1.6` **Growth Operations OS** 收口发布（[plans/v1.6-growth-ops-os.md](plans/v1.6-growth-ops-os.md)）：通过 `inquisitor` Round 3 **`UNCONDITIONAL_PASS`（`ART 98/100`、`ENG 98/100`、`0 P0/P1/P2`）**、Windows & NL Linux 双端 **`190/190`** 单测全绿、`media_paths_json` 压至 `300B`（无 base64 落库）及 NL `:8775` 42 表无损升级 | 验收达标，正式收口 | nate |
| 2026-12-25 | 完成 `v1.6.1` **7×24 真机试跑前置止血与降本加固**（[plans/v1.6.1-pretrial-hardening.md](plans/v1.6.1-pretrial-hardening.md)）：一次性清零 12 项断链/泄漏/安全/成本隐患，新增 34 项对抗与跨四切片全链路端到端单测，全仓 **`223 passed, 1 skipped, 0 failed`** 全绿通过 | 主人要求“先优化再去试跑，让 neon 完成，你负责验收” | nate |
