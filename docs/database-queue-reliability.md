# P0-08: isolated PostgreSQL and Redis acceptance

Baseline: 41fac4da0c5b667f19dd0afa209bc2ac32057d40. On Windows both Docker engine endpoints were unavailable. No local container or production resource was used. GitHub Actions coverage now starts disposable PostgreSQL 16 and Redis 7 services on runner-assigned ports; no host data mounts. Coverage still uses its original test selection and 85% threshold. The first workflow run failed before creating jobs; mapped port expressions were moved into step context.

## Receipt and execution

Run `python -m pytest -q tests/infrastructure/real_services.py --junitxml=p008-services.xml` with the workflow's isolated loopback endpoints. Missing services fail, rather than switching to SQLite or mocks. CI uploads the JUnit receipt before coverage. Local evidence: four tests collected, Ruff passed, existing `tests/tasks/test_worker_reliability.py` reported 14 passed (not real service acceptance). CI run 48057996916 was queued at the last recorded check.

| Probe | Scope |
|---|---|
| Concurrent claim | Alembic-migrated disposable schema, two simultaneous TaskRepository claims, exactly one winner. |
| Commit before ACK | Real TaskBroker publishes and reads; repository commits terminal state; another TaskWorker reclaims and ACKs; duplicate delivery cannot change the result. Injects the durable boundary, not a real kill or execution of a document handler. |
| Cache | Real Redis SessionCache writes, observes TTL, checks tenant/owner misses, and deletes the exact thread. Does not restart Redis. |
| SQL resource bound | Transaction-local statement_timeout, expected 57014, rollback, successful next query and zero checked-out connections. Not an application-wide timeout deployment. |
| Checkpoint | Two separate interpreters use PostgresSaver to write and read an isolated thread, then test deletion. Does not claim cross-process product session recovery. |

Outstanding: actual worker termination before ACK, normal handler business idempotency, Redis outage/restart, product checkpoint recovery, and full coverage conclusion. The prior coverage failure is separate from threshold compliance; known issues include external qualified PDF, absent environment templates, historical Git object and timeout contract. Do not create dummy evidence or change thresholds to make the job green.

Verified receipt: [run 48057996916](https://github.com/csl1234213/financial-research-assistant/actions/runs/48057996916), head 74fdf42ce0b7e725ed8458eb0f8a94721e4f2d78. Container initialization succeeded and the downloaded `p008-real-services` JUnit artifact records 4 tests, 0 failures, 0 errors and 0 skipped. All four probes in the table ran against service containers. Coverage was still in progress at verification.
