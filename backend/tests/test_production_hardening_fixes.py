from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import logging

import pytest
from starlette.requests import Request

from app.contracts.wfm import (
    SolverAvailabilityItem,
    SolverEmployeeItem,
    SolverInputDTO,
    SolverRequirementItem,
    SolverRoleItem,
    SolverShiftItem,
)
from app.main import get_client_ip
from app.services import push_service
from app.services.solver import solve_to_dto
from app.workers import wfm_analytics_worker


def _make_request(headers: dict[str, str], client_host: str = "172.19.0.1") -> Request:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/auth/me",
        "headers": raw_headers,
        "client": (client_host, 12345),
    }
    return Request(scope)


class TestClientIpAndNginxConfig:
    def test_get_client_ip_prefers_public_x_forwarded_for_when_x_real_ip_is_private(self):
        req = _make_request(
            {
                "X-Real-IP": "172.19.0.1",
                "X-Forwarded-For": "8.8.8.8, 172.19.0.1",
            }
        )
        assert get_client_ip(req) == "8.8.8.8"

    def test_get_client_ip_returns_public_x_real_ip(self):
        req = _make_request(
            {
                "X-Real-IP": "1.1.1.1",
                "X-Forwarded-For": "8.8.8.8, 172.19.0.1",
            }
        )
        assert get_client_ip(req) == "1.1.1.1"

    def test_get_client_ip_falls_back_to_private_real_ip_or_client_host(self):
        req = _make_request({"X-Real-IP": "172.19.0.1"})
        assert get_client_ip(req) == "172.19.0.1"

        req_empty = _make_request({}, client_host="10.0.0.5")
        assert get_client_ip(req_empty) == "10.0.0.5"

    def test_nginx_conf_resolves_real_ip_and_exempts_auth_me_from_login_limit(self):
        repo_root = Path(__file__).resolve().parents[2]
        nginx_conf = (repo_root / "nginx" / "nginx.conf").read_text(encoding="utf-8")

        assert "set_real_ip_from 172.16.0.0/12;" in nginx_conf
        assert "real_ip_header X-Real-IP;" in nginx_conf
        assert "zone=auth_refresh_limit:" in nginx_conf

        # location = /auth/token must keep strict auth_limit
        assert "location = /auth/token {" in nginx_conf
        token_block = nginx_conf.split("location = /auth/token {", 1)[1].split("}", 1)[0]
        assert "limit_req zone=auth_limit" in token_block

        # generic location /auth must NOT apply limit_req (protects GET /auth/me)
        assert "location /auth {" in nginx_conf
        generic_auth_block = nginx_conf.split("location /auth {", 1)[1].split("}", 1)[0]
        assert "limit_req" not in generic_auth_block


class TestPushTokenMaskingAndCleanup:
    def test_mask_fcm_token_hides_middle(self):
        raw = "dgNOhXi-1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZ-end999"
        masked = push_service._mask_fcm_token(raw)
        assert masked == "dgNOhXi-12...end999"
        assert raw not in masked
        assert push_service._mask_fcm_token("short") == "***"

    def test_send_push_cleans_permanent_errors_and_masks_tokens(self, caplog):
        class FakeUnregisteredError(Exception):
            code = "UNREGISTERED"

        class FakeThirdPartyAuthError(Exception):
            pass

        class FakeInvalidArgumentError(Exception):
            pass

        t1 = "unreg_token_1234567890_abcdef123456"
        t2 = "webpush_denied_1234567890_ghijkl123456"
        t3 = "invalid_arg_1234567890_mnopqr123456"
        t4 = "generic_webpush_msg_1234567890_stuvwx"

        fake_responses = [
            SimpleNamespace(success=False, exception=FakeUnregisteredError("Not registered")),
            SimpleNamespace(
                success=False,
                exception=FakeThirdPartyAuthError("Permission denied by the third party webpush service."),
            ),
            SimpleNamespace(success=False, exception=FakeInvalidArgumentError("Invalid argument.")),
            SimpleNamespace(
                success=False,
                exception=RuntimeError("Permission denied by the third party webpush service."),
            ),
        ]
        fake_batch = SimpleNamespace(success_count=0, failure_count=4, responses=fake_responses)

        with (
            patch.object(push_service, "_ensure_firebase_initialized", return_value=True),
            patch.object(push_service.messaging, "send_each_for_multicast", return_value=fake_batch),
            patch.object(push_service, "_remove_stale_tokens") as mock_remove,
            patch.object(push_service, "log_event"),
            caplog.at_level(logging.WARNING),
        ):
            push_service.send_push_to_tokens(
                [t1, t2, t3, t4],
                title="Test",
                body="Body",
                session=MagicMock(),
            )

        mock_remove.assert_called_once()
        removed = mock_remove.call_args.args[0]
        assert removed == [t1, t2, t3, t4]

        log_text = caplog.text
        for raw_token in (t1, t2, t3, t4):
            assert raw_token not in log_text
            assert push_service._mask_fcm_token(raw_token) in log_text


