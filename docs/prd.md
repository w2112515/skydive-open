# skydive-open PRD

产品方向见 [direction.md](direction.md)；各版本细节见 [plans/](plans/)；多方协作规矩见 [collaboration.md](collaboration.md)。本文站在整体描述产品现在是什么。

功能状态、现行规则和整体结构核对于：2026-12-16（v1.0 核心代码已交付待 Linux 真机点火收官；v1.1 战役总管草案已立项）。

## 谁在用、用来做什么

1. **平台主人 / 自营多账号运营者（第一阶段核心用户：nate）**：用自己的 Agent（DSH / Claude Code / 脚本）管理分布在 X、Reddit、小红书、LinkedIn、linux.do、TikTok 及各类无 API 业务后台的几十上百个隔离工位，一方面按一对一参数表批量发布图文视频、完成账号初始化配置与互动获客，另一方面 7×24 按真人作息冲浪养号与跨站监控采集。
2. **外部独立开发者与业务团队及其 AI Agent（SaaS 租户）**：不想维护易封号的 Playwright 脚本、也不想每次烧昂贵主模型一步步看截图试错；挂载本平台的 **MCP Server** 或调用 **HTTP API**，由平台上的**客户专属 AI 运营总管**记住其品牌规矩与账号花名册，通过“1 号先遣探路固化攻略 → 百号错峰零算力量产”拿回带真实证据校验的交付结果。
3. **授权救急确认人（主人或租户本人）**：平时完全不盯屏幕；仅在客户自有账号首次扫码登录或突遇人机滑块/2FA 验证时，点开**一次性救急短链**，10 秒手动点过验证后一键交还 AI 续跑。

## 功能全景

### 1. 对外接入、客户专属总管与多租户计量（接单与编排大门）
- **零轮询任务级 MCP Server（`sky_dispatch` 25s 短同步快返、`sky_task_wait` 服务端零 Token 阻塞长轮询、建号、素材暂存、状态查询、长程使命控制）**：已实现待真机收口（v1.0）
- **多租户 REST API、API Key 鉴权、`/api/health` 脱敏与租户公平排队（WFQ）**：已实现待真机收口（v1.0）
- **带证据锚点的结构化结果交付（`result_schema` + X11 剪贴板真 URL 提取 + OCR 交叉核验防编造）**：已实现待真机收口（v1.0）
- **租户用量账本与精密操作风 Web 控制台单页（`/console` 亮/暗自适应、WCAG 2.2 AA 对比度、移动端容器查询卡片化）**：已实现待真机收口（v1.0）
- **按需水合客户专属 Super-Agent 总管（空闲 0 MB 内存；维护客户品牌记忆、板块禁忌与账号×邮箱×代理花名册；支持 `per_profile_params` 一对一异构参数表战役拆单）**：已规划（v1.1 草案）
- **Canary-First 先遣探路门禁与 `Tenant×Site×ASN` 泊松错峰发车器（1 号未跑通固化前 2..N 号零槽位待命，跑通后按随机人类间隔错峰入场防同秒齐射封号）**：已规划（v1.1 草案）
- **自助充值与 Stripe 在线双阶计费（1 号开荒工位时长 + 批量核验有效结果单 + 月度身份托管）**：以后（v1.2）

### 2. 账号身份资产、站外收码桥与反风控环境（资产保险柜）
- **多租户隔离持久化身份目录（`browser_data/` 锁 `--password-store=basic` 保 Cookie 跨容器不丢，`Cache/Code Cache` 挂 `tmpfs` 退房即焚锁死单号磁盘 ~20MB）**：已实现待真机收口（v1.0）
- **双浏览器引擎支持（原生瘦身 `Chromium` + `Camoufox` C++ 级反指纹内核选配）**：已实现待真机收口（v1.0）
- **单身份真实分辨率固化 + 开窗前 HTTPS/SOCKS5 代理出口与时区强制对齐硬熔断（零 `PySocks` 本地异步桥接）+ 单协程 `asyncio` 代理网关**：已实现待真机收口（v1.0）
- **单身份专属媒体暂存盘（`media/` 目录，支持预传视频/图片供系统文件框秒选上传）**：已实现待真机收口（v1.0）
- **宿主机只读邮箱 OTP / 激活链接收码桥（`MailboxConnector`：支持 IMAP / Webhook 自动提取验证码注入工位，0 邮箱密钥入容器、不占人工救急槽）**：已规划（v1.1 草案）

