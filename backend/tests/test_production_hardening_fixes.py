from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import logging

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
