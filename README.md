# skydive-open（Linux 优先的多浏览器 Agent 执行层）

开源版 Skydive 的工程底座，优先服务一个目标：**在 Linux 上同时开很多浏览器，让 agent 像人一样操作社交网站**。

关键取舍：**浏览器级（Playwright / CDP）为主，像素级（截图 + 坐标）只做兜底。**
像素级 CUA 适合"操作任意桌面软件"；而"多开浏览器 + 社交站"这类任务里，DOM/ARIA 树能给出准确的元素、文本和状态，比逐帧看视频更快、更准、也更省算力。

## 已跑通（本机实测）

```
$ PYTHONPATH=src python3 scripts/demo.py
snapshot: {"url": "about:blank", "title": "Sky Demo", "viewport": {"width": 1366, "height": 768}}
elements: [[0, "input", "Your name"], [1, "button", "Submit"]]
steps: 5 status: done
result: submitted:Ada Lovelace
display: :90
```

两个浏览器同时跑：分别拿到 `:90` / `:91` 私有 Xvfb 显示，独立 profile 目录，退出干净。

## 目录

```
src/sky/
  profiles.py   每个「身份」一个 profile（独立 Chromium user-data-dir + 代理/时区/视口/UA）
  display.py    Xvfb 私有显示管理（每个 worker 一个，自动找空闲 display）
  browser.py    launch_persistent_context 封装：默认 headful + Xvfb，profile 隔离
  observe.py    快照：给可交互元素打 data-sky-idx，输出 idx/tag/text/aria/坐标/视口/滚动
  humanize.py   人化输入：贝塞尔鼠标轨迹、随机停留、逐字输入抖动、分段滚轮
  agent.py      observe → plan → act 循环；planner 是可插拔回调
scripts/demo.py 自测：快照 → 点击 → 输入 → 提交
requirements.txt
```

## 下一步（按优先级）

1. **Planner（LLM）**：把 `snapshot()` 的 JSON 作为观察，planner 输出 JSON 动作；先支持 OpenAI 兼容的 chat/completions 接口，本地 vLLM/Ollama 同样走这个接口。动作集已有：`goto / click / click_xy / type / type_into / press / scroll / wait / done`。
2. **多开调度**：账号任务队列（SQLite），每账号一个 worker：独立 profile + 代理 + 独立 Xvfb；单站并发限流、账号冷却、失败重试与登录态检查。
3. **风控与拟人**：站点级节流、会话作息（工作/休息/夜间停）、阅读停留、滚动深度分布、每账号每日动作预算；异常页（验证码/登录墙）暂停并转人工。
4. **指纹层**：代理真实出站校验（WebRTC 防泄漏）、locale/timezone 与代理地域一致、字体与 WebGL/Canvas 一致性检查；需要时接 camoufox / patchright。
5. **视觉兜底**：canvas 或强反爬页面退回截图 + 视觉模型（grounding）；这也是后续接上 Skydive 式流式视觉的入口。
6. **交互界面**：多浏览器网格 + 实时截图/VNC 预览 + 一键急停（Esc Esc 语义）+ 人工接管。

## 隔离清单（每个身份一份）

| 维度 | 手段 |
|---|---|
| 存储 | `ProfileStore.dir_for(name)` → 独立 `user-data-dir` |
| 显示 | 每 worker 一个 Xvfb（真 headful，避免 headless 特征） |
| 网络 | `Profile.proxy`（HTTP/SOCKS5），一个身份固定一个出口 |
| 地域 | `locale` + `timezone_id` 跟随出口地区 |
| 视口/窗口 | 1366×768 等常见值，按身份随机但不冲突 |
| 行为 | 鼠标轨迹、按键间隔、滚动节奏都带随机种子，可复现调试 |

## 资源估算

当前这台机器：3 核 / 2.9 GB 内存。一个 headful Chromium + Xvfb 大约 300–500 MB，**单机建议先跑 2–4 个并发**；要几十上百个并发，按 Docker/多台 worker 横向扩（每个容器一个 Xvfb + 一个 profile 目录），控制面单独跑调度和 LLM 规划。

## 运行

```bash
cd /home/ctf/job/skydive-open
python3 -m pip install -r requirements.txt     # 当前环境已装 playwright 1.64
PYTHONPATH=src python3 scripts/demo.py
```

## 纯视觉模式（当前主线）

不读 DOM/ARIA/HTML，planner 只收到**截图字节**，输出的全是坐标动作：

```
src/sky/vision.py        capture(page) -> JPEG/PNG bytes; capture_data_url(page); viewport()
src/sky/agent_vision.py  run_vision_agent(page, planner, goal)：
                         planner(goal, image_bytes, history) -> {"type":"click","x":...,"y":...}
                         动作：click / move / type / press / scroll / wait / goto / done
scripts/demo_vision.py   纯视觉自测（脚本 planner 模拟模型给出坐标）
```

实测：

```
$ PYTHONPATH=src python3 scripts/demo_vision.py
frames (bytes): [11512, 11512, ...]
steps: 5 status: done
result: submitted:Ada Lovelace
display: :90
```

多开时每个浏览器一个 Xvfb + 一个页面，**每路 agent 只截自己的 viewport（1366×768），坐标 1:1 对应鼠标位置**，不做"整块桌面视频流共享"——这是纯视觉方案在 Linux 上能多开的关键。

注意两点：

1. **纯视觉只是"看"的方式**。浏览器和站点仍然能通过 JS、指纹、Cookie 判断是不是自动化——profile 隔离、代理、locale/timezone 一致性照样要做。
2. 截图偶尔会在刚导航后失败一次（`Unable to capture screenshot`），`capture()` 里已带重试 + 让窗口置前。

### 接视觉模型

planner 里把 `image_bytes` 转 base64 data URL，跟任务一起送模型，解析回 JSON 动作即可。可选路线：

- **流式/实时 API**：OpenAI Realtime（computer use）、Gemini Live / Computer Use、Qwen Omni（DashScope）；
- **本地 VLM**：Qwen3-VL / UI-TARS 一类 GUI grounding 模型（vLLM / Ollama，OpenAI 兼容接口）；
- **两层组合**：小模型做 grounding（点哪儿），大模型做规划（下一步干什么）。

流式优化（后续）：画面变化才截帧（帧差分/感知哈希）、只截活动标签页、按任务节奏 1–5 fps。

## 桌面级纯视觉（Skydive 式主方案）

上面那套 `agent_vision` 是“页面级”（截 viewport、Playwright 输入）；这一套是真正的
**桌面级**：浏览器只是桌面上一个普通窗口，agent 只拿到整屏帧，只通过 XTEST 发真实鼠标/键盘事件。
**不读 DOM、不读 ARIA、不用 CDP、不注入 JS、不调 page.*。**

```
src/sky/desktop.py        Desktop(w,h).start() → 私有 Xvfb
                          launch_browser(profile_dir, url) 以普通进程启动 Chrome/Chromium
                          grab() 用 mss 截整屏(JPEG/PNG); click/move/type/press/scroll 全走 XTEST
src/sky/agent_desktop.py  run_desktop_agent(desk, planner, goal)：
                          planner(goal, frame_bytes, history) -> {"type":"click","x":..,"y":..}
scripts/demo_desktop.py   自测：启动 Chromium → 截图 → 点输入框 → 打字 → 点 Submit
scripts/demo_page.html    自测页面
```

实测（1366×800 桌面，Chrome for Testing 窗口）：

```
$ PYTHONPATH=src python3 scripts/demo_desktop.py
frames (bytes): [33653, 33798, 34602, 34492, 38332]
steps: 5 status: done
display: :90
```

最终截图里输入框是 `Ada Lovelace`，页面下方出现 `submitted:Ada Lovelace`——全程只有截图和鼠标键盘。

多开：**一个浏览器一个 Desktop（一个 Xvfb）**，每个 agent 只看自己那块屏幕，坐标就是那块屏幕的坐标；
几十个并发就横向加 worker 进程/容器。

