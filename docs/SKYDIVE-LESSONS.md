# 从 OpenAI Skydive 公开说明里还能学什么

来源：https://openai.com/index/meet-skydive/ （2026-12-14）

## 它公开提到的做法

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
