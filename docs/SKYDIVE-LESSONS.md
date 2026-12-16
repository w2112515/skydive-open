# 从 OpenAI Skydive 公开说明里还能学什么

来源：https://openai.com/index/meet-skydive/ （2026-12-14）

## 它公开提到的做法

（下表写于早期版本，“我们现状”一列以当前代码为准。）

| 做法 | 原文要点 | 我们现状 | 可以怎么改 |
|---|---|---|---|
| 连续视频输入 | 不再"截图→看→再截图"，而是持续送整块桌面的 live video feed，动作执行时模型也能看 | **已做**：`Desktop.start_capture` 后台抓帧线程（0.12s/帧，基线差分），`get_frame`/`wait_for_change` 条件变量；下一步：动作执行期间并行取帧 + 语音 | 继续做语音与并行 |
| 音频 token 流 | 说话直接以 audio token 流进模型，经常话没说完第一步已经开始 | 没有语音 | 可选：流式 ASR 或 realtime audio 模型；文本通道保留 |
| 推理栈为流式优化 | "optimized our inference stack to stream real-time audio and images as fast as possible" | 0.75 缩放 + JPEG + 缓存 | 预捕获 + 并行 JEV/规划；按置信度决定是否调用大模型 |
| 实时安全栈 | 在说/做之前实时检查，危险可被阻断；高风险动作会先征询并暂停几秒 | 每步 JEV Choice 状态闸门 + Noul 风险分（≥0.7 block） | 与规划并行跑；对"发消息/删除/支付"加倒计时确认流程 |
| 用户输入优先 | 用户动鼠标即打断，永远优先用户输入 | 有 STOP 文件 + live view 的 /stop | 全局快捷键（Esc×2）、监听物理输入设备、打断即释放按键 |
| 不保留画面/音频 | 屏幕图像和麦克风音频从不保存；只可能保留文字转写、屏幕摘要、动作记录 | 每步 before/after PNG 落盘 | 加保留策略：`privacy_mode` 只存哈希/摘要，或不存 |
| 速度可调 | 用户可调光标速度 | `Profile.speed` 控制人化输入 | 把模型/推理速度也纳入 profile 配置 |
| 限制 | 仍要等 App/网站响应；有些站点限制操作速度 | `wait_for_change` 超时 6s | 站点级节流（已有 site cooldown）+ 页面响应时间统计 |

## 优先级建议

1. **抓帧线程 + 变化触发**（最大延迟收益，也是 Skydive 快的核心）
2. **用户输入优先 / 全局打断**（安全与体验）
3. **隐私保留策略**（不落盘 / 只留摘要）
4. **风险动作"审阅 + 倒计时"**（发消息/删除前）
5. **语音输入**（可选，最后做）

## 社区"开源 Skydive"调研（2026-12-15）

**OpenAI 没有开源 Skydive**：发布页、learn.chatgpt.com 帮助文档和 openai 的 GitHub 组织里都没有源码、SDK 或 API，
只有 GPT-6.1 Terra 系统卡里的一份 Skydive 安全附录（未读）。GitHub 上的"开源 Skydive"都是社区仿制品：

- 看了 12 个：freefall、saadkamal/opensky、icode-dive、localdive、DeskDive、wr-web/openskydive、Rikinshah787/open-skydive、
  Valen-Team/open-skydive、Steelman-Labs/open-skydive、Abhishek764/opensky、BOT-HARI-01/opendive、tiptour-macos。
  只读代码，没有运行。除 tiptour（2026-04）外都创建于 12-14 至 12-15。
- 基本是"对着自己电脑说话"的个人语音助手，以 macOS / Windows 为主，用 Gemini Live、OpenAI Realtime 或本地 GPU 小模型。
- 公布的都是单项毫秒级延迟（抓屏、点击、语音识别），**没有真实网站多步任务的成功率**；
  唯一的任务成功率是 wr-web 自训模型在虚拟任务上的 5/24。
- 同名的 skydive-project/skydive 是网络拓扑分析工具，与此无关。

| 它们的做法 | 出处 | 我们 | 判断 |
|---|---|---|---|
| 画面变了才送新帧 | freefall、DeskDive | 已有：capture 线程 + 动作点附近窗口 | 已具备 |
| 模型写完一行动作就先执行 | freefall | P13 试过：表单用例 2 次 16.8 / 23.5 s，串行 10.2 / 10.0 s | 暂不重做 |
| 是/否、选一类判断交给快速判断模型 | freefall（自报 5 个判断 736 ms）、localdive、DeskDive | 已有：JEV 合并请求 | 思路一致 |
| 常用口令本地直接执行，不调模型 | wr-web（L0）、Valen、saadkamal | 动作都来自规划器 | 不适用 |
| 本地 GPU 小模型点击 / 判断 | DeskDive（自报 RTX 4090：Dexter-1-0.8B 24.8 ms，VLX-Decide-2B 404 ms） | JEV 约 0.2 s/次（上游短任务实测） | 收益小，需要 GPU |
| 实时模型 | 多数项目 | DeskDive 自测 n=5：Gemini 4 Live 首段语音 2.4–3.0 s；deepseek-flash（我们的默认）首 token 1.36 s | 首响应不更快，多浏览器连续送画面成本高；不换 |
| 每个动作分段计时 | freefall（six clocks） | 已有：`outcome.t` + bench 汇总 | 已具备 |
| 旧历史压成一行一条，失败记录一直带着 | icode-dive `sidecar/internal/agent/context_budget.go` | 规划器只看最近 10 步（plan）/ 8 步（plan_batch），更早的失败被丢掉；长任务 22–45 步 | **值得学**，先看 bench 轨迹 |

- 速度：短任务上 DeepSeek 单次请求是最大头（DEVLOG“结论：速度瓶颈在 DeepSeek 单次请求”，2 步 4.6 s 里 DS 约 2.4 s）；
  长任务每步 5–6 s 怎么分布未测，下一轮 bench 的 `ms.*` 字段会给出。
- 某个仿制品 README 里的"Skydive 271 ms / 178 ms"在 OpenAI 的两个页面上都找不到，不要引用。
- 这些仓库多为 MIT / Apache-2.0；tiptour-macos 没有明确许可证，不抄它的代码。

下一步（按证据推进）：
1. 先跑 REVIEW.md 7.5 的 bench，拿到分阶段耗时和失败轨迹。
2. 如果轨迹里出现"窗口外（8–10 步以前）失败过的做法又被重试"，在 `planner_deepseek.py` 加失败记忆：
   窗口外的失败步骤（没变化、定位失败、checkpoint 被拒）每条压成一行带进提示词，用同一 bench 对比。
3. 只有 `ms.plan` 成为最大头时，才重新试流式逐行执行。
