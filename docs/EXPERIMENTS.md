# 长任务实验记录（如实，含失败）

任务（同一套）：automationexercise.com 登录 → Products 搜索 "Blue Top" → 加购 → Cart → Checkout；
经本地 VLESS socks5（`23.236.77.236`，数据中心 IP，非住宅）；账号 `skydive.tester.978450@mailinator.com`。
每行都是**单次**运行，不构成统计显著对比；profile 是否带登录态、网站弹窗/加载快慢都会影响结果。

| # | 配置 | 结果 | 说明 |
|---|---|---|---|
| A | 无任务单，profile live-autoex | **done** 43 步 / 414.5s / DS 29 / JEV 63 | P16 之前的长任务基线；中途登录（未登录） |
| B | auto sheet（第 8 步触发），profile 已保存登录态 | **done** 28 步 / 107.9s / DS 17 / JEV 50 | 5 个 checkpoint 全过；与 A 非同一登录条件 |
| C | auto sheet，新 profile（需登录） | **fail** 45 步 max_steps / 257.2s | sheet 里出现“Close overlay and log in”这类已完成项；被拒 8 次后模型 logout/login 死循环 |
| D | C + done_context + 不 logout 规则 + 拒绝提示 | **fail** 第 9 步 blocked / 44.5s | 状态闸门把画面判成 captcha_or_login 0.84（误判）；`blocked_confidence` 0.7→0.9 |
| E | D + blocked_confidence 0.9 | **done** 37 步 / 233.8s / DS 28 / JEV 48 | 5 个 checkpoint：0.93/0.93/0.81/0.99 过，第 5 个 0.2 拒绝，最后 done Noul 0.95 通过 |
| F | 新：JEV 并行判定“是否需要 checkpoint 单” + DeepSeek **effort=high** 设计 sheet；effect_p 仍参与 blocked | **fail** 第 4 步 blocked / 52.1s | effect_p 连续 3 次低（0.03/0.06/0.03）触发 verify_fail_streak；实际动作成功 → 改为 effect_p 仅作信息、不再 blocked |
| G | F + effect_p 不再 blocked，其余同 F | **done** 27 步 / 77.5s / DS 12 / JEV 48 | JEV 判定需要 sheet，high-effort 生成 4 个 checkpoint；0.86/0.95/0.97 过，第 4 个 0.22 拒绝，done Noul 0.96 |
| H | “攻略模式”：DeepSeek **effort=high** 一次出大 guide（plan_batch=8），JEV 只看/做/验证，不建任务单 | **done** 11 步 / 187.4s / DS 7 / JEV 21 | 步数明显最少；但 high effort 单次更慢，总时长反而比 G 长 |
| I | JEV-first：默认无 sheet，只有卡住（no-change/重复动作/effect 低）才向 DeepSeek(low) 要一次 sheet（on_demand_sheet） | **done** 19 步 / 104.8s / DS 17 / JEV 20 | 全程没卡住 → sheet 从未创建；DS 仍按 batch 规划 17 次；JEV 调用最少 |
| J | JEV 自主原型：OCR 生成候选 → JEV Choice 选下一步 → JEV Box/Noul 验证（SauceDemo 登录，max_steps=15） | **fail** 第 4 步 blocked / 38s / JEV 12 / DS 0 | JEV 连续 4 次选 “type standard_user” 而没先点 Username 框（choice 置信度 0.83–0.9）；no-change 3 次后 blocked |
| K | I 为底 + G 的“困难情景 high 攻略”：`monitor_sheet=True, on_demand_sheet=True`（I 主，G 兜底） | **done** 32 步 / 178.0s / DS 26 / JEV 39 | 4 个 checkpoint（0.89/0.91/0.96/0.67 全通过），done 0.89；比 I 和 G 单跑都慢 |
| G2 | G 配置复跑（仅 monitor + high sheet，新 profile） | **done** 20 步 / 89.1s / DS 14 / JEV 27 | 5 个 checkpoint；与 G 的 27 步/77.5s 有差异 → 噪声大 |

