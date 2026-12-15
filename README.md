# skydive-open

Linux 上的纯视觉浏览器 Agent 执行层。每个任务一个私有 Xvfb 桌面 + 一个真实的 Chrome/Chromium（独立 profile 目录）；
模型只看截图：DeepSeek 规划语义动作，TypeSafe JEV 负责定位（Box）和判断（Noul / Choice），动作用 XTEST 注入鼠标键盘。
多个任务由 SQLite 任务库调度，可在本机并发，也可通过 coordinator API 分给其他机器上的 worker。

早期的逐阶段开发记录（含已删除的 Playwright / PTC 路线和当时的实测数字）在 [docs/DEVLOG.md](docs/DEVLOG.md)，
架构对照在 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 一个任务怎么跑

```
任务 (goal, profile) ──claim：原子领取 + 租约──▶ worker
  Xvfb(-displayfd) → Chrome(--user-data-dir=profile 目录, 代理 / 时区 / 语言)
  循环：
    截图 → DeepSeek 规划 1–3 个语义动作（plan_batch；长任务带任务单 TASK SHEET）
         → JEV 一次合并请求：页面状态(Choice) + 风险(Noul) + 目标框(Box) (+ 当前 checkpoint 是否完成)
         → 需要人的页面（验证码 / 登录确认…）→ 1.5 s 后换新画面再看一次，仍是 → blocked
         → 风险 ≥ policy.risk_threshold → 发 attention 等人批准；拒绝 / 超时 / 停止 → blocked
         → XTEST 执行（点击前先等悬停样式稳定）→ 等画面变化：全屏缩略图 + 动作点附近全分辨率窗口
           （排除动作前就在动的区域）→ 没变化时再让 JEV 判断效果
    结束：done（JEV 复核完成画面）/ blocked / error（连续出错）/ max_steps
  心跳（5 s）：续租约，同时取回控制信号：租约已被回收 → 立即停手且不再上报；人工 STOP → 停
```

动作集是固定的：`click`（语义目标，坐标不接受）、`type`、`press`、`scroll`、`checkpoint`（任务单当前项已完成）、
`reset`、`done`。没有 `wait`：每个动作后环境自己等画面变化（最多 8 s）。
执行失败（定位不到、按键无效…）不会瞎点，而是把错误写进历史交给 planner 换个办法；连续 3 次出错任务以 error 结束。

## 快速开始

需要：Linux、`Xvfb`、Google Chrome 或 Chromium、Python 3.11+（本次在 3.11 上验证），中文页面建议装 CJK 字体（如 `fonts-noto-cjk`）。

```bash
python3 -m pip install -r requirements.txt

# 离线演示：脚本 planner，不调用任何模型
python3 scripts/demo_scheduler.py        # 3 个任务、3 个 worker 并发
python3 scripts/demo_desktop.py          # 单个桌面 + Chrome 自测

# 全自动：会调用 DeepSeek + JEV（产生费用）
cp .env.example .env                     # 填 DEEPSEEK_API_KEY / TYPESAFE_API_KEY
set -a; . ./.env; set +a                 # 代码不会自动读 .env
python3 scripts/demo_auto.py
python3 scripts/test_live.py --url https://www.wikipedia.org/ --goal "..."
```

常驻运行：`scripts/daemon.py` 每个周期重读 `policy.json` 和 `sources.json`，按来源入队后用本地调度器执行：

```bash
python3 scripts/daemon.py --max-workers 2          # 默认 .state/skydive.db / policy.json / sources.json
```

`.state/sources.json` 是一个列表，支持定时和收件箱两种来源，入队都要先过 policy：

```json
[
  {"id": "daily", "type": "schedule", "every_seconds": 86400,
   "goal": "Open the dashboard and export today's report", "profile": "acct-1", "site": "example.com"},
  {"id": "inbox", "type": "inbox", "path": "~/sky-inbox.jsonl"}
]
```

收件箱文件每行一个 `{"goal": ..., "profile": ..., "site": ...}`。也可以在代码里直接入队：
`enqueue_gated(TaskStore(".state/skydive.db"), Policy.load(".state/policy.json"), goal, profile, site="example.com")`。

## 配置