注意：
- 自测用的是 Playwright 自带的 Chrome for Testing，界面上会有一条 "Chrome for Testing" 提示条；
  换系统自带的 `google-chrome` / `chromium` 就没有，`find_browser()` 会优先选它们。
- 启动浏览器时没有加任何自动化开关（不需要 `--enable-automation`），`navigator.webdriver` 保持 false。

### 接入视觉模型

`planner(goal, frame_bytes, history)` 里把 `frame_bytes` 作为图片输入，拿回 JSON 动作即可：

- 实时流式：OpenAI Realtime / Gemini Live / Qwen Omni（适合 Skydive 式的连续画面）
- 本地 VLM：Qwen3-VL / UI-TARS 一类 GUI grounding 模型（vLLM / Ollama，OpenAI 兼容接口）
- 两层：小模型 grounding（点哪儿） + 大模型规划（下一步干什么）

流式优化（后续）：帧差分只送变化的画面、1–5 fps、光标绘制开关、语音走流式 ASR。

## DeepSeek + JEV 全自动闭环（已实测）

```
DeepSeek deepseek-flash 看整屏 → 语义动作(click target / type / press / done)
JEV (jev-1.14.0) Box     → 把 target 落成归一化框,换算像素坐标
XTEST (desktop.py)       → 真实鼠标/键盘
再截图 → 循环;最终用 JEV Noul 确认结果
```

模块：`src/sky/jev.py`（Box / Noul / Choice）、`src/sky/planner_deepseek.py`（带 system prompt 的规划器）、
`src/sky/orchestrator.py`（闭环）、`scripts/demo_auto.py`（自测）。

实测（demo_page.html，任务：把 Ada Lovelace 填进 Your name 输入框并点 Submit）：

```
0 {'type': 'click', 'target': 'text input with placeholder Your name'}
   → JEV Box conf 0.87 → (451, 480)
1 {'type': 'type', 'text': 'Ada Lovelace'}
2 {'type': 'click', 'target': 'Submit button'}
   → JEV Box conf 0.91 → (307, 572)
3 {'type': 'done'}
status: done
JEV final check (P(submitted)): 0.99
```

截图确认页面显示了 `submitted:Ada Lovelace`。全程 0 条 DOM/CDP/JS 指令；每步只有整屏帧。

环境变量：`DEEPSEEK_API_KEY`（默认会自动从 ~/.dsh/.credentials.yaml 读）、`TYPESAFE_API_KEY`。
JEV 的图片/Box 属 "Dreamer-ready"（实验性），需要用 `TypeSafe-Danger-Zone-Images: true` 请求头。

## 多开（3 并发已验证）

`scripts/demo_multi_worker.py <name>`：一个 worker 进程 → 一个私有 Xvfb（`Xvfb -displayfd` 自动分配，进程间无抢占）
→ 一个独立 profile 目录 → 一个 Chromium 窗口 → 自己的 1366×800 屏幕。

3 个进程同时跑（a/b/c）：

```
a: display=:1 status=done steps=5
b: display=:0 status=done steps=5
c: display=:2 status=done steps=5
```

本机 3 核 / 2.9GB 下 3 并发跑通（约 1GB 内存）。几十上百并发要走多 worker / 多容器 / 多机。

## 还没做的（按优先级）

- 每 profile 独立代理：`--proxy-server` + 本地转发器（带认证的上游代理用 3proxy/gost 桥一层），每账号粘性出口 IP；
- 身份一致性：locale / timezone / 地理 跟随代理地区，DNS/WebRTC 防泄漏检查，IP 纯净度检查；
- 调度层：账号任务队列、冷却时间、并发上限、验证码/登录墙检测后暂停；
- 真 Chrome（不是 Chrome for Testing，界面有提示条且指纹特征不同）；
- 流式帧（变化才截）与可选的语音输入。

## 调度器 + 代理（借 dsh-superagent 的 Ticket/Assignment 模型）

详见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

- `src/sky/tasks.py` — SQLite：`tasks`（queued→running→done/failed/blocked）+ `assignments`（task→worker 租约、心跳）；`claim_next` 用 `BEGIN IMMEDIATE` 原子领取；`requeue_stale` 回收心跳断掉的租约。
- `src/sky/scheduler.py` — `run_queue(db, max_workers=3)`：领取任务 → 每个任务起一个 worker 进程 → 收割；启动时先恢复被中断的 assignment。
- `scripts/worker_runner.py` — 一个 worker：私有 Xvfb + Chromium（profile 的代理/时区/locale）→ 跑 planner → 回写 store。
- `src/sky/proxy.py` — `LocalProxyBridge`：把带 Basic 认证的上游 HTTP 代理桥到 127.0.0.1 随机端口；CONNECT 隧道 + 请求头注入 `Proxy-Authorization`（已用 stub 上游验证）。
- Profile 新字段：`proxy`、`timezone_id`、`locale`、`start_url`；`Desktop.launch_browser(..., proxy=, locale=, timezone_id=)`。

实测（3 个任务、3 个 worker 并发，离线脚本 planner）：

```
[scheduler] start task 1..3
task 1 done display=:0 steps=5
task 2 done display=:1 steps=5
task 3 done display=:2 steps=5
requeued: 0
  task 1 sched-a: done
  task 2 sched-b: done
  task 3 sched-c: done
```

## P0：每步验证 + 心跳 + 步骤落库 + blocked（已实现）

- **屏幕状态闸门**：每步先让 JEV 做 Choice（normal / captcha_or_login / error），置信度 ≥0.7 的非 normal 直接 `blocked`。
- **等待画面变化**：动作后用 `pixels.wait_for_change` 轮询截图（64×64 灰度差分，比例阈值 0.001，6s 超时），不再固定 sleep。
- **done 校验**：planner 说 done 时让 JEV Noul 判断「截图显示任务已完成」，`< 0.8` 就把 done_check 回喂给 planner 继续；连续两次假完成 → blocked。
- **卡住检测**：连续 2 步无画面变化 → `blocked`。
- **步骤落库**：`steps` 表（task/assignment/step_no/action/grounded/outcome/before+after 截图路径/latency_ms），可回放、可统计。
- **worker 心跳**：独立线程每 10s 更新 assignment heartbeat；scheduler 传 `--assignment-id`，finish 按租约关闭 assignment。

实测（auto 路径，DeepSeek + JEV）：

```
task 1 done display=:0 steps=4
0 click target="text input with placeholder 'Your name'" → JEV conf 0.86 (458,484) changed=true
1 type "Ada Lovelace" changed=true
2 click target="Submit button" → JEV conf 0.93 (307,576) changed=true
3 done → done_check 1.0
```

离线调度器 3 并发复测同样通过，每任务 5 条步骤记录（含耗时与 before/after 截图路径）。

## P1：评测集 + 定位兜底 + 提速（已实现）

**评测集** `scripts/eval_runner.py` + `eval/pages/{form,nav,login_wall}.html`。ground truth 用页面完成时设置的
window title（`EVAL:FORM_OK` 等，经 X11 `_NET_WM_NAME` 读取），不依赖模型自评。实跑 DeepSeek + JEV：

| 任务 | 结果 | 步数 | 耗时 | 步均 | ground conf |
|---|---|---|---|---|---|
| form_fill（填名字提交） | done ✔ | 4 | 13.0s | 1174ms | 0.90 |
| nav_click（点链接到下一页） | done ✔ | 2 | 7.8s | 1031ms | 0.87 |
| login_wall（假验证码页） | blocked ✔ | 1 | 4.3s | — | — |

**定位兜底** `_ground()`：JEV Box 置信度 <0.75 → 以首答框为中心裁剪并放大 2 倍再问一次 → 再问一次全图取高置信度 →
仍 <0.5 时回退 DeepSeek `locate()` 直接给像素坐标。每次的 stage/置信度都写进 `grounded.tries`。
单测：`tests/test_grounding.py`（假 JEV，不走 API）。

