# 工程能力验证记录：首个可独立验收的 P0 切片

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
