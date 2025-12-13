"""
Newton Insights DLT Client Library
===================================

A Python SDK for easy integration with the Newton Insights
Distributed Ledger Technology (DLT) system.

Installation:
    pip install httpx

Usage:
    from newton_dlt_client import NewtonDLTClient
    
    client = NewtonDLTClient("http://localhost:8000")
    
    # Create a batch
    batch = client.create_batch(
        batch_id="BATCH-2025-1201-A",
        product_id="PROD-001",
        product_name="Acetaminophen API",
        quality_specs={"purity": {"min": 99.0, "max": 100.0}}
    )
    
    # Record a measurement
    result = client.record_measurement(
        batch_id="BATCH-2025-1201-A",
        predictions={"purity": 99.5, "moisture": 0.3},
        instrument_id="NIR-001",
        location="reactor_1"
    )
"""

import httpx
from typing import Dict, List, Optional, Any, Union
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import json
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("newton_dlt")


class BatchStatus(Enum):
    """Batch status enumeration."""
    IN_PROGRESS = "in_progress"
    PENDING_RELEASE = "pending_release"
    RELEASED = "released"
    REJECTED = "rejected"
    ON_HOLD = "on_hold"


@dataclass
class BlockchainBlock:
    """Represents a block in the blockchain."""
    index: int
    timestamp: str
    block_type: str
    data: Dict[str, Any]
    prev_hash: str
    hash: str
    
    @classmethod
    def from_dict(cls, data: dict) -> "BlockchainBlock":
        return cls(
            index=data["index"],
            timestamp=data["timestamp"],
            block_type=data["block_type"],
            data=data["data"],
            prev_hash=data["prev_hash"],
            hash=data["hash"]
        )


@dataclass
class Batch:
    """Represents a manufacturing batch."""
    batch_id: str
    product_id: str
    product_name: str
    created_at: str
    status: str
    quality_specs: Dict[str, Dict[str, float]]
    measurement_count: int = 0
    latest_predictions: Optional[Dict[str, float]] = None
    released_at: Optional[str] = None
    released_by: Optional[str] = None
    coa_hash: Optional[str] = None
    
    @classmethod
    def from_dict(cls, data: dict) -> "Batch":
        return cls(
            batch_id=data["batch_id"],
            product_id=data["product_id"],
            product_name=data["product_name"],
            created_at=data["created_at"],
            status=data["status"],
            quality_specs=data["quality_specs"],
            measurement_count=data.get("measurement_count", 0),
            latest_predictions=data.get("latest_predictions"),
            released_at=data.get("released_at"),
            released_by=data.get("released_by"),
            coa_hash=data.get("coa_hash")
        )
    
    @property
    def is_released(self) -> bool:
        return self.status == "released"
    
    @property
    def is_active(self) -> bool:
        return self.status in ["in_progress", "pending_release"]


@dataclass
class CertificateOfAnalysis:
    """Represents a blockchain-verified Certificate of Analysis."""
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
    
    @classmethod
    def from_dict(cls, data: dict) -> "CertificateOfAnalysis":
        return cls(**data)
    
    def all_passed(self) -> bool:
        """Check if all quality parameters passed."""
        return all(r.get("pass", False) for r in self.quality_results.values())


@dataclass
class QualityAlert:
    """Represents a quality alert."""
    alert_id: str
    timestamp: str
    batch_id: str
    measurement_id: str
    severity: str
    parameter: str
    value: float
    spec_min: float
    spec_max: float
    message: str
    
    @classmethod
    def from_dict(cls, data: dict) -> "QualityAlert":
        return cls(**data)
    
    @property
    def is_critical(self) -> bool:
        return self.severity in ["critical", "out_of_spec"]


@dataclass
class MeasurementResult:
    """Result from recording a measurement."""
    success: bool
    message: str
    block_hash: Optional[str]
    block_index: Optional[int]
    measurement_id: str
    batch_id: str
    lifecycle_actions: List[str] = field(default_factory=list)
    
    @classmethod
    def from_response(cls, data: dict) -> "MeasurementResult":
        return cls(
            success=data.get("success", False),
            message=data.get("message", ""),
            block_hash=data.get("block_hash"),
            block_index=data.get("data", {}).get("block_index"),
            measurement_id=data.get("data", {}).get("measurement_id", ""),
            batch_id=data.get("data", {}).get("batch_id", ""),
            lifecycle_actions=data.get("data", {}).get("lifecycle_actions", [])
        )
    
    @property
    def was_released(self) -> bool:
        """Check if this measurement triggered a batch release."""
        return any("RELEASED" in action for action in self.lifecycle_actions)