class TestSolverOverTargetDeduplication:
    def test_over_target_warning_emitted_once_per_employee_and_month(self):
        # Employee already at 112h / 115h target; assigned 2 shifts of 7.5h in the same month (127h total)
        payload = SolverInputDTO(
            tenant_id=1,
            start_date="2027-01-04",
            end_date="2027-01-05",
            save=False,
            roles=[SolverRoleItem(id=1, name="Kasjer")],
            shifts=[SolverShiftItem(id=1, name="Poranna", start_time="08:00", end_time="15:30")],
            employees=[
                SolverEmployeeItem(
                    id="emp-1",
                    full_name="Kateryna Test",
                    role_ids=[1],
                    target_hours_per_month=115.0,
                    worked_or_scheduled_hours=112.0,
                    monthly_hours_by_month={"2027-01": 112.0},
                )
            ],
            requirements=[
                SolverRequirementItem(date="2027-01-04", shift_def_id=1, role_id=1, min_count=1),
                SolverRequirementItem(date="2027-01-05", shift_def_id=1, role_id=1, min_count=1),
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="emp-1", date="2027-01-04", shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="emp-1", date="2027-01-05", shift_def_id=1, status="AVAILABLE"),
            ],
        )

        result = solve_to_dto(payload)
        assert result.status == "success"
        assert result.count == 2

        ot_decisions = [d for d in result.decisions if d.category == "OVER_TARGET_WARNING"]
        assert len(ot_decisions) == 1
        assert "Kateryna Test" in ot_decisions[0].message
        assert "2027-01" in ot_decisions[0].message

        ot_warnings = [
            w for w in result.warnings if isinstance(w, dict) and w.get("category") == "OVER_TARGET_WARNING"
        ]
        assert len(ot_warnings) == 1


class TestWfmAnalyticsWorkerControls:
    def test_use_async_analytics_worker_override(self, monkeypatch):
        monkeypatch.setenv("USE_ASYNC_WORKER", "true")
        monkeypatch.setenv("USE_ASYNC_ANALYTICS_WORKER", "false")
        assert wfm_analytics_worker.use_async_analytics_worker() is False

        monkeypatch.setenv("USE_ASYNC_ANALYTICS_WORKER", "true")
        assert wfm_analytics_worker.use_async_analytics_worker() is True

        monkeypatch.delenv("USE_ASYNC_ANALYTICS_WORKER", raising=False)
        assert wfm_analytics_worker.use_async_analytics_worker() is True

    def test_analytics_ttl_cache_coalesces_and_invalidates(self, monkeypatch):
        wfm_analytics_worker.invalidate_wfm_analytics_cache()
        monkeypatch.setenv("USE_ASYNC_ANALYTICS_WORKER", "false")
        monkeypatch.setenv("WFM_ANALYTICS_CACHE_TTL_SEC", "60")

        calls = {"count": 0}

        def fake_exec(**kwargs):
            calls["count"] += 1
            return {"status": "ok", "seq": calls["count"]}

        with patch.object(wfm_analytics_worker, "execute_wfm_analytics_sync", side_effect=fake_exec):
            r1 = wfm_analytics_worker.run_wfm_analytics_job(
                start_date=date(2027, 1, 4),
                end_date=date(2027, 1, 10),
                tenant_id=1,
            )
            r2 = wfm_analytics_worker.run_wfm_analytics_job(
                start_date=date(2027, 1, 4),
                end_date=date(2027, 1, 10),
                tenant_id=1,
            )
            assert r1["seq"] == 1
            assert r2["seq"] == 1
            assert calls["count"] == 1

            # Mutating returned dict must not corrupt cache
            r1["seq"] = 999
            r3 = wfm_analytics_worker.run_wfm_analytics_job(
                start_date=date(2027, 1, 4),
                end_date=date(2027, 1, 10),
                tenant_id=1,
            )
            assert r3["seq"] == 1
            assert calls["count"] == 1

            # Invalidating tenant 2 leaves tenant 1 cached
            wfm_analytics_worker.invalidate_wfm_analytics_cache(tenant_id=2)
            r4 = wfm_analytics_worker.run_wfm_analytics_job(
                start_date=date(2027, 1, 4),
                end_date=date(2027, 1, 10),
                tenant_id=1,
            )
            assert r4["seq"] == 1
            assert calls["count"] == 1

            # Invalidating tenant 1 forces recompute
            wfm_analytics_worker.invalidate_wfm_analytics_cache(tenant_id=1)
            r5 = wfm_analytics_worker.run_wfm_analytics_job(
                start_date=date(2027, 1, 4),
                end_date=date(2027, 1, 10),
                tenant_id=1,
            )
            assert r5["seq"] == 2
            assert calls["count"] == 2

        wfm_analytics_worker.invalidate_wfm_analytics_cache()


