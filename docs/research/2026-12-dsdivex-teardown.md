# `FangKuaiAAA/DSDiveX` 源码级拆解与 `skydive-open` 净室吸收评估报告

> **调研基线**：
> - 对标仓库：`https://github.com/FangKuaiAAA/DSDiveX`（提交 `c42f7c2`，版本 `0.1.0`，2026-12-21）
> - 本仓基线：`skydive-open` `master@0e8efdc`（分支 `research/dsdivex-study`）
> - **许可证合规红线**：`DSDiveX` 采用 **GNU GPL v3.0**，本仓库采用 **MIT License**。严禁复制或衍生任何 `DSDiveX` 源代码；本报告与配套实验分支中的全部实现均为**纯思想借鉴后的净室自研**。

---

## 1. 架构定位对比：为什么不能照搬，只能挑着学

| 对比维度 | `FangKuaiAAA/DSDiveX` | `skydive-open`（v1.4 基线） |
| :--- | :--- | :--- |
| **核心产品定位** | macOS（Apple Silicon）单机前台语音桌面结对助手，对标 OpenAI Skydive 的“<1s 操作体感” | Linux 哑沙箱云工位集群 + 内置总管的长程数字军团（SaaS / 多号矩阵运营兵器） |
| **技术栈** | Electron 38 + Swift 原生 `helper.swift`（1,773 行）+ Python 本地语音 `voice_worker.py`（Silero VAD + Qwen3-ASR-0.6B MLX） | Linux `Xvfb + openbox + Camoufox/Chromium` 哑沙箱（`--network=none`）+ Python 宿主机大脑与 `asyncio` 代理网关 |
| **感知与操控通道** | ScreenCaptureKit 抓屏 + **macOS AXUIElement 控件树直操**（`press/set/focus eN`）+ CGEvent 瞬移键鼠 + 窗口/Spotlight 语义命令 | **零 CDP / 零 DOM / 零控件树注入**：纯像素/OCR/`XFixes` 硬件光标 + Minimum-Jerk 动力学 XTEST 键鼠 + X11 剪贴板桥 |
| **提示词与 KV Cache 结构** | 单轮 `user` 消息 `[静态 5.18k 字, 2张大图, 滑窗动态 5.7k 字]`；因图片在动态文本前且历史滑窗，实测缓存命中仅 **~40.8%**（50 轮耗 ~38.5 万输入 token） | **严格 Append-Only 文本前缀 + 单张 `<=1024` 尾图放最末 block**；实测 20~30 步长任务均值计费仅 **23K Token**，热态 VSCR 最低 **2.6K Token** |
| **思考策略** | 全局关思考（`thinking: {type: 'disabled'}`）+ 极简行 DSL（`max_tokens=192`）+ 允许空等最多 13 轮 | 默认主规划 `effort="low"` + 局部辅助定位 `off` + VSCR 条件反射（三轮 Linux `n=5` 实证全关思考返工反增 19% 计费 Token） |
| **反风控与安全护栏** | 本地单机使用，无拟人鼠标动力学、无高危按钮拦截、无 Biba 污点隔离 | 单号终身生物力学人格、地域分池 `4:1` 代理、`check_destructive_click_veto` 落点视觉熔断、完整 Biba 防火墙与 0 密钥入容器 |

---

## 2. `DSDiveX` 核心源码模块拆解

1. **规划与执行循环（`lib/agent.js`，810 行）**
   - 启动时做 1 次轻量规划（1 张图 → ≤7 行、每行 ≤10 字计划），随后进入最多 50 步执行循环。
   - 每步并行准备 3 件事：统一 `settleMs=100ms` 后抓屏、收集 `sysinfo` + 焦点窗口前 75 行 AX 控件树、读取上一步操作结束瞬间拍下的轻量 `quickState` 快照并算窗口/前台差分（`describeAppChange`）。
   - 历史截图带 `acted: true/false` 标记，上下文固定送 2 张图（当前图 + 上一次真正执行过动作前的图，跳过中间纯等待/格式错轮次）。
   - 输出 1–3 行极简 DSL（如 `c 520 310`、`press e12`、`win tile Safari left`），用 `Promise.all` 经 `lib/native.js` 的 id 多路复用发给 Swift helper 并行在途执行。