## 结论与 caveats

- 最好一次是 G（27 步 / 77.5s），但每轮只有一个样本，且 B 用已登录 profile、A 中途才登录，**不能把差异全归因于机制**。
- 已确认的健壮性修复（这些有直接证据）：
  - 状态闸门普通登录页误判 → `login_form` 类别 + `blocked_confidence=0.9`
  - checkpoint 清单里的已完成项 → `done_context`（最近动作历史传给 `plan_sheet`）
  - checkpoint 被拒后模型 logout 循环 → 不 logout 规则 + 拒绝提示
  - JEV effect Noul 对成功动作也给 0.02–0.1 → 不再用它触发 blocked（仅作信息 + 小幅 UI 变化覆盖）
  - wait 动作画面不变 → 不再清空 pending、不调 JEV
- 仍未根治：模型绕路/重复点击、checkpoint 判分噪声（0.22–0.5 区间）、网站慢加载导致 wait_for_change 等到 8s。
- J（JEV 自主原型）：`src/sky/candidates.py`（OCR 文字块 + `type '<引号内容>'` + scroll/press/done 候选）+ `autonomous.py`（JEV choice → box 坐标 → XTEST → Noul，DeepSeek 只在选不出时写 sheet）。
  首次实测失败原因：JEV Choice 不能可靠区分“先点输入框”还是“直接输入”（它选了 type 4 次，且置信度很高）。要修：候选加前置条件/状态（当前是否有输入框聚焦）、让 JEV 先判断“焦点在哪”，或者只在刚点击文本框后提供 type 候选。
- 后续对照（均为单次）：I 19 步/104.8s/DS17/JEV20；G2 20 步/89.1s/DS14/JEV27；K（I+G 组合）32 步/178s/DS26/JEV39。
  **K 没有比 I 或 G2 更好**；I 的性价比（JEV 调用最少）仍是最优，G2 墙钟最快。差异可能来自单次样本与网络/网站负载，需多次重复才能下结论。
- G vs I（单次）：G 的 sheet 让 DS 调用从 17→12、步数 19→27 但总耗时 77.5s 少于 104.8s；差异里混有网络/网站负载因素，
  不能下强结论。但“JEV 主力、卡住才问 DS 一次 low effort 攻略”在 I 中根本没触发（因为没卡住）——说明这个触发条件本身太窄。

## 重复基准（n=3/配置，交替执行；同任务，新 profile，经 VLESS，effort=low，max_steps=45）

脚本 `scripts/bench_long.py --runs 3 --configs I,G`；原始记录 `docs/bench-results.jsonl`。
本轮前还改了两处（两配置都生效）：checkpoint 被拒阈值 0.5→0.25（只在强反对时拒绝），重复无进展动作 → 清空 pending 强制换策略。

| 配置 | 成功 | 各次结果（status / 步 / 秒 / DS / JEV） | 中位秒 | 中位步 | 中位 DS | 中位 JEV |
|---|---|---|---|---|---|---|
| I（on_demand low sheet） | 2/3 | done 32/134.7/22/62；max_steps 45/357.9/34/52；done 41/279.8/30/41 | 279.8 | 41 | 30 | 52 |
| G（JEV monitor + high sheet） | 2/3 | done 28/158.6/21/58；blocked 16/44.9/8/29；done 33/115.5/20/66 | **115.5** | **28** | **20** | 58 |

- 两者成功率相同（2/3）；**G 在中位耗时、步数、DS 调用上都更好**；JEV 调用两者接近（G 略高）。
- 两配置本轮**都创建了任务单**（I 的 on-demand 在本轮触发了，之前单次实验 I 没触发过）。
- G 的失败是 blocked（16 步），I 的失败是 max_steps（45 步）；失败原因未逐条归因。
- n=3、同机交替、网站负载不可控：这只是“倾向性”证据，不是定论；之前 I 单次 19 步/104.8s 的成绩没有复现（本轮 I 三轮都更慢）。