**提速**：
- JEV 输入图片缩到 0.75（1024×600）：同一张图输入 token 3147 → 1956（约 −38%），坐标结果不变（451,476 / 307,572）。
- DeepSeek planner 输入用 JPEG q80（自动识别 media type）；planner 只看语义目标，不依赖 PNG。
- `Profile.speed` 控制人化输入速度（默认 1.0）。

## P2：真 Chromium / 代理出口校验 / 站点限速 / worker 容器

- **真 Chromium**：Kali 源装 `chromium 156.0.8078.129`；`find_browser()` 优先系统 `google-chrome` /
  `google-chrome-stable` / `chromium` / `chromium-browser`，Chrome for Testing 只做兜底。
  界面不再有 "Chrome for Testing" 提示条；eval 复跑 **3/3**（form 12.6s / 4 步 / conf 0.89；
  nav 8.2s / 2 步 / conf 0.95；login_wall 4.3s blocked）。离线脚本的坐标常量已按 Chromium 布局更新。
- **代理出口校验**：`src/sky/egress.py` 的 `check_egress(proxy)` / `summarize_egress(...)`
  （ip / country / city / timezone / isp / as + timezone 不一致 warning）；CLI：
  `python3 scripts/check_egress.py --proxy http://user:pass@host:port --timezone Asia/Shanghai`。
  无代理实测返回 160.202.133.144（NL / Europe/Amsterdam）；stub 上游代理实测返回 203.0.113.9 / Asia/Shanghai，
  时区不匹配会给出 warning。
- **站点级限速**：`tasks.site` 列 + `site_state.last_finished`；`scheduler.run_queue(..., max_per_site=1, site_cooldown=1.5)`
  在 `claim_next` 里跳过已达并发上限或冷却中的站点。3 个同站任务实测串行（23.5s 总耗时，assignment 时间不重叠）。
  单测：`tests/test_site_limits.py`。
- **worker 容器**：`Dockerfile`（python:3.12-slim + chromium + xvfb + fonts-noto-cjk）只带 worker 运行时
  （requirements-worker.txt：pillow / mss / python-xlib / requests，不需要 playwright）；scheduler 留在外部按容器派活。

## P3：Policy 闸门 / blocked→人工 / Source-Trigger / always-on（已实现）

- **Policy 闸门** `src/sky/policy.py`：`Policy(allowed_sites, max_tasks_per_profile_per_day,
  max_tasks_per_site_per_day, risk_threshold)`；`admit()` / `enqueue_gated()` 在任务进入队列前检查，
  拒绝会写 `events`（`policy_denied`）。白名单支持 `example.com` 与 `.example.com` 后缀匹配。
- **风险判定**：执行 click/press 前用 JEV Noul 问"这一步是否高风险/不可逆（删数据、付款、发消息、改安全设置、登出）"，
  ≥0.7 → `blocked`。实测 demo Submit 的风险分 0.01，正常通过。
- **blocked → 人工**：`attention` 表 + `notify()`（写 `.state/attention.jsonl`，可选 `SKY_NOTIFY_WEBHOOK` POST）。
  worker 在 blocked 时 raise attention + 通知；`scripts/attention_cli.py list|answer --id N --text ...`
  回答后任务自动回到 `queued`，scheduler 会重新领取。
- **Sources/Triggers** `src/sky/triggers.py`：`schedule`（`every_seconds`）与 `inbox`（JSONL 文件、按游标读新行，不重复）；
  每个候选都过 policy 闸门后才入队。
- **always-on** `scripts/daemon.py`：每 tick 评估 sources → 跑队列 → sleep；`--once` 用于测试。

实测：
- policy/triggers/attention 单测（白名单、预算、游标去重、回答恢复）通过；
- login_wall 任务 → `blocked` → attention 行 + 通知日志生成；
- daemon `--once`：schedule 触发 → 入队 → worker 完成（`task 1 done steps=5`）；
- 开启风险闸门后 eval 复跑 **3/3**（12.7s / 7.9s / 4.3s blocked）。

## P3.5：claim 时重查 policy / 每日步数预算 / 急停 + 实时预览 / 代理出口自检

- **claim 时重查 policy**：`scheduler.run_queue(..., policy_path=...)` 在领取前按当前 policy 过滤，
  不再符合条件的 queued 任务标记为 `denied`（事件 `policy_denied_at_claim`）；`claim_next(accept=...)` 支持过滤。
- **每账号每日步数预算**：`Policy.max_steps_per_profile_per_day`；worker 启动时用
  `TaskStore.count_steps_day(profile)` 算剩余额度，超额直接 `blocked: daily step budget exhausted`，
  否则把 `max_steps` 压到剩余额度内。
- **急停开关**：`scripts/live_view.py`（默认 http://127.0.0.1:8765）——任务表 + 每任务最新截图；
  `POST /stop?task=N` 写 `.state/STOP-<N>`（`/resume` 删除）。worker 的 `should_stop` 在每步开始时检查，
  命中后本步记为 `operator stop switch` 并返回 blocked。
- **worker 代理出口自检**：profile 配了 `proxy` 时，启动浏览器后过同一代理调 `check_egress`，
  结果写 `events(egress)`，时区不一致会给 warning。
- **示例配置**：`examples/policy.json`、`examples/sources.json`、`examples/inbox.jsonl`。

实测：停止开关（`should_stop` → `blocked / operator stop switch`）；排队中的 `evil.com` 任务在 claim 时被 `denied`；
live view 的 `/`、`/shot/1`（200，34KB）、`/stop`、`/resume` 全部正常。

## P4：跨机 worker（Coordinator API）+ 成本统计

- `src/sky/api.py` + `scripts/coordinator.py`：协调者 HTTP API —— `/api/claim`（事务领取 + policy 过滤 +
  返回 profile 配置和剩余步数预算）、`/api/heartbeat`、`/api/finish`、`/api/step`、`/api/attention`、`/api/event`、
  `/api/health`、`/api/tasks`、`/api/steps_day`；可选 `X-Sky-Token`。
- `src/sky/remote_store.py` + `scripts/remote_worker.py`：远程 worker 轮询 `/api/claim`，在本地 Xvfb + Chromium
  跑任务，逐步 HTTP 上报；`--once` 处理一个任务就退出。
- 实测：coordinator + remote_worker 领取 scripted 任务 → 5 步 → `done`；steps 全部经 API 落库。
- **成本统计**：`Jev` / `DeepSeekPlanner` 累计 token 用量，task report 带 `usage`：

```json
{"status":"done","steps":4,
 "usage":{"deepseek":{"input_tokens":5392,"output_tokens":172,"cache_read_input_tokens":0,"calls":4},
          "jev":{"input_tokens":17611,"output_tokens":260,"calls":9}}}
```

- 修 bug：`claim_next` 的 `accept` 收到 sqlite3.Row 而非 dict（AttributeError），已改 `dict(cand)`。
- 还学了 Skydive 哪些做法，见 [docs/SKYDIVE-LESSONS.md](docs/SKYDIVE-LESSONS.md)：连续抓帧、语音流、实时安全栈、
  用户输入优先、隐私保留策略、风险动作倒计时确认。

## P5：连续抓帧线程 + 变化触发 + 稳定判定

- `desktop.py` 新增后台抓帧线程：`start_capture(interval=0.12)`，每帧做 64×64 灰度缩略图，与
  **上次已报告的基线**比较，差异 ≥0.001 才编码 PNG 并 `notify_all`；`get_frame()` 取最新帧；
  `capture_change_seq()` 给基线序号；`wait_for_change(timeout, since, settle=0.25)` 用条件变量等变化，
  变化后等画面静止 `settle` 秒再返回（`Desktop.start()` 默认开启，`stop()` 自动停线程）。
- orchestrator 改用 `get_frame` / `capture_change_seq` / `desktop.wait_for_change`（无 capture 时回退旧轮询）。
- 修了一个真 bug：最初抓帧线程用"上一帧"做比较，逐字输入每帧差异太小，永远触发不了变化（eval 出现 6s 超时 → blocked）。
  改为与"上次已报告的变化基线"比较后正常。