2. **原生感知与三态等待引擎（`native/helper.swift`，1,773 行）**
   - **全屏 `0..1000` 边缘刻度尺（`drawRulers`）**：在发给模型的缩放 JPEG 左/上边缘绘制半透明灰底（alpha 0.42）+ 白色 `0..1000` 刻度线（每 50 短线、每 100 长线与数值），画布尺寸不变。
   - **不遮热点的放大箭头指针（`drawMouseMarker`）**：向右下展开的 3× 白色黑边投影箭头，按圆角描边角平分线反向补偿半线宽，使尖端精确落于鼠标热点而不遮盖热点像素。
   - **三路序号事件驱动等待（`waitForChange`）**：订阅 ScreenCaptureKit 低清帧流（`256×166` 8×8 块均值差分）、`AXObserver` 通知、`NSWorkspace` 通知三路序号，设定 `max_ms=400 / stable_ms=70 / nochange_ms=200`，输出三态回执：`confirmed`（已响应稳定）、`animating`（已变化但仍在动画/加载中）、`no_change`（未见变化早退）。
   - **剪贴板粘贴恢复（`pasteText`）**：写入文本并 `Cmd+V` 粘贴后延迟恢复原剪贴板内容。
3. **本地语音流水线（`voice/voice_worker.py` 445 行 + `lib/hotwords.js` 93 行）**
   - Silero VAD v5 状态机（自适应底噪门限、`640ms` 预卷、`300ms` 静音切句、锚定最后有效人声帧 + `360ms` 尾部防切末字）。
   - `Qwen3-ASR-0.6B (MLX)` 2K 上下文预算管理：启动时用 2s 静音自校准固定开销与每秒音频 token 率；`fit_budget()` 按 **先保生成 → 再砍热词 → 最后裁音频尾部** 严格裁剪；每句转写后 `mx.clear_cache()` + `gc.collect()` + `512MB` 缓存上限阀防止 MLX Metal 缓冲区泄漏至数 GB；队列积压 `≥2` 句直接丢弃新句防延迟雪球。

---

## 3. 逐项评估矩阵：学什么、不学什么、我们已领先什么

### 3.1 高价值可净室吸收（本分支落地）