class DLTClientError(Exception):
    """Base exception for DLT client errors."""
    pass


class BatchNotFoundError(DLTClientError):
    """Raised when a batch is not found."""
    pass


class BatchAlreadyExistsError(DLTClientError):
    """Raised when trying to create a batch that already exists."""
    pass


class InvalidBatchStatusError(DLTClientError):
    """Raised when batch is in invalid status for an operation."""
    pass


class NewtonDLTClient:
    """
    Newton Insights DLT Client
    
    A Python SDK for interacting with the Newton Insights blockchain
    for spectroscopy data in chemical manufacturing.
    
    Example:
        >>> client = NewtonDLTClient("http://localhost:8000")
        >>> 
        >>> # Create a batch with quality specs
        >>> client.create_batch(
        ...     batch_id="BATCH-001",
        ...     product_id="PROD-001",
        ...     product_name="API Compound",
        ...     quality_specs={
        ...         "purity": {"min": 99.0, "max": 100.0},
        ...         "moisture": {"min": 0.0, "max": 0.5}
        ...     }
        ... )
        >>> 
        >>> # Record inline spectroscopy measurements
        >>> result = client.record_measurement(
        ...     batch_id="BATCH-001",
        ...     predictions={"purity": 99.5, "moisture": 0.2},
        ...     instrument_id="NIR-001",
        ...     location="reactor_1"
        ... )
        >>> 
        >>> if result.was_released:
        ...     coa = client.get_coa("BATCH-001")
        ...     print(f"Batch released! CoA: {coa.coa_id}")
    """
    
    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        timeout: float = 30.0,
        api_key: Optional[str] = None
    ):
        """
        Initialize the Newton DLT client.
        
        Args:
            base_url: The base URL of the DLT API server
            timeout: Request timeout in seconds
            api_key: Optional API key for authentication
        """
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.api_key = api_key
        self._measurement_counter = 0
        
        # Configure HTTP client
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            headers=headers
        )
    
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
    
    def close(self):
        """Close the HTTP client."""
        self._client.close()
    
    # ==================== HEALTH & STATUS ====================
    
    def health_check(self) -> Dict[str, Any]:
        """
        Check the health of the DLT server.
        
        Returns:
            Health status including chain validity
        """
        response = self._client.get("/health")
        response.raise_for_status()
        return response.json()
    
    def is_healthy(self) -> bool:
        """Check if the DLT server is healthy."""
        try:
            health = self.health_check()
            return health.get("status") == "healthy"
        except Exception:
            return False
    
    def get_status(self) -> Dict[str, Any]:
        """Get server status including block count."""
        response = self._client.get("/")
        response.raise_for_status()
        return response.json()
    
    # ==================== BATCH OPERATIONS ====================
    
    def create_batch(
        self,
        batch_id: str,
        product_id: str,
        product_name: str,
        quality_specs: Dict[str, Dict[str, float]]
    ) -> Batch:
        """
        Create a new manufacturing batch to track.
        
        Args:
            batch_id: Unique identifier for the batch (e.g., "BATCH-2025-1201-A")
            product_id: Product identifier (e.g., "PROD-001")
            product_name: Human-readable product name
            quality_specs: Quality specifications dict, e.g.:
                {
                    "purity": {"min": 99.0, "max": 100.0},
                    "moisture": {"min": 0.0, "max": 0.5}
                }
        
        Returns:
            The created Batch object
            
        Raises:
            BatchAlreadyExistsError: If batch already exists
        """
        response = self._client.post("/batches", json={
            "batch_id": batch_id,
            "product_id": product_id,
            "product_name": product_name,
            "quality_specs": quality_specs
        })
        
        if response.status_code == 400:
            error = response.json().get("detail", "")
            if "already exists" in error.lower():
                raise BatchAlreadyExistsError(f"Batch {batch_id} already exists")
            raise DLTClientError(error)
        
        response.raise_for_status()
        
        logger.info(f"Created batch: {batch_id}")
        return self.get_batch(batch_id)
    
    def get_batch(self, batch_id: str) -> Batch:
        """
        Get information about a specific batch.
        
        Args:
            batch_id: The batch identifier
            
        Returns:
            Batch object with current status
            
        Raises:
            BatchNotFoundError: If batch doesn't exist
        """
        response = self._client.get(f"/batches/{batch_id}")
        
        if response.status_code == 404:
            raise BatchNotFoundError(f"Batch {batch_id} not found")
        
        response.raise_for_status()
        data = response.json()
        return Batch.from_dict(data["batch"])
    
    def list_batches(
        self,
        status: Optional[Union[str, BatchStatus]] = None
    ) -> List[Batch]:
        """
        List all batches, optionally filtered by status.
        
        Args:
            status: Optional status filter (e.g., "in_progress", "released")
            
        Returns:
            List of Batch objects
        """
        params = {}
        if status:
            if isinstance(status, BatchStatus):
                status = status.value
            params["status"] = status
        
        response = self._client.get("/batches", params=params)
        response.raise_for_status()
        
        data = response.json()
        return [Batch.from_dict(b) for b in data["batches"]]
    
    def update_batch_status(
        self,
        batch_id: str,
        status: Union[str, BatchStatus],
        reason: str = ""
    ) -> Batch:
        """
        Update the status of a batch.
        
        Args:
            batch_id: The batch identifier
            status: New status
            reason: Reason for status change
            
        Returns:
            Updated Batch object
        """
        if isinstance(status, BatchStatus):
            status = status.value
        
        response = self._client.put(f"/batches/{batch_id}/status", json={
            "status": status,
            "reason": reason
        })
        
        if response.status_code == 404:
            raise BatchNotFoundError(f"Batch {batch_id} not found")
        
        response.raise_for_status()
        
        logger.info(f"Updated batch {batch_id} status to: {status}")
        return self.get_batch(batch_id)
    
    # ==================== MEASUREMENT OPERATIONS ====================
    
    def record_measurement(
        self,
        batch_id: str,
        predictions: Dict[str, float],
        instrument_id: str,
        location: str,
        measurement_id: Optional[str] = None,
        operator_id: Optional[str] = None,
        spectrum_hash: Optional[str] = None,
        raw_spectrum_data: Optional[str] = None,
        wavelength_range: List[float] = None,
        confidence_scores: Optional[Dict[str, float]] = None,
        sample_type: str = "inline"
    ) -> MeasurementResult:
        """
        Record a spectroscopy measurement on the blockchain.
        
        This is the primary method for integrating Newton Insights
        spectroscopy data with the DLT.
        
        Args:
            batch_id: The batch this measurement belongs to
            predictions: ML model predictions, e.g., {"purity": 99.5, "moisture": 0.2}
            instrument_id: Identifier of the spectrometer (e.g., "NIR-001")
            location: Location in the process (e.g., "reactor_1", "dryer_outlet")
            measurement_id: Optional custom ID (auto-generated if not provided)
            operator_id: Optional operator identifier
            spectrum_hash: Pre-computed hash of raw spectrum data
            raw_spectrum_data: Raw spectrum data to hash (if spectrum_hash not provided)
            wavelength_range: Wavelength range, e.g., [900, 1700] for NIR
            confidence_scores: Model confidence scores for each prediction
            sample_type: Type of sample ("inline", "at-line", "raw_material")
            
        Returns:
            MeasurementResult with block hash and lifecycle actions
            
        Raises:
            BatchNotFoundError: If batch doesn't exist
            InvalidBatchStatusError: If batch is released/rejected
        """
        # Auto-generate measurement ID if not provided
        if measurement_id is None:
            self._measurement_counter += 1
            timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
            measurement_id = f"MEAS-{timestamp}-{self._measurement_counter:04d}"
        
        payload = {
            "measurement_id": measurement_id,
            "batch_id": batch_id,
            "instrument_id": instrument_id,
            "location": location,
            "predictions": predictions,
            "sample_type": sample_type,
            "wavelength_range": wavelength_range or [900, 1700]
        }
        
        if operator_id:
            payload["operator_id"] = operator_id
        if spectrum_hash:
            payload["spectrum_hash"] = spectrum_hash
        if raw_spectrum_data:
            payload["raw_spectrum_data"] = raw_spectrum_data
        if confidence_scores:
            payload["confidence_scores"] = confidence_scores
        
        response = self._client.post("/measurements", json=payload)
        
        if response.status_code == 400:
            error = response.json().get("detail", "")
            if "does not exist" in error.lower():
                raise BatchNotFoundError(f"Batch {batch_id} not found")
            if "cannot add" in error.lower():
                raise InvalidBatchStatusError(error)
            raise DLTClientError(error)
        
        response.raise_for_status()
        result = MeasurementResult.from_response(response.json())
        
        logger.info(
            f"Recorded measurement {measurement_id} for batch {batch_id} "
            f"(block #{result.block_index})"
        )
        
        if result.was_released:
            logger.info(f"🎉 Batch {batch_id} was automatically released!")
        
        return result
    
    def record_spectrum(
        self,
        batch_id: str,
        spectrum_data: Union[List[float], str],
        predictions: Dict[str, float],
        instrument_id: str,
        location: str,
        **kwargs
    ) -> MeasurementResult:
        """
        Convenience method to record a spectrum with raw data.
        
        Automatically hashes the spectrum data before recording.
        
        Args:
            batch_id: The batch this measurement belongs to
            spectrum_data: Raw spectrum as list of floats or string
            predictions: ML model predictions
            instrument_id: Spectrometer identifier
            location: Process location
            **kwargs: Additional arguments passed to record_measurement
            
        Returns:
            MeasurementResult
        """
        if isinstance(spectrum_data, list):
            spectrum_str = json.dumps(spectrum_data)
        else:
            spectrum_str = spectrum_data
        
        return self.record_measurement(
            batch_id=batch_id,
            predictions=predictions,
            instrument_id=instrument_id,
            location=location,
            raw_spectrum_data=spectrum_str,
            **kwargs
        )
    
    def get_batch_measurements(self, batch_id: str) -> List[BlockchainBlock]:
        """
        Get all measurements for a specific batch.
        
        Args:
            batch_id: The batch identifier
            
        Returns:
            List of measurement blocks
        """
        response = self._client.get(f"/batches/{batch_id}/measurements")
        
        if response.status_code == 404:
            raise BatchNotFoundError(f"Batch {batch_id} not found")
        
        response.raise_for_status()
        data = response.json()
        return [BlockchainBlock.from_dict(m) for m in data["measurements"]]
    
    # ==================== RELEASE OPERATIONS ====================
    
    def check_release_conditions(self, batch_id: str) -> Dict[str, Any]:
        """
        Check if a batch is eligible for release.
        
        Args:
            batch_id: The batch identifier
            
        Returns:
            Dict with can_release flag and condition details
        """
        response = self._client.get(f"/batches/{batch_id}/release-check")
        
        if response.status_code == 404:
            raise BatchNotFoundError(f"Batch {batch_id} not found")
        
        response.raise_for_status()
        return response.json()
    
    def release_batch(
        self,
        batch_id: str,
        released_by: str,
        force: bool = False
    ) -> Dict[str, Any]:
        """
        Attempt to release a batch.
        
        Args:
            batch_id: The batch identifier
            released_by: Identifier of person/system releasing
            force: Force release even if conditions not met
            
        Returns:
            Release result including CoA if successful
        """
        response = self._client.post(f"/batches/{batch_id}/release", json={
            "released_by": released_by,
            "force": force
        })
        
        if response.status_code == 404:
            raise BatchNotFoundError(f"Batch {batch_id} not found")
        
        response.raise_for_status()
        result = response.json()
        
        if result.get("success"):
            logger.info(f"✓ Batch {batch_id} released by {released_by}")
        else:
            logger.warning(f"✗ Batch {batch_id} release failed: {result.get('message')}")
        
        return result
    
    def get_coa(self, batch_id: str) -> CertificateOfAnalysis:
        """
        Get the Certificate of Analysis for a released batch.
        
        Args:
            batch_id: The batch identifier
            
        Returns:
            CertificateOfAnalysis object
            
        Raises:
            DLTClientError: If no CoA exists for the batch
        """
        response = self._client.get(f"/coas/{batch_id}")
        
        if response.status_code == 404:
            raise DLTClientError(f"No CoA found for batch {batch_id}")
        
        response.raise_for_status()
        data = response.json()
        return CertificateOfAnalysis.from_dict(data["coa"])
    
    # ==================== ALERTS ====================
    
    def get_alerts(
        self,
        batch_id: Optional[str] = None,
        severity: Optional[str] = None,
        limit: int = 100
    ) -> List[QualityAlert]:
        """
        Get quality alerts.
        
        Args:
            batch_id: Optional filter by batch
            severity: Optional filter by severity
            limit: Maximum number of alerts to return
            
        Returns:
            List of QualityAlert objects
        """
        params = {"limit": limit}
        if batch_id:
            params["batch_id"] = batch_id
        if severity:
            params["severity"] = severity
        
        response = self._client.get("/alerts", params=params)
        response.raise_for_status()
        
        data = response.json()
        return [QualityAlert.from_dict(a) for a in data["alerts"]]
    
    # ==================== AUDIT & BLOCKCHAIN ====================
    
    def get_audit_trail(self, batch_id: str) -> List[BlockchainBlock]:
        """
        Get complete audit trail for a batch.
        Suitable for FDA 21 CFR Part 11 compliance.
        
        Args:
            batch_id: The batch identifier
            
        Returns:
            List of all blockchain blocks related to the batch
        """
        response = self._client.get(f"/batches/{batch_id}/audit")
        
        if response.status_code == 404:
            raise BatchNotFoundError(f"Batch {batch_id} not found")
        
        response.raise_for_status()
        data = response.json()
        return [BlockchainBlock.from_dict(b) for b in data["audit_trail"]]
    
    def validate_chain(self) -> Dict[str, Any]:
        """
        Validate the integrity of the entire blockchain.
        
        Returns:
            Validation result with is_valid flag
        """
        response = self._client.get("/chain/validate")
        response.raise_for_status()
        return response.json()
    
    def export_chain(self) -> Dict[str, Any]:
        """
        Export the complete blockchain for backup or audit.
        
        Returns:
            Complete chain export with all blocks
        """
        response = self._client.get("/chain/export")
        response.raise_for_status()
        return response.json()


