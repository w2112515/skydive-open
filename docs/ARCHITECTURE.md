# 架构：借鉴 dsh-superagent 的域模型

参考：[deepseek-ai/dsh-superagent-prototype](https://github.com/deepseek-ai/dsh-superagent-prototype)
（*Super-agent 设计探索*：大脑、任务记录、执行环境三者解耦；任务状态持久化；worker 可替换；
被中断的 Assignment 能恢复）。我们借它的 **Ticket / Assignment / Executor** 划分来做多开浏览器。

## 对应关系

| dsh-superagent | skydive-open | 说明 |
|---|---|---|
| Source / Trigger | 任务来源：目前 `TaskStore.enqueue()`；以后接定时、消息、API | 承接"没人盯着也要跑"的入口 |
| Policy + Eval | 准入闸门：站点白名单、每账号预算、proxy 策略；JEV Noul 可做风险判定 | **TODO**：当前 enqueue 不做 policy 检查 |
| Ticket + Mandate | `tasks` 表一行：goal / profile / planner / status | `queued → running → done / failed / blocked` |
| Assignment | `assignments` 表一行：task → worker 租约 + heartbeat | 一个 task 可先后由不同 worker 执行 |
| Executor | `scripts/worker_runner.py` 进程：Xvfb + Chromium + proxy | 不共享内存；通过 store 汇报 |
| Engine 单写者 + 事务 | `TaskStore.claim_next()`：`BEGIN IMMEDIATE` 原子领取 | 多个 scheduler 共用一个 DB 也安全 |
| Outbox / effects | `steps` 表已记录每步 action/grounded/outcome/截图/耗时（执行后落库）；先落库再执行的真 Outbox 仍 **TODO** | 已可回放与统计 |
| Question for a person | 每步 JEV Choice 检测 captcha/login/error → `blocked` + report；通知人工与回复恢复仍 **TODO** | 检测与状态已实现 |
| Resume interrupted | `TaskStore.requeue_stale()`：心跳过期的 assignment 回收、任务重排 | 已实现 |

## 借来的几条原则

1. **大脑无状态**：DeepSeek（规划）和 JEV（定位/判定）只是可替换的调用，不持有任务状态。
2. **状态只在 store**：SQLite 是唯一写者；worker 结束、崩溃、被杀，任务状态不丢。
3. **领取是事务**：`claim_next` 原子地改成 running + 建 assignment；重复调用不会重复派活。
4. **执行器可换**：同一 task 可以重试、换 worker、换机器；worker 只负责跑。
5. **出错可恢复**：scheduler 每次启动先 `requeue_stale()`，把心跳断掉的租约回收。
6. **遇到必须人来解决的**（验证码、短信、登录确认）→ `blocked`，不硬刚。

## 当前链路

```
enqueue → TaskStore(tasks) → scheduler.claim_next → worker 进程
   worker: Xvfb(displayfd) → Chromium(profile: user-data-dir + proxy + TZ/locale)
           → DeepSeek planner（看图出语义动作）
           → JEV Box（定位坐标）/ Noul（完成/风险确认）
           → XTEST 鼠标键盘 → 再截图 → 循环
           → finish(task, status, report)
```

## 环境一致性（每个 profile）

| 维度 | 落点 |
|---|---|
| 存储/登录态 | `ProfileStore.dir_for(name)` → 独立 `--user-data-dir` |
| 出口 IP | `Profile.proxy`：无认证走 `--proxy-server`；带认证走 `LocalProxyBridge`（127.0.0.1 本地转发，加 `Proxy-Authorization`） |
| 地理 | `Profile.locale` 写 `--lang`；`Profile.timezone_id` 写 Chromium 进程 `TZ` |
| 防泄漏 | `--proxy-bypass-list=<-loopback>` 强制回环也走代理；`--force-webrtc-ip-handling-policy=disable_non_proxied_udp` |
| 屏幕 | 每 worker 私有 Xvfb（`-displayfd` 自动分配），互不串屏 |
