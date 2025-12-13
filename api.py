"""
Newton Insights DLT - REST API
FastAPI-based API for Newton Insights platform integration
"""

from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Dict, List, Optional, Any
from datetime import datetime
import uvicorn

from blockchain import (
    NewtonBlockchain,
    SpectroscopyMeasurement,
    BatchStatus,
    hash_generator
)
from contracts import (
    QualityMonitorContract,
    AutoReleaseContract,
    BatchLifecycleContract
)


# ==================== PYDANTIC MODELS ====================

class MeasurementCreate(BaseModel):
    """Request model for creating a new spectroscopy measurement."""
    measurement_id: str = Field(..., example="MEAS-0001")
    batch_id: str = Field(..., example="BATCH-2025-1201-A")
    instrument_id: str = Field(..., example="NIR-001")
    operator_id: Optional[str] = Field(None, example="OP-123")
    
    # Spectrum data
    spectrum_hash: Optional[str] = Field(None, description="Pre-computed hash of raw spectrum")
    raw_spectrum_data: Optional[str] = Field(None, description="Raw spectrum data to hash")
    wavelength_range: List[float] = Field([900, 1700], example=[900, 1700])
    
    # Predictions from Newton Insights ML models
    predictions: Dict[str, float] = Field(..., example={"purity": 99.2, "moisture": 0.3})
    confidence_scores: Optional[Dict[str, float]] = Field(None, example={"purity": 0.95})
    
    # Metadata
    sample_type: str = Field("inline", example="inline")
    location: str = Field(..., example="reactor_1")
    
    class Config:
        json_schema_extra = {
            "example": {
                "measurement_id": "MEAS-0001",
                "batch_id": "BATCH-2025-1201-A",
                "instrument_id": "NIR-001",
                "operator_id": "OP-123",
                "wavelength_range": [900, 1700],
                "predictions": {"purity": 99.2, "moisture": 0.3, "api_content": 98.5},
                "confidence_scores": {"purity": 0.95, "moisture": 0.92, "api_content": 0.94},
                "sample_type": "inline",
                "location": "reactor_1"
            }
        }


class BatchCreate(BaseModel):
    """Request model for creating a new batch."""
    batch_id: str = Field(..., example="BATCH-2025-1201-A")
    product_id: str = Field(..., example="PROD-001")
    product_name: str = Field(..., example="Acetaminophen API")
    quality_specs: Dict[str, Dict[str, float]] = Field(
        ...,
        example={
            "purity": {"min": 99.0, "max": 100.0},
            "moisture": {"min": 0.0, "max": 0.5}
        }
    )


class BatchStatusUpdate(BaseModel):
    """Request model for updating batch status."""
    status: str = Field(..., example="on_hold")
    reason: str = Field("", example="Manual quality review required")


class ReleaseRequest(BaseModel):
    """Request model for batch release."""
    released_by: str = Field(..., example="QA-MANAGER-001")
    force: bool = Field(False, description="Force release even if conditions not met")


class BlockchainResponse(BaseModel):
    """Standard response with blockchain hash."""
    success: bool
    message: str
    block_hash: Optional[str] = None
    data: Optional[Dict[str, Any]] = None


class ChainValidationResponse(BaseModel):
    """Response for chain validation."""
    is_valid: bool
    message: str
    block_count: int
    latest_hash: str


# ==================== API SETUP ====================

app = FastAPI(
    title="Newton Insights DLT API",
    description="""
    ## Blockchain API for Spectroscopy Data in Chemical Manufacturing
    
    This API provides endpoints for:
    - **Measurements**: Record spectroscopy measurements on the blockchain
    - **Batches**: Create and manage manufacturing batches
    - **Smart Contracts**: Automated quality monitoring and batch release
    - **Audit**: Retrieve immutable audit trails for FDA 21 CFR Part 11 compliance
    
    ### Integration with Newton Insights
    
    This DLT layer integrates with the Newton Insights spectroscopy platform
    to provide immutable, tamper-proof records of all inline measurements
    and quality decisions.
    """,
    version="1.0.0",
    contact={
        "name": "Newton Insights",
        "url": "https://newton-insights.com"
    }
)

# CORS middleware for Newton Insights frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize blockchain and contracts
blockchain = NewtonBlockchain()
quality_contract = QualityMonitorContract("QM-001", blockchain)
release_contract = AutoReleaseContract("AR-001", blockchain, min_measurements=5)
lifecycle_contract = BatchLifecycleContract(
    "LC-001", blockchain, quality_contract, release_contract
)


# ==================== HEALTH & STATUS ====================

@app.get("/", tags=["Status"])
async def root():
    """API root - returns service info."""
    return {
        "service": "Newton Insights DLT",
        "version": "1.0.0",
        "blockchain_length": len(blockchain),
        "active_batches": len(blockchain.batches)
    }


