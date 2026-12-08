# Docker acceptance (P0-09)

## Final P0 receipts

[48082273961](https://github.com/csl1234213/financial-research-assistant/actions/runs/48082273961)
and [48082364316](https://github.com/csl1234213/financial-research-assistant/actions/runs/48082364316)
passed isolated Compose. Task IDs 3ec166a82fc946c0 and 5104699c09f04961:
authenticated upload 200, cross-tenant 403, worker claim true, task and
document failed, service /ready 200. Document READY and verified answer
NOT_EXECUTED. Old receipts do not establish the terminal error; the probe
now records a bounded classification without exposing exception bodies.

Both Coverage jobs: 3473 passed, 1 failed, 24 skipped, 8 warnings, 88.62%
against 85%. Formal tus replay PASS on real services, including identity,
bad type/tenant/missing binding rejection, Redis restart, duplicate replay,
ACK/Pending, stable checkpoint/artifact and document assertions. The only
failure is the unavailable sealed Git object; do not modify the AST assertion.

Local E5 snapshot loaded offline on CPU. English query and Chinese passage
produced shape (2,384) and norms [1,1]; a fresh ephemeral Chroma collection
accepted the passage vector and returned its ID. Existing index compatibility
and semantic accuracy NOT_EXECUTED. Local Docker and Ollama unavailable.

Default seeding checks for an existing tenant; restart/concurrent seeding
NOT_EXECUTED. Rejected stream identities do not ACK the pending entry
(verified by tus regression); this does not establish poison-message cleanup.
No change to either policy. Worker process kill, product session recovery
and end-to-end verified answer NOT_EXECUTED. Resume with an isolated engine,
approved cached E5 mounted read-only, a supported local Ollama model, and
the original trusted sealed Git object for the release suite.

## P0-09C receipts and blockers

Runs [48081133062](https://github.com/csl1234213/financial-research-assistant/actions/runs/48081133062)
and [48081195151](https://github.com/csl1234213/financial-research-assistant/actions/runs/48081195151):
downloaded Compose artifacts show a successful infrastructure receipt in both
runs (Nginx health OK, Alembic 20261002_10, PostgreSQL/Redis/Chroma read/write).
The product probe FAILED: both upload receipts were empty. Backend log:
`POST /api/v1/auth/register` 500, `Default tenant not found. Run init_db() first.`
The disposable stack now runs seed_defaults after migrations, not create_all.
Registration uses the default tenant; the probe provisions a distinct synthetic
peer tenant before checking cross-tenant access. It reports task success separately
from claim and makes no document READY or verified-answer claim without evidence.
The normal /upload probe takes PROCESS_DOCUMENT. The formal tus path takes
FORMAL_READY_DOCUMENT and is the candidate for the five-stage READY demo; the
two paths are not a combined E2E receipt.

Formal replay retest adds rejected task type, wrong tenant and missing upload
binding cases and checks Redis pending count before/after ACK. Local collection
and lint passed; isolated PG/Redis execution requires the remote result.
Real Worker process termination around persistence and ACK, Chroma restart,
and product-authenticated session restart/delete: NOT_EXECUTED. Previous
P0-08 boundary replay is not a process-kill receipt.

### Model resources

- Embedding: configured intfloat/multilingual-e5-small at
  614241f622f53c4eeff9890bdc4f31cfecc418b3. That local snapshot path exists,
  with a 470,641,600-byte safetensors file and tokenizer/configuration assets.
  File presence is not a load or index-compatibility check. Mount an approved
  verified snapshot into the isolated runtime, retain identical encoder revision
  and normalization, and verify dimensionality (expected 384) before reuse.
- Ollama: loopback 11434 unavailable, so no installed server/model version
  could be verified. Need an approved local text model whose exact tag and digest
  are proven to support streaming, schema and tools (for example a suitable
  Qwen3 tag, subject to verification). Exact download size, license and minimum
  runtime memory for that tag are UNKNOWN; record the manifest and license before
  acquisition. CPU can be used if latency fits the configured deadline; GPU is
  not assumed. No model was downloaded or sent to the CI runner.
- Local Docker engine remains unavailable. Real model tests BLOCKED; approved
  offline assets must be accessible to an isolated running stack, not merely
  present in a host cache.

The shared non-shallow repository still lacks sealed ac968d5…; bounded bundle
discovery did not find a source. A trusted Git object/bundle is required; retain
the original AST check and 85% threshold.

## P0-09B run receipts

[48063114888](https://github.com/csl1234213/financial-research-assistant/actions/runs/48063114888)
and [48063238975](https://github.com/csl1234213/financial-research-assistant/actions/runs/48063238975)
both passed isolated-compose. Downloaded receipts confirm six running services,
backend health through Nginx, migration 20261002_10, actual PostgreSQL/Redis/Chroma
read/write and no loaded model. The job also checked matching runtime image IDs
and the Worker startup message. These receipts did not test /ready or upload.

Latest baseline coverage: 3472 passed, 2 failed, 24 skipped, 8 warnings.
The official report SHA check succeeded and both narrative fixture cases no
longer failed. Remaining: missing sealed Git object (BLOCKED) and tus replay
returning rejected after the real stage run and subprocess promotion (FAILED).
The isolated stream consumer was still requiring process_document even though
the durable row and dispatcher use formal_ready_document. Keep the tenant,
upload binding and exact message-to-DB task-type checks; use the durable task
type in the duplicate replay. Real-service retest is required.

The upload probe now uses a per-project shared uploads volume (same mount path
and runtime UID), separate registered tenants, and checks the document SHA
and persisted Worker owner via PostgreSQL. It records actual /ready HTTP and
task/document state but does not authorize a document READY claim. With no
approved model cache available on the runner, model-dependent E2E is BLOCKED.
No synthetic model was introduced to satisfy this gate.

Use the independent isolated-compose CI job, not the production Compose project.
It runs config → build → up → ps/logs → probes. It mounts no host data, publishes
no host ports and uses an internal network and disposable runner volumes. Backend
and Worker must resolve to the same runtime image ID. The production build gate
and its coverage dependency remain intact.

## Reading the evidence

- A green build step verifies images, not container readiness.
- Successful upstream requests through Nginx verify frontend assets, backend DNS
  and API access; /health remains diagnostic and does not substitute for /ready.
- The receipt includes Alembic revision and actual PostgreSQL, Redis and Chroma
  read/write probes. The Chroma probe supplies an explicit vector, not an embedding
  model or document-to-answer verification. The Worker startup log is not evidence
  of document consumption.
- The legacy formal tus test exercises a separate path on isolated runner
  loopback, with a fresh pytest directory and labeled containers. Linux uses host
  networking only for that test's loopback hook and listener; it does not expose
  the Compose stack. The official report is staged outside the repo only after
  matching the published fixture SHA-256 requirement.

## Troubleshooting

Baseline observations: Windows-only D: assertion stopped the tus test before
any container launch; the runner now verifies an empty new directory under its
pytest temp root. Local Docker Engine was unavailable in P0-08; a successful
GitHub runner check does not imply Windows Docker is healthy. Missing deployment
version templates and contradictory Ollama timeout expectations were reproduced
from baseline CI; tests now check tracked safe templates and the existing
60/45/10/120 timeout contract. No real env file or timeout was changed.

For a failed CI run, download isolated-compose-evidence. If ps shows backend
unhealthy, read its startup log first: Alembic exits before serving HTTP on a
migration or PostgreSQL connection error. If frontend starts but the API proxy
fails, compare Nginx upstream errors with backend logs and test DNS from inside
the disposable network. Diagnose Worker with its startup log and Redis
connection settings, not just container status. Check Chroma with HTTP health
then an explicit collection write/read. If a path fails with EACCES, inspect
container UID and mount ownership before changing permissions. These are
diagnostic procedures, not claims that each fault was injected.

The sealed AST comparison remains mandatory: the local checkout is not
shallow, the object is absent, and the GitHub commit API returned 422. A
trusted original Git object is needed. Do not manufacture a reference snapshot.

## JD evidence levels

| Item | Evidence and limits |
|---|---|
| P0-01 async upload | ASGI and injected blocking validation |
| P0-02 streaming | Native protocol / ASGI transport; bounded social path |
| P0-03 structured tools | Protocol and real fixture-backed tool; no real model |
| P0-04 LangGraph | Executed graph and trace; no real model |
| P0-05 context | HTTP fixture-backed three turns; estimated budget |
| P0-06 retrieval | Deterministic offline ablation; not real model or Chroma quality |
| P0-07 uncertainty | HTTP fault injection with mock upstream |
| P0-08 data and queue | Four CI real-service probes; no actual Worker kill |
| P0-09 Docker | CI smoke plus original full-suite gates; see run results |

Product-level restart, actual process termination around ACK, provider-backed
QA, Chroma/Redis restart persistence and complete upload-to-answer validation
are not inferred from these probes.
