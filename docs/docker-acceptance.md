# Docker acceptance (P0-09)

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