@app.get("/health", tags=["Status"])
async def health_check():
    """Health check endpoint."""
    is_valid, message = blockchain.validate_chain()
    return {
        "status": "healthy" if is_valid else "degraded",
        "chain_valid": is_valid,
        "chain_message": message,
        "block_count": len(blockchain)
    }


# ==================== MEASUREMENTS ====================

@app.post("/measurements", response_model=BlockchainResponse, tags=["Measurements"])
async def create_measurement(measurement: MeasurementCreate, background_tasks: BackgroundTasks):
    """
    Record a spectroscopy measurement on the blockchain.
    
    This endpoint:
    1. Validates the batch exists
    2. Creates an immutable measurement record
    3. Runs quality monitoring smart contract
    4. Triggers auto-release if conditions are met
    """
    # Generate spectrum hash if raw data provided
    spectrum_hash = measurement.spectrum_hash
    if not spectrum_hash and measurement.raw_spectrum_data:
        spectrum_hash = hash_generator(measurement.raw_spectrum_data)
    elif not spectrum_hash:
        spectrum_hash = hash_generator(f"{measurement.measurement_id}_{datetime.utcnow().isoformat()}")
    
    # Create measurement object
    spectro_measurement = SpectroscopyMeasurement(
        measurement_id=measurement.measurement_id,
        timestamp=datetime.utcnow().isoformat() + "Z",
        batch_id=measurement.batch_id,
        instrument_id=measurement.instrument_id,
        operator_id=measurement.operator_id,
        spectrum_hash=spectrum_hash,
        wavelength_range=tuple(measurement.wavelength_range),
        predictions=measurement.predictions,
        confidence_scores=measurement.confidence_scores or {},
        sample_type=measurement.sample_type,
        location=measurement.location
    )
    
    try:
        # Record on blockchain
        block = blockchain.record_measurement(spectro_measurement)
        
        # Run lifecycle contract (quality checks + auto-release)
        lifecycle_result = lifecycle_contract.on_measurement(spectro_measurement)
        
        return BlockchainResponse(
            success=True,
            message="Measurement recorded on blockchain",
            block_hash=block.hash,
            data={
                "block_index": block.index,
                "measurement_id": measurement.measurement_id,
                "batch_id": measurement.batch_id,
                "lifecycle_actions": lifecycle_result.get("actions", [])
            }
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/measurements/{measurement_id}", tags=["Measurements"])
async def get_measurement(measurement_id: str):
    """Get a specific measurement from the blockchain."""
    for block in blockchain.chain:
        if block.data.get("measurement_id") == measurement_id:
            return {
                "success": True,
                "block": block.to_dict()
            }
    raise HTTPException(status_code=404, detail=f"Measurement {measurement_id} not found")


# ==================== BATCHES ====================

@app.post("/batches", response_model=BlockchainResponse, tags=["Batches"])
async def create_batch(batch: BatchCreate):
    """
    Create a new manufacturing batch to track.
    
    Quality specs define the acceptable ranges for each parameter.
    Smart contracts will monitor measurements against these specs.
    """
    try:
        block = blockchain.create_batch(
            batch_id=batch.batch_id,
            product_id=batch.product_id,
            product_name=batch.product_name,
            quality_specs=batch.quality_specs
        )
        
        return BlockchainResponse(
            success=True,
            message=f"Batch {batch.batch_id} created",
            block_hash=block.hash,
            data={
                "block_index": block.index,
                "batch_id": batch.batch_id,
                "quality_specs": batch.quality_specs
            }
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/batches", tags=["Batches"])
async def list_batches(
    status: Optional[str] = Query(None, description="Filter by status")
):
    """List all batches, optionally filtered by status."""
    batches = []
    for batch_id, batch in blockchain.batches.items():
        if status is None or batch.status.value == status:
            batches.append(batch.to_dict())
    return {"batches": batches, "count": len(batches)}


@app.get("/batches/{batch_id}", tags=["Batches"])
async def get_batch(batch_id: str):
    """Get detailed information about a specific batch."""
    batch = blockchain.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    
    measurements = blockchain.get_batch_measurements(batch_id)
    
    return {
        "batch": batch.to_dict(),
        "measurement_count": len(measurements),
        "latest_measurement": measurements[-1].to_dict() if measurements else None
    }


@app.put("/batches/{batch_id}/status", response_model=BlockchainResponse, tags=["Batches"])
async def update_batch_status(batch_id: str, update: BatchStatusUpdate):
    """Manually update batch status."""
    try:
        new_status = BatchStatus(update.status)
    except ValueError:
        valid = [s.value for s in BatchStatus]
        raise HTTPException(
            status_code=400, 
            detail=f"Invalid status. Valid options: {valid}"
        )
    
    try:
        block = blockchain.update_batch_status(batch_id, new_status, update.reason)
        return BlockchainResponse(
            success=True,
            message=f"Batch status updated to {new_status.value}",
            block_hash=block.hash,
            data={"batch_id": batch_id, "new_status": new_status.value}
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/batches/{batch_id}/measurements", tags=["Batches"])
async def get_batch_measurements(batch_id: str):
    """Get all measurements for a specific batch."""
    batch = blockchain.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    
    measurements = blockchain.get_batch_measurements(batch_id)
    return {
        "batch_id": batch_id,
        "measurements": [block.to_dict() for block in measurements],
        "count": len(measurements)
    }


@app.get("/batches/{batch_id}/audit", tags=["Batches"])
async def get_batch_audit_trail(batch_id: str):
    """
    Get complete audit trail for a batch.
    Suitable for FDA 21 CFR Part 11 compliance.
    """
    batch = blockchain.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    
    audit_trail = blockchain.get_audit_trail(batch_id)
    return {
        "batch_id": batch_id,
        "audit_trail": audit_trail,
        "record_count": len(audit_trail),
        "chain_valid": blockchain.validate_chain()[0]
    }


# ==================== RELEASE ====================

@app.post("/batches/{batch_id}/release", response_model=BlockchainResponse, tags=["Release"])
async def release_batch(batch_id: str, request: ReleaseRequest):
    """
    Attempt to release a batch.
    
    Checks all release conditions:
    - Minimum measurements taken
    - Recent measurements within spec
    - No critical quality alerts
    
    If conditions are met, generates a Certificate of Analysis.
    """
    batch = blockchain.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    
    # Check conditions
    can_release, details = release_contract.check_release_conditions(batch_id)
    
    if not can_release and not request.force:
        return BlockchainResponse(
            success=False,
            message="Release conditions not met",
            data=details
        )
    
    # Execute release
    execution = release_contract.execute(batch_id, request.released_by)
    
    if execution.result == "RELEASED":
        coa = release_contract.coas_generated[-1] if release_contract.coas_generated else None
        return BlockchainResponse(
            success=True,
            message="Batch released successfully",
            block_hash=blockchain.get_latest_block().hash,
            data={
                "batch_id": batch_id,
                "coa": coa.to_dict() if coa else None,
                "release_details": execution.details
            }
        )
    else:
        return BlockchainResponse(
            success=False,
            message=f"Release failed: {execution.result}",
            data=execution.details
        )


@app.get("/batches/{batch_id}/release-check", tags=["Release"])
async def check_release_conditions(batch_id: str):
    """Check if a batch is eligible for release without executing."""
    batch = blockchain.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    
    can_release, details = release_contract.check_release_conditions(batch_id)
    return {
        "batch_id": batch_id,
        "can_release": can_release,
        "details": details
    }


@app.get("/coas/{batch_id}", tags=["Release"])
async def get_certificate_of_analysis(batch_id: str):
    """Get the Certificate of Analysis for a released batch."""
    for coa in release_contract.coas_generated:
        if coa.batch_id == batch_id:
            return {"coa": coa.to_dict()}
    raise HTTPException(status_code=404, detail=f"No CoA found for batch {batch_id}")


# ==================== ALERTS ====================

@app.get("/alerts", tags=["Alerts"])
async def get_alerts(
    batch_id: Optional[str] = None,
    severity: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000)
):
    """Get quality alerts from the monitoring contract."""
    alerts = quality_contract.alerts
    
    if batch_id:
        alerts = [a for a in alerts if a.batch_id == batch_id]
    if severity:
        alerts = [a for a in alerts if a.severity.value == severity]
    
    alerts = alerts[-limit:]  # Most recent
    
    return {
        "alerts": [a.to_dict() for a in alerts],
        "count": len(alerts)
    }


# ==================== CHAIN ====================

@app.get("/chain", tags=["Blockchain"])
async def get_chain(
    start: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000)
):
    """Get the full blockchain (paginated)."""
    blocks = blockchain.chain[start:start + limit]
    return {
        "blocks": [block.to_dict() for block in blocks],
        "total_blocks": len(blockchain),
        "start": start,
        "limit": limit
    }


@app.get("/chain/validate", response_model=ChainValidationResponse, tags=["Blockchain"])
async def validate_chain():
    """Validate the integrity of the entire blockchain."""
    is_valid, message = blockchain.validate_chain()
    return ChainValidationResponse(
        is_valid=is_valid,
        message=message,
        block_count=len(blockchain),
        latest_hash=blockchain.get_latest_block().hash
    )


@app.get("/chain/export", tags=["Blockchain"])
async def export_chain():
    """Export the complete blockchain for backup or audit."""
    return {
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "block_count": len(blockchain),
        "chain": blockchain.export_chain()
    }


# ==================== MAIN ====================

if __name__ == "__main__":
    print("=" * 60)
    print("Starting Newton Insights DLT API Server")
    print("=" * 60)
    print("\nAPI Documentation available at:")
    print("  - Swagger UI: http://localhost:8000/docs")
    print("  - ReDoc: http://localhost:8000/redoc")
    print()
    
    uvicorn.run(app, host="0.0.0.0", port=8000)