### 3. 双层槽位池与双模式脉搏调度（调度中心）
- **双层槽位池（`max_active_slots` 活跃计算槽 + `max_frozen_rescue_slots` `cgroup.freeze` 零 CPU 冰封待救急槽 + 解封后 `_resuming_waiters` 最高优先级抢占回槽）**：已实现待真机收口（v1.0）
- **预热 `--network=none` 纯图形哑沙箱槽位池（`standby` 预启动 + `:110..:899` 隔离 X11 软链 + 退房 Cookie 持久化回写）**：已实现待真机收口（v1.0）
- **按需冷启即毁（`on_demand`）与 7×24 脉搏作息巡航（`pulse_24x7`，跨午夜作息窗 + `feed_unchanged_fast_check` 无新帖 2s 零 Token 快退 + `ReflexSurfer` 零 Token 拟人养号）**：已实现待真机收口（v1.0）
- **超时未激活冰封槽位自动刷盘休眠（冻结满 3 分钟无人点开则保存登录态销毁容器释放 100% 物理内存，点开链接 1.2s 热恢复）**：已规划（v1.1 草案）

### 4. 云端 Linux 工位底座与跨平台 Mac / Windows 边缘节点（执行手脚）
- **Linux 纯图形哑沙箱容器（`tini + Xvfb + openbox + 浏览器 + xclip + socat`，0 平台密钥入容器，`chromium-lockdown.json` 封锁逃逸协议）**：已实现待真机收口（v1.0）
- **XTEST 真物理动力学拟人输入 + 双模中文/Emoji/剪贴板双向桥**：已实现待真机收口（v1.0）
- **操作系统级硬件光标形态感知（X11 `XFixesGetCursorImage` 0 Token 确认 `I-beam` 输入框真聚焦与 `pointer` 可点击态，杜绝未点中盲敲）**：已规划（v1.1 草案）
- **跨操作系统统一 `DesktopDriver` 协议与轻量边缘节点 `sky-node`（支持客户自备或物理专机托管的 Windows `Win32/DXGI` 与 macOS `Quartz/ScreenCaptureKit` 节点反向接入云端大脑，零重写跑通 Win/Mac 独占原生软件）**：以后（v1.2）
- **浏览器级 Playwright / CDP / DOM 注入自动化**：**放弃**（旧遗留代码已在 v1.0 彻底移除）

### 5. 纯血 DeepSeek 伪全双工大脑与双层攻略自愈引擎（决策核心）
- **VSCR 纯视觉剧本引擎（首通事后自动提炼最长优先单趟参数化 `VisualPlaybook`，本地 ROI OCR + 无边框伪影 Sobel Edge-ZNCC 零 Token 回放，带 `result_schema` 自动衔接终点结构化提取）**：已实现待真机收口（v1.0）
- **双层攻略固化（`SemanticSOP` 语义秘籍 + 分辨率分桶向量化 `VisualPlaybook`）与局部失配补刀重入（Partial-Step Re-entry：快脑 1 步拍掉偶发 A/B 弹窗后自动重回 0 Token 反射轨道）**：已规划（v1.1 草案）
- **三环伪全双工流水线（`120ms` 零 PNG BGRA 方差掩码脊髓 + Append-Only >95% 缓存纯 JSON 单尾图快脑与 AST 安全白名单 `ptc.py` + 连续受阻才唤醒的 `effort=high` 慢脑任务单修复）**：已实现待真机收口（v1.0）
- **纯 DeepSeek 两段式定位（粗框本地 OCR 吸附 + ≤28px 无字小图标 3 倍微网格 `Crop-and-Zoom` `effort=off`；默认 `SKY_USE_JEV=0` 零第三方视觉税）**：已实现待真机收口（v1.0）
- **实时语音流输入与桌面画笔教学（Overlay）**：**放弃**

### 6. 按需人工救急与隐私合规护栏（兜底机制）
- **“付款码式”一次性远程可点击救急页（防 IM 预览爬虫确认壳、秒级解冻推流、滑块轨迹 `(x,y,dt)` 平滑回放、回车文本注入、逃逸快捷键防火墙、取消状态严格保留）**：已实现待真机收口（v1.0）
- **默认零原图落盘隐私保护（全链路统一默认 `privacy_mode="hash"`，仅留画面指纹与内存瞬时缓冲，退房即焚）**：已实现（v1.0）
- **救急短链主动推送卡片（企业微信 / 飞书 / Telegram Webhook 实时告警）与高危不可逆动作独立闸门**：已规划（v1.1 草案）

## 核心流程

