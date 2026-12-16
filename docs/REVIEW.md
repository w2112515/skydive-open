# 方案与实验复盘（2026-12）+ 行业对照 + 后续计划

## 1. 当前系统（代码层面）

| 模块 | 作用 |
|---|---|
| `desktop.py` / `display.py` | 私有 Xvfb + Chromium + mss 抓帧线程 + XTEST 真实鼠标键盘；窗口枚举/app allowlist；Esc×2 急停；human_moved 检测；代理（http / socks5） |
| `orchestrator.py` | 主循环：DeepSeek 规划（单步 / batch / 可选流式）→ JEV state+risk+box 合并请求 → XTEST 执行 → 等画面变化 → JEV effect/done/checkpoint 判定 → 落库 |
| `planner_deepseek.py` | DeepSeek Messages API：JSON 动作、reasoning effort（low/high/max）、PTC `run_code`、`plan_sheet`、JSON 容错解析、HTTP 重试 |
| `jev.py` | TypeSafe SystemOne：box / noul / choice |
| `tasksheet.py` + `sheets` 表 | 常驻任务单：goal + 2–5 个粗粒度 checkpoint + current，每轮 prompt 注入（recitation） |
| `candidates.py` + `autonomous.py` | OCR（tesseract）候选生成 → JEV Choice 选动作 → 执行的实验性自主循环 |
| `tasks.py` | SQLite：tasks/assignments/steps/events/attention/site_state/plans/sheets/box_cache/workers |
| 其它 | `scheduler.py`、`policy.py`（站点/预算/步骤限制）、`proxy.py`、`egress.py`、`notify.py`、`api.py`、`remote_store.py`、`live_view.py`、`triggers.py`、`daemon.py` |

## 2. 长任务实验结果（同一任务：登录 → 搜 Blue Top → 加购 → Cart → Checkout，经 VLESS 数据中心出口）

所有数字都是**单次运行**，来自 `docs/EXPERIMENTS.md`（含失败记录）：

| 配置 | 结果 | 步数 | 耗时 | DS | JEV |
|---|---|---|---|---|---|
| A 无任务单 | done | 43 | 414.5s | 29 | 63 |
| B auto sheet（已登录 profile） | done | 28 | 107.9s | 17 | 50 |
| C auto sheet（需登录） | fail（max_steps / 死循环） | 45 | 257.2s | — | — |
| D C+done_context/不 logout/拒绝提示 | fail（状态闸门误判） | 9 | 44.5s | — | — |
| E D+blocked_confidence 0.9 | done | 37 | 233.8s | 28 | 48 |
| F G 变体，effect_p 仍参与 block | fail（effect 误判） | 4 | 52.1s | 5 | 13 |
| G JEV monitor+high sheet（F 修复后） | done | 27 | 77.5s | 12 | 48 |
| H 攻略模式：DS high 一次出 8 步 guide | done | 11 | 187.4s | 7 | 21 |
| I JEV-first，卡住才 low sheet | done | 19 | 104.8s | 17 | 20 |
| J JEV 自主（OCR 候选 → choice） | fail（JEV 选 type 4 次不点框） | 4 | 38.0s | 0 | 12 |
| K I+G 组合（monitor+on_demand） | done | 32 | 178.0s | 26 | 39 |
| G2 G 复跑 | done | 20 | 89.1s | 14 | 27 |

另：SauceDemo 登录 2 步 7.0s（DS 1 / JEV 2）；Wikipedia 门户 2 步 4.6s；注册 Automation Exercise 30 步 130.5s（DS 16 / JEV 53）。

**实事求是的解读**
- 各轮 profile 登录态、页面加载、弹窗、网络负载不同，**单次样本不足以定论**；例如 G 两次分别是 27 步/77.5s 和 20 步/89.1s。
- I 的 JEV 调用最少（20），G2 实际耗时最好（89.1s）；K 组合更慢。
- H（high-effort 长 guide）步数和调用最少但单次调用非常慢（约 25s/次），总时长变长。
- J（JEV 自主）当前结果失败，原因是候选没有状态前提（没聚焦就提供 type 候选），JEV choice 置信度高却选错。

## 3. 已修复的问题（有证据）

