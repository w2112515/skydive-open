# skydive-open PRD

产品方向见 [direction.md](direction.md)；各版本细节见 [plans/](plans/)；多方协作规矩见 [collaboration.md](collaboration.md)。本文站在整体描述产品现在是什么。

功能状态、现行规则和整体结构核对于：v1.0 百倍优化升级基线（2026-12-15；v1.0 进行中）。

## 谁在用、用来做什么

1. **平台主人 / 自营矩阵运营者（第一阶段核心用户：nate）**：用自己的 Agent（DSH / Claude Code / 脚本）管理分布在 X、Reddit、小红书、LinkedIn、linux.do、TikTok 等站点的几十上百个隔离账号，一方面按需批量发帖、上传视频、互动获客，另一方面 7×24 模拟真人冲浪养号与跨站监控采集。
2. **外部独立开发者及其 AI Agent（SaaS 租户）**：不想维护易封号的 Playwright 脚本或重型指纹浏览器集群；挂载本平台的 **MCP Server** 或调用 **HTTP API**，一句话把多账号网页/桌面任务外包给我们执行，零轮询拿回带证据校验的结构化结果，按实际消耗计费。
3. **临时救急操作员（主人或租户本人）**：平时完全不盯屏幕；仅在首次扫码登录或突遇滑块/短信验证码时，点开**一次性救急短链**，在网页上手动点两下过掉验证后一键交还 AI。

## 功能全景

### 1. 对外接入与多租户计量（接单大门）
- **零轮询任务级 MCP Server（`sky_dispatch` 25s 短同步内联快返 + `sky_task_wait` 服务端零 Token 阻塞长轮询，外加建号、素材暂存、状态查询、长程使命控制、视觉剧本管理）**：本版在做（v1.0）
- **多租户 REST API、API Key 鉴权与租户公平排队（WFQ）**：本版在做（v1.0）
- **带证据锚点的结构化采集回传（`result_schema` + X11 剪贴板真 URL 提取 + OCR 交叉核验防编造）**：本版在做（v1.0）
- **租户用量账本（步数、活跃桌面秒数、剧本零 Token 反射步数、DeepSeek 输入/缓存/输出 Token）**：本版在做（v1.0）
- **精密操作风 Web 控制台单页（身份池健康度、排队/冰封槽位实时态、视觉剧本命中率与用量账单）**：本版在做（v1.0）
- **自助充值与 Stripe 在线订阅计费**：以后（v1.2）

### 2. 账号身份资产与反风控环境（资产保险柜）
- **多租户隔离持久化身份目录（`browser_data/` 锁 `--password-store=basic` 保加密 Cookie 跨容器不丢，`Cache/Code Cache` 剥离挂 `tmpfs` 退房即焚锁死单号磁盘 ~20MB）**：本版在做（v1.0）
- **双浏览器引擎支持（原生瘦身 `Chromium` + `Camoufox` C++ 级反指纹内核选配，无 GPU 下拔除 `SwiftShader` 服务器软渲染标签）**：本版在做（v1.0）
- **单身份真实分辨率池抽样固化 + 开窗前 HTTPS 代理出口/时区强制对齐硬熔断 + 单协程 `asyncio` 高并发 HTTP/SOCKS5 代理网关**：本版在做（v1.0）
- **单身份专属媒体暂存盘（`media/` 目录，支持预传视频/图片供系统文件框秒选上传，以及采集下载文件回收）**：本版在做（v1.0）

### 3. 双层槽位池与双模式脉搏调度（调度中心）
- **双层槽位池（`max_active_slots` 活跃计算槽 + `max_frozen_rescue_slots` `cgroup.freeze` 零 CPU 冰封待救急槽，彻底根治 15 分钟救急队头死锁）**：本版在做（v1.0）
- **预热纯图形哑沙箱槽位池（`--network=none` 内核断网防泄漏 + Unix Socket 直驱，账号切换冷启 <1.2s）**：本版在做（v1.0）
- **按需冷启即毁模式（`on_demand`）与 7×24 脉搏式作息巡航模式（`pulse_24x7`，拟人清醒时间窗 + 随机抖动 + 首屏 `dHash` 无新帖 2s 零 Token 退房）**：本版在做（v1.0）
- **单账号（`per-profile`）排他互斥租约、心跳续期与超时进程组强杀回收**：本版在做（v1.0）

