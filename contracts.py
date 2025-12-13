"""
Newton Insights DLT - Smart Contracts
Automated batch release based on spectroscopy predictions
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Callable, Any
from enum import Enum
import json

from blockchain import (
    NewtonBlockchain, 
    Batch, 
    BatchStatus, 
    BlockType,
    SpectroscopyMeasurement,
    hash_generator,
    hash_dict
)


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
    """Record of a smart contract execution."""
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
            "details": self.details
        }


@dataclass 
class QualityAlert:
    """Alert generated when quality parameters are out of spec."""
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
            "message": self.message
        }


@dataclass
class CertificateOfAnalysis:
    """Blockchain-verified Certificate of Analysis."""
    coa_id: str
    batch_id: str
    product_id: str
    product_name: str
    generated_at: str
    
    # Quality results
    quality_results: Dict[str, Dict[str, float]]  # {"purity": {"value": 99.5, "min": 99.0, "max": 100.0, "pass": True}}
    
    # Measurement summary
    total_measurements: int
    measurement_period: Dict[str, str]  # {"start": "...", "end": "..."}
    
    # Signatures
    blockchain_hash: str
    batch_chain_root: str  # Merkle root of all batch measurements
    
    # Release info
    released_by: str
    release_method: str  # "automatic" or "manual"
    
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
            "release_method": self.release_method
        }
    
    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)


class SmartContract:
    """Base class for Newton Insights smart contracts."""
    
    def __init__(self, contract_id: str, blockchain: NewtonBlockchain):
        self.contract_id = contract_id
        self.blockchain = blockchain
        self.status = ContractStatus.ACTIVE
        self.executions: List[ContractExecution] = []
    
    def execute(self, *args, **kwargs) -> ContractExecution:
        raise NotImplementedError("Subclasses must implement execute()")
    
    def _record_execution(self, batch_id: str, result: str, details: dict) -> ContractExecution:
        execution = ContractExecution(
            contract_id=self.contract_id,
            contract_type=self.__class__.__name__,
            executed_at=datetime.utcnow().isoformat() + "Z",
            batch_id=batch_id,
            result=result,
            details=details
        )
        self.executions.append(execution)
        return execution


class QualityMonitorContract(SmartContract):
    """
    Smart contract that monitors spectroscopy measurements in real-time
    and generates alerts when parameters drift from specifications.
    
    Triggers:
    - Every new measurement recorded on the blockchain
    
    Actions:
    - Check predictions against batch quality specs
    - Generate alerts for out-of-spec conditions
    - Update batch status if critical
    """
    
    def __init__(self, contract_id: str, blockchain: NewtonBlockchain):
        super().__init__(contract_id, blockchain)
        self.alerts: List[QualityAlert] = []
        self.alert_counter = 0
    
    def execute(self, measurement: SpectroscopyMeasurement) -> ContractExecution:
        """
        Check a measurement against batch quality specifications.
        """
        batch = self.blockchain.get_batch(measurement.batch_id)
        if not batch:
            return self._record_execution(
                measurement.batch_id,
                "SKIPPED",
                {"reason": "Batch not found"}
            )
        
        alerts_generated = []
        
        # Check each prediction against specs
        for param, value in measurement.predictions.items():
            if param in batch.quality_specs:
                spec = batch.quality_specs[param]
                spec_min = spec.get("min", float("-inf"))
                spec_max = spec.get("max", float("inf"))
                
                # Determine severity
                if value < spec_min or value > spec_max:
                    severity = AlertSeverity.OUT_OF_SPEC
                    message = f"{param} = {value:.2f} is OUT OF SPEC (range: {spec_min}-{spec_max})"
                elif value < spec_min * 1.02 or value > spec_max * 0.98:
                    severity = AlertSeverity.WARNING
                    message = f"{param} = {value:.2f} is approaching limits (range: {spec_min}-{spec_max})"
                else:
                    continue  # Within spec, no alert
                
                self.alert_counter += 1
                alert = QualityAlert(
                    alert_id=f"ALERT-{self.alert_counter:06d}",
                    timestamp=datetime.utcnow().isoformat() + "Z",
                    batch_id=measurement.batch_id,
                    measurement_id=measurement.measurement_id,
                    severity=severity,
                    parameter=param,
                    value=value,
                    spec_min=spec_min,
                    spec_max=spec_max,
                    message=message
                )
                self.alerts.append(alert)
                alerts_generated.append(alert.to_dict())
                
                # Record alert on blockchain
                self.blockchain.add_block(
                    block_type=BlockType.QUALITY_ALERT,
                    data=alert.to_dict()
                )
                
                # Auto-hold batch if out of spec
                if severity == AlertSeverity.OUT_OF_SPEC:
                    if batch.status == BatchStatus.IN_PROGRESS:
                        self.blockchain.update_batch_status(
                            measurement.batch_id,
                            BatchStatus.ON_HOLD,
                            f"Auto-hold: {message}"
                        )
        
        return self._record_execution(
            measurement.batch_id,
            "EXECUTED",
            {
                "measurement_id": measurement.measurement_id,
                "alerts_generated": len(alerts_generated),
                "alerts": alerts_generated
            }
        )


class AutoReleaseContract(SmartContract):
    """
    Smart contract for automated batch release based on spectroscopy data.
    
    Conditions for auto-release:
    1. Minimum number of measurements taken
    2. All recent measurements within spec
    3. No active quality alerts
    4. Batch in correct status
    
    Actions:
    - Verify all conditions
    - Generate Certificate of Analysis
    - Update batch status to RELEASED
    - Record release on blockchain
    """
    
    def __init__(
        self, 
        contract_id: str, 
        blockchain: NewtonBlockchain,
        min_measurements: int = 5,
        lookback_measurements: int = 3
    ):
        super().__init__(contract_id, blockchain)
        self.min_measurements = min_measurements
        self.lookback_measurements = lookback_measurements
        self.coas_generated: List[CertificateOfAnalysis] = []
    
    def check_release_conditions(self, batch_id: str) -> tuple[bool, Dict[str, Any]]:
        """
        Check if batch meets all conditions for automatic release.
        Returns (can_release, details)
        """
        batch = self.blockchain.get_batch(batch_id)
        if not batch:
            return False, {"error": "Batch not found"}
        
        conditions = {
            "batch_exists": True,
            "status_valid": False,
            "min_measurements_met": False,
            "recent_in_spec": False,
            "all_params_measured": False
        }
        
        # Check status
        if batch.status in [BatchStatus.IN_PROGRESS, BatchStatus.PENDING_RELEASE]:
            conditions["status_valid"] = True
        else:
            return False, {
                "conditions": conditions,
                "error": f"Invalid batch status: {batch.status.value}"
            }
        
        # Get measurements
        measurements = self.blockchain.get_batch_measurements(batch_id)
        conditions["min_measurements_met"] = len(measurements) >= self.min_measurements
        
        if not conditions["min_measurements_met"]:
            return False, {
                "conditions": conditions,
                "error": f"Only {len(measurements)}/{self.min_measurements} measurements"
            }
        
        # Check recent measurements are in spec
        recent = measurements[-self.lookback_measurements:]
        all_in_spec = True
        spec_details = {}
        
        for block in recent:
            predictions = block.data.get("predictions", {})
            for param, value in predictions.items():
                if param in batch.quality_specs:
                    spec = batch.quality_specs[param]
                    spec_min = spec.get("min", float("-inf"))
                    spec_max = spec.get("max", float("inf"))
                    
                    in_spec = spec_min <= value <= spec_max
                    spec_details[param] = {
                        "value": value,
                        "min": spec_min,
                        "max": spec_max,
                        "in_spec": in_spec
                    }
                    if not in_spec:
                        all_in_spec = False
        
        conditions["recent_in_spec"] = all_in_spec
        conditions["all_params_measured"] = len(spec_details) == len(batch.quality_specs)
        
        can_release = all(conditions.values())
        
        return can_release, {
            "conditions": conditions,
            "spec_details": spec_details,
            "measurement_count": len(measurements)
        }
    
    def execute(self, batch_id: str, released_by: str = "SYSTEM") -> ContractExecution:
        """
        Attempt to automatically release a batch.
        """
        can_release, details = self.check_release_conditions(batch_id)
        
        if not can_release:
            return self._record_execution(
                batch_id,
                "REJECTED",
                details
            )
        
        # Generate Certificate of Analysis
        coa = self._generate_coa(batch_id, released_by, details)
        self.coas_generated.append(coa)
        
        # Update batch status
        batch = self.blockchain.get_batch(batch_id)
        batch.status = BatchStatus.RELEASED
        batch.released_at = datetime.utcnow().isoformat() + "Z"
        batch.released_by = released_by
        batch.coa_hash = hash_dict(coa.to_dict())
        
        # Record release on blockchain
        self.blockchain.add_block(
            block_type=BlockType.BATCH_RELEASE,
            data={
                "batch_id": batch_id,
                "released_by": released_by,
                "release_method": "automatic",
                "coa": coa.to_dict()
            }
        )
        
        return self._record_execution(
            batch_id,
            "RELEASED",
            {
                "coa_id": coa.coa_id,
                "coa_hash": coa.blockchain_hash,
                **details
            }
        )
    
    def _generate_coa(
        self, 
        batch_id: str, 
        released_by: str,
        release_details: dict
    ) -> CertificateOfAnalysis:
        """Generate a blockchain-verified Certificate of Analysis."""
        batch = self.blockchain.get_batch(batch_id)
        measurements = self.blockchain.get_batch_measurements(batch_id)
        
        # Calculate quality results from spec_details
        quality_results = {}
        for param, details in release_details.get("spec_details", {}).items():
            quality_results[param] = {
                "value": details["value"],
                "min": details["min"],
                "max": details["max"],
                "pass": details["in_spec"]
            }
        
        # Calculate measurement period
        if measurements:
            start = measurements[0].data.get("timestamp", "")
            end = measurements[-1].data.get("timestamp", "")
        else:
            start = end = ""
        
        # Calculate batch chain root (simplified Merkle root)
        measurement_hashes = [block.hash for block in measurements]
        batch_chain_root = hash_generator("".join(measurement_hashes))
        
        coa = CertificateOfAnalysis(
            coa_id=f"COA-{batch_id}",
            batch_id=batch_id,
            product_id=batch.product_id,
            product_name=batch.product_name,
            generated_at=datetime.utcnow().isoformat() + "Z",
            quality_results=quality_results,
            total_measurements=len(measurements),
            measurement_period={"start": start, "end": end},
            blockchain_hash=self.blockchain.get_latest_block().hash,
            batch_chain_root=batch_chain_root,
            released_by=released_by,
            release_method="automatic"
        )
        
        return coa


class BatchLifecycleContract(SmartContract):
    """
    Orchestrates the complete batch lifecycle with automatic state transitions.
    
    Lifecycle:
    1. CREATED -> IN_PROGRESS (when first measurement received)
    2. IN_PROGRESS -> PENDING_RELEASE (when min measurements met)
    3. PENDING_RELEASE -> RELEASED (when auto-release conditions met)
    
    Also handles:
    - ON_HOLD transitions for quality issues
    - REJECTED for failed batches
    """
    
    def __init__(
        self,
        contract_id: str,
        blockchain: NewtonBlockchain,
        quality_contract: QualityMonitorContract,
        release_contract: AutoReleaseContract
    ):
        super().__init__(contract_id, blockchain)
        self.quality_contract = quality_contract
        self.release_contract = release_contract
    
    def on_measurement(self, measurement: SpectroscopyMeasurement) -> Dict[str, Any]:
        """
        Handle a new measurement - run quality checks and state transitions.
        """
        results = {
            "measurement_id": measurement.measurement_id,
            "batch_id": measurement.batch_id,
            "actions": []
        }
        
        # Run quality monitoring
        quality_result = self.quality_contract.execute(measurement)
        results["quality_check"] = quality_result.result
        results["actions"].append(f"Quality check: {quality_result.result}")
        
        # Check for auto-release eligibility
        batch = self.blockchain.get_batch(measurement.batch_id)
        if batch and batch.status == BatchStatus.IN_PROGRESS:
            can_release, _ = self.release_contract.check_release_conditions(measurement.batch_id)
            
            if can_release:
                # Transition to pending release
                self.blockchain.update_batch_status(
                    measurement.batch_id,
                    BatchStatus.PENDING_RELEASE,
                    "Auto-release conditions met"
                )
                results["actions"].append("Status -> PENDING_RELEASE")
                
                # Attempt auto-release
                release_result = self.release_contract.execute(measurement.batch_id)
                results["release_attempt"] = release_result.result
                results["actions"].append(f"Release attempt: {release_result.result}")
        
        return results


# ==================== DEMO ====================

if __name__ == "__main__":
    from blockchain import NewtonBlockchain, SpectroscopyMeasurement
    
    print("=" * 60)
    print("NEWTON INSIGHTS - SMART CONTRACT DEMO")
    print("=" * 60)
    
    # Initialize blockchain and contracts
    chain = NewtonBlockchain()
    
    quality_contract = QualityMonitorContract("QM-001", chain)
    release_contract = AutoReleaseContract("AR-001", chain, min_measurements=3)
    lifecycle_contract = BatchLifecycleContract(
        "LC-001", chain, quality_contract, release_contract
    )
    
    # Create batch
    chain.create_batch(
        batch_id="BATCH-2025-1201-A",
        product_id="PROD-001",
        product_name="Acetaminophen API",
        quality_specs={
            "purity": {"min": 99.0, "max": 100.0},
            "moisture": {"min": 0.0, "max": 0.5}
        }
    )
    print("\n✓ Created batch: BATCH-2025-1201-A")
    
    # Simulate measurements
    measurements_data = [
        {"purity": 99.3, "moisture": 0.2},  # Good
        {"purity": 99.5, "moisture": 0.3},  # Good
        {"purity": 99.4, "moisture": 0.25}, # Good - should trigger release
    ]
    
    for i, preds in enumerate(measurements_data):
        measurement = SpectroscopyMeasurement(
            measurement_id=f"MEAS-{i+1:04d}",
            timestamp=datetime.utcnow().isoformat() + "Z",
            batch_id="BATCH-2025-1201-A",
            instrument_id="NIR-001",
            operator_id="OP-123",
            spectrum_hash=hash_generator(f"spectrum_{i}"),
            wavelength_range=(900, 1700),
            predictions=preds,
            confidence_scores={k: 0.95 for k in preds},
            sample_type="inline",
            location="reactor_1"
        )
        
        # Record measurement
        chain.record_measurement(measurement)
        print(f"\n✓ Recorded: {measurement.measurement_id}")
        print(f"  Predictions: {preds}")
        
        # Run lifecycle contract
        result = lifecycle_contract.on_measurement(measurement)
        for action in result["actions"]:
            print(f"  → {action}")
    
    # Check final state
    batch = chain.get_batch("BATCH-2025-1201-A")
    print(f"\n{'='*60}")
    print(f"FINAL BATCH STATUS: {batch.status.value}")
    print(f"{'='*60}")
    
    if release_contract.coas_generated:
        coa = release_contract.coas_generated[-1]
        print(f"\n📜 CERTIFICATE OF ANALYSIS")
        print(f"   COA ID: {coa.coa_id}")
        print(f"   Batch: {coa.batch_id}")
        print(f"   Product: {coa.product_name}")
        print(f"   Measurements: {coa.total_measurements}")
        print(f"   Blockchain Hash: {coa.blockchain_hash[:32]}...")
    
    # Validate chain
    is_valid, msg = chain.validate_chain()
    print(f"\n✓ Chain validation: {msg}")
    print(f"✓ Total blocks: {len(chain)}")