# ==================== CONVENIENCE FUNCTIONS ====================

def create_client(
    base_url: str = "http://localhost:8000",
    **kwargs
) -> NewtonDLTClient:
    """
    Create a Newton DLT client.
    
    Args:
        base_url: The DLT API server URL
        **kwargs: Additional arguments for NewtonDLTClient
        
    Returns:
        Configured NewtonDLTClient instance
    """
    return NewtonDLTClient(base_url, **kwargs)


# ==================== DEMO ====================

if __name__ == "__main__":
    print("=" * 60)
    print("Newton DLT Client Library - Demo")
    print("=" * 60)
    
    # Check if server is running
    client = NewtonDLTClient()
    
    if not client.is_healthy():
        print("\n⚠️  DLT server is not running!")
        print("   Start it with: python api.py")
        print()
        exit(1)
    
    print("\n✓ Connected to DLT server")
    status = client.get_status()
    print(f"  Blocks: {status['blockchain_length']}")
    print(f"  Active batches: {status['active_batches']}")
    
    # Create a batch
    print(f"\n{'─' * 60}")
    print("Creating batch...")
    
    try:
        batch = client.create_batch(
            batch_id="CLIENT-DEMO-001",
            product_id="PROD-001",
            product_name="Ibuprofen API",
            quality_specs={
                "purity": {"min": 99.0, "max": 100.0},
                "moisture": {"min": 0.0, "max": 0.5},
                "assay": {"min": 98.5, "max": 101.5}
            }
        )
        print(f"✓ Created batch: {batch.batch_id}")
    except BatchAlreadyExistsError:
        batch = client.get_batch("CLIENT-DEMO-001")
        print(f"✓ Using existing batch: {batch.batch_id}")
    
    # Record measurements
    print(f"\n{'─' * 60}")
    print("Recording measurements...")
    
    measurements = [
        {"purity": 99.3, "moisture": 0.22, "assay": 99.8},
        {"purity": 99.5, "moisture": 0.20, "assay": 100.1},
        {"purity": 99.4, "moisture": 0.18, "assay": 99.9},
        {"purity": 99.6, "moisture": 0.19, "assay": 100.0},
        {"purity": 99.5, "moisture": 0.21, "assay": 99.7},
    ]
    
    for i, preds in enumerate(measurements, 1):
        result = client.record_measurement(
            batch_id="CLIENT-DEMO-001",
            predictions=preds,
            instrument_id="NIR-001",
            location="granulator_outlet",
            operator_id="OP-DEMO"
        )
        print(f"  [{i}] Recorded: {result.measurement_id}")
        
        if result.was_released:
            print(f"\n🎉 BATCH RELEASED!")
            break
    
    # Check final status
    print(f"\n{'─' * 60}")
    batch = client.get_batch("CLIENT-DEMO-001")
    print(f"Final status: {batch.status.upper()}")
    print(f"Measurements: {batch.measurement_count}")
    
    if batch.is_released:
        coa = client.get_coa("CLIENT-DEMO-001")
        print(f"\n📜 Certificate of Analysis")
        print(f"   COA ID: {coa.coa_id}")
        print(f"   All Passed: {'Yes' if coa.all_passed() else 'No'}")
        print(f"   Blockchain Hash: {coa.blockchain_hash[:32]}...")
    
    # Validate chain
    validation = client.validate_chain()
    print(f"\n✓ Chain validation: {'VALID' if validation['is_valid'] else 'INVALID'}")
    
    client.close()
    print(f"\n{'=' * 60}")
    print("Demo complete!")