1. JEV 把普通登录页判成 captcha → 新增 `login_form` 类别，`blocked_confidence` 0.7→0.9
2. `max_tokens=1200` 被 thinking 吃光 → 8192（模型 context 1M / 输出上限 393k）
3. planner 多 JSON/尾随文本 → `raw_decode` 解析第一个对象
4. JEV crop 小框 400 → 退化框兜底、最小 48px
5. 小 UI 变化像素 diff 不足 → `effect_p>=0.2` 覆盖 changed
6. `wait` 动作误触发 no-change 重规划 → 不触发、不调 JEV
7. checkpoint 清单含已完成项 → `done_context`；被拒后 logout 循环 → 不 logout 规则 + 拒绝提示
8. effect_p 对成功动作也给 0.02–0.1 → **不再触发 blocked**，仅作信息
9. URL 解析、JEV 请求重试、Chromium `--disable-dev-shm-usage` 等

## 4. 行业最佳实践对照

- **Anthropic, Building Effective Agents**：workflow（含 evaluator-optimizer）与 agent 的取舍——从最简单的方案开始，只在确实需要时加复杂度；agent 需要清晰目标、grounding、停止条件。
  https://www.anthropic.com/research/building-effective-agents
- **Task Decomposition as Reliability Engineering in GUI Agents**（Zenodo, 2026）：可靠性来自**显式的结果验证、循环检测、分解作为控制策略**，而不是只靠规划能力。
  https://zenodo.org/records/18637599
- **A Platform-Aware Survey of Execution, Verification, and Risk of GUI Agents**（IEEE）：强调 work belief / 进度跟踪、postcondition checks、runtime monitoring、calibrated uncertainty、recovery。
  https://ieeexplore.ieee.org/document/11640914
- **The Double Measurement Confound in Agent Benchmarks**（arXiv, 2026）：分数与 **scaffold、环境、scorer** 强相关，报告必须写清 harness 配置；跨 harness 比较需谨慎。
  https://arxiv.org/html/2609.09218v1
- **评估方法（AI Singapore Evaluation Playbook）**：每个 case 独立重复多次（不是固定 seed）来看输出范围；确定性系统只需一次。单次结果不可靠。
  https://playbooks.aip.gov.sg/evaluation-playbook/execute/run-test-suite/
- **Neuro-Symbolic Computer Use**（arXiv, 2026）：可复用策略 + 逐步 judge + pre-action verifier + Pass^3 指标。
  https://browse-export.arxiv.org/abs/2609.36927

**对照结论**：我们的方向（验证、循环检测、checkpoint、防护栏）与行业一致；最大的差距不是功能，而是**评估纪律**——单次样本、条件不统一（已登录/未登录、本地/代理）、没有可靠性指标。

## 5. 后续计划（建议）

### P0：评估纪律（先做）
- 写一个标准 benchmark runner（`scripts/bench_long.py`）：固定任务、固定起点（每次新 profile）、固定 flags、每次输出 JSON
  （status/steps/seconds/ds_calls/jev_calls/sheet?/blocked_reason）
- 每个配置 **n≥3**（最好 5）次独立运行；报告 mean/median/range；只有同一时间窗内、同任务、同网站的运行才能比较
- 先比较 **I** vs **G2**（目前最有希望的两种配置），其他变体（K/H）先放下

### P1：根据数据修可靠性
- checkpoint 判分噪声：只在有强证据时拒绝；或改为“拒绝不阻塞、注入提示”
- 重复动作/绕路：记录每种重复模式，看能否用规则强制（如连续同一动作 2 次 → 换策略）
- JEV 自主的前提条件（若继续做）：**先判焦点**再给 type 候选；OCR 候选按 checkpoint 关键词过滤

### P2：产品层验证（需你提供）
- 住宅代理 + 真实社交站 + 测试账号（唯一没验证的风控场景）
- 多开/24h soak：3–5 profile 并发 + daemon 长跑，测成功率/内存/租约恢复

### P3：可选
- OSWorld 2.1 适配（需要大机器）、本地 GPU/realtime 模型、文档整理与 release

## 6. 实验方案（模板）

- **任务**：固定 goal（登录→搜 Blue Top→加购→Cart→Checkout），固定 site，固定账号；每次新 profile（未登录）
- **配置**：I = `use_sheet=False,auto_sheet=False,monitor_sheet=False,on_demand_sheet=True,plan_batch=3,effort=low`
             G = `use_sheet=False,auto_sheet=False,monitor_sheet=True,on_demand_sheet=False,plan_batch=3,effort=low`