```mermaid
flowchart TD
  A["客户或外部 Agent 调 MCP / API 下发单号或批量战役"] --> SA["按需水合客户专属总管 (空闲 0MB RAM)<br>加载客户记忆与账号花名册 → 绑定每号独立参数与邮箱收码源"]
  SA --> Gate{"同站点同意图已有<br>双层攻略 (SOP + Playbook)?"}
  Gate -- "尚无攻略 (批量单自动锁住 2..N 号待命)" --> Canary["派 1 号先遣工位 (Canary) 探路<br>出口预检熔断 → 纯血 DS Low/Off 边看边走 (卡住才升 DS High)"]
  Canary --> OTP{"遇邮箱 OTP 或真人滑块?"}
  OTP -- "邮箱验证码" --> Mail["宿主机 MailboxConnector 5s 只读取码自动填入"] --> Canary
  OTP -- "真人滑块 / 首次扫码" --> Freeze["cgroup.freeze 零 CPU 冰封转入救急槽<br>签发防爬虫一次性短链由客户本人 10s 点过"] --> Canary
  Canary -- "终点剪贴板真 URL + OCR 证据核验通过" --> Compile["事后双层固化器 (剪除废步)<br>产出 SemanticSOP + 同分辨率 VisualPlaybook"]
  Compile --> Pacer["Tenant×Site 泊松错峰发车器<br>按随机人类间隔依次释放 2..N 号工位"]
  Gate -- "已有攻略" --> Pacer
  Pacer --> Reflex["VSCR 零 Token 脊髓反射执行<br>ROI OCR + 向量化边缘匹配 + X11 光标硬件确认"]
  Reflex --> Drift{"偶发 A/B 弹窗或界面漂移?"}
  Drift -- "正常通过 (90%+ 步数)" --> Done["优雅刷盘保留登录态 → 销毁/归还槽位<br>交付带证据包的确定性结果"]
  Drift -- "某步锚点失配" --> Heal["0ms 切 DS Low + SemanticSOP 拍掉干扰<br>重对齐锚点切回零 Token VSCR 跑完剩余步骤"] --> Done
```

**走读**：无论是 1 个号还是 Alan 的 10 个异构账号任务，系统先毫秒级唤醒该客户的专属记忆拆好一对一参数单；若该网站流程还没跑过，自动只放 1 号先遣工位下水真跑（邮箱验证码宿主机自动收，真人滑块发 1 条短链请客户点过），跑通验资后事后提炼出“语义 SOP + 零 Token 视觉剧本”；随后 2..10 号按真人随机间隔错峰上场，90% 步数零 Token 极速复现，偶发弹窗 1 步拍掉重回轨道，最终笔笔带证据交差。

## 现行规则

1. **零自动化注入与大脑出容器双红线**：严禁开启 CDP / Playwright / WebDriver；云端桌面容器必须以 `--network=none` 纯图形哑沙箱运行且**零平台密钥/邮箱密钥入容器**。
2. **合法自有身份与拒绝黑产红线**：平台仅托管客户合法持有的账号身份与代理；严禁破解/绕过 CAPTCHA（一律走一次性短链由客户本人完成），严禁承接匿名垃圾注册与刷量黑产。
3. **启动前代理硬熔断与同站错峰**：开窗前必须完成代理出口与时区校验（失败直接熔断绝不裸奔）；同租户同站点多账号批量任务必须错峰入场，严禁毫秒级齐射。
4. **先跑通后编译、纯 DeepSeek 开箱可用与证据防幻觉**：严禁事前空想写死长攻略；未配 `TYPESAFE_API_KEY`（默认 `SKY_USE_JEV=0`）必须 100% 正常运行；凡要求返回链接或页面数据的任务，必须经剪贴板或 OCR 交叉核验。
5. **默认零原图落盘与新接口 `n≥5` 基准门禁**：默认 `privacy_mode="hash"` 不落盘原始截图；`Tool Calls`、多图拼图、`diff_crop_on_stall`、`Files API` 等默认关闭，须过 `scripts/bench_long.py` `n≥5` 不劣于纯 JSON 单图基线才可开启。

## 术语

- **客户专属总管（Tenant Super-Agent）**：每个租户独立拥有、记忆持久化在磁盘（空闲 0 MB 内存）、按事件毫秒级唤醒的顶层拆单与记忆编排器（借鉴 `dsh-superagent` Router-Worker 分离范式）。
- **云工位 / 身份（Profile & Slot）**：绑定独立持久化 `browser_data/`、`media/`、固化分辨率与住宅代理的隔离桌面环境；活跃时在活跃槽运行，等客户点短链时冰封在救急槽，平时休眠占 0 MB 内存。
- **先遣工位（Canary）与双层攻略（`SemanticSOP` + `VisualPlaybook`）**：批量新任务中唯一先下水探路的 1 号工位；跑通后同时提炼出供大模型读的 250 字语义秘籍（`SemanticSOP`）和供本地反射跑的零 Token 视觉定位剧本（`VisualPlaybook`）。
- **跨平台边缘手脚端（`sky-node`，v1.2 规划）**：装在客户自备 Windows / macOS 电脑或独享物理专机上的轻量无密钥执行代理，实现“云端同一颗大脑，跨 Linux / Win / Mac 全桌面通吃”。