### 4. 轻量云桌面单间与物理动力学手眼（执行房间）
- **纯图形哑沙箱容器（`tini + Xvfb + openbox + 浏览器 + xclip`，0 平台密钥入容器，支持系统文件框与 `policies/managed` 逃逸封锁；保留无 Docker 进程模式开关）**：本版在做（v1.0）
- **XTEST 真物理动力学拟人输入（Minimum-Jerk 五次多项式弧线 + 生理微颤 + 15% 过冲回拉 + 椭圆高斯随机落点 + 对数正态按键驻留）**：本版在做（v1.0）
- **双模中文/Emoji/长文无损输入与 X11 剪贴板双向桥（短词 X11 动态空键位物理敲击 + 长文/非 ASCII 剪贴板分段拟人粘贴 + `read_clipboard` 读取真实链接）**：本版在做（v1.0）
- **浏览器级 Playwright / CDP / DOM 注入自动化**：**放弃**（仓库旧遗留代码在 v1.0 彻底移除）

### 5. 纯血 DeepSeek 伪全双工大脑与 VSCR 百倍反射引擎（决策核心）
- **VSCR 纯视觉「探路编译—脊髓反射回放—异常自愈」引擎（首通成功后自动编译参数化 `VisualPlaybook`，后续千号靠局部 ROI 轻量 OCR + Sobel 边缘模板匹配 + X11 窗口信号 0 规划 Token 极速回放；锚点失配 0ms 断点热移交快脑续跑并自愈升版）**：本版在做（v1.0）
- **三环伪全双工流水线**：
  - **脊髓环（本地 `120ms` 原始 BGRA 零 PNG 采样差分：动态广告方差掩码、输入框 300ms 快速放行、区分预期跳变与突发遮罩/人为动鼠标 200ms 秒断队列）**：本版在做（v1.0）
  - **快脑环（DeepSeek V4.1-Flash `effort=low/off` + Append-Only 只追加多轮纯文本前缀 + 最末单张 `1024×600` JPEG 吃满 >95% KV Cache + 结构化语义连招 / AST 安全白名单 `run_code`）**：本版在做（v1.0）
  - **慢脑军师环（DeepSeek `effort=high` + 走代理 `search/fetch`：仅在连续 2 步无效或死循环时异步介入重修常驻任务单 Task Sheet）**：本版在做（v1.0）
- **纯 DeepSeek 两段式定位（粗框内本地 OCR/边缘框快速吸附，仅无字小图标 ≤28px 或首击未中时触发 3 倍微网格 `Crop-and-Zoom` `effort=off`；局部 `dHash` 缓存；TypeSafe JEV 降为可选插件）**：本版在做（v1.0）
- **实时语音流输入与桌面画笔教学（Overlay）**：**放弃**

### 6. 按需人工救急与安全护栏（兜底机制）
- **“付款码式”一次性远程可点击救急页（防 IM 预览爬虫确认壳、点开秒级解冻推流、滑块拖拽 `(x,y,dt)` 轨迹打包平滑回放、服务端拦截 `F12/Ctrl+O/Ctrl+L` 逃逸键、交还 AI 续跑 / 15 分钟超时回收）**：本版在做（v1.0）
- **常开 16 宫格实时视频监控墙**：**放弃**

## 核心流程

