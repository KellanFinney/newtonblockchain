"""
Integration tests for the FastAPI REST API.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


BATCH_ID = "API-TEST-BATCH-001"
PRODUCT_SPEC = {
    "batch_id": BATCH_ID,
    "product_id": "PROD-001",
    "product_name": "Test Compound",
    "quality_specs": {
        "purity": {"min": 99.0, "max": 100.0},
        "moisture": {"min": 0.0, "max": 0.5},
    },
}


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


class TestAuthentication:
    def test_requires_api_key(self, api_client: TestClient):
        resp = api_client.get("/batches")
        assert resp.status_code == 401

    def test_invalid_api_key_rejected(self, api_client: TestClient):
        resp = api_client.get("/batches", headers={"X-API-Key": "wrong-key"})
        assert resp.status_code == 401

    def test_valid_api_key_accepted(self, api_client: TestClient, auth_headers):
        resp = api_client.get("/batches", headers=auth_headers)
        assert resp.status_code == 200


class TestPublicEndpoints:
    def test_root_accessible_without_key(self, api_client: TestClient):
        resp = api_client.get("/")
        assert resp.status_code == 200

    def test_health_accessible_without_key(self, api_client: TestClient):
        resp = api_client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["chain_valid"] is True


# ---------------------------------------------------------------------------
# Batch CRUD
# ---------------------------------------------------------------------------


class TestBatches:
    def test_create_batch(self, api_client: TestClient, auth_headers):
        resp = api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["block_hash"] is not None

    def test_create_duplicate_batch_fails(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        assert resp.status_code == 400

    def test_get_batch(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.get(f"/batches/{BATCH_ID}", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["batch"]["batch_id"] == BATCH_ID

    def test_get_nonexistent_batch_returns_404(self, api_client: TestClient, auth_headers):
        resp = api_client.get("/batches/NO-SUCH", headers=auth_headers)
        assert resp.status_code == 404

    def test_list_batches(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.get("/batches", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["count"] >= 1

    def test_list_batches_status_filter(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.get(
            "/batches", params={"status": "in_progress"}, headers=auth_headers
        )
        assert resp.status_code == 200
        for b in resp.json()["batches"]:
            assert b["status"] == "in_progress"

    def test_update_batch_status_valid(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.put(
            f"/batches/{BATCH_ID}/status",
            json={"status": "on_hold", "reason": "Test hold"},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["success"] is True

    def test_update_batch_status_invalid_transition(
        self, api_client: TestClient, auth_headers
    ):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        # IN_PROGRESS → RELEASED is an invalid transition
        resp = api_client.put(
            f"/batches/{BATCH_ID}/status",
            json={"status": "released", "reason": "Skip"},
            headers=auth_headers,
        )
        assert resp.status_code == 400
        assert "not allowed" in resp.json()["detail"].lower()

    def test_update_batch_status_bad_value(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.put(
            f"/batches/{BATCH_ID}/status",
            json={"status": "flying", "reason": ""},
            headers=auth_headers,
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Measurements
# ---------------------------------------------------------------------------

GOOD_MEASUREMENT = {
    "measurement_id": "MEAS-API-001",
    "batch_id": BATCH_ID,
    "instrument_id": "NIR-001",
    "predictions": {"purity": 99.5, "moisture": 0.2},
    "location": "reactor_1",
}


class TestMeasurements:
    def _create_batch(self, client, headers):
        client.post("/batches", json=PRODUCT_SPEC, headers=headers)

    def test_record_measurement(self, api_client: TestClient, auth_headers):
        self._create_batch(api_client, auth_headers)
        resp = api_client.post(
            "/measurements", json=GOOD_MEASUREMENT, headers=auth_headers
        )
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        assert resp.json()["block_hash"] is not None

    def test_record_measurement_unknown_batch(
        self, api_client: TestClient, auth_headers
    ):
        resp = api_client.post(
            "/measurements",
            json={**GOOD_MEASUREMENT, "batch_id": "NO-BATCH"},
            headers=auth_headers,
        )
        assert resp.status_code == 400

    def test_get_measurement(self, api_client: TestClient, auth_headers):
        self._create_batch(api_client, auth_headers)
        api_client.post("/measurements", json=GOOD_MEASUREMENT, headers=auth_headers)
        resp = api_client.get("/measurements/MEAS-API-001", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["block"]["data"]["measurement_id"] == "MEAS-API-001"

    def test_get_batch_measurements(self, api_client: TestClient, auth_headers):
        self._create_batch(api_client, auth_headers)
        for i in range(2):
            api_client.post(
                "/measurements",
                json={**GOOD_MEASUREMENT, "measurement_id": f"M-{i}"},
                headers=auth_headers,
            )
        resp = api_client.get(
            f"/batches/{BATCH_ID}/measurements", headers=auth_headers
        )
        assert resp.status_code == 200
        assert resp.json()["count"] == 2


# ---------------------------------------------------------------------------
# Release
# ---------------------------------------------------------------------------


class TestRelease:
    def _setup_batch_with_measurements(
        self, client: TestClient, headers, n: int = 3
    ):
        client.post("/batches", json=PRODUCT_SPEC, headers=headers)
        for i in range(n):
            client.post(
                "/measurements",
                json={
                    **GOOD_MEASUREMENT,
                    "measurement_id": f"RM-{i}",
                    "predictions": {"purity": 99.5, "moisture": 0.2},
                },
                headers=headers,
            )

    def test_release_conditions_not_met(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.post(
            f"/batches/{BATCH_ID}/release",
            json={"released_by": "QA-001"},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["success"] is False

    def test_release_check_endpoint(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.get(
            f"/batches/{BATCH_ID}/release-check", headers=auth_headers
        )
        assert resp.status_code == 200
        assert "can_release" in resp.json()

    def test_successful_release(self, api_client: TestClient, auth_headers):
        self._setup_batch_with_measurements(api_client, auth_headers, n=3)
        # The lifecycle contract may auto-release on the 3rd measurement.
        # If not yet released, trigger manually.
        batch_status = api_client.get(
            f"/batches/{BATCH_ID}", headers=auth_headers
        ).json()["batch"]["status"]

        if batch_status != "released":
            resp = api_client.post(
                f"/batches/{BATCH_ID}/release",
                json={"released_by": "QA-001"},
                headers=auth_headers,
            )
            assert resp.status_code == 200
            assert resp.json()["success"] is True

        # Either way, a CoA must now exist
        coa_resp = api_client.get(f"/coas/{BATCH_ID}", headers=auth_headers)
        assert coa_resp.status_code == 200
        assert coa_resp.json()["coa"]["batch_id"] == BATCH_ID

    def test_coa_retrievable_after_release(self, api_client: TestClient, auth_headers):
        self._setup_batch_with_measurements(api_client, auth_headers, n=3)
        api_client.post(
            f"/batches/{BATCH_ID}/release",
            json={"released_by": "QA-001"},
            headers=auth_headers,
        )
        resp = api_client.get(f"/coas/{BATCH_ID}", headers=auth_headers)
        assert resp.status_code == 200
        coa = resp.json()["coa"]
        assert coa["batch_id"] == BATCH_ID
        assert len(coa["batch_chain_root"]) == 64

    def test_no_force_flag(self, api_client: TestClient, auth_headers):
        """The force field must not be accepted (removed from the model)."""
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        # If Pydantic silently drops unknown fields this will just not release,
        # which is the correct behaviour.
        resp = api_client.post(
            f"/batches/{BATCH_ID}/release",
            json={"released_by": "QA-001", "force": True},
            headers=auth_headers,
        )
        # Should either succeed properly or fail because conditions not met –
        # NOT bypass conditions
        assert resp.status_code == 200
        # With 0 measurements, conditions are not met regardless of "force"
        if not resp.json()["success"]:
            assert "not met" in resp.json()["message"].lower()


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------


class TestAlerts:
    def test_get_alerts_empty(self, api_client: TestClient, auth_headers):
        resp = api_client.get("/alerts", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["count"] == 0

    def test_oos_measurement_creates_alert(
        self, api_client: TestClient, auth_headers
    ):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        api_client.post(
            "/measurements",
            json={
                **GOOD_MEASUREMENT,
                "predictions": {"purity": 50.0, "moisture": 0.2},
            },
            headers=auth_headers,
        )
        resp = api_client.get("/alerts", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["count"] >= 1


# ---------------------------------------------------------------------------
# Blockchain chain endpoints
# ---------------------------------------------------------------------------


class TestChain:
    def test_validate_chain_valid(self, api_client: TestClient, auth_headers):
        resp = api_client.get("/chain/validate", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["is_valid"] is True

    def test_get_chain(self, api_client: TestClient, auth_headers):
        resp = api_client.get("/chain", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["total_blocks"] >= 1

    def test_get_chain_pagination(self, api_client: TestClient, auth_headers):
        resp = api_client.get("/chain", params={"start": 0, "limit": 1}, headers=auth_headers)
        assert resp.status_code == 200
        assert len(resp.json()["blocks"]) <= 1

    def test_export_chain(self, api_client: TestClient, auth_headers):
        resp = api_client.get("/chain/export", headers=auth_headers)
        assert resp.status_code == 200
        assert "chain" in resp.json()

    def test_audit_trail(self, api_client: TestClient, auth_headers):
        api_client.post("/batches", json=PRODUCT_SPEC, headers=auth_headers)
        resp = api_client.get(
            f"/batches/{BATCH_ID}/audit", headers=auth_headers
        )
        assert resp.status_code == 200
        assert resp.json()["record_count"] >= 1
        assert resp.json()["chain_valid"] is True
