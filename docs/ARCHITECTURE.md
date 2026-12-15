# 架构：借鉴 dsh-superagent 的域模型

参考：[deepseek-ai/dsh-superagent-prototype](https://github.com/deepseek-ai/dsh-superagent-prototype)
（*Super-agent 设计探索*：大脑、任务记录、执行环境三者解耦；任务状态持久化；worker 可替换；
被中断的 Assignment 能恢复）。我们借它的 **Ticket / Assignment / Executor** 划分来做多开浏览器。

## 对应关系

| dsh-superagent | skydive-open | 说明 |
|---|---|---|
| Source / Trigger | `triggers.py`：`schedule`（every_seconds）+ `inbox`（JSONL 游标去重）；`daemon.py` 常驻循环 | 已实现 |
| Policy + Eval | `policy.py`：allowed_sites（也约束 profile 的 start_url）+ 每日预算 + 单任务步数 + 风险阈值；入队和领取时各查一次，拒绝写 events；执行前 JEV 风险判定（≥ 阈值 → 人工审批） | 已实现 |
| Ticket + Mandate | `tasks` 表一行：goal / profile / planner / status | `queued → running → done / failed / blocked` |
| Assignment | `assignments` 表一行：task → worker 租约 + heartbeat | 一个 task 可先后由不同 worker 执行；只有仍在运行的租约能 finish / 上报（fencing） |
| Executor | `scripts/worker_runner.py` 进程：Xvfb + Chromium + proxy | 不共享内存；通过 store 汇报 |
| Engine 单写者 + 事务 | `TaskStore.claim_next()`：`BEGIN IMMEDIATE` 原子领取；同一 profile 同时只发一个任务 | 多个 scheduler 共用一个 DB 也安全 |
| Outbox / effects | `steps` 表已记录每步 action/grounded/outcome/截图/耗时（执行后落库）；先落库再执行的真 Outbox 仍 **TODO** | 已可回放与统计 |
| Question for a person | attention 表 + notify（JSONL + 可选 webhook）。`blocked`：回答后任务重新入队；`risk_review`：绑定 assignment / 步号 / 动作，worker 轮询这一条的回答（超时记为 expired）。每条只能回答一次 | 已实现 |
| Resume interrupted | `TaskStore.requeue_stale()`：心跳过期的 assignment 回收、任务重排；原 worker 的下一次心跳得到 `lease: lost`，立即停手，它之后的 finish 被拒（API 返回 409） | 已实现 |
| Control signals | 心跳应答 `{"lease": "ok"/"lost", "stop": bool}`；`tasks.stop_requested` 由 live view / attention_cli 设置，finish 时清零 | 已实现 |

## 借来的几条原则

1. **大脑无状态**：DeepSeek（规划）和 JEV（定位/判定）只是可替换的调用，不持有任务状态。
2. **状态只在 store**：SQLite 是唯一写者；worker 结束、崩溃、被杀，任务状态不丢。
3. **领取是事务**：`claim_next` 原子地改成 running + 建 assignment；重复调用不会重复派活。
4. **执行器可换**：同一 task 可以重试、换 worker、换机器；worker 只负责跑。
5. **出错可恢复**：scheduler 定期、coordinator 每次领取前 `requeue_stale()`，把心跳断掉的租约回收；
   被回收的 worker 不能再改写任务结果（租约 fencing）。
6. **遇到必须人来解决的**（验证码、短信、登录确认）→ `blocked`，不硬刚。

## 当前链路

```
enqueue_gated → TaskStore(tasks)
   本机：scheduler.claim_next → worker_runner 进程
   多机：coordinator /api/claim → remote_worker（HTTP(S) + token，RemoteStore 与 TaskStore 同接口）
   worker（sky.worker.run_claimed_task）:
           Xvfb(displayfd) → Chrome(profile: user-data-dir + proxy + TZ/locale)
           Lease 线程：每 5 s 心跳，带回 lease lost / stop
           → DeepSeek planner（看图出语义动作，1–3 个）
           → JEV 合并请求：Choice（页面状态）+ Noul（风险）+ Box（定位）
           → 风险 ≥ 阈值：attention(risk_review) 等人工批准
           → XTEST 鼠标键盘（点击前等悬停样式稳定）→ 等画面变化：全屏 64×64 缩略图 + 动作点附近
             480×160 全分辨率窗口（排除自己在动的区域）→ 没变化时 JEV 判断效果（仅供参考，不触发 blocked）
           → 长任务：任务单（2–5 个 checkpoint）每次规划都注入；checkpoint 由 JEV 复核或合并请求自动推进
           → finish(task, status, report, assignment_id)   # 租约已丢则被拒
```

## 环境一致性（每个 profile）

| 维度 | 落点 |
|---|---|
| 存储/登录态 | `ProfileStore.dir_for(name)` → 独立 `--user-data-dir` |
| 出口 IP | `Profile.proxy`：无认证走 `--proxy-server`；带认证走 `LocalProxyBridge`（127.0.0.1 本地转发，加 `Proxy-Authorization`） |
| 地理 | `Profile.locale` 写 `--lang`；`Profile.timezone_id` 写 Chromium 进程 `TZ` |
| 防泄漏 | `--proxy-bypass-list=<-loopback>` 强制回环也走代理；`--force-webrtc-ip-handling-policy=disable_non_proxied_udp` |
| 屏幕 | 每 worker 私有 Xvfb（`-displayfd` 自动分配），互不串屏 |
| 输入法 | 私有显示上的程序固定用 GTK 内置输入法，不接宿主的 fcitx / ibus；非 ASCII 文本经剪贴板粘贴 |
| 机密 | `{{secret:NAME}}` 在键盘输入时才替换；coordinator 只经 TLS 或回环地址下发 profile secrets |