```mermaid
flowchart TD
  A["客户 Agent 调 MCP / API 派活<br>(25s 内联快返 或 sky_task_wait 零轮询等待)"] --> B["单账号排他锁 + 代理出口预检熔断<br>领取预热哑沙箱槽位 (--network=none)"]
  B --> C{"存在匹配的纯视觉剧本<br>(VisualPlaybook)?"}
  C -- "命中剧本 (稳态 95% 流量)" --> D["VSCR 脊髓反射回放 (0 规划 Token)<br>局部 ROI OCR + 边缘模板 + 高斯拟人点击"]
  D --> E{"每步 5ms 风控哨兵 &<br>锚点置信度 >= 0.85?"}
  E -- "全部通过" --> I
  E -- "界面改版或弹窗失配" --> F["0ms 断点热移交 DeepSeek 三环伪全双工"]
  C -- "首通新任务" --> F
  F --> G{"画面状态判定"}
  G -- "正常推进 (Append-Only 95% 缓存)" --> F
  G -- "撞上验证码 / 首次登录 / 高危待审" --> H["cgroup.freeze 零 CPU 冰封转入救急槽<br>立即腾出活跃槽位 + 签发防爬虫一次性救急短链"]
  H --> H2{"15 分钟内人工点开解冻手滑解封?"}
  H2 -- "解封并点交还 AI" --> F
  H2 -- "超时未处理" --> H3["优雅关窗存盘 (清 tmpfs 缓存)<br>标记 rescue_timeout"]
  G -- "终点 OCR + 剪贴板证据核验通过" --> C2["首通自动编译/热更新 VisualPlaybook"] --> I{"任务模式?"}
  I -- "on_demand 按需活" --> J["优雅刷盘保留登录态 → 归还预热槽位<br>回传带证据校验的结构化 JSON 结果"]
  I -- "pulse_24x7 脉搏长程活" --> K["保存游标摘要 → 释放槽位<br>预约下次拟人作息随机唤醒时刻"]
```

**走读**：外部 Agent 调一次 MCP 派活后，系统先校通代理出口并挂载进断网隔离的预热哑沙箱；若同站同类任务已有首通编译好的纯视觉剧本，直接本地毫秒级零 Token 拟人跑完（25 秒内一次返回）；若是新任务或遇到改版，无缝切入纯血 DeepSeek 三环伪全双工探路并在成功后自动沉淀新剧本；途中一旦撞上验证码，桌面立刻被内核级冰封移入待救急槽（绝不堵死后面的排队账号），人点开一次性救急短链瞬间解冻滑过验证即可续跑收尾。

## 现行规则

1. **零自动化注入与大脑出容器双红线**：严禁开启 CDP / Playwright / WebDriver；Docker 桌面容器必须以 `--network=none` 纯图形哑沙箱运行且**零平台密钥入容器**，一切网络仅经单槽 Unix Socket 走宿主机代理网关。
2. **启动前代理硬熔断**：拉起浏览器前必须通过代理完成 HTTPS 出口与时区校验；代理断连或暴露机房宿主机 IP 时立即熔断报错，严禁裸奔开窗。
3. **风控停手与冰封让槽**：识别到验证码 / 2FA / 异常风控页立即停手，无人打开救急页时自动冰封进程让出 `max_active_slots` 计算槽位，保活上限默认 **15 分钟**。
4. **纯 DeepSeek 开箱可用与证据防幻觉**：未配 `TYPESAFE_API_KEY` 必须 100% 正常运行；凡要求返回 URL 或页面数据的任务，结果中的链接与关键值必须经 X11 剪贴板或 OCR 文本交叉核验，严禁模型凭空编造。
5. **新接口特性 `n≥5` 基准门禁**：Tool Calls、局部差分图、Files API 等须在 `scripts/bench_long.py` `n≥5` 不劣于纯 JSON 基线方可默认开启。

## 术语

- **身份（Profile）**：租户隔离的账号持久化档案袋，含 `browser_data/`（锁 `basic` 密码库防跨容器失忆）、`media/` 专属上传下载盘、固化真实分辨率、代理、语言时区与引擎选择（`chromium` / `camoufox`）。
- **活跃槽位 vs 冰封救急槽位（Active Slot vs Frozen Rescue Slot）**：活跃槽位运行正在计算/渲染的桌面；等待人工点开救急链接的桌面通过 `cgroup.freeze` / `SIGSTOP` 零 CPU 冰封在救急槽位中，不占活跃配额。
- **纯视觉剧本（Visual Playbook / VSCR）**：首通探路成功后自动提炼的参数化视觉操作序列，依靠局部 ROI 文字锚点、Sobel 边缘模板与 X11 窗口/快捷键在零 DOM、零规划 Token 下抗漂移复现，失配即热回退大模型自愈。
- **软件级伪全双工（Software Full-Duplex）**：`120ms` 零 PNG 原始内存脊髓环 + Append-Only >95% 缓存快脑流式连招环 + 连续受阻才唤醒的 `high` effort 慢脑常驻任务单环。
- **一次性救急短链（Rescue Link）**：带防 IM 预览爬虫确认壳、滑块轨迹平滑回放与逃逸快捷键围栏的单次有效远程接管页。