class TestRamDiskAndPipelineContracts:
    def test_importing_main_with_async_worker_does_not_load_ortools_or_pandas(self):
        import os
        import subprocess
        import sys

        repo_root = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{repo_root / 'backend'}"
        env["USE_ASYNC_WORKER"] = "true"
        env["APP_ENV"] = "development"
        env["TESTING"] = "true"
        env.setdefault("JWT_SECRET_KEY", "a" * 32)
        env.setdefault("MANAGER_REGISTRATION_PIN", "12345678")

        check_code = (
            "import sys; "
            "import backend.app.main; "
            "loaded = [m for m in ('ortools', 'pandas') if m in sys.modules]; "
            "assert not loaded, f'Unexpected heavy modules loaded: {loaded}'; "
            "print('LAZY_IMPORT_OK')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", check_code],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
        assert "LAZY_IMPORT_OK" in proc.stdout

    def test_requirements_slimmed_for_api_and_worker(self):
        repo_root = Path(__file__).resolve().parents[2]
        req_dir = repo_root / "backend" / "requirements"
        base_lines = [
            line.strip().lower()
            for line in (req_dir / "base.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        worker_lines = [
            line.strip().lower()
            for line in (req_dir / "worker.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

        assert "psycopg[binary]" in base_lines
        assert "psycopg2-binary" not in base_lines
        assert "asyncpg" not in base_lines

        assert "-r base.txt" not in worker_lines
        for forbidden in ("sqlmodel", "alembic", "psycopg2-binary", "psycopg[binary]", "sqlalchemy"):
            assert forbidden not in worker_lines
        for required in ("pydantic", "aio-pika", "ortools", "python-dateutil>=2.8.2,<3.0.0"):
            assert required in worker_lines

    def test_postgres_url_normalization_uses_psycopg3(self, monkeypatch):
        repo_root = Path(__file__).resolve().parents[2]
        env_py = (repo_root / "backend" / "alembic" / "env.py").read_text(encoding="utf-8")
        db_py = (repo_root / "backend" / "app" / "database.py").read_text(encoding="utf-8")
        for content in (env_py, db_py):
            assert 'replace("postgres://", "postgresql+psycopg://", 1)' in content
            assert 'replace("postgresql://", "postgresql+psycopg://", 1)' in content

        import importlib.util

        def _normalize_with_same_logic(url: str) -> str:
            if url.startswith("postgres://"):
                return url.replace("postgres://", "postgresql+psycopg://", 1)
            if url.startswith("postgresql://"):
                return url.replace("postgresql://", "postgresql+psycopg://", 1)
            return url

        assert _normalize_with_same_logic("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
        assert _normalize_with_same_logic("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
        assert _normalize_with_same_logic("postgresql+psycopg2://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"
        assert _normalize_with_same_logic("sqlite:///./planner.db") == "sqlite:///./planner.db"

    def test_dockerfile_multistage_and_dockerignore(self):
        repo_root = Path(__file__).resolve().parents[2]
        dockerfile = (repo_root / "backend" / "Dockerfile").read_text(encoding="utf-8")
        stages = dockerfile.split("\nFROM ")
        assert len(stages) >= 2, "Expected multi-stage backend/Dockerfile"
        runtime_stage = stages[-1]
        assert "gcc" not in runtime_stage
        assert "COPY --from=builder /opt/venv /opt/venv" in runtime_stage

        dockerignore = (repo_root / "backend" / ".dockerignore").read_text(encoding="utf-8")
        for entry in ("tests/", "*.db", "logs/", "__pycache__/", ".pytest_cache/"):
            assert entry in dockerignore

    def test_jenkinsfile_nginx_and_compose_memory_optimizations(self):
        repo_root = Path(__file__).resolve().parents[2]
        jenkinsfile = (repo_root / "Jenkinsfile").read_text(encoding="utf-8")
        assert "buildDiscarder(logRotator(numToKeepStr: '10', artifactNumToKeepStr: '5'))" in jenkinsfile
        assert "disableConcurrentBuilds()" in jenkinsfile
        assert "KEEP_DEV_ALIVE" in jenkinsfile
        assert "ENABLE_RABBIT_MANAGEMENT" in jenkinsfile
        assert "20-memory.conf" in jenkinsfile
        assert "256MiB" in jenkinsfile
        assert "224MiB" in jenkinsfile
        assert "timeout 45s docker exec plannerv2-backend-dev python -m app.workers.smoke_check --mode=backend-e2e" in jenkinsfile
        assert "timeout 45s docker exec plannerv2-backend python -m app.workers.smoke_check --mode=backend-e2e" in jenkinsfile
        assert "postgres:15" in jenkinsfile
        assert "postgres:15-alpine" not in jenkinsfile
        assert "RABBITMQ_VM_MEMORY_HIGH_WATERMARK" not in jenkinsfile
        assert "parallel {" not in jenkinsfile

        nginx_conf = (repo_root / "nginx" / "nginx.conf").read_text(encoding="utf-8")
        assert "worker_processes 1;" in nginx_conf
        assert "zone=auth_limit:2m" in nginx_conf
        assert "zone=auth_refresh_limit:2m" in nginx_conf

        compose = (repo_root / "docker-compose.yml").read_text(encoding="utf-8")
        assert "image: postgres:15\n" in compose or "image: postgres:15\r\n" in compose
        assert "postgres:15-alpine" not in compose
        assert "work_mem=2MB" in compose
        assert "maintenance_work_mem=32MB" in compose

    @pytest.mark.asyncio
    async def test_amqp_dispatch_times_out_when_publish_blocks(self, monkeypatch):
        import asyncio
        import sys
        import types
        from app.workers import solver_worker
        from app.workers.smoke_check import build_smoke_solver_input

        class _BlockedExchange:
            async def publish(self, *_args, **_kwargs):
                await asyncio.sleep(60)

        class _FakeQueue:
            name = "amq.gen-reply"

        class _FakeChannel:
            default_exchange = _BlockedExchange()

            async def set_qos(self, prefetch_count=1):
                pass

            async def declare_queue(self, *args, **kwargs):
                return _FakeQueue()

        class _FakeConn:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def channel(self):
                return _FakeChannel()

        async def _fake_connect(_url):
            return _FakeConn()

        fake_aio_pika = types.SimpleNamespace(
            connect_robust=_fake_connect,
            DeliveryMode=types.SimpleNamespace(PERSISTENT=2),
            Message=lambda **kwargs: kwargs,
        )
        monkeypatch.setitem(sys.modules, "aio_pika", fake_aio_pika)

        payload = build_smoke_solver_input()
        with pytest.raises(asyncio.TimeoutError):
            await solver_worker._dispatch_solver_payload_amqp(payload, timeout_sec=0.1)

    def test_sync_db_auth_and_export_handlers_do_not_block_event_loop(self):
        import inspect
        from app import auth_utils
        from app.routers import manager as manager_router

        assert not inspect.iscoroutinefunction(auth_utils.verify_user_token)
        assert not inspect.iscoroutinefunction(auth_utils.get_current_superadmin)
        assert not inspect.iscoroutinefunction(manager_router._resolve_export_manager)
        for fn in (
            manager_router.export_attendance_pdf,
            manager_router.export_schedule_pdf,
            manager_router.export_monthly_payroll_csv,
            manager_router.export_monthly_payroll_pdf,
            manager_router.export_haccp_pdf,
        ):
            assert not inspect.iscoroutinefunction(fn), f"{fn.__name__} must be sync def"

        repo_root = Path(__file__).resolve().parents[2]
        jenkinsfile = (repo_root / "Jenkinsfile").read_text(encoding="utf-8")
        assert 'DB_POOL_SIZE="2"' not in jenkinsfile
        assert 'DB_MAX_OVERFLOW="2"' not in jenkinsfile
        assert 'DB_POOL_SIZE="5"' in jenkinsfile
        assert 'DB_MAX_OVERFLOW="5"' in jenkinsfile
        assert 'DB_MAX_OVERFLOW="10"' in jenkinsfile