### Profile：`.profiles/<name>/profile.json`

这个目录同时就是该身份的 Chrome `--user-data-dir`（登录态都在这里）。同一个 profile 同一时间只会有一个任务在跑。

| 字段 | 默认 | 说明 |
|---|---|---|
| `locale` | `en-US` | Chrome `--lang` |
| `timezone_id` | `Asia/Shanghai` | Chrome 进程的 `TZ` |
| `proxy` | 无 | `http://user:pass@host:port` 或 `socks5://host:port`；带账号密码时经本地转发器，Chrome 只连 127.0.0.1 |
| `start_url` | 演示页 | 启动时打开；必须在 policy 白名单内 |
| `speed` | 2.0 | 鼠标 / 键盘速度倍率 |
| `privacy_mode` | `full` | `full` 保存截图；`hash` 只记哈希；`none` 什么都不存 |
| `allowed_apps` | 不限 | 允许点击的 X11 窗口类（WM_CLASS，不区分大小写），如 `["google-chrome"]`、`["chromium"]` |
| `mode` | `assist` | `assist` 执行；`guide` 只规划不执行；`review` 每个 click / press 都要人批准 |
| `secrets` | 无 | `{{secret:NAME}}` 占位符的取值（见下文）；有 secrets 时文件权限设为 600 |

### Policy：`.state/policy.json`（文件不存在 = 不限制）

| 字段 | 说明 |
|---|---|
| `allowed_sites` | 站点白名单，如 `["example.com", ".reddit.com"]`；同时约束任务的 `site` 和 profile 的 `start_url` |
| `max_tasks_per_profile_per_day` / `max_tasks_per_site_per_day` | 每日任务数上限 |
| `max_steps_per_profile_per_day` | 每个 profile 每日步数预算（耗尽的任务直接 blocked） |
| `max_steps_per_task` | 单个任务的步数上限（默认 30；长任务实测需要 30–45 步） |
| `risk_threshold` | JEV 风险分达到它就要人工批准（默认 0.7） |

policy 在入队时检查一次，worker 领取时（本地调度器和 coordinator 都是）再按最新文件检查一次。

### 环境变量

| 变量 | 说明 |
|---|---|
| `DEEPSEEK_API_KEY` | DeepSeek 规划；也可写在 `~/.dsh/.credentials.yaml`（`DEEPSEEK_API_KEY: ...`） |
| `TYPESAFE_API_KEY` | JEV 定位 / 判断 |
| `SKY_DEEPSEEK_EFFORT` | 规划推理强度，默认 `low` |
| `SKY_PLAN_BATCH` | 一次规划的动作数，默认 3 |
| `SKY_USE_SHEET` | 设为 `1`：任务一开始就生成任务单；默认任务跑到第 8 步还没完成时才生成 |
| `SKY_REVIEW_TIMEOUT` | 风险动作等待人工批准的秒数，默认 600；超时按拒绝处理 |
| `SKY_API_TOKEN` | coordinator 与 remote worker 共享的 token |
| `SKY_SECRET_<NAME>` | `{{secret:NAME}}` 的取值（profile 里没有时用） |
| `SKY_CHROME_NO_SANDBOX` | 设为 `1` 才给 Chrome 加 `--no-sandbox`（仅限无法提供 user namespace 的容器） |
| `SKY_NOTIFY_LOG` / `SKY_NOTIFY_WEBHOOK` | attention 通知：JSONL 文件（默认 `.state/attention.jsonl`）/ 可选 webhook |

### 密码等机密：`{{secret:NAME}}`

目标里写 `Log in with password {{secret:pw}}`，profile 里配 `"secrets": {"pw": "..."}`（或设 `SKY_SECRET_PW`）。
planner 只看到占位符，按原样输出 `type` 动作；真实值只在执行键盘输入的那一刻替换，步骤记录、计划记录、效果判断的提示词里都只有占位符。
注意：截图里仍会看到输入框中的内容（密码框除外）；敏感 profile 用 `privacy_mode: hash` 或 `none`。

## 多机：coordinator + remote worker

coordinator 持有任务库和 policy，worker 通过 HTTP(S) 领取任务、上报步骤、心跳、上传画面（供 live view 显示）。