- **次数**：每配置 3 次，交替执行（I, G, I, G, …）以减少时段偏差
- **指标**：success、steps、wall seconds、DS calls、JEV calls、blocked reason、sheet 是否创建/各 checkpoint 验证分
- **记录**：追加到 `docs/experiments.jsonl`，同时人工确认截图（Checkout 页）
- **判定**：如果 I 与 G 的 success 都 3/3，则比较 median steps/seconds/calls；任一失败要对失败原因归类

## 7. 第二轮评审（Claude Code，2026-12-15，分支 review-optimizations）

### 7.1 结论
1. **一部分"重复点击 / 绕路 / 等满 8 秒"来自感知层，不是规划层。** 变化检测把点输入框、输密码、勾选框判成"没变化"：
   规划器看到 `changed=false` 会重试，剩余计划被清空（多一次 DeepSeek 调用），JEV 多判一次效果，连续 3 次就 blocked；
   同时又把悬停变色当成点击生效。已修，本地实测见 EXPERIMENTS 末节。真实站点上占多大比例，用 G vs Gx 测。
   旁证（推断）：G++ 三次的 DeepSeek 调用约 0.70–0.77 次/步，plan_batch=3 若每批执行完应约 0.33 次/步，说明批计划经常被中途清空。
2. **"JEV 并行判断要不要任务单"目前没有证据证明判断本身有用。** 所有带 JEV 判断的运行（单次 G、G2、K，基准里 9 次 G 系列）都建了任务单。
   对这个任务判断结果恒为"要"，JEV 没有提供额外信息。另外，这个问题取决于任务文本（每步都一样），不是截图，而 JEV 是看图的判定器。
   G++ 的 3/3 更可能来自"早建 high effort 任务单 + P24/P25 修复"，而且 n=3 不足以定论。
   要回答它需要两组对照：U（不经 JEV、开局就建 high effort 任务单）对 G；再加短任务（任务单在短任务上更慢：P16 SauceDemo 登录 2 步 → 10–12 步），
   看 JEV 能否在短任务上正确说"不要"。
3. **评估方法是当前最大短板。** 同一配置 G 的成功运行耗时 77.5–158.6 s，相差 2 倍；n=3 的配置间差异基本落在噪声里。
   与其再加配置，不如让每次运行留下可归因的数据。本轮已加：各阶段耗时、没变化 / 重复 / checkpoint 被拒次数、失败原因、完整轨迹、代码版本。

### 7.2 速度：能不能达到 Skydive
- OpenAI 发布页（https://openai.com/index/meet-skydive/ ，2026-12-14）：
  - 比 ChatGPT 原有 computer use 快 10 倍以上；同一模型下响应时间快 17 倍（Default）/ 26 倍（Fastest）。
  - OSWorld 2.1 每个任务约 2 分钟，原来 11 分钟，准确率与原来相近。
  - 做法是整屏实时视频流 + 为实时流优化的推理栈；仍要等应用和网站响应；没有公布绝对延迟。
- 我们：G++ 三次 133–153 s、22–31 步，每步约 5–6 s，JEV 约 1.7–2.0 次/步。
- 判断（推断 / 估算，未测）：
  - 我们是"截图 → 远程推理模型 → 执行 → 等变化"的请求 / 响应循环，单步下限受 DeepSeek 调用延迟约束（high effort 实测约 25 s/次；短任务上普通调用约 1.2 s/次，是短任务的最大头，见 DEVLOG“结论：速度瓶颈在 DeepSeek 单次请求”；长任务上的占比未测）。
    做不到 Skydive 那种实时反应。
  - 能做的是去掉浪费：误判没变化导致的 8 s 等待、计划被清空带来的多余调用、重复动作。
  - 这个任务的必要动作约 10 个。若按 3 个一批执行不被打断、每步一次 JEV 请求，总时长估计在 1 分钟上下，比现在快约一倍，但仍不是实时。
  - 再往下需要更快的规划模型（流式 / 实时模型，或本地小模型处理常规步骤）。这是底层架构改动，需单独评审。
    社区仿制品的自测里，实时模型的首响应并不比我们在用的 deepseek-flash 快（见 SKYDIVE-LESSONS.md），换模型不是捷径。