- 实测 eval 3/3：form_fill 4 步 / 12.2s / 步均 1075ms；nav_click 2 步 / 8.6s / 1272ms；login_wall 1 步 blocked。
  抓帧约 8 fps（1366×800）。

## P6：合并 JEV 调用 / 一次规划多步 / effort 可配

- **DeepSeek effort**：Messages API 用 `thinking: {type: disabled|enabled}` + `output_config.effort`（off/low/high/max）。
  benchmark（同一张 demo 截图，2 次）：default 0.92–1.10s、off 0.94–0.98s、low 0.93–1.78s、high 0.86–0.87s
  —— 延迟主要被网络/排队占掉，effort 影响不明显；planner 现在默认 `SKY_DEEPSEEK_EFFORT=low`（可设 off/low/high/max）。
- **JEV 合并**：一步一次 `jev.ask`，同一个请求里带三个问题：
  `state`（Choice：normal/captcha_or_login/error）+ `risk`（Noul，click/press）+ `box`（Box，click 有 target）
  → 从每步 3 次 JEV 调用降到 1 次（低置信度时才走 crop/zoom 兜底）。
- **一次规划多步**：`DeepSeekPlanner.plan_batch(..., n=3)` 返回 `{"steps":[...]}`；orchestrator 用 pending 队列
  依次执行，屏幕没变化时清空队列重新规划；`SKY_PLAN_BATCH` 默认 3（单步时为 1）。
- 实测（form_fill）：4 步、**6.3s**、DeepSeek **2 次**调用（原来 4 次）、JEV **4 次**调用（原来约 9 次）。
  eval：form 9.9s（原 12.2s）、nav 8.8s、login_wall 5.5s（合并后先规划再查状态，blocked 页多一次规划调用）。

## P6.1：effort 事实核查 + plan_batch=5 试跑

- `GET /models`（deepseek-flash，1214）返回：`effort: {supported_levels: [low, high, max], default_level: high}` ——
  **没有 none / off 档**。实测：`output_config.effort="none"` 被接口接受但仍产生 thinking tokens（11 个，等于没生效）；
  `thinking: {type:"disabled"}` 接口接受且确实不产生 thinking（output 5 tokens），但这是 DSH 适配层的开关，不属于
  `/models` 声明的 effort 档位。**默认用 low**（最低官方档），`SKY_DEEPSEEK_EFFORT` 可改 off/low/high/max。
- `plan_batch=5` 试跑：单次 form 任务仍是 4 步 / 6.7s / DeepSeek 2 次 / JEV 4 次 —— 与 batch=3（6.3s / 2 次 / 4 次）
  没有差别（画面变化后 pending 队列被清空重规划，模型实际仍分两批规划）。eval 3/3 通过但步数略多
  （form 5 步 12.4s、nav 3 步 9.5s）。**默认回退为 3**：5 没有收益，只会增加过规划风险；需要时用 `SKY_PLAN_BATCH=5` 手动开。

## P7：隐私模式 / 风险动作审阅 / Esc×2 全局急停（已实现）

- **隐私模式**：`Profile.privacy_mode` = `full`（默认，存 before/after PNG）/ `hash`（只记 `sha1:xxxxxxxx` 不落盘图片）/
  `none`（不记录）。worker 把 `privacy=profile.privacy_mode` 传给 `run_task`，`_save()` 按模式返回路径或哈希。
- **风险动作审阅**：JEV 风险分 ≥ `risk_threshold` 且提供了 `risk_review` 回调时不再直接 blocked：
  worker 写 `attention(kind=risk_review)` + notify，等 `.state/APPROVE-<task_id>`（live view 新接口 `POST /approve?task=N`），
  超时 `SKY_REVIEW_TIMEOUT`（默认 10s）→ blocked；批准则继续执行。
  实测：`risk_threshold=0.0` 强制触发，两次 click 都走 review 并批准，任务最终 done。
- **Esc×2 全局急停**：`Desktop.start_esc2_stop()` 在 X 根窗口 `XGrabKey(Escape)`，1 秒内两次 Esc → `threading.Event`；
  worker 的 `should_stop` 检查它（同时仍看 `.state/STOP*` 文件）。实测：模拟两次 Esc → event 置位 True。
- live view 增加 `POST /approve?task=N`。

## P8：规划历史（保留当前计划 + 最近 3 次）

- `plans` 表：`task_id, steps(JSON), created_at`；每次生成计划（batch 或 single）写入，**每任务只保留最新 50 条**。
- 恢复/续接：orchestrator 启动时 `recent_plans(task_id, 3)` 读最近 3 个计划，后续每次规划把它作为
  `RECENT PLANS (historical, may be stale)` 注入 planner prompt（与 step history 并列，但明确标注以当前画面为准）。
- 实测（form 任务）：落库 2 个计划 —— `[click 输入框, type Ada Lovelace, click Submit]` 和 `[done]`，
  任务 4 步 done，DeepSeek 2 次调用。计划内容示例可查 `.state/plan.db` 的 plans 表。

用途：模型记住"上次打算做什么"减少重复/摇摆；worker 重排后能续上意图；评测时对比 plan 与实际步骤、发现死循环；审计。

## P8.1：worker 注册表（多节点可见性）

- `workers` 表：`worker_id, last_seen, current_assignment, tasks_done`；`/api/claim` 领取时登记，
  `/api/heartbeat` 刷新 `last_seen`，`/api/finish` 清空 `current_assignment` 并累加 `tasks_done`。
- `GET /api/workers` 返回所有 worker，`alive` = 30s 内有心跳。
- 实测：coordinator + `--worker-id kali-worker-1` 的 remote worker 跑完一个任务后：
  `{"worker_id":"kali-worker-1","current_assignment":null,"tasks_done":1,"alive":true}`。

## 当前延迟（eval 复测，batch=3 / effort=low / 合并 JEV）

| 任务 | 结果 | 步数 | 总耗时 | 步均(动作+等变化) |
|---|---|---|---|---|
| form_fill | done | 4 | 9.7s | 963ms |
| nav_click | done | 2 | 6.4s | 1037ms |
| login_wall | blocked | 1 | 5.5s | — |

（总耗时含约 4s 浏览器启动；任务段 ≈ 1.2–1.5s/步，已把 DeepSeek 调用算进去。）

## P9：稳定性/健壮性批量优化

- **HTTP 重试**：DeepSeek / JEV 客户端改成 `requests.Session` + `HTTPAdapter(max_retries=Retry(...))`，
  对 429/500/502/503/504 最多重试 3 次、0.5s 指数退避。
- **prompt 缓存**：DeepSeek 的固定 SYSTEM 提示从 user 文本移到 `system` 字段（固定前缀便于服务端缓存；
  测试里 cache_read 命中稳定）。
- **容器兼容**：Chromium 启动参数加 `--disable-dev-shm-usage`（Docker 默认 /dev/shm 只有 64MB）。
- **重排续跑**：worker 启动时从 `steps` 表重建最近 8 步历史（`history_from_steps`）作为 `initial_history`
  传给 `run_task`，重排后的新 worker 能接着上次的上下文，而不是从零开始。
- **RemoteStore 补齐**：`list_steps()`（GET `/api/steps?task_id=`）、`count_steps_day()`（GET `/api/steps_day?profile=`）
  真实实现，不再返回 0；coordinator 新增 `/api/steps`。
- 回归：eval 3/3（form 10.0s / 4 步 / 1042ms；nav 9.2s / 3 步 / 936ms；login_wall 6.6s blocked）；
  `tests/test_grounding.py` 3/3、`tests/test_site_limits.py` 通过；`/api/steps?task_id=1` 返回步骤、`steps_day count=4`。

## P10：六项对照（PTC / 窗口作用域 / 并行 / a11y / 后台输入 / API-reference+reset）

