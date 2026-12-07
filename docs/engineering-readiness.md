# 工程能力验证记录：首个可独立验收的 P0 切片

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
