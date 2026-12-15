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