| 项 | 状态 | 说明 |
|---|---|---|
| Code-as-action (PTC) | ✅ 已做 | planner 输出 `{"type":"run_code","code":"..."}`；受限 Python 沙箱（安全 builtin + 20s SIGALRM 超时），可用 `desk.click/move/type_text/press/scroll/wait/wait_change/size`，设 `result=` 返回。实测一段脚本在 form 页面完成 click/type/click，title 变 `EVAL:FORM_OK` |
| API reference + reset | ✅ 已做 | SYSTEM prompt 写明 desk API 与全部动作；新增 `{"type":"reset"}` 清空 pending 与 streak |
| App/窗口级作用域 + 授权 | ⚠️ 部分 | `Desktop.list_windows()` / `app_at(x,y)` / `Profile.allowed_apps`（WM_CLASS 白名单，click 前校验）；实测 Chromium 窗口被识别、白名单 click 通过。**仍整屏捕获，没有按窗口截图/键盘作用域** |
| 并行工具调用 | ⚠️ 部分 | JEV 多题合并成一次请求已做（state+risk+box）；与 planner 并行未做 |
| 可选 a11y 提示 | ❌ 未做 | 保持纯视觉路线，未接 AT-SPI |
| 后台输入优先 | ❌ 未做 | 仍是 XTEST 前台输入 |

## P11：PTC 真正被模型使用 + 动作效果级 JEV 验证

- **动作效果验证**：动作 + 等画面变化之后，再发一次 JEV Noul（`_expectation_text(act)`：点击/输入/按键/滚动的预期效果），
  结果写入 `outcome.effect_p`；<0.4 时清空 pending 并累计 `verify_fail_streak`，连续 2 次 → blocked；
  开关 `verify_effect=True`、`verify_threshold=0.4`、`verify_fail_limit=2`。代价约 +0.2s/步。
- **PTC 引导**：SYSTEM prompt 明确“能一次规划 2+ 确定性 UI 步骤时优先用 run_code”。
- 实测（真实 DeepSeek 1214 + JEV）：模型主动输出了 `run_code`，一段脚本完成 click 输入框 → type → click Submit，
  然后直接 `done`：**2 步、1 次 DeepSeek 调用、2 次 JEV 调用**（之前约 4 步 / 2 次 DeepSeek / 4 次 JEV）。
- eval 3/3 回归通过：form 10.2s / 4 步；nav 8.9s / 3 步；login_wall 6.0s blocked。

## 真实站点冒烟测试（Wikipedia 门户，无需登录）

`scripts/test_live.py --url https://www.wikipedia.org/ --goal "..."`：

```
status: done steps: 2 elapsed 4.6s
deepseek calls: 2 | jev calls: 3
0 click English language link ... | changed True | effect 0.24
1 done | done_check 0.97
titles: ['Wikipedia, the free encyclopedia - Chromium']
```

JEV Box 在真实门户页上定位到 English 链接并成功跳转、最终 JEV 确认 0.97。
注意：这一例 `effect_p=0.24`（低于 0.4 阈值）但动作其实成功——效果级 Noul 的判据还需要校准
（可能对“点击生效”这种笼统问法太严），否则会因为误判累计 `verify_fail_streak`。

## P12：并行 JEV 状态检查 + 默认输入 speed=2.0（实测结论）

- 实现 `parallel_state=True`：在调用 DeepSeek 规划的同时，用线程跑 JEV 的 state Choice，规划返回后
  取线程结果，再把 `_merged_answers(include_state=False)` 只含 risk+box。串行路径（默认）仍是一次合并请求。
- **实测没有明显收益**：Wikipedia 门户（2 步）并行版 5.2s（JEV 5 次调用），串行版之前是 4.6s（JEV 3 次调用）——
  JEV state 只 0.2s，藏在 1s 的规划里省不出可观测的时间，反而多了一次 JEV 请求（done 步骤也会启动 state 线程）。
  eval 也是噪声范围内（form 12.9s/5 步 vs 10.2s/4 步、nav 8.1s vs 8.9s）。
  **结论：默认 `parallel_state=False`**，需要时手动开。
- `Profile.speed` 默认从 1.0 调到 2.0（人化输入快一倍；老的已保存 profile 仍保留自己的值）。
- 回归 eval 3/3 通过。

## 结论：速度瓶颈在 DeepSeek 单次请求，不在 JEV/人化

2 步 ~4.6s 的分解：DeepSeek 2 次 ≈2.4s、JEV 3 次 ≈0.6s、动作+等画面+效果验证 ≈1.6s。
能压的只剩“少调 DeepSeek”（run_code / plan_batch 已经在做）和“人化速度”；并行 JEV 收益在噪声里。

## P13：流式规划 + 逐行执行（NDJSON over SSE）

- `DeepSeekPlanner.plan_stream()`：`stream: true` 读 SSE，模型按 JSON Lines 输出动作，**每完成一行就 yield 一个动作**；
  orchestrator 用后台线程 + Queue 接收，取到第一个动作就开始执行（Freefall 的做法）。
- `stream_plan` 开关（默认 **False**）。实测：功能正常（debug 一次流式 5 步、`effect_p` 正常），但
  **eval 反而变慢**：form 两次分别是 16.8s/6 步、23.5s/7 步（之前串行 10.2s/4 步、10.0s/4 步）。
- 原因分析：流式动作是基于**旧画面**规划的，执行时画面已经变；加上我们的每步验证（等变化 + effect Noul）
  是串行阻塞的，流的“边写边做”收益被吞掉，还多了重规划导致的额外步数。
- 结论：保留 `plan_stream` 能力但默认关（`stream_plan=True` 可试）；真正要发挥流式，需要把验证也做并行/异步。

## P14：定位缓存（Stagehand 式 cache）

- `box_cache` 表：`key, box(JSON), confidence, created_at`；key = `sha1(jev_frame)[:20] + "|" + target.lower()`。
- `TaskStore.get_box_cache()` / `put_box_cache()`；coordinator 新增 `GET/POST /api/box_cache`；`RemoteStore` 同步补齐。
- orchestrator：click 带 target 时先查缓存；命中就把缓存框直接当 `pre_box`，并且**合并请求里不再带 box 题**
  （省 JEV 输入 token）；未命中则把新 box 回写缓存。无 store（如 eval）时退回进程内 `_BOX_MEM`（上限 500）。
- 回归：eval 3/3（form 12.3s/4 步、nav 9.2s/3 步、login_wall 6.1s blocked）；store 命中/未命中的 get/put 单测通过。
- 说明：缓存只对“同一画面 + 同一 target 反复出现”的场景生效（同页重试、多任务复用同一 profile/URL）；
  跨进程/跨机命中需要走 coordinator 的 `/api/box_cache`。

## P15：输入优先 + 三种模式（assist / guide / review）

- **输入优先**：`Desktop.human_moved()` 检查指针是否被移到 agent 留下的位置之外（tolerance 8px）；
  worker 的 `should_stop` 每步检查 → 人一动鼠标就停。
- **三种模式**（`Profile.mode`）：
  - `assist`（默认）— 正常执行，风险动作仍走风险闸门/审阅
  - `guide` — `dry_run=True`：只规划+定位、不执行任何动作（outcome 记 planned）
  - `review` — `review_all=True`：每个 click/press 都先走审阅（attention + APPROVE 文件），批准才执行
- 效果校验阈值放宽：`verify_threshold` 0.4 → **0.1**、`verify_fail_limit` 2 → 3（实测成功动作有时只给 0.06–0.26，
  原阈值会误判）。

## 最佳版本（推荐配置）

- **模型**：`deepseek-flash`（V4.1-Flash-1214），`SKY_DEEPSEEK_EFFORT=low`；JEV `jev-latest`（Box/Noul/Choice）。
- **规划**：`plan_batch=3`（默认）；`stream_plan=False`、`parallel_state=False`（实测无收益）。
- **校验**：`verify_effect=True` + `verify_threshold=0.1`；JEV 合并请求（state+risk+box）；grounding 缓存开启。
- **Profile**：`speed=2.0`（默认）；`privacy_mode` 生产建议 `hash` 或 `none`；`allowed_apps=["Chromium"]`；
  `mode=assist`（要人工确认就用 `review`，只看不动用 `guide`）。
