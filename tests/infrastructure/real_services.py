"""Explicit acceptance suite; missing real services fail, never fall back."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import redis
from sqlalchemy.exc import DBAPIError

from cache import session
from models.task import TaskStatus, TaskType
from tasks import broker, worker
from tasks.repository import TaskRepository
from tests.formal_ingestion_test_harness import formal  # noqa: F401


@pytest.fixture
def redis_service(monkeypatch):
    url = os.environ["FRA_P008_REDIS_URL"]
    parts = urlsplit(url)
    assert parts.scheme == "redis" and parts.hostname == "127.0.0.1" and parts.path == "/15"
    assert parts.port is not None and parts.port != 6379
    with redis.Redis.from_url(url, decode_responses=True, socket_timeout=2) as client:
        assert client.info("server")["redis_version"].split(".")[0] == "7"
        monkeypatch.setattr(broker, "STREAM_NAME", "p008:" + uuid4().hex)
        yield client
        client.delete(broker.STREAM_NAME)


def test_cache_ttl_and_scope(redis_service, monkeypatch):
    monkeypatch.setattr(session, "get_redis_client", lambda: redis_service)
    monkeypatch.setattr(session, "is_redis_available", lambda: True)
    cache = session.SessionCache()
    thread = "p008-" + uuid4().hex
    assert cache.save_session(thread, {"value": 1}, 1, "request", user_id=2)
    key = cache._key(thread, 1, "request", user_id=2)
    assert 0 < redis_service.ttl(key) <= session.SESSION_TTL
    assert cache.get_session(thread, 1, "request", user_id=2) == {"value": 1}
    assert cache.get_session(thread, 1, "request", user_id=3) is None
    assert cache.get_session(thread, 2, "request", user_id=2) is None
    assert cache.delete_thread(thread, 1, user_id=2).successful
    assert not redis_service.exists(key)


@pytest.mark.parametrize("formal", ["postgresql"], indirect=True)
def test_concurrent_claim_and_commit_before_ack(formal, redis_service, monkeypatch):  # noqa: F811
    engine, _, factory = formal
    with engine.connect() as connection:
        assert connection.exec_driver_sql("SHOW server_version_num").scalar().startswith("16")
    with factory() as db:
        task_id = TaskRepository(db).create_task(TaskType.AGENT_TASK, {}, 1, 2).public_id
    start = Barrier(2)

    def claim():
        with factory() as db:
            start.wait(timeout=5)
            return TaskRepository(db).claim_task(task_id) is not None

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: claim(), range(2))) == [False, True]
    queue = broker.TaskBroker()
    queue._redis, queue._enabled = redis_service, True
    queue.set_consumer_name("original")
    assert queue.publish_task(task_id, 1, TaskType.AGENT_TASK.value)
    abandoned = queue.consume_task(timeout=1)
    assert abandoned["task_id"] == task_id
    with factory() as db:
        TaskRepository(db).update_task(task_id, status=TaskStatus.SUCCESS, result={"durable": True})
    # Reproduce the durable state at the crash boundary without pretending
    # that this is a process-kill or real business handler test.
    monkeypatch.setattr(worker, "get_broker", lambda: queue)
    monkeypatch.setattr(worker, "get_task_repository", lambda: TaskRepository(factory()))
    monkeypatch.setattr(worker, "PENDING_RECLAIM_MIN_IDLE_MS", 0)
    consumer = worker.TaskWorker()
    consumer._process_next_task()
    assert redis_service.xpending(broker.STREAM_NAME, broker.CONSUMER_GROUP)["pending"] == 0
    assert queue.publish_task(task_id, 1, TaskType.AGENT_TASK.value)
    consumer._process_next_task()
    assert redis_service.xpending(broker.STREAM_NAME, broker.CONSUMER_GROUP)["pending"] == 0
    with factory() as db:
        assert TaskRepository(db).get_task(task_id).result == {"durable": True}


@pytest.mark.parametrize("formal", ["postgresql"], indirect=True)
def test_statement_timeout_rolls_back_and_returns_connection(formal):  # noqa: F811
    engine, _, _ = formal
    with engine.connect() as conn:
        before = conn.exec_driver_sql("SHOW statement_timeout").scalar()
        conn.rollback()
        with pytest.raises(DBAPIError) as raised, conn.begin():
            conn.exec_driver_sql("SET LOCAL statement_timeout = '50ms'")
            conn.exec_driver_sql("SELECT pg_sleep(1)")
        assert raised.value.orig.sqlstate == "57014"
        assert conn.exec_driver_sql("SHOW statement_timeout").scalar() == before
        assert conn.exec_driver_sql("SELECT 1").scalar() == 1
    assert engine.pool.checkedout() == 0


def test_postgres_checkpoint_cross_process():
    from sqlalchemy.engine import make_url

    url = make_url(os.environ["P23_ISOLATED_POSTGRES_URL"])
    assert url.host == "127.0.0.1" and url.database == "p23_upload_test"
    script = """
import os, sys
from sqlalchemy.engine import make_url
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import StateGraph, START, END
from typing import TypedDict
class State(TypedDict):
    n: int
url = make_url(os.environ['P23_ISOLATED_POSTGRES_URL']).set(drivername='postgresql')
with PostgresSaver.from_conn_string(url.render_as_string(hide_password=False)) as saver:
    saver.setup()
    builder = StateGraph(State)
    builder.add_node('increment', lambda state: {'n': state['n'] + 1})
    builder.add_edge(START, 'increment')
    builder.add_edge('increment', END)
    graph = builder.compile(checkpointer=saver)
    config = {'configurable': {'thread_id': sys.argv[1]}}
    if sys.argv[2] == 'write':
        assert graph.invoke({'n': 4}, config)['n'] == 5
    else:
        assert graph.get_state(config).values['n'] == 5
        assert not graph.get_state({'configurable': {'thread_id': sys.argv[1] + '-other'}}).values
        saver.delete_thread(sys.argv[1])
        assert not graph.get_state(config).values
"""
    thread = "p008-" + uuid4().hex
    for phase in ("write", "read"):
        subprocess.run([sys.executable, "-c", script, thread, phase], check=True, timeout=30)