## 整体怎么搭的

1. **接单网关、专属总管路由与精密控制台（`gateway.py` + `mcp_server.py` + `ui.py` + v1.1 `campaign.py`）**：对外暴露 REST API、零轮询 6 工具 MCP Server、防爬虫平滑救急台与多租户控制台；对内按需水合客户记忆拆解战役单。
2. **常驻 WAL 账本与错峰脉搏调度器（`tasks.py` + `scheduler.py`）**：SQLite WAL 统一管理租户公平队列（WFQ）、单账号互斥锁、Canary 先遣门禁、站点错峰节律、跨午夜 `pulse_24x7` 巡航与 `usage_ledger` 计量。
3. **预热哑沙箱池、异步代理桥与只读收码桥（`slot_executor.py` + `proxy.py` + `egress.py` + v1.1 `mailbox.py`）**：宿主机跑 `asyncio` HTTP/SOCKS5 代理网关与站外邮箱收码桥；容器 `--network=none` 只跑图形与 Chromium/Camoufox。
4. **物理动力学桌面驱动层（`desktop.py` + `pixels.py`，预留跨 OS `DesktopDriver` 接口）**：120ms 零 PNG BGRA 抓帧脊髓、Minimum-Jerk 动力学弧线鼠标、双模中文输入、剪贴板桥与 X11 光标形态硬件信号。
5. **双层攻略反射器与纯血 DeepSeek 三环大脑（`playbook.py` + `orchestrator.py` + `planner_deepseek.py` + `grounding.py` + `ptc.py`）**：Tier-0 零 Token 反射回放 → Tier-1 `DS Low + SemanticSOP` 弹窗补刀重入 → Tier-2 `DS Low/Off` Append-Only >95% 缓存探路与 3× 放大定位 → Tier-3 `DS High` 卡顿任务单重修，配合预分配内存封顶的 AST 白名单沙箱。

## 版本地图

| 版本 | 目标 | 状态 | 计划 |
| --- | --- | --- | --- |
| v0 | 单机纯视觉试验原型（Xvfb + XTEST + DeepSeek + 必选 JEV + 常驻任务单 G++ 基准） | 已完成 | 历史记录见 [REVIEW.md](REVIEW.md) |
| v1.0 | SaaS 云桌面与纯血 DeepSeek 百倍全双工底座（去 DOM 旧栈、VSCR 零 Token 剧本、Append-Only 95% 缓存纯血大脑、预热哑沙箱+冰封槽+Camoufox 双核、动力学中文/剪贴板桥、高工艺救急/控制台、零轮询 MCP） | 进行中（代码与两轮监督官终审已完成，待 Linux 真机点火收官） | [plans/v1.0-saas-foundation.md](plans/v1.0-saas-foundation.md) |
| v1.1 | 客户专属按需水合 Super-Agent 战役编排、1 号先遣双层攻略固化（SOP+向量化分桶剧本局部重入）、宿主机邮箱 OTP 收码桥、X11 光标硬件感知、冰封槽超时刷盘休眠与 IM 救急卡片推送 | 草案 | [plans/v1.1-campaign-superagent.md](plans/v1.1-campaign-superagent.md) |
| v1.2 | 跨平台 Windows / macOS 轻量边缘手脚节点（`sky-node` BYOD & 独享专机）、多机横向集群扩容与 Stripe 双阶自助计费开放 | 以后 | — |

## 修改记录

| 日期 | 改了什么 | 为什么 | 同意人 |
| --- | --- | --- | --- |
| 2026-12-15 | 首次建立完整 PRD | 基于两轮访谈、回放确认及 A+B 融合方案拍板 | nate |
| 2026-12-15 | 并入三路红队审计百倍优化方案并转入进行中 | 消除 8 项致命隐患并将稳态推理成本与单机托管吞吐提升 >100x | nate |
| 2026-12-16 | 对齐红队淬炼后的产品定义与商业边界，更新 v1.0 状态为待真机收官，新增 v1.1（客户专属总管战役编排 + 先遣双层攻略 + 邮箱收码桥 + 光标感知）与 v1.2（跨平台 Win/Mac `sky-node` 边缘节点）路线图，统一默认 `privacy_mode="hash"` 与 `diff_crop_on_stall=False` | 落实 Carbon 与 Neon/Pro 双子代理对抗审计结论及主人跨 OS 演进确认 | nate |