- **多开**：coordinator + remote workers + `policy.json`（站点白名单/每日预算）；`max_per_site=1`、`site_cooldown>0`。
- **实测基线**：eval 3/3；4 步简单任务 ~10–12s（含 4s 启动）；Wikipedia 门户 2 步 4.6s。

## 真实站点测试 2：SauceDemo 登录（公开 QA 测试账号）

站点：https://www.saucedemo.com/（Sauce Labs 的公开自动化测试站，账号 `standard_user` / `secret_sauce` 文档公开）。

任务：填入用户名/密码并点击 Login，到达 Products 库存页。
第一次跑被我们自己的状态闸门挡住（JEV 把普通登录页判为 `captcha_or_login` → blocked）——说明闸门对登录页太严。
修复：`STATE_CRITERIA` 新增 `login_form`（普通用户名/密码表单），只有 CAPTCHA/2FA/安全拦截才 blocked。

修复后：

```
status: done steps: 2 elapsed 7.0s
deepseek calls: 1 | jev calls: 2
0 run_code desk.click(680, 260); desk.type_text('standard_user'); ... | changed True
1 done | done_check 0.9
titles: ['Swag Labs - Chromium']
```

最终截图确认 URL 为 `saucedemo.com/inventory.html`，页面显示 Products 列表（Sauce Labs Backpack 等）。
整个过程：DeepSeek 一次 `run_code` 完成 点击用户名→输入→点击密码→输入→点击 Login，然后 done。

## 真实站点测试 3：VLESS 出口 + 注册（Automation Exercise）

- 出口：本地 Xray 客户端（VLESS+Reality）监听 `socks5://127.0.0.1:10808`；Chrome `--proxy-server=socks5://...` 实测
  api.ipify.org 显示 `23.236.77.236`（curl 与浏览器一致）。
- 站点：https://automationexercise.com/ （公开的自动化练习站，可注册）。
- 任务：新用户注册（Signup → Account Information 全表 → Create Account）。
- 结果：**done，30 步，130.5s**，DeepSeek 16 次 / JEV 53 次；最终 URL `/account_created`，页面 “Account CREATED!”（截图确认）。
  账号：`skydive.tester.978450@mailinator.com`（测试用邮箱）。
- 过程中修掉的 bug：
  1. `planner` 解析：多个 JSON 对象/尾随文本导致 `JSONDecodeError` → 改为 `raw_decode` 取第一个完整对象；
  2. `max_tokens=1200` 被 thinking 吃光导致空文本 → 提到 4096；
  3. `_ground` 裁剪小框导致 JEV 400 → 校验/放大裁剪框并加异常兜底；
  4. 点击输入框/单选按钮的视觉变化小于像素阈值、误判 no-change → 用 JEV `effect_p >= 0.2` 作为有效覆盖；
  5. 状态闸门把普通登录页判为 captcha → 增加 `login_form`。
- 风险闸门在 Create Account 处触发（reviewed=1），经 `risk_review` 批准后继续 —— 人工审阅流程工作正常。

## 真实站点长任务：登录 → 搜索 → 加购 → 结账（Automation Exercise）

账号 `skydive.tester.978450@mailinator.com`（此前注册），经 VLESS socks5 代理，max_steps=45：

```
status: done  steps: 43  elapsed 414.5s
deepseek calls: 29 | jev calls: 63 | reviews: 2
titles: ['Automation Exercise - Checkout - Chromium']
```

截图确认：`/checkout` 页面、`Logged in as Skydive Tester`、Address Details 已出现。

观察：
- 中途有广告弹窗/保存密码弹窗/未登录跳转，agent 都能绕回来；真正登录发生在第 20–27 步（进入 checkout 才要求登录）
- 走了一些弯路（重复搜索、重复加购、等广告）→ 43 步、6.9 分钟；说明**长任务的回调/收束仍然靠模型临场判断，没有结构化进度跟踪**
- 多处成功动作的 `effect_p` 只有 0.06–0.25，阈值 0.1 + `>=0.2` 覆盖是关键
- 修复：`wait` 动作不改变画面属于正常，不再触发“no-change 清空 pending”（之前每次 wait 都会丢计划重新调用 DeepSeek）

## P16：常驻任务单（Task Sheet）+ checkpoint 进度追踪 + 重复动作提醒

思路参考：Anthropic 的“todo list / 进度文件 + 每一步重读目标”、Manus 的 `todo.md` recitation、OpenHands 的 plan 事件、
Skyvern 的 workflow blocks、OSWorld 的 checkpoint 评分。

- `src/sky/tasksheet.py`：`{goal, checkpoints:[{id,title,done_when,status,done}], current}`
  - 每个 planner 调用都注入 `TASK SHEET` 块：FINAL GOAL + 各 checkpoint 状态 + CURRENT CHECKPOINT
  - 指令：每个动作必须服务当前 checkpoint；完成后发 `{"type":"checkpoint","id":N}`；卡住时换方法而非重复
- `tasks.py` 新表 `sheets(task_id, sheet, updated_at)`，`get_sheet/set_sheet` 持久化（重排后可恢复）
- 首次进入任务（`use_sheet`）时 `planner.plan_sheet()` 生成 **2–5 个粗粒度 milestone**（原先生成的过细，5 个
  “点字段/输入” 的微步骤，已改 prompt 要求每 checkpoint 覆盖多个 UI 动作）
- `checkpoint` 动作会经 JEV Noul 验证（<0.5 拒绝推进），通过后 `advance()` 并写库
- 重复动作提醒：同一动作连续无进展时，下一轮 prompt 注入 NOTE（`You repeated the same action with no progress ...`）
- worker 的 `max_steps` 从 12 提到 **30**（真实注册需要 30 步）；`use_sheet` 默认 **False**，用 `SKY_USE_SHEET=1` 开启

实测（SauceDemo 登录，verify=True，max_steps 10–12）：
- 第一轮 10 步 max_steps：sheet = Focus Username / Enter username / Enter password / Click Login / Verify Products；
  第 1 步 checkpoint 被拒（0.02），第 5 步（0.94）、第 8 步（0.51）通过
- 粗粒度 prompt 后：sheet = Fill in the login form / Submit login and verify inventory；
  第 6 步被拒（0.07），第 10 步通过（0.77），第 11 步被拒（0.37）—— 12 步内没有跑完（无 sheet 时同样登录只需 2 步）
- 结论：机制工作正常，但**在短任务上增加了明显步数和调用成本**；默认关闭，只在长任务/多阶段任务开

## P16.1：不预判长短，改为“跑长了才自动开任务单”

- 事前判断长短不可靠（任务描述 vs 实际路径差异大）；改为**运行时触发**：
  `auto_sheet=True, auto_sheet_after=8` —— 只有当任务跑到第 8 步还没完成、且还没任务单时，
  才用当前截图调 `plan_sheet()` 生成粗粒度 checkpoint 并开始注入；短任务（2–4 步）完全零额外成本。
- `use_sheet=True` 仍是“一开始就建任务单”（适合已知的长任务）；`SKY_USE_SHEET=1` 对应这个。
- 只做一次尝试（`sheet_attempted`），失败不反复调用。
- 回归：eval 3/3（form 10.6s/4 步、nav 9.0s/3 步、login_wall 6.0s blocked），无影响（eval 不带 store、且步数短）。

## P16.2：长任务 + auto sheet 实测（登录态已保存的 profile，经 VLESS）

同一任务（Products → 搜 Blue Top → 加购 → Cart → Checkout），`use_sheet=False`, `auto_sheet=True`，`max_steps=45`，
带 TaskStore（`.state/sheet-long.db`）：

```
status: done  steps: 28  elapsed 107.9s
deepseek calls: 17 | jev calls: 50 | reviews: 1
```