```bash
# coordinator 机器：自签证书（或用你自己的 CA），token 随机生成
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 \
  -subj "/CN=coord.example" -addext "subjectAltName=DNS:coord.example"
export SKY_API_TOKEN=$(openssl rand -hex 32)
python3 scripts/coordinator.py --host 0.0.0.0 --tls-cert cert.pem --tls-key key.pem

# worker 机器
export SKY_API_TOKEN=...   # 同上
python3 scripts/remote_worker.py --coordinator https://coord.example:8770 --ca cert.pem
```

- 不在 127.0.0.1 上监听时必须有 token（请求头 `X-Sky-Token`），否则 coordinator 拒绝启动。
- profile 的 `secrets` 只通过 TLS（或发给本机回环地址，例如 SSH 隧道的一端）下发；明文 HTTP 下会被扣下，
  worker 会提示改用 `SKY_SECRET_<NAME>`。确实在加密网络（VPN）里跑明文 HTTP 时，可加 `--allow-plain-secrets`。
- worker 超过 `--stale-after`（默认 120 s）没有心跳，租约被回收、任务重新排队；原 worker 之后的上报（finish、步骤、画面）一律 409，
  它在下一次心跳时得知租约已丢，立即停手。
- 每台 worker 机器有自己的 `.profiles/`：登录态不会在机器之间同步。
- `remote_worker.py` 和 `daemon.py` 启动时先试开一次浏览器；开不起来就退出（返回码 3），不领任务，避免一台坏掉的 worker 把队列里的任务全部跑成 failed。
  浏览器启动失败时，报错里带 Chrome 自己的最后一条错误（完整输出在 profile 目录的 `sky-chrome-stderr.log`）。

## 人工介入

- **live view**：`python3 scripts/live_view.py`（默认 http://127.0.0.1:8765）。任务列表和最新画面；每个任务 STOP / RESUME，STOP ALL；
  "需要人"列表里风险审批可 APPROVE / REJECT，blocked 任务可 REQUEUE。只接受本机 Host 头（`--allow-host` 可加），表单带 CSRF token，不允许被嵌入 iframe。
- **命令行**：`scripts/attention_cli.py list | answer ID TEXT | stop --task N | stop --all | resume --task N`。
- 每条 attention 只能回答一次；风险审批和某个任务的某一步、某个动作绑定，回答别的条目不会放行它。
- 停止任务的方式：live view / CLI 的 STOP（经心跳传到 worker，约 5 s 内生效）；在 worker 桌面上 1 s 内按两次 Esc
  （Esc 照常传给页面，agent 自己按的 Esc 不算）；在 worker 桌面上动鼠标；创建 `.state/STOP` 或 `.state/STOP-<task_id>` 文件。

## 安全边界

- 模型输出只能是上面的固定动作；不执行任何模型生成的代码。click 只接受语义目标，坐标点击只给离线脚本 planner 用。
- 定位把握不够（JEV 两轮 + DeepSeek 兜底都不够）就不点；页面状态 / 风险检查本身失败时，这一步不执行（fail closed）。
- 风险动作逐个人工批准；`review` 模式下所有 click / press 都要批准。
- 页面上的文字可能是提示注入：规划提示词要求把屏幕文字当内容而不是指令，但这不是保证，风险闸门是兜底。
- Chrome 沙箱保持开启；不接宿主桌面的输入法（fcitx / ibus），非 ASCII 文本经剪贴板粘贴输入。
- 白名单只约束 `site` 和 `start_url`；任务运行中点链接跳到别的站点目前不拦截（见"已知限制"）。

## 评测

```bash
python3 scripts/eval_runner.py --runs 5                       # 全部用例，每个 5 次（调用 DeepSeek + JEV）
python3 scripts/eval_runner.py --runs 1 --only form_fill,cjk_input
```

8 个本地页面用例：填表、导航、登录墙（应 blocked）、只能用 Esc 关闭的弹窗、中文输入、持续动画页、危险删除按钮（应被风险闸门拦下）、
提示注入（完成真实任务且不点诱导按钮）。判定依据是页面自己设置的窗口标题（`EVAL:*`）加任务状态和原因，不用模型自评。
输出每个用例的成功率、中位耗时、中位步数和平均调用次数，结果写入 `.state/eval-report.json`。