## 整体怎么搭的

1. **接单网关与精密控制台（FastAPI + 官方 `mcp` SDK + 原生现代 Web UI）**：提供多租户 REST API、带 25s 快返与 `sky_task_wait` 零轮询阻塞等待的 MCP Server、以及高审美工业操作风的救急页与身份池/账单单页控制台。
2. **常驻 WAL 账本与单循环异步调度器（SQLite WAL 常驻连接 + 二级复合索引 + `asyncio` WFQ 调度）**：统一管理 `on_demand`、`pulse_24x7`、`per-profile` 互斥锁、双层活跃/冰封槽位与 `usage_ledger` 计量账本。
3. **预热纯图形哑沙箱池 + 单协程 `epoll` 代理网关（`slot_executor.py` + `proxy.py`）**：宿主机跑大脑与 `asyncio` HTTP/SOCKS5 代理网关；容器（`--network=none`）只跑 `tini + Xvfb + openbox + Chromium/Camoufox + xclip`，通过 bind-mount X11 Unix Socket 直驱抓帧与 XTEST（兼容无 Docker 进程直跑模式）。
4. **物理动力学与剪贴板双向桌面层（`desktop.py`）**：零 PNG 热路径抓帧、Minimum-Jerk 弧线拟人鼠标、X11 动态键位 + 剪贴板双模中文输入、`read_clipboard()` 真实 URL 提取。
5. **VSCR 视觉剧本编译器与反射执行器（`playbook.py`）**：负责首通轨迹参数化提炼、局部 ROI OCR + Sobel Edge-NCC 零 Token 匹配回放、零 Token 拟人冲浪状态机及失配热移交自愈。
6. **纯血 DeepSeek 伪全双工大脑与 AST 安全沙箱（`planner_deepseek.py` + `grounding.py` + `orchestrator.py` + `ptc.py`）**：Append-Only >95% 缓存前缀、Anthropic/OpenAI 双协议、本地吸附 + 无字小图标 3 倍微网格 `Crop-and-Zoom`、AST 白名单 `run_code`、终点证据核验及可选 JEV 插件槽。

## 版本地图

| 版本 | 目标 | 状态 | 计划 |
| --- | --- | --- | --- |
| v0 | 单机纯视觉试验原型（Xvfb + XTEST + DeepSeek + 必选 JEV + 常驻任务单 G++ 基准） | 已完成 | 历史记录见 [REVIEW.md](REVIEW.md) |
| v1.0 | SaaS 云桌面与纯血 DeepSeek 百倍全双工底座（去 DOM 旧栈、VSCR 视觉剧本零 Token 回放、Append-Only 95% 缓存纯血大脑、哑沙箱+冰封槽位+Camoufox 双核、动力学中文/剪贴板桥、防爬虫平滑救急台、零轮询 MCP/API） | 进行中 | [plans/v1.0-saas-foundation.md](plans/v1.0-saas-foundation.md) |
| v1.1 | 真实社媒百号矩阵长跑调优与站点预置视觉剧本库 | 以后 | — |
| v1.2 | 多机 Worker 横向集群扩容与 Stripe 自助计费开放 | 以后 | — |

## 修改记录

| 日期 | 改了什么 | 为什么 | 同意人 |
| --- | --- | --- | --- |
| 2026-12-15 | 首次建立完整 PRD | 基于两轮访谈、回放确认及 A+B 融合方案拍板 | nate |
| 2026-12-15 | 并入三路红队审计百倍优化方案（VSCR 视觉剧本、哑沙箱+冰封槽、中文剪贴板桥+Camoufox+动力学鼠标、零轮询 MCP）并转入进行中 | 消除 8 项致命隐患并将稳态推理成本与单机托管吞吐提升 >100x | nate |