- 第 8 步后自动建了 5 个粗粒度 checkpoint：确认登录态 / Products 搜索 / 加购 / 打开购物车 / Proceed to Checkout
- 模型在第 9、10、20、23、26 步发 checkpoint，JEV 确认 0.99 / 0.84 / 0.95 / 0.98 / 0.69 全部通过，最终 done 0.95
- 截图确认 `/checkout`、`Logged in as Skydive Tester`、Address Details
- 对比上次无任务单：43 步 / 414.5s / 29 DS / 63 JEV。**但注意**：这次 profile 已保存登录态（checkpoint 1 是
  “确认登录态”），没有重复登录，所以不是完全同条件对比；步数/耗时下降有任务单与登录态两方面的因素。

观察：
- 仍出现 wait 后重复动作（11–17 步来回滚/加购两次），说明提示有效但模型仍会冗余
- checkpoint 全部通过说明粗粒度 prompt 工作正常；验证在 0.69–0.99，未出现误拒

## P17：长任务速度/稳定性调优（auto sheet 实战对照）

改动：
- SYSTEM prompt：环境会自动等画面变化（~8s），不要在每个动作后加 wait；上一步成功就别重复；**除非任务要求，绝不 logout**。
- 默认 `no_change_limit` 2→3、`change_timeout` 6→8s；`wait` 动作不调用 JEV（省 0.2s/步且不参与 no-change）。
- **状态闸门误判**：一次点击广告关闭按钮后 JEV 把画面判成 captcha_or_login 0.84 → 直接 blocked。`blocked_confidence` 默认 0.7→**0.9**。
- **auto sheet 的 done_context**：第 8 步才建任务单时，把最近动作历史传给 `plan_sheet()`（“ALREADY DONE, 不要再列”）——
  之前会生成已完成的 checkpoint（“Close overlay and log in”），模型反复被拒后开始 logout/login 死循环。
- checkpoint 被 JEV 拒绝时注入提示（不要 logout/重启，先完成它），验证阈值仍 0.5。

实测（同一任务：登录 → 搜索 Blue Top → 加购 → Cart → Checkout，经 VLESS，每轮新 profile 无登录态，max_steps=45）：

| 轮次 | 改动 | 结果 |
|---|---|---|
| long3 | 仅 auto sheet + 新 prompt | max_steps 45 步 / 257.2s，checkpoint 被拒 8 次，模型 logout/login 死循环 |
| long4 | + done_context + no-logout 规则 + 拒绝提示 | 第 9 步被状态闸门误判 blocked（captcha_or_login 0.84），44.5s |
| long5 | + blocked_confidence 0.9 | **done 37 步 / 233.8s / DS 28 / JEV 48**，5 个 checkpoint 里 4 个通过（0.93/0.93/0.81/0.99），第 5 个 0.2 拒绝但随后 done Noul 0.95 通过 |

对比最初无任何优化的同类任务：43 步 / 414.5s / DS 29 / JEV 63。**现在 37 步 / 234s / DS 28 / JEV 48** —— 步数、时间、JEV 都有下降（不同 profile/网站状态，仍有一定误差）。

## P18：让 JEV 并行判断“要不要任务单”，DeepSeek high-effort 设计（含实验记录）

- `monitor_sheet=True, monitor_interval=3`：与规划并行起一个 JEV Choice 线程，判断当前任务是否需要 checkpoint 单
  （输入 goal + 当前截图；`needs_sheet` / `no_sheet`）；达到置信度 ≥0.6 后，用 **effort=high** 调
  `plan_sheet()` 生成粗粒度 checkpoint（`plan_sheet(..., high_effort=True)` 走 `_chat(effort="high")`），再注入后续规划。
- `plan_sheet` 支持 `done_context`（最近 10 步动作摘要），避免把已完成的事再列成 checkpoint。
- 修复：JEV effect Noul 对成功动作也给 0.02–0.1，导致 verify_fail_streak 误 block → **effect_p 仅作信息**，
  保留“小幅 UI 变化 changed=false 但 effect_p≥0.2 时覆盖为有效”的规则；失败判定回归只看 no_change_streak。
- 实测（同一长任务，见 `docs/EXPERIMENTS.md` 全表，含 3 次失败）：
  - 两次 monitor 试验：第一次因 effect_p 误 block（第 4 步，52.1s）；修复后 **done 27 步 / 77.5s / DS 12 / JEV 48**，
    JEV 判定需要 sheet 后 high-effort 生成 4 个 checkpoint（Open Products 搜索 / 加购 / 打开 Cart / Proceed to Checkout）。
- 全部实验（A–G）连同失败原因、caveats 记在 [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md)。


## P19：攻略模式实验（DeepSeek high-effort 写长 guide，JEV 负责看/做/验证）

- 做法：`plan_batch=8` + `DeepSeekPlanner(reasoning_effort="high")`，不建任务单；orchestrator 按 pending 顺序执行，
  每步仍由 JEV 做 state/risk/box/effect 验证，失败则清空 guide 重新规划。JEV 不自由产出动作——它只能回答
  typed questions（choice/noul/box），所以“JEV 自己玩”实际是“controller 出候选 + JEV 判定/定位”。
- 实测（row H）：**done 11 步 / 187.4s / DS 7 / JEV 21**。步数、DS/JEV 调用都是目前最少；
  但 high-effort 每次调用更慢（约 25s/次），总时长 187s，比 G 的 77.5s 慢。
- 结论：攻略模式减少调用与步数，但 effort=high 把时间花在思考上；如果要“JEV 主导 + DS 偶尔当军师”，
  下一步应是：DS 用 low effort 写短攻略（或只在卡住时给建议），JEV 用 choice 在候选动作里选、noul 判进展。


## P20：JEV-first 按需 low-effort sheet 实验（对比 G）

- 新增 `on_demand_sheet=True`：默认不建 sheet；只有当出现卡住信号（no-change / 重复动作 / effect_p 低于阈值）时，
  才用 DeepSeek low 调 `plan_sheet(..., done_context)` 生成一次任务单（`sheet_attempted` 防重复）。
- 实测（row I，同任务/新 profile/经 VLESS，plan_batch=3，effort=low）：
  **done 19 步 / 104.8s / DS 17 / JEV 20**，`SHEET: []` —— 全程没有卡住信号，sheet 从未创建。
- 对比 G（JEV 并行判定需要 sheet + high-effort 建 4 个 checkpoint）：G 27 步 / 77.5s / DS 12 / JEV 48。
  G 的好处：checkpoint 让 DS 规划次数更少（12 vs 17）、步数少、每个 checkpoint 被 JEV 确认（0.86/0.95/0.97）。
  但两者都只有单次样本，网络/网站负载也会影响总耗时。
- 说明：JEV 本身只会回答 typed questions（choice/noul/box），不能自由生成动作；所谓 “JEV 主力” 实际是
  JEV 做状态/定位/效果验证，动作文本仍由 DeepSeek 或 controller 提供。on-demand 触发条件太窄（I 中一次没触发），
  下一步可改成按步数/时间/低置信度等更宽的条件。


## P21：G + JEV 自主执行原型（可组合，但首次实测失败）

- **G 层**（已有）：JEV 并行 monitor 判断是否要 sheet；DeepSeek(high) 写 checkpoint sheet。
- **自主层**（新增 `src/sky/candidates.py` + `src/sky/autonomous.py`）：控制器从 OCR 生成候选动作
  （可见文字点击、引号内容输入、滚动/回车/done）→ JEV Choice 选下一步 → JEV state/Noul 验证 → XTEST 执行；
  DeepSeek 只在 JEV 选不出（置信度 <0.45）时用 low effort 写一次 sheet。
- 实测 J（SauceDemo 登录）：**fail** 4 步 blocked / 38s / JEV 12 / DS 0。JEV 连续 4 次选择 “type standard_user”
  （置信度 0.83–0.9）而没先点 Username 输入框 → changed=false 累计 3 次 blocked。
- 结论：架构可组合（G 当策略层，JEV 当执行层），但 **JEV Choice 在当前候选设计下不可靠**：
  它无法区分“先点框再输入”与“直接输入”。需要给候选加状态前提（焦点判断 / 只在点击文本框后提供 type），
  这也说明 “JEV 自己玩” 目前还做不到开箱即用。


## P22：I 为底 + G 的困难情景 high 攻略（组合实验 K）与 G 复跑

