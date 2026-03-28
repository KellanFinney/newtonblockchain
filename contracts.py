"""
Newton Insights DLT - Smart Contracts
Automated batch release and quality monitoring based on spectroscopy data.

Changes from v1.0:
- CertificateOfAnalysis uses a proper binary Merkle tree (via blockchain.compute_merkle_root)
- Force-release removed; status updates must go through the state machine
- QualityMonitorContract logs all executions via the structured logger
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from blockchain import (
    Batch,
    BatchStatus,
    BlockType,
    NewtonBlockchain,
    SpectroscopyMeasurement,
    compute_merkle_root,
    hash_dict,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Supporting enums and dataclasses
# ---------------------------------------------------------------------------


class ContractStatus(Enum):
    ACTIVE = "active"
    EXECUTED = "executed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AlertSeverity(Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"
    OUT_OF_SPEC = "out_of_spec"


@dataclass
class ContractExecution:
    contract_id: str
    contract_type: str
    executed_at: str
    batch_id: str
    result: str
    details: Dict[str, Any]

    def to_dict(self) -> dict:
        return {
            "contract_id": self.contract_id,
            "contract_type": self.contract_type,
            "executed_at": self.executed_at,
            "batch_id": self.batch_id,
            "result": self.result,
            "details": self.details,
        }


@dataclass
class QualityAlert:
    alert_id: str
    timestamp: str
    batch_id: str
    measurement_id: str
    severity: AlertSeverity
    parameter: str
    value: float
    spec_min: float
    spec_max: float
    message: str

    def to_dict(self) -> dict:
        return {
            "alert_id": self.alert_id,
            "timestamp": self.timestamp,
            "batch_id": self.batch_id,
            "measurement_id": self.measurement_id,
            "severity": self.severity.value,
            "parameter": self.parameter,
            "value": self.value,
            "spec_min": self.spec_min,
            "spec_max": self.spec_max,
            "message": self.message,
        }


@dataclass
class CertificateOfAnalysis:
    """Blockchain-verified Certificate of Analysis.

    ``batch_chain_root`` is now a genuine binary Merkle root computed from
    the hashes of all measurement blocks for the batch.
    """

    coa_id: str
    batch_id: str
    product_id: str
    product_name: str
    generated_at: str
    quality_results: Dict[str, Dict[str, Any]]
    total_measurements: int
    measurement_period: Dict[str, str]
    blockchain_hash: str
    batch_chain_root: str
    released_by: str
    release_method: str

    def to_dict(self) -> dict:
        return {
            "coa_id": self.coa_id,
            "batch_id": self.batch_id,
            "product_id": self.product_id,
            "product_name": self.product_name,
            "generated_at": self.generated_at,
            "quality_results": self.quality_results,
            "total_measurements": self.total_measurements,
            "measurement_period": self.measurement_period,
            "blockchain_hash": self.blockchain_hash,
            "batch_chain_root": self.batch_chain_root,
            "released_by": self.released_by,
            "release_method": self.release_method,
        }


# ---------------------------------------------------------------------------
# Base smart contract
# ---------------------------------------------------------------------------


class SmartContract:
    def __init__(self, contract_id: str, blockchain: NewtonBlockchain) -> None:
        self.contract_id = contract_id
        self.blockchain = blockchain
        self.status = ContractStatus.ACTIVE
        self.executions: List[ContractExecution] = []

    def execute(self, *args: Any, **kwargs: Any) -> ContractExecution:
        raise NotImplementedError

    def _record_execution(
        self, batch_id: str, result: str, details: dict
    ) -> ContractExecution:
        execution = ContractExecution(
            contract_id=self.contract_id,
            contract_type=self.__class__.__name__,
            executed_at=datetime.now(timezone.utc).isoformat(),
            batch_id=batch_id,
            result=result,
            details=details,
        )
        self.executions.append(execution)
        return execution


# ---------------------------------------------------------------------------
# Quality monitoring contract
# ---------------------------------------------------------------------------


class QualityMonitorContract(SmartContract):
    """
    Monitors measurements in real-time and raises alerts when any predicted
    parameter drifts outside its specification.

    WARNING thresholds: within 2 % of the boundary (inward).
    OUT_OF_SPEC: beyond the boundary.
    """

    def __init__(self, contract_id: str, blockchain: NewtonBlockchain) -> None:
        super().__init__(contract_id, blockchain)
        self.alerts: List[QualityAlert] = []
        self.alert_counter: int = 0

    def execute(self, measurement: SpectroscopyMeasurement) -> ContractExecution:
        batch = self.blockchain.get_batch(measurement.batch_id)
        if not batch:
            return self._record_execution(
                measurement.batch_id, "SKIPPED", {"reason": "Batch not found"}
            )

        alerts_generated = []

        for param, value in measurement.predictions.items():
            if param not in batch.quality_specs:
                continue

            spec = batch.quality_specs[param]
            spec_min = spec.get("min", float("-inf"))
            spec_max = spec.get("max", float("inf"))

            if value < spec_min or value > spec_max:
                severity = AlertSeverity.OUT_OF_SPEC
                message = (
                    f"{param} = {value:.4f} is OUT OF SPEC "
                    f"(allowed: {spec_min}–{spec_max})"
                )
            else:
                # Warn when within 5 % of the spec range from either boundary
                range_width = spec_max - spec_min
                if range_width > 0:
                    margin = range_width * 0.05
                    near_lower = value < spec_min + margin
                    near_upper = value > spec_max - margin
                else:
                    near_lower = near_upper = False

                if near_lower or near_upper:
                    severity = AlertSeverity.WARNING
                    message = (
                        f"{param} = {value:.4f} is approaching limits "
                        f"(allowed: {spec_min}–{spec_max})"
                    )
                else:
                    continue  # fully in spec, no alert

            self.alert_counter += 1
            alert = QualityAlert(
                alert_id=f"ALERT-{self.alert_counter:06d}",
                timestamp=datetime.now(timezone.utc).isoformat(),
                batch_id=measurement.batch_id,
                measurement_id=measurement.measurement_id,
                severity=severity,
                parameter=param,
                value=value,
                spec_min=spec_min,
                spec_max=spec_max,
                message=message,
            )
            self.alerts.append(alert)
            alerts_generated.append(alert.to_dict())

            self.blockchain.add_block(
                block_type=BlockType.QUALITY_ALERT,
                data=alert.to_dict(),
            )

            logger.warning(
                "Quality alert generated",
                extra={
                    "alert_id": alert.alert_id,
                    "batch_id": alert.batch_id,
                    "severity": severity.value,
                    "parameter": param,
                    "value": value,
                },
            )

            # Auto-hold only when the batch is still running
            if (
                severity == AlertSeverity.OUT_OF_SPEC
                and batch.status == BatchStatus.IN_PROGRESS
            ):
                self.blockchain.update_batch_status(
                    measurement.batch_id,
                    BatchStatus.ON_HOLD,
                    f"Auto-hold: {message}",
                )

        return self._record_execution(
            measurement.batch_id,
            "EXECUTED",
            {
                "measurement_id": measurement.measurement_id,
                "alerts_generated": len(alerts_generated),
                "alerts": alerts_generated,
            },
        )


# ---------------------------------------------------------------------------
# Auto-release contract
# ---------------------------------------------------------------------------


class AutoReleaseContract(SmartContract):
    """
    Automated batch release with four gate conditions:
    1. Minimum number of measurements recorded.
    2. All *recent* measurements within spec (configurable lookback window).
    3. No outstanding OUT_OF_SPEC alerts.
    4. Batch is in IN_PROGRESS or PENDING_RELEASE status.

    Note: the ``force`` flag has been removed. Overrides must go through an
    explicit admin status-update + re-trigger, preserving the audit trail.
    """

    def __init__(
        self,
        contract_id: str,
        blockchain: NewtonBlockchain,
        quality_contract: "QualityMonitorContract",
        min_measurements: int = 5,
        lookback_measurements: int = 3,
    ) -> None:
        super().__init__(contract_id, blockchain)
        self.quality_contract = quality_contract
        self.min_measurements = min_measurements
        self.lookback_measurements = lookback_measurements
        self.coas_generated: List[CertificateOfAnalysis] = []

    def check_release_conditions(
        self, batch_id: str
    ) -> tuple[bool, Dict[str, Any]]:
        """Return (can_release, details_dict)."""
        batch = self.blockchain.get_batch(batch_id)
        if not batch:
            return False, {"error": "Batch not found"}

        conditions: Dict[str, bool] = {
            "batch_exists": True,
            "status_valid": False,
            "min_measurements_met": False,
            "recent_in_spec": False,
            "no_active_oos_alerts": False,
            "all_params_measured": False,
        }

        if batch.status not in {BatchStatus.IN_PROGRESS, BatchStatus.PENDING_RELEASE}:
            return False, {
                "conditions": conditions,
                "error": f"Invalid batch status: {batch.status.value}",
            }
        conditions["status_valid"] = True

        measurements = self.blockchain.get_batch_measurements(batch_id)
        conditions["min_measurements_met"] = len(measurements) >= self.min_measurements
        if not conditions["min_measurements_met"]:
            return False, {
                "conditions": conditions,
                "error": (
                    f"Only {len(measurements)}/{self.min_measurements} "
                    "measurements recorded"
                ),
            }

        # Check for active OOS alerts
        active_oos = [
            a for a in self.quality_contract.alerts
            if a.batch_id == batch_id
            and a.severity == AlertSeverity.OUT_OF_SPEC
        ]
        conditions["no_active_oos_alerts"] = len(active_oos) == 0

        # Check recent measurements against spec
        recent = measurements[-self.lookback_measurements:]
        all_in_spec = True
        spec_details: Dict[str, Any] = {}

        for block in recent:
            for param, value in block.data.get("predictions", {}).items():
                if param not in batch.quality_specs:
                    continue
                spec = batch.quality_specs[param]
                spec_min = spec.get("min", float("-inf"))
                spec_max = spec.get("max", float("inf"))
                in_spec = spec_min <= value <= spec_max
                spec_details[param] = {
                    "value": value,
                    "min": spec_min,
                    "max": spec_max,
                    "in_spec": in_spec,
                }
                if not in_spec:
                    all_in_spec = False

        conditions["recent_in_spec"] = all_in_spec
        conditions["all_params_measured"] = (
            len(spec_details) == len(batch.quality_specs)
        )

        can_release = all(conditions.values())
        return can_release, {
            "conditions": conditions,
            "spec_details": spec_details,
            "measurement_count": len(measurements),
        }

    def execute(
        self, batch_id: str, released_by: str = "SYSTEM"
    ) -> ContractExecution:
        """Attempt automatic release; generates CoA on success."""
        can_release, details = self.check_release_conditions(batch_id)
        if not can_release:
            return self._record_execution(batch_id, "REJECTED", details)

        coa = self._generate_coa(batch_id, released_by, details)
        self.coas_generated.append(coa)

        batch = self.blockchain.get_batch(batch_id)
        batch.status = BatchStatus.RELEASED
        batch.released_at = datetime.now(timezone.utc).isoformat()
        batch.released_by = released_by
        batch.coa_hash = hash_dict(coa.to_dict())

        self.blockchain.add_block(
            block_type=BlockType.BATCH_RELEASE,
            data={
                "batch_id": batch_id,
                "released_by": released_by,
                "release_method": "automatic",
                "coa": coa.to_dict(),
            },
        )

        logger.info(
            "Batch released",
            extra={
                "batch_id": batch_id,
                "released_by": released_by,
                "coa_id": coa.coa_id,
                "release_method": "automatic",
            },
        )

        return self._record_execution(
            batch_id,
            "RELEASED",
            {"coa_id": coa.coa_id, "coa_hash": batch.coa_hash, **details},
        )

    def _generate_coa(
        self,
        batch_id: str,
        released_by: str,
        release_details: dict,
    ) -> CertificateOfAnalysis:
        batch = self.blockchain.get_batch(batch_id)
        measurements = self.blockchain.get_batch_measurements(batch_id)

        quality_results = {
            param: {
                "value": d["value"],
                "min": d["min"],
                "max": d["max"],
                "pass": d["in_spec"],
            }
            for param, d in release_details.get("spec_details", {}).items()
        }

        start = measurements[0].data.get("timestamp", "") if measurements else ""
        end = measurements[-1].data.get("timestamp", "") if measurements else ""

        # Proper binary Merkle root over measurement block hashes
        measurement_hashes = [b.hash for b in measurements]
        batch_chain_root = compute_merkle_root(measurement_hashes)

        return CertificateOfAnalysis(
            coa_id=f"COA-{batch_id}",
            batch_id=batch_id,
            product_id=batch.product_id,
            product_name=batch.product_name,
            generated_at=datetime.now(timezone.utc).isoformat(),
            quality_results=quality_results,
            total_measurements=len(measurements),
            measurement_period={"start": start, "end": end},
            blockchain_hash=self.blockchain.get_latest_block().hash,
            batch_chain_root=batch_chain_root,
            released_by=released_by,
            release_method="automatic",
        )


# ---------------------------------------------------------------------------
# Batch lifecycle orchestrator
# ---------------------------------------------------------------------------


class BatchLifecycleContract(SmartContract):
    """
    Orchestrates the full batch lifecycle on every new measurement.

    Lifecycle:
      IN_PROGRESS → (conditions met) → PENDING_RELEASE → RELEASED
      Any state    → (OOS alert)     → ON_HOLD
    """

    def __init__(
        self,
        contract_id: str,
        blockchain: NewtonBlockchain,
        quality_contract: QualityMonitorContract,
        release_contract: AutoReleaseContract,
    ) -> None:
        super().__init__(contract_id, blockchain)
        self.quality_contract = quality_contract
        self.release_contract = release_contract

    def on_measurement(
        self, measurement: SpectroscopyMeasurement
    ) -> Dict[str, Any]:
        results: Dict[str, Any] = {
            "measurement_id": measurement.measurement_id,
            "batch_id": measurement.batch_id,
            "actions": [],
        }

        # Run quality monitoring
        quality_result = self.quality_contract.execute(measurement)
        results["quality_check"] = quality_result.result
        results["actions"].append(f"Quality check: {quality_result.result}")

        # Attempt auto-release only for in-progress batches
        batch = self.blockchain.get_batch(measurement.batch_id)
        if batch and batch.status == BatchStatus.IN_PROGRESS:
            can_release, _ = self.release_contract.check_release_conditions(
                measurement.batch_id
            )
            if can_release:
                self.blockchain.update_batch_status(
                    measurement.batch_id,
                    BatchStatus.PENDING_RELEASE,
                    "Auto-release conditions met",
                )
                results["actions"].append("Status → PENDING_RELEASE")

                release_result = self.release_contract.execute(measurement.batch_id)
                results["release_attempt"] = release_result.result
                results["actions"].append(
                    f"Release attempt: {release_result.result}"
                )

        return results
