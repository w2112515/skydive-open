# AGENTS.md — skydive-open 记忆与协作入口

## 产品文档（每次开工先读）

- 产品方向 [docs/direction.md](docs/direction.md)：判断一切工作的标尺。修改它要先得到主人（`nate`）的明确同意；新要求与它冲突时先告诉主人。
- PRD [docs/prd.md](docs/prd.md)；版本计划在 `docs/plans/`（当前推进：[docs/plans/v1.4-digital-legion-superagent.md](docs/plans/v1.4-digital-legion-superagent.md)，待 Linux 真机验收：[docs/plans/v1.3-digital-employee-envelope.md](docs/plans/v1.3-digital-employee-envelope.md)、[docs/plans/v1.2-trcsa-and-linux-hardening.md](docs/plans/v1.2-trcsa-and-linux-hardening.md)，前序计划：[docs/plans/v1.1-campaign-superagent.md](docs/plans/v1.1-campaign-superagent.md)、[docs/plans/v1.0-saas-foundation.md](docs/plans/v1.0-saas-foundation.md)），状态为“进行中”的是当前版本。
- 改“做什么”先征得主人同意；进度和证据随做随记。
- 多方协作约定 [docs/collaboration.md](docs/collaboration.md)：跨端/跨会话（如 Mac 架构方与 Linux/DSH 实测方）开 issue、发评论和回执之前必须先读，严格遵守首行署名与 `等某方` 标签流转。
- 全景架构推演与 13 大系统拆解总卷 [docs/research/2026-12-architecture-teardown-and-xhigh-synthesis.md](docs/research/2026-12-architecture-teardown-and-xhigh-synthesis.md)：完整收录 7 大前沿 Agent、5 大开源矩阵/数据仓与商业全链路标杆（微盟星系列 `星创/星枢/星联`）拆解、11 项 `xHigh` 逆向压力测试及内置可插拔 `CommanderBackend` + `CampaignFlowDAG` 直连纯 `MIT` 开源 AI 无限画布（`canvas_bridge.py` 对接 `Toonflow` / `TapCanvas` / `@xyflow/react` / `Excalidraw`）终局方案，其他评审 Agent 必读。

## 项目规则（已实测与红队审计踩过的坑，勿重踩）

1. **零 CDP / DOM 红线**（2026-12-15 定）：绝不开启 `--remote-debugging-port`、绝不用 Playwright/WebDriver 注入页面；一切感知走像素/OCR/X11 窗口与剪贴板，一切操作走 XTEST 物理键鼠（Minimum-Jerk 动力学弧线 + 椭圆高斯落点）。
2. **绝不强绑付费 JEV**（2026-12-15 定）：未设置 `TYPESAFE_API_KEY` 时默认走纯 DeepSeek 单核（粗框 + 本地 ROI 吸附 / 无字小图标 `Crop-and-Zoom` 3 倍微网格定位）与 `VisualPlaybook` 本地反射回放，严禁崩溃。
3. **Append-Only 真 95%+ KV Cache 铁律**（2026-12-15 审计修复）：采用只追加多轮纯文本前缀（静态 System → 只读初始目标与任务单 → 只追加极简步进记录，绝不滑窗删首部），**单张 `1024×600` JPEG 永远只放在最末尾消息的最后一个 block**，绝不把图放在文本前面冲毁缓存。
4. **零 PNG 热路径与局部落稳**（2026-12-15 审计修复）：`120ms` 抓帧线程直接对 `mss` 原始 BGRA 内存做步长网格差分（带高频动态广告方差掩码与输入框 300ms 快速放行），**严禁在 120ms 循环里压 PNG**；仅在大脑取帧或救急观看时直出 JPEG。
5. **双模中文输入与剪贴板取真 URL**（2026-12-15 审计修复）：XTEST `ord(ch)` 遇非 ASCII/中文必崩——短词走 X11 空闲键位动态映射物理敲击，中文/Emoji/长文走 X11 `CLIPBOARD` 分段拟人粘贴；采集链接走 `read_clipboard()` + OCR 证据核验防幻觉编造。
6. **大脑出容器、哑沙箱与 AST 白名单**（2026-12-15 安全铁律）：Docker 桌面容器只跑图形与浏览器（`--network=none` + Unix Socket 代理桥，**0 密钥入容器**）；`ptc.py` 严禁用 `exec` 暴露私有属性，必须走受限 AST 白名单解释器；Chromium 必带 `--password-store=basic --hide-crash-restore-bubble` 与固定 hostname 防丢 Cookie 和 `SingletonLock` 死锁。
7. **冰封救急不堵主队列**（2026-12-15 审计修复）：进入 `waiting_rescue` 且无人打开短链时立即 `cgroup.freeze`（或 `SIGSTOP`）冰封桌面转入独立冻结槽位，当场释放活跃计算槽位防 15 分钟队头死锁；`GET /rescue/<token>` 仅返确认壳防 IM 预览爬虫误消单次令牌。
8. **DeepSeek `max_tokens=8192` 与新特性 `n≥5` 门禁**（2026-12 实测）：开启 `thinking` 时保持 `8192` 防思考截断，纯坐标回归显式设 `effort="off"`；Tool Calls / 局部差分图 / Files API 须过 `scripts/bench_long.py` `n≥5` 不劣于纯 JSON 基线才默认开启。
9. **代理出口预检熔断与 `epoll` 网关**（2026-12-15 审计修复）：拉起浏览器前先校验 HTTPS 代理出口与时区对齐（失败直接熔断绝不裸奔）；代理桥必须用单线程 `asyncio`（禁用每连接一线程与 `select.select` 1024 FD 上限）。