- 组合配置：`use_sheet=False, auto_sheet=False, monitor_sheet=True, on_demand_sheet=True, plan_batch=3, effort=low`
  （平时 I；JEV monitor 判断困难时用 high-effort `plan_sheet`）。
- K 实测：**done 32 步 / 178.0s / DS 26 / JEV 39**，4 个 checkpoint 全过（0.89/0.91/0.96/0.67），done 0.89。
- G 复跑（仅 monitor + high sheet）：**done 20 步 / 89.1s / DS 14 / JEV 27**（5 个 checkpoint，最后一个 0.17 被拒，done 0.95）。
- 对比：I 19 步 / 104.8s / DS 17 / JEV 20。**组合 K 没有更好**；I 的 JEV 调用最低（性价比），G2 墙钟最快（89s）。
  单次样本、网络/网站负载波动大，这些差异不能当定论；需要多次重复（≥3 次/配置）才能比较。

## P23：完整复盘与后续计划

见 [docs/REVIEW.md](docs/REVIEW.md)：代码模块盘点、A–K/G2 全部实验（含失败与 caveats）、行业最佳实践对照（Anthropic Building Effective Agents、GUI agent 可靠性综述、评估纪律）、以及 P0–P3 后续计划与实验模板。

## P24：按 REVIEW 的 P0/P1 优化 + I vs G 交替基准（n=3）

- P1 两处：checkpoint 被拒阈值 0.5→**0.25**（只有 JEV 强反对才拒绝）；同一动作重复无进展时 **清空 pending 强制换策略**。
- P0：新增 `scripts/bench_long.py`（固定任务、每次新 profile、输出 JSONL）；本轮 `--runs 3 --configs I,G` 交替跑，
  结果写入 `docs/bench-results.jsonl`。
- 结果：I 成功 2/3（中位 279.8s / 41 步 / DS30 / JEV52）；G 成功 2/3（中位 **115.5s / 28 步 / DS20** / JEV58）。
  **G 本轮中位指标更好**；两配置都创建了任务单。n=3 且网站负载不可控，仅作倾向性证据。

## P25：G 方案机制优化（monitor 退避 / 去 wait / merged 自动推进 checkpoint）

- monitor 退避：JEV 说 no_sheet 或置信度 <0.6 后，下次检查间隔 `monitor_interval*2`（减少无谓 JEV 调用）
- 动作集合去掉 `wait`（SYSTEM prompt 写明 disabled；需要延时用 run_code 的 desk.wait）
- `_merged_answers` 顺带一个 checkpoint Noul 问题（当前 checkpoint 是否完成）；≥0.85 时自动 `sheet_advance` 并写库
- 实测（`docs/bench-results.jsonl` 第 10–12 行，n=3）：**3/3 done**，22/31/23 步，133.0/153.2/132.8s，DS 17/22/16，JEV 42/54/47
  - 对比 G 基线（2/3，中位 28 步 / 115.5s / DS20 / JEV58）：成功率↑、步数与调用数↓，墙钟略高（在波动范围）
  - 中间一轮只改了 state 重确认+重复 effect 时是 1/3（45 步/284s）→ 波动很大，n=3 不足以定论

## P26：G++ 稳定性验证（再跑 6 次）

- 验证1（0.85 阈值）：3/3，22/31/23 步，133.0/153.2/132.8s，DS 17/22/16，JEV 42/54/47
- 验证2（0.85 阈值）：2/3，24/31 步 done、一次 max_steps 45 步 366.5s（模型在 Products 页滚动循环，checkpoint 自动验证 0.61–0.78 低于 0.85 未推进）
- 验证3（把 `checkpoint_conf` 降到 0.7）：3/3，23/31/45 步，80.0/136.6/342.2s，DS 15/20/36，JEV 47/59/53
- **G++ 合计 8/9 成功**；中位 31 步 / 136.6s / DS 20 / JEV 49（G 基线 n=3：2/3，中位 28 步 / 115.5s / DS 20 / JEV 58）
- 结论：G++ 成功率更高，JEV 调用略低；步数与耗时没有全面优势（还有一次 45 步循环）。下一步应针对循环本身（重复动作/滚动循环检测）而不是继续调阈值。

## P27：接入 DeepSeek 官方能力（Tool Calls / OCR / Files API / 多帧 / Search-Fetch）

- **Tool Calls（默认开，SKY_USE_TOOLS=0 可关）**：planner 新增 `_tool_schema()`（工具 `computer_actions`，
  `steps:[action...]`，覆盖 click/type/press/scroll/run_code/checkpoint/search/fetch/reset/done）与 `_chat_tool()`；
  `plan()` / `plan_batch()` 优先走官方 Anthropic 格式 tool calling，失败回退旧的 JSON 文本解析。
- **图像多帧（multi_frame 默认 2）**：`pixels.montage_jpeg()` 把最近帧按时间顺序拼一张 2×1 网格（0.5 缩放，最后一格=当前画面），
  planner 收到“历史帧+当前帧”而不是单张；SYSTEM 说明“最后一张是当前屏幕”。
- **官方 OCR（默认开，SKY_DS_OCR=0 可关）**：`candidates.ocr_lines_deepseek()` 调 `POST /v1/tools/ocr`
  （purpose=text_recognition）。OCR 只给文字无坐标 → 自主模式候选点击改用 JEV Box 定位；失败回退本地 tesseract（带坐标）。
- **Files API（SKY_USE_FILES_API=1 开）**：planner 上传图片一次（sha1 缓存 64 条）→ 请求用
  `{"type":"image","source":{"type":"file","file_id":...}}` + `anthropic-beta: files-api-2025-04-14`；
  手动验证：上传 200、文件引用 200、planner.plan 成功。
- **Search / Fetch**：`src/sky/websearch.py`（POST /v1/tools/search、/v1/tools/fetch）；新动作
  `{"type":"search","query":...}`、`{"type":"fetch","url":...}`，结果（标题/链接/摘要 或 Markdown 正文前 1500 字）
  写入 history 供 planner 参考；SYSTEM 已列出。
- 回归：eval 3/3（form 10.9s/4 步；nav 23.7s/3 步，一次 fallback——多帧拼图下 locator 置信度偏低；
  login_wall 7.2s blocked）；Tool calls / Files API / OCR / Search 均单独 smoke 通过。

## P28：官方能力（Tool Calls / 多帧）对比基准 + 默认值回退

`scripts/bench_long.py --runs 3 --configs GJ,GT,GM`（同一长任务，新 profile，经 VLESS，effort=low，
G++ 机制 monitor+high sheet 不变），结果在 `docs/bench-results.jsonl` 第 19–27 行：

| 配置 | 成功 | 各次（状态/步/秒/DS/JEV） | 中位步 | 中位秒 | 中位 DS | 中位 JEV |
|---|---|---|---|---|---|---|
| **GJ** JSON 文本 + 单帧（旧路径） | **3/3** | done 16/123.7/13/30；done 18/106.5/11/33；done 26/141.4/18/50 | **18** | 123.7 | 13 | **33** |
| GT 官方 Tool Calls + 单帧 | 1/3 | max_steps 45/343.9/46/55；done 22/65.0/14/40；blocked 4/32.2/5/8 | 22 | 65.0 | 14 | 40 |
| GM Tool Calls + 双帧拼图 | 2/3 | done 22/88.5/16/43；done 25/105.2/16/46；blocked 16/91.3/10/33 | 22 | 91.3 | 16 | 43 |

- 这一轮 **旧路径 GJ 反而 3/3 且中位步数/JEV 最少**；官方 Tool Calls + 多帧没有显示出准确率优势（n=3，噪声大，不能当定论）。
- 结论：**默认回退**为 `use_tools=False`（SKY_USE_TOOLS=1 可开）、`multi_frame=1`（参数可设 2）；官方能力保持可选。
- 注：官方 OCR/Files API/Search-Fetch 的单独 smoke 都通过，但它们不参与这条 G++ 基准路径（OCR 只用于自主模式候选）。