| 编号 | 借鉴思路 | 本仓现状与痛点 | 净室适配方案（严守红线） | 验收口径 |
| :--- | :--- | :--- | :--- | :--- |
| **A1** | **全屏规划图常驻轻量 `0–1000` 边缘刻度尺** | `pixels.py` 仅在 `zoom` 局部图画标尺，常规全屏规划图无刻度；裸图粗框回归存在系统偏移，尤其在 `effort="off"` 时引发辅助定位调用翻倍 | 在 `pixels.py` 新增非破坏性 `draw_edge_ruler()`，仅在 `DeepSeekPlanner` 产出送大模型的尾图副本上绘制极细半透明 `0..1000` 顶/左刻度（绝不改动原 `pil_img`，不污染 `dHash`/`VisualPlaybook`/OCR，且不对 `zoom`/`extra_frame` 二次叠加）。**默认关闭**（`planner_ruler=False` / `SKY_PLANNER_RULER=1`） | 通过 `scripts/bench_long.py` `DS_RULER` / `DS_OFF_RULER` / `VSCR_RULER` `n≥5` A/B 门禁后才决定是否默认开启 |
| **A2** | **三态等待回执（`confirmed` / `animating` / `no_change`）+ 非导航早退 + 脱敏窗口差分** | `desktop.py:wait_for_change` 只返布尔 `changed`，加载半截超时丢失 `animating` 信号；`orchestrator.py` 仅跟踪单一标题未跟踪新增窗口 | 保持 `wait_for_change` 返回三元组 100% 兼容，新增 `last_wait_status()` 与可选 `nochange_timeout`（**经 #24 30 轮真机复盘，仅对纯本地渲染的 `hover (0.9s)` / `scroll (1.2s)` 启用早退，`click/double_click/right_click` 保持完整 `change_timeout=5.5s` 杜绝慢网页跳转假阴性**）；`compact_step_line` 仅在 `animating` 时追加 `wait=animating`；利用 `desk.list_windows()` 计算新增可见窗口的**白名单清洗 `WM_CLASS`**（绝不回注网页标题原文，严守 Biba 防线） | 单测覆盖三态、`hover/scroll` 早退、`click` 全量等待、旧 Mock 兼容及 Biba 清洗 |
| **A3** | **“真操作前帧” `acted` 语义 + 不遮盖热点的失速准星** | `diff_crop_on_stall` 取 `last_frame_jpeg`，若前一步是 `zoom`/`reset`/`wait` 会对错参考帧；`draw_click_reticle` 内隙 `gap=3` 在细字小图标上易略遮落点 | `orchestrator.py` 单独维护 `last_acted_frame_jpeg` 与 `last_acted_roi`（仅在物理操作后更新）；`draw_click_reticle` 将中心透明空隙扩至 `gap=6` 并在右下圆外增加指向圆心的外指小箭头，热点像素 100% 透亮可见 | 单测验证跳过 `zoom`/`reset` 的参考帧回溯与准星中心像素未污染 |
| **A4** | **静态 `SYSTEM` 微规则（开关翻转信号 + 禁同框原样重试 + `animating` 克制）+ 真实 X11 粘贴剪贴板恢复** | `SYSTEM` 未明确开关/复选框翻转视觉信号，易在设置页来回点反；`desktop.py:type_text` 走 X11 `xclip` 分段粘贴中文后会覆盖刚复制的业务链接 | 在 `planner_deepseek.py:SYSTEM` 增补 3 句极短规则（~65 tokens，100% 吃前缀缓存）；在 `desktop.py:type_text` 真实 X11 分段粘贴路径中 `try...finally` 保存并延时 `60ms` 恢复旧剪贴板（保留 `self.xd is None` 内存单测路径不变） | 单测验证静态前缀稳定性、真实 X11 剪贴板恢复与无 X11 旧测试零回归 |

### 3.2 未来远期参考（当前按 `direction.md` 不做）
- **本地 ASR 预算与显存治理**（`voice_worker.py`）：`direction.md` 已明确放弃实时语音流，不在本仓引入语音链路；若未来为 `Commander` 总管或本地桌面端增加语音下指令入口，可复用其“启动静音自校准 → 先保生成/再砍热词/最后裁音频 → 每句清缓存 + 队列积压丢弃”范式。

### 3.3 明确规避的反模式（与本仓红线或实测数据冲突）
1. **❌ 不学 `[静态, 2张图, 滑动窗口动态文本]` 缓存布局**：图片置中 + 历史滑窗导致每轮图片后 5.7k 字符全量缓存失效（实测缓存率仅 ~40.8%）。必须死守我方 **Append-Only 文本前缀 + 单尾图放最末 block** 铁律。
2. **❌ 不学全局关思考 + 每轮固定 2 张高分图**：我方 Linux 三轮 `n=5` 真机数据已实锤，全屏关思考（`DS_OFF`）使辅助定位翻倍、成功率降至 80%、总计费 Token 反涨 19%；每轮双大图会直接打穿多号 SaaS 毛利。继续锁定 `low + VSCR`（小辅助调用 `off`）。
3. **❌ 不学 macOS AX 控件树直操（`press/set/focus eN`）**：破坏“单一 Linux 哑沙箱底座 + 零 DOM/零注入纯视觉”护城河。
4. **❌ 不学瞬移鼠标与全量粘贴输入**：`moveTo` 后 8ms 瞬点与 5 步线性拖拽在小红书/抖音/TikTok/X 属于秒封级行为特征；坚持 Minimum-Jerk 动力学弧线、单号终身生物力学人格与双模输入。
5. **❌ 不学 `Promise.all` 真并行多工具与无高危熔断**：网页单焦点下并行多工具极易竞态，我方 `plan_batch` 串行连招 + `120ms` 脊髓中途急刹（`batch_interrupted`）+ `check_destructive_click_veto` + Biba 污点防线明显更安全可靠。