## G 方案迭代（每轮 n=3，全部交替同任务/新 profile/经 VLESS/effort=low）

原始记录 `docs/bench-results.jsonl` 第 2、4、6 行 = G 基线；第 7–9 行 = 中间改动；第 10–12 行 = 本轮优化后。

| 轮次 | 改动 | 成功 | 各次（状态/步/秒/DS/JEV） | 中位步 | 中位秒 | 中位 DS | 中位 JEV |
|---|---|---|---|---|---|---|---|
| G 基线 | monitor + high sheet（P24 前） | 2/3 | done 28/158.6/21/58；blocked 16/44.9/8/29；done 33/115.5/20/66 | 28 | 115.5 | 20 | 58 |
| G+ 中间 | state 重确认 + 重复需 effect | **1/3** | done 45/284.4/32/69；max_steps 45/336.3/31/71；blocked 27/127.2/17/49 | 45 | 284.4 | 31 | 69 |
| G++ 本轮 | + monitor 退避（no_sheet 后间隔×2）、移除 wait 动作、merged JEV 顺带 checkpoint Noul 自动推进 | **3/3** | done 22/133.0/17/42；done 31/153.2/22/54；done 23/132.8/16/47 | **23** | 133.0 | **17** | **47** |

- G++ 3/3 全成功；中位步数 23（比基线 28 少）、DS 17（比 20 少）、JEV 47（比 58 少）；中位墙钟 133s 比基线 115.5s 略高，在单次波动范围。
- auto-advance 只在第 11 行那轮触发 1 次（阈值 0.85 偏严），大多数 checkpoint 仍由模型显式 checkpoint 动作推进。
- 中间轮 1/3 说明这些改动叠加的顺序/波动影响不小，n=3 仍不足以定论；G++ 的改善需要再重复验证。

## G++ 稳定性验证（2026-12，n=3/批，同任务/新 profile/经 VLESS/effort=low）

`docs/bench-results.jsonl` 第 13–18 行：

| 批次 | 阈值 | 结果 | 各次（状态/步/秒/DS/JEV） | 中位步 | 中位秒 | 中位 DS | 中位 JEV |
|---|---|---|---|---|---|---|---|
| G++ 验证1（0.85） | 0.85 | 3/3 | done 22/133.0/17/42；done 31/153.2/22/54；done 23/132.8/16/47 | 23 | 133.0 | 17 | 47 |
| G++ 验证2（0.85） | 0.85 | 2/3 | done 24/155.0/19/43；done 31/129.8/21/49；max_steps 45/366.5/38/52 | 31 | 155.0 | 21 | 49 |
| G++ 验证3（0.70） | 0.70 | 3/3 | done 23/80.0/15/47；done 31/136.6/20/59；done 45/342.2/36/53 | 31 | 136.6 | 20 | 53 |
| **G++ 合计** | — | **8/9** | — | 31 | 136.6 | 20 | 49 |

- 验证2 的失败（第 15 行）是 max_steps 45：模型在 Products 页反复滚动找 Blue Top，checkpoint 2 的自动验证分 0.61–0.78 一直低于 0.85 没推进，形成循环。
- 于是验证3 把 `checkpoint_conf` 降到 **0.7**：3/3 成功（其中一次 45 步 342s，仍慢），说明阈值降低有帮助但不能消除循环。
- 对比 G 基线（n=3，2/3，中位 115.5s/28 步/DS20/JEV58）：G++ 9 轮成功率 8/9，JEV 中位 49 略低、DS 20 持平、中位步数 31 与耗时 136.6s 略高。**结论：G++ 可靠性提升明显，但耗时/步数没有全面优势；样本仍小。**