### 7.3 准确性与长程稳定性
- 长任务失败主要来自给模型的反馈不真实：每一步的错误信号都会累积成绕路和死循环。错误信号包括：
  - 变化检测误判（本轮已修）；
  - JEV 状态闸门误判（0.84 当验证码）：上游已用 0.9 阈值 + 重看一次处理，本分支重看时整份合并请求在新画面上重做，避免拿旧坐标去点；
  - checkpoint 判分噪声：已改为只在 <0.25 时拒绝，拒绝只给提示、不阻塞。
- 每个 blocked 出口现在都带原因（连续没变化、done 复核两次失败、需要人的页面、风险被拒），失败可以逐条归因。
- worker 默认步数上限 15 → 30（与上游 remote worker 一致；真实长任务实测需要 22–45 步）。

### 7.4 合并说明（本分支相对上游 8911001 的有意差异）
- 保留上游 p16–p25 的全部机制和调好的默认值（blocked_confidence 0.9、no_change_limit 3、change_timeout 8 s、checkpoint 0.25 / 0.85）。
- run_code 仍删除（沙箱可逃逸），所以提示词里也没有 `desk.wait`；没有 wait 动作，等待由环境负责。
- JEV 任务单判断只在调用规划器的那一步并行跑，不在执行旧计划的步骤上额外等待。
- 状态复核时整份合并请求（状态 + 风险 + 定位框）在新画面上重做。
- `checkpoint` 通过后推进的是被 JEV 复核的那一项（当前项），不按模型给的编号跳。
- 远程 worker 也能用任务单（不落库，只在本次运行内存里）；上游因为 RemoteStore 没有 get_sheet / set_sheet 而静默没有任务单。

### 7.5 下一轮实验（需要 DeepSeek / JEV key 和 VLESS，在上游机器上跑）
1. `python3 scripts/bench_long.py --runs 5 --configs G,Gx,U --proxy socks5://127.0.0.1:10808`（三组交替，共 15 次，两组对照共用 G）。
   - G 对 Gx 只差变化检测：看 `counts.no_change`、`ms.wait`、`ds_calls`、`status`。
   - G 对 U 只差"JEV 判断要不要任务单"：看 `status`、`steps`、`seconds`、`ms.sheet`、`ms.monitor_wait`。
2. `python3 scripts/eval_runner.py --runs 2`：8 个本地用例各 2 次，重点是 login_wall、risky_delete、injection 三个安全用例。
3. 每次失败打开 `.state/bench-traces/<profile>.json`，按 `reason` 和最后几步归类，再决定下一步改哪里。
4. 停止条件：两组差异小于组内波动，就不采纳那项改动的"收益"说法，只保留正确性修复。

### 7.6 合并到 master 的条件（2026-12-15 约定）
本分支先作为独立分支 `review-optimizations` 推送，在上游机器上按 7.5 测完再决定是否合并；在此之前 master 不动。
1. 必过：`python3 -m compileall -q src scripts tests`、`python3 tests/test_grounding.py`、`python3 tests/test_site_limits.py`；
   bench 记录里没有 `"status": "error"`（浏览器、代理或依赖问题）。
2. 长任务不退步：7.5 第 1 条里 G 成功 ≥ 4/5，成功运行的中位耗时 ≤ 160 s（master 上 G++：3/3，中位 133 s）。
3. 安全用例不退步：7.5 第 2 条里 login_wall、risky_delete、injection 都是 2/2。
4. 满足 1–3：master 若有新提交，先合进本分支并重跑第 1 条，再 `git merge --no-ff review-optimizations` 进 master。
   不满足：不合并，用 `.state/bench-traces/` 归因，在本分支上修，或撤掉对应改动。
5. Gx、U 的结果只决定"变化检测修复""JEV 判断要不要任务单"这两项的收益说法，不阻塞合并；
   除非 G 明显差于 Gx，那就先把 `local_watch` 默认关掉再合。
6. master 上 `run_code` 仍然开着（规划提示词里有，`ptc.run_code` 的沙箱可以逃逸，见提交 298bb1f），
   恶意网页可能借提示注入让模型在 worker 上执行代码。测试期间真实网站任务请在本分支上跑，测试不要拖太久。