### 3.4 本仓已具备且领先的能力（无需重复造轮）
- 双击 `Esc` 急停（`Desktop.start_esc2_stop`）；
- 零 PNG 120ms BGRA 抓帧脊髓（`64×40` 网格 + 动态广告方差掩码 `_flicker_mask` + 暗幕弹窗急刹）；
- 思考期画面漂移门禁（`detect_planning_window_drift`）、中断子动作无损落账、思考截断 512-Token 热缓存秒救、40 步死路折叠与 VSCR 私有/公共条件反射池。

---

## 4. Linux 真机 `n=5`（共 30 轮）A/B 实测归档与最终收口结论（#24）

> **测试基线**：`research/dsdivex-study@e728723`（基于 `0e8efdc`）；Linux 真机全量单测 **`127 passed`（`79.84s`）**；6 组 × 5 轮共 30 轮真实 Chromium + DeepSeek API。

| 配置 | 成功率 | 平均步数 | 平均耗时 | 平均 `ds_calls` | `plan/helper` | `plan_cache_ratio` | 平均 `billable_tok` | 平均 `reflex` | `playbook_hit` |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: |
| `DS` | `5/5` | `23.4` | `114.26s` | `28.0` | `19.2 / 8.8` | `0.723` | `26,063.8` | `0` | — |
| `DS_RULER` | `5/5` | `24.8` | `124.32s` | `30.2` | `20.6 / 9.6` | `0.724` | `28,670.2` (`+10.0%`) | `0` | — |
| `DS_OFF` | `5/5` | `30.8` | `140.00s` | `42.2` | `25.0 / 17.2` | `0.725` | `33,325.4` | `0` | — |
| **`DS_OFF_RULER`** | **`5/5`** | **`25.2`** | **`117.96s`** | **`31.8`** | **`20.0 / 11.8`** | **`0.724`** | **`25,461.4` (`-23.6%`)** | `0` | — |
| `VSCR` | `4/5` | `27.6` | `98.72s` | `18.4` | `12.0 / 6.4` | `0.693` | `17,719.0` | `15.4` | `2/5` |
| `VSCR_RULER` | `5/5` | `36.2` | `142.74s` | `23.6` | `17.2 / 6.4` | `0.721` | `24,330.4` (`+37.3%`) | `19.8` | `2/5` |

### 核心实测结论与合入裁定（主人 2026-12-20 拍板按推荐方案 A 收口）
1. **`planner_ruler` 保持默认关闭（`False`），保留为 `effort="off"` 的高收益 Opt-In 能力**：
   - 在默认 `low` / `VSCR` 路线上加标尺没有计费收益（`DS_RULER +10.0%`、`VSCR_RULER +37.3%`）。
   - 在无思考路线上收益巨大：`DS_OFF_RULER` 较裸图 `DS_OFF` 将辅助定位 `helper` 压降 **`-31.4%`**（`17.2 → 11.8`）、计费 Token 压降 **`-23.6%`**（`33,325.4 → 25,461.4`，甚至低于 `DS low` 的 `26,063.8`）、耗时缩短 `22s` 且 `5/5 (100%)` 通关。
2. **撤除 `click / double_click / right_click` 早退，彻底消除慢网页导航假阴性**：
   - 30 轮实测暴露原 `2.8s` 点击早退在 `Proceed To Checkout` 慢跳转上触发 21 次假 `changed=False`（其中 20 次实际已成功跳转）。收口版已撤销所有点击类动作的 `nochange_timeout` 早退（吃满完整 `change_timeout=5.5s`），仅对纯本地渲染的 `hover (0.9s)` 与 `scroll (1.2s)` 保留温和早退。
3. **其余通用加固全部过关并合入 `master`**：
   - `wait_status=animating` 30 轮 840 步 **0 次误中断**；Biba 白名单窗口差分（`new_win`）、热点无遮挡失速准星、`last_acted_frame_jpeg` 回溯、`SYSTEM` 微规则与真实 Xvfb+Chromium **中文剪贴板粘贴恢复**（哨兵 `ORIGINAL-CLIP-123` 原样还原）全部真机验收通过。
   - 同步修复 `scripts/bench_long.py` 中不同 `VSCR*` 配置共用 `bench_vscr_shared.db` 的串库问题（改为按配置名独立 `bench_<cfg>_shared.db`）。