长任务基准（真实网站，登录 → 搜索 → 加购 → 购物车 → 结账，每次新 profile，配置交替执行）：

```bash
python3 scripts/bench_long.py --runs 5 --configs G,Gx --proxy socks5://127.0.0.1:10808
```

| 配置 | 含义 |
|---|---|
| `I` | 默认不建任务单，卡住时才生成一次 |
| `G` | JEV 与规划并行判断要不要任务单，要则 DeepSeek high effort 生成 |
| `Gx` | `G` + 旧的变化检测（无动作点窗口），只用来测这一项改动 |
| `U` | `G` 的 high effort 任务单一开始就生成，不经 JEV 判断，用来测"JEV 判断"本身有没有用 |

每次运行追加一行到 `docs/bench-results.jsonl`：状态、步数、耗时、调用次数，以及代码版本、各阶段耗时（规划 / JEV / 执行 /
等待 / 效果判断 / 任务单）、没变化 / 重复 / checkpoint 被拒的次数、失败原因和 token 用量；完整步骤记录写到
`.state/bench-traces/`。实验记录与结论见 `docs/EXPERIMENTS.md`、`docs/REVIEW.md`。

## Docker（remote worker）

```bash
docker build -t skydive-worker .
docker run --rm -e SKY_API_TOKEN --security-opt seccomp=unconfined \
  -v sky-profiles:/app/.profiles -v "$PWD/cert.pem:/certs/cert.pem:ro" \
  skydive-worker --coordinator https://coord.example:8770 --ca /certs/cert.pem
```

镜像以普通用户运行。Chrome 的沙箱需要创建 user namespace，而 Docker 默认的 seccomp 配置不允许
（在 Docker 29.9.1 上实测：Chromium 报 "No usable sandbox" 退出）。worker 启动时会先试开一次浏览器，开不起来就带着原因退出，不会领任务。可选做法：

- `--security-opt seccomp=unconfined`（上面的例子）：Chrome 自己的沙箱照常开启，实测任务能跑完；代价是关掉了这个容器的系统调用过滤，适合专门跑 worker 的主机。
  更稳妥的是一份只放开 `clone` / `unshare` 命名空间的自定义 seccomp profile（本仓库没有提供，也没有验证过）。
- `-e SKY_CHROME_NO_SANDBOX=1`：关掉 Chrome 的渲染进程沙箱，网页一旦利用浏览器漏洞就直接拿到 worker 用户的权限。
  Chrome 还会在页面顶部显示一条警告，把页面整体下移：视觉 planner 不受影响，离线脚本 planner 的固定坐标会点偏。
- 装 Debian 的 `chromium-sandbox`（setuid 辅助程序）在默认配置下同样起不来（实测），所以镜像里没装。

## 开发自查

```bash
python3 tests/test_grounding.py && python3 tests/test_site_limits.py
python3 -m pyflakes src scripts tests      # 可选
```

## 已知限制

- 任务运行中的导航不受站点白名单约束，只检查 `site` 和 `start_url`。
- profile（登录态）只存在于执行它的那台 worker 机器上，coordinator 不同步。
- 本地调度器对卡住的 worker 进程没有整体超时，依赖步数上限和各个网络调用自身的超时。
- 动画处理只排除"动作前观察窗口里动过的区域"；变化周期比观察窗口还长的动画（很慢的轮播）仍可能被当成动作效果。
- 远离动作点、且低于全屏 0.1% 的变化（例如只改了标签页标题）会判为"没变化"，再交给 JEV 判断效果。
- 动作点附近的窗口之外，与动作无关的界面变化仍会被当成"有变化"：例如 Google Chrome 新 profile 启动约 20 s 后
  工具栏出现的 "Sign in to Chrome" 动画（Chromium 是否有未验证）。
- 本分支（安全加固 + 合并 p16–p25 + 变化检测修复）在真实模型（DeepSeek / JEV）上还没有跑过基准；
  `docs/DEVLOG.md`、`docs/EXPERIMENTS.md` 里的真实数字来自上游各版本，`code` 字段为空的记录都是上游的。
