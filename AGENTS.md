# AGENTS.md — skydive-open 记忆与协作入口

## 产品文档（每次开工先读）

- 产品方向 [docs/direction.md](docs/direction.md)：判断一切工作的标尺。修改它要先得到主人（`nate`）的明确同意；新要求与它冲突时先告诉主人。
- PRD [docs/prd.md](docs/prd.md)；版本计划在 `docs/plans/`（当前主计划：[docs/plans/v1.0-saas-foundation.md](docs/plans/v1.0-saas-foundation.md)），状态为“进行中”的是当前版本。
- 改“做什么”先征得主人同意；进度和证据随做随记。
- 多方协作约定 [docs/collaboration.md](docs/collaboration.md)：跨端/跨会话（如 Mac 架构方与 Linux/DSH 实测方）开 issue、发评论和回执之前必须先读，严格遵守首行署名与 `等某方` 标签流转。

## 项目规则（已实测踩过的坑，勿重踩）

1. **零 CDP / DOM 红线**（2026-12-15 定）：绝不开启 `--remote-debugging-port`、绝不用 Playwright/WebDriver 注入页面；一切感知走截图/OCR，一切操作走 XTEST 物理键鼠。
2. **绝不强绑付费 JEV**（2026-12-15 定）：未设置 `TYPESAFE_API_KEY` 时必须默认走纯 DeepSeek 单核（粗框 + `Crop-and-Zoom` 局部 3 倍放大定位 + 合并状态判定）正常运行，严禁崩溃。
3. **99% KV Cache 前缀铁律**（2026-12-15 实测）：静态 System + 常驻任务单 + 纯文本历史放固定前缀，**截图永远只放在最末尾消息**，绝不在历史消息堆旧图冲毁前缀缓存。
4. **DeepSeek `max_tokens` 不得过小**（2026-12 实测）：开启 `thinking` 时 `max_tokens=1200` 会被思考吃光导致无正文，需保持 `8192`；JSON 提取需用 `raw_decode` 容忍尾随文本。
5. **新接口特性须过 `n≥5` 基准门禁**（2026-12-15 `bench-results.jsonl` 实测）：单帧纯 JSON（`GJ` 3/3）曾显著稳于盲开 Tool Calls（`GT` 1/3）；Tool Calls、双帧拼图、Files API 等须在 `scripts/bench_long.py` 同条件 `n≥5` 不劣于基线才可默认开启。
6. **官方 `/v1/tools/ocr` 无坐标框**（2026-12-15 实测）：DeepSeek OCR 工具接口只返回识别文本不返像素框，仅用于文本采集与存在性核验，点选坐标需走视觉定位或本地框提取。
7. **普通登录页不是风控阻断**（2026-12 实测）：状态分类必须区分可填写的 `login_form` 与真正的 `captcha_or_2fa`；且动作后 `effect_p` 偏低不能直接判 `blocked`（仅作重规划信号）。
8. **遇阻塞保留桌面现场**（2026-12-15 定）：进入待救急状态时严禁立即 `desk.stop()` 销毁浏览器，须原地保活等待一次性救急短链处理或超时回收。
