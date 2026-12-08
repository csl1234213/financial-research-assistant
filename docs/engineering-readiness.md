# 工程能力验证记录：首个可独立验收的 P0 切片

P0 收尾：[最终收据与验收状态](docker-acceptance.md#final-p0-receipts)。
隔离 Docker、正式 tus 重放及本地 E5 离线编码 PASS；普通上传和领取 PASS，
处理 FAILED；可信答案与产品恢复 NOT_EXECUTED；真实 Ollama 和发布 BLOCKED。
P0-01–08 原证据等级不变。

P0-09：[Docker 隔离验收与故障排查](docker-acceptance.md)，含 P0-01–09 的证据等级及未验收边界。

P0-09B：隔离 Compose 基础设施 PASS（两次远端收据）；产品 E2E PARTIAL，
真实模型 BLOCKED、实际 Worker 终止和产品会话重启 NOT_EXECUTED。
全量 CI 仍有独立发布阻断，不进入 P1。

P0-09C：[远端实测与模型资源](docker-acceptance.md#p0-09c-receipts-and-blockers)。
基础设施 PASS；指定两轮产品探针 FAILED（注册初始化），修复复测待收据。
正式重放、发布门槛、真实模型和产品恢复不得从基础设施 PASS 推导。

P0-08：[隔离数据库与消息队列验收](database-queue-reliability.md)。本机 Docker 未就绪；CI 专用服务和回归入口已接入，真实通过须以执行收据为准。

P0-07：[可靠性实际调用链、故障对照与边界](reliability-failure-analysis.md)；[隔离故障演练收据](reliability-drill-results.json)。

## P0-06：检索消融与 RRF 重复票修复

见 [复现、指标定义与适用范围](rag-failure-analysis.md) 及 [逐阶段原始结果](rag-ablation-results.json)。实践覆盖向量、BM25、RRF、元数据过滤与规则覆盖排序；不把结构化 Fact 命中计入 RAG 召回。合成样本证实并修复同通道重复投票，未声称真实模型答案质量提升。

## P0-05：同线程的年度单指标追问与输入预算

实际链路：POST /api/v1/chat → ChatService → agent_runtime.runtime._load_history → AgentRepository 按 tenant/user/thread 读取 → recent_turns → LangGraph execute → core_engine.run_rag → resolve_reference → 原 AgentRuntime / 持久 Fact 查询、证据校验、答案与引用。native-fact 仍是独立的自包含入口，不借历史补全工具权限。没有启用新模型。

**HTTP 对照（固定顺序，不是开放域准确率）**：测试用原 PDF fixture 生成财务行，经迁移后的独立 SQLite 入库；使用实际会话存储和 ASGI 主 Chat，替换鉴权、配额及计费依赖。在基线 706e804 的 git archive 中执行同一测试：2025 总资产通过，第二轮未得到结构化执行结果，断言失败后第三轮未执行。候选版：

| 实际提问 | 重新读取的证据 | 一次本地 HTTP 耗时 |
|---|---|---|
| 贵州茅台2025年总资产是多少？ | FY2025 total_assets | 105.1ms |
| 那上一年呢？ | FY2024 total_assets | 61.2ms |
| 净利润呢？ | FY2024 net_income | 59.1ms |

三轮各一次 Fact lookup、零模型调用；逐题核对当前数据库呈现、指标、财年、PDF 页码及文档 SHA。新线程仅发第二题得到 CLARIFICATION，零引用，不额外查 Fact。没有真实 Token 或成本节省率。单次延迟不是 P95，也不证明吞吐提升。公司切换、冲突、英文短追问用规则测试另验。只处理可证明的年度简短省略，复杂比较/季度问法保留既有路径。

**上下文管理**：最多读取 64 条消息，不等于 64 轮；最多约 4096 个 UTF-8 序列化字节的完整近期轮次，不在金额、引用或工具交换中间截断。从窗口之外但仍在读取范围内的原用户消息派生公司、年度、指标、口径摘要（v1，末条来源消息 ID）。没有来源或遇到话题边界就丢弃，不从助手答案取数。不永久保存摘要、偏好或旧财务事实。固定五轮混合文本（每轮用户 FY2025 total assets?，助手重复 100 次“历史说明 USD 100.00 ”）：原末 8 条序列化 9933 字节；新窗口 2 条 2484 字节。

**预算边界**：六个现有 Provider 的 chat 发送前统一检查；Ollama native_turn 另计 tools/format，stream_chat 同样检查。把 system、完整消息（含证据、工具结果）、结构定义的 UTF-8 JSON 字节数作为保守估算，另留请求输出上限和 max(128, 窗口的10%) 模板余量；这不是 tokenizer，没有经实模校准的误差区间。模型实际模板、上下文配置不同仍可能拒绝。必要内容过大则终止，不裁切数字或降低证据门槛。现有财务证据选择与这个最终请求检查分开。

**缓存/记忆**：会话表是可重读的原消息；Checkpoint 是执行状态，不是事实来源。缓存键增加上下文策略版本，保留身份、线程、语言和设置版本。没有统一财报数据版本，故有引用或非 direct_chat 的结果不使用答案缓存。删除接口原有 checkpoint → cache → session 检查保留。LongTermMemory.store/retrieve 仍是 skeleton；未新增语义跨会话记忆。SQLite 的 InMemorySaver 不支持跨进程。真实 PG saver 双进程恢复、生产 Redis、真实模型本轮均未验收。

**复现**：`python -m pytest -sq tests/integration/test_multi_turn_fact_chat.py tests/test_conversation_budget.py`。阶段定向回归（同上两文件加 tests/test_context_budget.py、tests/agent/test_production_memory.py、tests/integration/test_agent_session_api.py、tests/security/test_agent_session_security.py、tests/test_prompt_builder.py、P0-01 上传、P0-02/03/04 流式及工具、AgentRuntime/LangGraph、Chat API、runtime LLM settings）196 passed，1 warning。仅本地回归，不代替 CI 全量结果。

**CI 分类**：706e804 的两行 E501 属本分支，6fb38c2 独立纯格式提交。77197be 的 coverage 日志为 3334 passed、20 failed、100 errors、24 skipped，88% 不代表通过。100 个 setup error 全部明确要求独立真实 PG（96+3+1）。20 个失败中，16 个分布在六个 Provider 相关测试文件，另 1 个是路由 timeout 期望冲突；实际日志显示 ProviderRegistry 清空后测试 bootstrap 少了 Ollama，10a41d6 修复，保留原断言。注册状态顺序回归 29 passed，其余相关套件 48 passed；末轮提示词和多轮回归 47 passed。另有 local timeout 期望 120 与“不得将 60/45 自动增至 120”的既有契约冲突，未擅改任一契约。版本测试缺 deploy/.env.dev（并要求 .env.prod）、SQLite 验收缺外部合格 PDF、AST 验收缺历史 commit ac968d5；未复制真实 .env、伪造 PDF/Git 历史或放宽阈值。未宣称全量 coverage 已恢复。

**面试说明**：会话帮助决定“查哪家公司、哪一年、哪一项”，不决定“答案是多少”。及时清除过期的指代比延长窗口更重要。输入预算用于避免超限；账单和优化成效只能用实际返回的 usage 和可比样本证明。

## P0-04：同一张图，两条发布路径

普通 Chat 继续经 runtime.run_agent、factory 和原 checkpointer 进入同步图。START 根据**服务端 Runtime Context**选边：无 native_runtime 时仍为 plan → execute（core_engine.run_rag）→ finalize。没有根据模型输出或请求中的模式字符串自动切到工具路径。Selected 与 verified SSE 未改。

认证的 POST /api/v1/chat/native-fact 经 research 调用同一编译图的 ainvoke。下面是协议测试通过 API 捕获并断言的实际 span 顺序，不是模型自述：

    fact_plan → structured_intent → tool_selection → tool_validation
      → tool_execution → answer_generation → evidence_validation → fact_finalize

| JD 能力 | 执行位置与判据 |
|---|---|
| State / 身份 | graph.AgentGraphState.native 按请求初始化。状态从 expected、semantics 到 choice、authorized、fact、candidate、verified、published；模型没有写 State 的通道。身份、Provider、时限和 trace 在服务端 context，不写入 checkpoint。 |
| Node / Tool | native_nodes.schema、choose、generate 分别发送 Ollama 的 Schema、tools、tool 消息。validate 仅允许参数一致的一次 verified_fact；execute 调已有 ToolEngine；evidence 与可信答案逐字比较，引用由数据库结果提供。 |
| Conditional Edge | 每个阶段根据结果前进或转 safe_failure；仅连接错误可在剩余时间允许时回到同一个模型节点，全请求最多一次。持续连接失败的实测路径：fact_plan → structured_intent → structured_intent → safe_failure，零次工具。429 原样为 429，权限错误、证据不足、篡改均不切回普通 Chat。 |
| Trace / 用量 | 记录实际节点顺序、耗时、错误分类、模型尝试、工具进入次数和重试数；失败的上游调用计为用量未知，不计成零 token。recursion_limit=16 只是附加保护。 |
| 权限 / 持久化 | owner 模式的候选与冲突 SQL 均先限制到该租户及 Owner 的文档，再做金额、版本及数量判断；不传 Owner 的租户共享语义不变。同步图的 InMemorySaver、用户/线程隔离有回归。native 请求不启用持久 checkpoint，不承诺崩溃续跑。 |

**资源保护**：每次工具等待最多 5 秒且受剩余总预算约束。读库在独立线程；504 是停止等待，不是已中止 SQL。尚未对真实 PG 做 statement_timeout 实验。若加入数据库侧限制，应在单次只读事务内 SET LOCAL，按剩余预算设置并核验连接池复用后不泄漏；本轮没有改变数据库全局配置。

**成本对照**：正常工具演示路径 3 次模型、1 次工具；一次连接重试时为 4 次模型尝试。既有确定性 Fact 命中无需模型生成。后续比较应冻结同一题集、用户和证据版本，分别统计联合正确率、合理拒答、调用数、真实上游 token 和端到端延迟，再决定是否改变默认路径。这里没有实测模型性能或成本结论。

**测试与边界**：权限修复前置套件 40 passed。运行
`python -m pytest -q tests/integration/test_native_fact_protocol.py tests/test_langgraph_agent.py tests/test_agent_runtime.py tests/integration/test_native_chat_transport.py tests/integration/test_chat_api.py tests/test_structured_financial_query.py tests/evaluation/test_local_ollama_probes.py tests/tools --disable-warnings --tb=short`：203 passed，1 warning。含同租户不同 Owner 的事实/冲突、同一编译图跨请求不泄漏、不可恢复故障零执行、Trace 顺序、持续失败、伪造答案拒绝及普通 RAG。模型 HTTP 对端为模拟；SQLite 工具查询、图和 API 真执行。真实 Ollama 本机端口不可达；真实 PostgreSQL checkpoint 恢复未执行。

**CI 快照**：基线 77197be 的 evaluation-contract 已绿（含原 UTF-8 回归）；coverage 红，日志包含外部合格 PDF 缺失、历史 Git 对象不可用及测试中的 Ollama 注册状态问题，docker-compose-build 跳过。未改测试阈值或据此宣称全 CI 通过。

**面试说明**：Node 是可观测的业务决策或执行步骤；Tool 是可被授权的实际能力。把授权、模型候选和数据库结果区分存放，才有可能解释一笔回答为什么发布、为什么拒绝，以及出错后有没有再次访问数据库。不能用“流程走完”代替证据正确。

## P0-03：受约束意图与原生工具往返

最终本地回归：下述 pytest 命令 705 passed、1 warning（55.86s），包含 19 个新 API/协议场景。历史 UTF-8 探针文件独立执行 5 passed。真实模型 smoke：NOT_EXECUTED。

**可调用入口**：已认证用户 POST `/api/v1/chat/native-fact`，例如 `{"question":"贵州茅台2025年总资产是多少？","answer_language":"zh-CN"}`。需要该用户配置默认本地 Ollama、模型支持 tools，且本人拥有可验证的来源文档。不修改普通 Chat、Selected 或财务 SSE。本入口是独立的自包含单指标查询，不支持多轮省略、开放域推理或自动降级到普通聊天。

| 能力 / JD | 代码及实际路径 | 限制 |
|---|---|---|
| 原生 Structured Output | OllamaProvider.native_turn → POST /api/chat 携带 JSON Schema 对象 format → ChatResponse.structured_result → FactIntent 严格校验 | 非 JSON 返回 STRUCTURED_OUTPUT_ERROR；缺字段、额外字段、类型或语义错不执行工具。 |
| 原生 Function Calling | research → 带 tools 的模型请求 → assistant.message.tool_calls → allowlist → ToolEngine.execute → VerifiedFactTool → 原生 role=tool、tool_name → 模型 final | Ollama 按名称关联，本流程一次仅一条调用；不伪造 tool_call_id。 |
| 证据与权限 | 用户和租户来自后端鉴权；只接受与原问题 IntentAnalyzer/指标注册表一致的字段。lookup_persisted_financial_fact 校验租户、可选文档 Owner、期间、口径、VERIFIED 行与来源定位 | 无唯一可信事实即拒绝。模型最终文本必须与已校验的财务呈现逐字相等；引用来自工具，模型无权提供引用。 |
| 不确定性与可观测性 | 三次逻辑模型调用、一次只读工具、全程 LLM_TOTAL_DEADLINE；仅 connect error 全流程最多额外重试一次。5 秒工具等待上限；Trace 记录阶段、耗时、重试及结果；请求级 usage 只汇总上游报告值 | 超时不会强杀已启动的同步 DB 线程，迟到结果丢弃。未测服务端 statement timeout、真实模型成功率或成本。 |

协议示意：第一轮输出对象含 company、fiscal_year（整数）、metric（注册表规范名）、query_type=FINANCIAL_FACT_QUERY。第二轮发送的是真实 tools 定义，接受例如 `{"function":{"name":"verified_fact","arguments":{...}}}`；第三轮携带前轮 assistant 消息和 `{"role":"tool","tool_name":"verified_fact","content":"<工具结果 JSON>"}`。Prompt 描述不是 Schema；规则路由不是 Function Calling；工具的 Python 实现只是闭环中的执行节点。没有改变 LangGraph 的边。

**Provider 矩阵（本仓库适配器，而非厂商总体能力）**：Ollama 接入原生 Schema 与 tools；OpenAI、DeepSeek、Gemini 等未接入此 native_turn 路径，默认拒绝。P0-02 的原生流式仍限问候/致谢。协议测试使用 httpx.MockTransport，不证明本地安装的任意模型支持上述协议。检查 127.0.0.1:11434/api/tags 连接失败；无付费调用。

**可复现测试**：`python -m pytest -q tests/evaluation tests/test_langgraph_agent.py tests/test_prompt_registry.py tests/integration/test_native_fact_protocol.py tests/integration/test_native_chat_transport.py tests/integration/test_chat_api.py tests/test_structured_financial_query.py tests/tools tests/test_agent_runtime.py tests/test_provider_runtime_contract.py --disable-warnings`。新协议用例通过 FastAPI、真实工具注册表、从测试 PDF 提取并持久化的 SQLite Fact；替换模型 HTTP 对端、测试身份与记账，不是生产运行或真实模型测试。

**CI 乱码来源**：完整 formal_20260916 结果不在 clean checkout，旧 probe 会回退到已损坏审计文本。保留完整数据优先级，缺行才查受 Git 管理的 p1_3_5_semantic_recheck_5.json；源自提交 3b8485d，工作文件与 Git blob 字节 SHA256 均为 a40d9838af02ce685306c41c1e96ccc0e0a9919551d9ab886a749acef3f43ee1。ZH-008 对应历史消息 236，question/original_question 一致。没有改题目、预期来源或答案。

**面试讲解**：模型提出意图和工具请求，程序决定能否执行。假如模型给出合法 JSON 但换了公司，Schema 可以通过，业务校验仍会拒绝。只有核实权限和财务证据的工具结果才能送回模型；最终文本若多写一个未验证的数值，同样不会发布。

## P0-02：安全社交回合的原生流

基线 18087eb。调用链：Chat.tsx → sendStreamingChat(fetch + AbortSignal) → POST /api/v1/chat 的原有身份和配额检查 → social_choices → 租户与用户的默认 Ollama 配置 → OllamaProvider.stream_chat → 本地 /api/chat（stream=true，逐行读取 NDJSON）→ SSE status/delta/complete 或终止 error。一个完成回合记录一次 CHAT_REQUEST，usage 仅取上游计数；不记录推测的 token、费用或 TTFT。断流不重试，不把部分结果当完成。不支持的默认 provider 对社交请求返回 verified_fallback 状态，继续原有受保护路径。

**范围限制**：原生通道目前只支持中英文问候和致谢，不是任意开放域普通聊天。输入要求完整匹配且没有公司参数；不携带历史、报表和工具数据。逐片验证模型输出是允许的社交回复前缀，才发送该片；不匹配则失败关闭，不改写为虚构的成功回复。其他问法仍是原有验证后分段。真实模型不一定遵守这个窄输出协议。页面切换会取消 fetch；没有新增停止按钮。

验证命令：

- `python -m pytest -q -s tests/integration/test_native_chat_transport.py tests/integration/test_chat_api.py tests/test_provider_runtime_contract.py tests/evaluation/test_llm_usage.py tests/integration/test_upload_api.py --disable-warnings`：73 passed。含旧财务 SSE、P0-01 上传、缺失用量、429、超时、部分输出后 EOF、不安全输出、客户端断连。隔离 fixture 代替身份、记账和本地模型，不是线上鉴权或真实模型运行。
- 新测试直接消费 ASGI 2.4 send 帧，不缓冲完整响应；通过真实 loopback HTTP 访问模拟 Ollama。上游须等首个 delta 送达才能结束，且人为再等 50ms。正常样本 status / 首内容 / complete 分别为 16 / 219 / 281 ms。不是 tokenizer 首 token 或真实模型性能。取消场景验证上游 TCP 对端收到 EOF，且只有一次 POST；不等于证明真实推理服务立即停止 GPU 运算。
- frontend 中执行 `npm ci --ignore-scripts --no-audit --no-fund` 后 `npm test`：74/74；`npm run build` 通过。未执行浏览器端到端、真实模型测试或生产压测。
- 基线 GitHub evaluation-contract 两个失败：已处理 llm.usage 缺失计数错误，本地测试通过；local_ollama_quality_probe 的历史 canonical UTF-8 样本问题不在本次范围。未据此宣称远端 CI 全绿。

基线为 GitHub main 的 c6e58d8da6602cb88d36016ae39ca7c6e9e2e265，不是本机带未提交修改的 REV3。历史候选的财务问答成绩不能作为本分支成绩。本文不是全仓认证或部署验收。

## 真实代码路径与证据边界

| 能力 | 路径及现状 | 本轮验证 |
|---|---|---|
| 异步服务的阻塞隔离 | app_factory → POST /api/v1/upload → upload_pdf → 校验、租户内查重、写盘、任务登记。改用 FastAPI 的同步端点调度，由框架工作线程执行整段同步操作。 | ASGI HTTP 集成验证；SQLite、替代身份与停用的 broker，仅限测试。 |
| Agent 编排 | ChatService.chat → runtime.run_agent → graph.run_agent → plan → execute（core.core_engine.run_rag）→ finalize。图本身只有普通边，不能将下层工具报告视为模型原生工具调用。 | 既有 agent runtime 测试执行；未验证真实模型工具往返或条件边。 |
| 会话与持久化 | runtime._load_history、checkpointing.agent_checkpointer、scoped_checkpoint_thread_id。 | 未验证跨进程恢复或 token 预算。 |
| SSE | api/routers/chat.py 的 _stream_chat_events 先发送 processing，随后 _stream_verified_response 将成品按 48 字符分段；frontend/src/api/chat.ts 解码事件。 | 是已验证内容的传输设计，不是 provider token streaming；未改动。 |
| RAG 与评估 | retrieval/hybrid_retriever.py 保留主体、期间与表格证据判断。历史 docs/P2_1_BENCHMARK_CHECKPOINT.md 使用内存 cosine store；71 页 fixture 中只有 16 页有 source blocks。 | 未重测召回率、财务正确性或线上向量库。 |
| 故障隔离 | tests/reliability/test_circuit_breaker_runtime.py、test_rate_limiter_runtime.py。 | 本地测试执行；不推断外部服务故障演练已通过。 |
| 任务与数据一致性 | tasks/ingestion_stream_consumer.py 的 handle 校验任务、租户并在终态 ACK，reclaim_one 调 XAUTOCLAIM；是显式隔离适配器。 | 未证明默认 Compose 走这个适配器；未验证 PostgreSQL commit 后、ACK 前中断。 |
| 观测、成本与部署 | ChatService.chat 收集 usage；docker-compose.yml 声明 PostgreSQL、Redis、agent-worker；CI 配置 Python 3.12。 | 未启动容器、未部署、未获得真实 cached tokens、成本或 TTFT。 |

## 可重现验证（Windows / Python 3.11.7）

1. 基线：`python -m pytest -q tests/test_agent_runtime.py --disable-warnings`，21 passed。
2. 修复前添加 HTTP 线程探针：`python -m pytest -q tests/integration/test_upload_api.py -k off_request_loop`，失败：事件循环和校验线程 ID 同为 30208，响应本身为 200。
3. 改后：`python -m pytest -q tests/integration/test_upload_api.py tests/test_agent_runtime.py tests/reliability/test_circuit_breaker_runtime.py tests/reliability/test_rate_limiter_runtime.py --disable-warnings`，86 passed（在添加下项测试之前执行）。
4. `python -m pytest -q -s tests/integration/test_upload_api.py -k independent_slow`，1 passed。两次独立请求各注入 100ms 延迟并抛出校验异常；均返回预期的 400。顺序 0.216s，并发 0.109s。同步屏障验证请求重叠；测试不以易波动的耗时作判据。

## 设计取舍与待验收项

此改动是事件循环隔离，不是异步数据库迁移。文件大小上限、鉴权依赖、租户查重、事务及响应契约保留。线程池是共享的；大量慢上传仍可能使其饱和，客户端断连也不能保证撤销已经开始的同步事务。不能据本次实验报告生产吞吐量或 P95。

后续优先在明确不会返回财务结论的普通对话分支测量原生流和取消，再验证有权限边界的工具往返与结构化输出；故障恢复须在独立 Redis/PostgreSQL 中测试。完整基线、前端端到端、依赖/迁移兼容性、付费模型、Judge 校准和新增平台均未验收。没有证据支持此时增加 broker、向量库或追踪平台。
