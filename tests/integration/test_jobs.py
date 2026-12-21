from __future__ import annotations

import os
import secrets
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bankbot.api.app import create_app
from bankbot.application.integrations import add_webhook
from bankbot.application.scheduler import configured_schedules, tick
from bankbot.application.tasks import registry
from bankbot.context import AppContext
from bankbot.errors import UserError
from bankbot.infrastructure.queue.redis_queue import run_worker
from tests import samples
from tests.conftest import make_config

pytestmark = pytest.mark.db


def test_scheduler_and_inline(tmp_path: Path, db_env, clean_db):
    ctx = AppContext(make_config(tmp_path, db_env=db_env))
    try:
        assert {s["task"] for s in configured_schedules(ctx.config)} <= registry.tasks.keys()
        assert not tick(ctx).errors
        assert ctx.job_repository.list_schedules()
        job = ctx.jobs.enqueue("matching.run")
        assert ctx.job_repository.get(job.id)["status"] == "succeeded"
        with pytest.raises(UserError, match="multiempresa"):
            add_webhook(ctx, name="test", url="https://example.org", company_ruc="00000000000")
    finally:
        ctx.close()


@pytest.mark.redis
def test_cycle_redis(tmp_path: Path, db_env, clean_db):
    url = os.environ.get("BANKBOT_TEST_REDIS_URL")
    if not url:
        if os.environ.get("BANKBOT_TEST_REDIS_REQUIRED") == "true":
            pytest.fail("Falta BANKBOT_TEST_REDIS_URL")
        pytest.skip("Sin Redis de pruebas")
    ns = "bankbot_test_" + secrets.token_hex(8)
    config = make_config(
        tmp_path,
        {"BANKBOT_REDIS_URL": url, "BANKBOT_QUEUE_NAMESPACE": ns, "BANKBOT_RUN_BACKUP": "false"},
        db_env,
    )
    ctx = AppContext(config)
    worker = AppContext(config)
    samples.bcp_xlsx(tmp_path / "inbox" / "test.xlsx")
    stop = threading.Event()
    thread = threading.Thread(
        target=run_worker,
        args=(worker.queue,),
        kwargs={"queues": ["ingest"], "threads": 1, "logger": worker.logger, "stop_event": stop},
        daemon=True,
    )
    try:
        with TestClient(create_app(ctx), base_url="https://bankbot.test") as client:
            key, _ = ctx.users.create_api_key(name="test", scope="write", created_by="test")
            headers = {"x-api-key": key}
            assert client.get("/readyz").status_code == 200
            first = client.post("/api/v1/runs", headers=headers)
            assert first.status_code == 202
            job_id = first.json()["job_id"]
            again = client.post("/api/v1/runs", headers=headers)
            assert again.json() == {"job_id": job_id, "created": False}
            path = f"/api/v1/jobs/{job_id}"
            assert client.get(path).status_code == 401
            assert client.get(path, headers=headers).json()["status"] == "queued"
            thread.start()
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                job = client.get(path, headers=headers).json()
                if job["status"] not in {"queued", "running"}:
                    break
                time.sleep(0.2)
            assert job["status"] == "succeeded", ctx.job_repository.get(job_id)
            assert job["attempts"] == 1
            assert len(ctx.repository.list_bot_runs(10)) == 1
            assert len(ctx.repository.list_statements()) == 1
    finally:
        stop.set()
        if thread.ident:
            thread.join(timeout=10)
        keys = list(worker.redis.scan_iter(match=f"{ns}:*"))
        if keys:
            worker.redis.delete(*keys)
        worker.close()
        ctx.close()
