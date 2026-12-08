#!/usr/bin/env bash
set -euo pipefail
# Disposable GitHub runner only; no persistent bind mounts or host ports.
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
dc=(docker compose -f deploy/acceptance.compose.yml)
"${dc[@]}" up -d --no-build --wait --wait-timeout 180
"${dc[@]}" ps -a
"${dc[@]}" exec -T backend python - <<'PY' > compose-receipt.json
import json
import urllib.request
import uuid

import chromadb
import redis
from sqlalchemy import create_engine, text
import os

def fetch(url):
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.read()

health = json.loads(fetch("http://frontend/api/v1/health"))
assert b"<html" in fetch("http://frontend/").lower()
key = "smoke-" + uuid.uuid4().hex
engine = create_engine(os.environ["DATABASE_URL"])
with engine.begin() as conn:
    assert conn.scalar(text("SHOW server_version_num")).startswith("16")
    rev = conn.scalar(text("SELECT version_num FROM alembic_version"))
    conn.execute(text("CREATE TEMP TABLE smoke_probe (value integer)"))
    conn.execute(text("INSERT INTO smoke_probe VALUES (3)"))
    assert conn.scalar(text("SELECT value FROM smoke_probe")) == 3
engine.dispose()
r = redis.Redis(host="redis")
assert r.info("server")["redis_version"].startswith("7.")
r.set(key, "ok", ex=30)
assert r.get(key) == b"ok"
r.delete(key)
c = chromadb.HttpClient(host="chroma", port=8000)
col = c.create_collection(key)
try:
    col.add(ids=["one"], embeddings=[[1., 0.]], documents=["isolated synthetic probe"])
    assert col.get(ids=["one"])["ids"] == ["one"]
finally:
    c.delete_collection(key)
print(json.dumps(dict(proxy_health=health, alembic_revision=rev, postgres_rw=True,
                      redis_rw=True, chroma_rw=True, business_workflow="NOT_EXECUTED")))
PY
backend=$("${dc[@]}" ps -q backend)
worker=$("${dc[@]}" ps -q worker)
test -n "$worker"
test "$(docker inspect -f '{{.Image}}' "$backend")" = "$(docker inspect -f '{{.Image}}' "$worker")"
"${dc[@]}" logs worker | grep -F 'TaskWorker started'
docker cp tests/fixtures/moutai-standard-statements-2025.pdf "$backend:/tmp/fra-acceptance.pdf"
"${dc[@]}" exec -T backend python - <<'PY' > compose-upload.json
import hashlib
import json
import os
import secrets
import time
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

pdf = Path("/tmp/fra-acceptance.pdf").read_bytes()
digest = hashlib.sha256(pdf).hexdigest()
base = "http://frontend/api/v1"
with httpx.Client(base_url=base, timeout=15) as http:
    def register():
        email = f"accept-{secrets.token_hex(8)}@example.com"
        result = http.post("/auth/register", json={
            "email": email,
            "password": secrets.token_urlsafe(24),
        })
        result.raise_for_status()
        return {"Authorization": "Bearer " + result.json()["token"]}, result.json()["id"]

    owner, _ = register()
    other, peer_id = register()
    # Registration places users in the default tenant. Provision a second
    # synthetic tenant only in the disposable database to test tenant isolation.
    from models.tenant import Tenant
    from models.user import User
    from sqlalchemy.orm import Session
    from storage.database import _import_models

    _import_models()
    engine = create_engine(os.environ["DATABASE_URL"])
    with Session(engine) as db, db.begin():
        tenant = Tenant(name="Acceptance peer", slug="acceptance-" + secrets.token_hex(8))
        db.add(tenant)
        db.flush()
        db.get(User, peer_id).tenant_id = tenant.id
    response = http.post("/upload", headers=owner, files={"file": ("fixture.pdf", pdf, "application/pdf")})
    response.raise_for_status()
    task = response.json()
    path = "/tasks/" + task["task_id"]
    assert http.get(path, headers=other).status_code == 403
    row = None
    for _ in range(70):
        with engine.connect() as connection:
            row = connection.execute(text("""
                SELECT t.status, t.worker_id, d.content_sha256, d.status AS document_status
                FROM tasks t JOIN documents d ON d.id=:doc AND d.tenant_id=t.tenant_id
                WHERE t.public_id=:task
            """), {"doc": task["document_id"], "task": task["task_id"]}).mappings().one()
        if row["worker_id"] and row["status"] in {"success", "failed"}:
            break
        time.sleep(1)
    assert row["content_sha256"] == digest
    ready = http.get("/ready")
    terminal = http.get(path, headers=owner)
    terminal.raise_for_status()
    error = str(terminal.json().get("error") or "").lower()
    error_kind = ("embedding_resource" if any(word in error for word in ("huggingface", "offline mode",
                  "embedding model")) else "unclassified" if error else None)
    print(json.dumps({"upload_status": response.status_code, "upload_accepted": True,
                      "task_id": task["task_id"], "document_id": task["document_id"],
                      "worker_claimed": bool(row["worker_id"]),
                      "processing_succeeded": row["status"] == "success",
                      "processing_timed_out": row["status"] not in {"success", "failed"},
                      "document_ready": "NOT_EXECUTED",
                      "verified_answer": "NOT_EXECUTED",
                      "task_status": row["status"], "document_status": row["document_status"],
                      "task_error_kind": error_kind,
                      "pdf_sha256": digest, "peer_tenant_status": 403, "ready_http": ready.status_code,
                      "path": "PROCESS_DOCUMENT"}))
    assert row["worker_id"], "No persisted Worker claim before probe deadline"
PY
