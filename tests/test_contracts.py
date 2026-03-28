"""
Unit tests for smart contracts: QualityMonitorContract, AutoReleaseContract,
BatchLifecycleContract.
"""

from __future__ import annotations

import pytest

from blockchain import BatchStatus, NewtonBlockchain
from contracts import AlertSeverity, AutoReleaseContract, QualityMonitorContract
from tests.conftest import make_measurement


# ---------------------------------------------------------------------------
# QualityMonitorContract
# ---------------------------------------------------------------------------


class TestQualityMonitorContract:
    def test_in_spec_generates_no_alert(
        self, chain_with_batch, quality_contract
    ):
        m = make_measurement(predictions={"purity": 99.5, "moisture": 0.2})
        chain_with_batch.record_measurement(m)
        result = quality_contract.execute(m)
        assert result.details["alerts_generated"] == 0
        assert len(quality_contract.alerts) == 0

    def test_out_of_spec_generates_alert(
        self, chain_with_batch, quality_contract
    ):
        m = make_measurement(predictions={"purity": 95.0, "moisture": 0.2})
        chain_with_batch.record_measurement(m)
        quality_contract.execute(m)
        assert len(quality_contract.alerts) == 1
        assert quality_contract.alerts[0].severity == AlertSeverity.OUT_OF_SPEC

    def test_warning_near_boundary(self, chain_with_batch, quality_contract):
        # 99.01 is within spec but within 2 % of 99.0 lower bound → WARNING
        m = make_measurement(predictions={"purity": 99.01, "moisture": 0.2})
        chain_with_batch.record_measurement(m)
        quality_contract.execute(m)
        assert len(quality_contract.alerts) == 1
        assert quality_contract.alerts[0].severity == AlertSeverity.WARNING

    def test_oos_auto_holds_batch(self, chain_with_batch, quality_contract):
        m = make_measurement(predictions={"purity": 95.0, "moisture": 0.2})
        chain_with_batch.record_measurement(m)
        quality_contract.execute(m)
        batch = chain_with_batch.get_batch("BATCH-TEST-001")
        assert batch.status == BatchStatus.ON_HOLD

    def test_alert_ids_increment(self, chain_with_batch, quality_contract):
        for i in range(3):
            m = make_measurement(
                measurement_id=f"M-{i}",
                predictions={"purity": 80.0, "moisture": 0.2},
            )
            chain_with_batch.record_measurement(m)
            quality_contract.execute(m)
        ids = [a.alert_id for a in quality_contract.alerts]
        assert ids == ["ALERT-000001", "ALERT-000002", "ALERT-000003"]

    def test_unknown_batch_skipped(self, chain, quality_contract):
        m = make_measurement(batch_id="NO-SUCH")
        result = quality_contract.execute(m)
        assert result.result == "SKIPPED"


# ---------------------------------------------------------------------------
# AutoReleaseContract
# ---------------------------------------------------------------------------


class TestAutoReleaseContract:
    def _add_good_measurements(
        self,
        chain: NewtonBlockchain,
        release_contract: AutoReleaseContract,
        n: int = 3,
    ):
        for i in range(n):
            m = make_measurement(
                measurement_id=f"MEAS-{i:04d}",
                predictions={"purity": 99.5, "moisture": 0.2},
            )
            chain.record_measurement(m)

    def test_release_conditions_not_met_too_few_measurements(
        self, chain_with_batch, release_contract
    ):
        can_release, details = release_contract.check_release_conditions(
            "BATCH-TEST-001"
        )
        assert not can_release
        assert "min_measurements_met" in str(details)

    def test_release_conditions_met(self, chain_with_batch, release_contract):
        self._add_good_measurements(chain_with_batch, release_contract, n=3)
        can_release, _ = release_contract.check_release_conditions("BATCH-TEST-001")
        assert can_release

    def test_execute_releases_batch(self, chain_with_batch, release_contract):
        self._add_good_measurements(chain_with_batch, release_contract, n=3)
        execution = release_contract.execute("BATCH-TEST-001", released_by="QA-001")
        assert execution.result == "RELEASED"
        assert chain_with_batch.get_batch("BATCH-TEST-001").status == BatchStatus.RELEASED

    def test_execute_rejected_when_oos(
        self, chain_with_batch, quality_contract, release_contract
    ):
        # Record measurements that are OOS → auto-hold, then try to release
        for i in range(3):
            m = make_measurement(
                measurement_id=f"M-{i}",
                predictions={"purity": 85.0, "moisture": 0.2},
            )
            chain_with_batch.record_measurement(m)
            quality_contract.execute(m)
        execution = release_contract.execute("BATCH-TEST-001")
        assert execution.result == "REJECTED"

    def test_coa_generated_on_release(self, chain_with_batch, release_contract):
        self._add_good_measurements(chain_with_batch, release_contract, n=3)
        release_contract.execute("BATCH-TEST-001", released_by="QA-001")
        assert len(release_contract.coas_generated) == 1
        coa = release_contract.coas_generated[0]
        assert coa.batch_id == "BATCH-TEST-001"
        assert len(coa.batch_chain_root) == 64  # valid sha-256 hex

    def test_coa_merkle_root_is_real(self, chain_with_batch, release_contract):
        """batch_chain_root must differ from a naive hash-join."""
        self._add_good_measurements(chain_with_batch, release_contract, n=3)
        release_contract.execute("BATCH-TEST-001", released_by="QA-001")
        coa = release_contract.coas_generated[0]

        # Naive concatenation of hashes (old v1 approach) should NOT match
        from blockchain import hash_generator, compute_merkle_root
        measurement_blocks = chain_with_batch.get_batch_measurements("BATCH-TEST-001")
        naive = hash_generator("".join(b.hash for b in measurement_blocks))
        proper = compute_merkle_root([b.hash for b in measurement_blocks])

        assert coa.batch_chain_root == proper
        # The proper Merkle root and naive join differ for >1 leaf
        if len(measurement_blocks) > 1:
            assert coa.batch_chain_root != naive


# ---------------------------------------------------------------------------
# BatchLifecycleContract
# ---------------------------------------------------------------------------


class TestBatchLifecycleContract:
    def test_lifecycle_auto_releases(
        self,
        chain_with_batch,
        lifecycle_contract,
    ):
        for i in range(3):
            m = make_measurement(
                measurement_id=f"L-{i}",
                predictions={"purity": 99.5, "moisture": 0.2},
            )
            chain_with_batch.record_measurement(m)
            result = lifecycle_contract.on_measurement(m)

        batch = chain_with_batch.get_batch("BATCH-TEST-001")
        assert batch.status == BatchStatus.RELEASED

    def test_lifecycle_holds_on_oos(
        self,
        chain_with_batch,
        lifecycle_contract,
    ):
        m = make_measurement(predictions={"purity": 85.0, "moisture": 0.2})
        chain_with_batch.record_measurement(m)
        lifecycle_contract.on_measurement(m)
        batch = chain_with_batch.get_batch("BATCH-TEST-001")
        assert batch.status == BatchStatus.ON_HOLD
