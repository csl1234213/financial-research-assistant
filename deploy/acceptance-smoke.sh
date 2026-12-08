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
