"""
Newton Insights DLT - REST API
FastAPI server with authentication, configurable CORS, rate limiting,
structured logging, and SQLite persistence.
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from blockchain import (
    BatchStatus,
    NewtonBlockchain,
    SpectroscopyMeasurement,
    hash_generator,
)
from config import settings
from contracts import (
    AutoReleaseContract,
    BatchLifecycleContract,
    CertificateOfAnalysis,
    QualityAlert,
    QualityMonitorContract,
)
from database import (
    AlertRecord,
    BatchRecord,
    BlockRecord,
    COARecord,
    init_db,
    get_db_session,
    save_alert,
    save_batch,
    save_block,
    save_coa,
)
from logging_config import setup_logging

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

setup_logging(level=settings.LOG_LEVEL, fmt=settings.LOG_FORMAT)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------

limiter = Limiter(key_func=get_remote_address, default_limits=["200/minute"])

# ---------------------------------------------------------------------------
# Application state helpers
# ---------------------------------------------------------------------------


def _build_contracts(chain: NewtonBlockchain):
    qc = QualityMonitorContract("QM-001", chain)
    rc = AutoReleaseContract(
        "AR-001",
        chain,
        qc,
        min_measurements=settings.MIN_MEASUREMENTS,
        lookback_measurements=settings.LOOKBACK_MEASUREMENTS,
    )
    lc = BatchLifecycleContract("LC-001", chain, qc, rc)
    return qc, rc, lc


def _load_state(chain: NewtonBlockchain, qc: QualityMonitorContract, rc: AutoReleaseContract) -> None:
    """Reload blockchain state from the database after a restart."""
    from blockchain import Block, BlockType, Batch, BatchStatus as BS

    with get_db_session() as db:
        block_records = db.query(BlockRecord).order_by(BlockRecord.index).all()
        if block_records:
            chain.chain.clear()
            for r in block_records:
                block = Block(
                    index=r.index,
                    timestamp=r.timestamp,
                    block_type=BlockType(r.block_type),
                    data=r.data,
                    prev_hash=r.prev_hash,
                    block_hash=r.hash,
                    hmac_signature=r.hmac_signature,
                )
                chain.chain.append(block)
            logger.info("Loaded %d blocks from database", len(chain.chain))

        batch_records = db.query(BatchRecord).all()
        for r in batch_records:
            batch = Batch(
                batch_id=r.batch_id,
                product_id=r.product_id,
                product_name=r.product_name,
                created_at=r.created_at,
                status=BS(r.status),
                quality_specs=r.quality_specs,
                measurement_count=r.measurement_count,
                latest_predictions=r.latest_predictions,
                released_at=r.released_at,
                released_by=r.released_by,
                coa_hash=r.coa_hash,
            )
            chain.batches[r.batch_id] = batch
        logger.info("Loaded %d batches from database", len(chain.batches))

        alert_records = db.query(AlertRecord).all()
        from contracts import AlertSeverity
        for r in alert_records:
            alert = QualityAlert(
                alert_id=r.alert_id,
                timestamp=r.timestamp,
                batch_id=r.batch_id,
                measurement_id=r.measurement_id,
                severity=AlertSeverity(r.severity),
                parameter=r.parameter,
                value=r.value,
                spec_min=r.spec_min,
                spec_max=r.spec_max,
                message=r.message,
            )
            qc.alerts.append(alert)
            # Restore counter to the highest seen ID number
            try:
                num = int(r.alert_id.split("-")[-1])
                qc.alert_counter = max(qc.alert_counter, num)
            except (ValueError, IndexError):
                pass
        logger.info("Loaded %d alerts from database", len(qc.alerts))

        coa_records = db.query(COARecord).all()
        for r in coa_records:
            coa = CertificateOfAnalysis(
                coa_id=r.coa_id,
                batch_id=r.batch_id,
                product_id=r.product_id,
                product_name=r.product_name,
                generated_at=r.generated_at,
                quality_results=r.quality_results,
                total_measurements=r.total_measurements,
                measurement_period=r.measurement_period,
                blockchain_hash=r.blockchain_hash,
                batch_chain_root=r.batch_chain_root,
                released_by=r.released_by,
                release_method=r.release_method,
            )
            rc.coas_generated.append(coa)
        logger.info("Loaded %d CoAs from database", len(rc.coas_generated))


# ---------------------------------------------------------------------------
# FastAPI lifespan
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()

    chain = NewtonBlockchain()
    qc, rc, lc = _build_contracts(chain)
    _load_state(chain, qc, rc)

    # Expose via app.state so tests and endpoints can access them
    app.state.blockchain = chain
    app.state.quality_contract = qc
    app.state.release_contract = rc
    app.state.lifecycle_contract = lc

    logger.info("Newton Insights DLT API started", extra={"config": str(settings)})
    yield
    logger.info("Newton Insights DLT API shutting down")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Newton Insights DLT API",
    description=(
        "Blockchain API for spectroscopy data in chemical manufacturing. "
        "Provides immutable records of inline measurements and quality decisions "
        "for FDA 21 CFR Part 11 compliance."
    ),
    version="1.1.0",
    lifespan=lifespan,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_api_key(api_key: str = Security(_api_key_header)) -> None:
    """Dependency: validate the X-API-Key header when API_KEY is configured."""
    if not settings.API_KEY:
        return  # auth disabled – warn only at startup
    if not api_key or api_key != settings.API_KEY:
        logger.warning("Rejected request with invalid API key")
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


# ---------------------------------------------------------------------------
# Convenience accessors (avoid app import inside lifespan closures)
# ---------------------------------------------------------------------------


def _chain(request: Request) -> NewtonBlockchain:
    return request.app.state.blockchain


def _qc(request: Request) -> QualityMonitorContract:
    return request.app.state.quality_contract


def _rc(request: Request) -> AutoReleaseContract:
    return request.app.state.release_contract


def _lc(request: Request) -> BatchLifecycleContract:
    return request.app.state.lifecycle_contract


# ---------------------------------------------------------------------------
# Pydantic request/response models
# ---------------------------------------------------------------------------


class MeasurementCreate(BaseModel):
    measurement_id: str = Field(..., examples=["MEAS-0001"])
    batch_id: str = Field(..., examples=["BATCH-2025-1201-A"])
    instrument_id: str = Field(..., examples=["NIR-001"])
    operator_id: Optional[str] = Field(None, examples=["OP-123"])
    spectrum_hash: Optional[str] = Field(None)
    raw_spectrum_data: Optional[str] = Field(None)
    wavelength_range: List[float] = Field([900, 1700])
    predictions: Dict[str, float] = Field(..., examples=[{"purity": 99.2, "moisture": 0.3}])
    confidence_scores: Optional[Dict[str, float]] = Field(None)
    sample_type: str = Field("inline")
    location: str = Field(..., examples=["reactor_1"])


class BatchCreate(BaseModel):
    batch_id: str = Field(..., examples=["BATCH-2025-1201-A"])
    product_id: str = Field(..., examples=["PROD-001"])
    product_name: str = Field(..., examples=["Acetaminophen API"])
    quality_specs: Dict[str, Dict[str, float]] = Field(
        ...,
        examples=[{"purity": {"min": 99.0, "max": 100.0}, "moisture": {"min": 0.0, "max": 0.5}}],
    )


class BatchStatusUpdate(BaseModel):
    status: str = Field(..., examples=["on_hold"])
    reason: str = Field("", examples=["Manual quality review required"])


class ReleaseRequest(BaseModel):
    released_by: str = Field(..., examples=["QA-MANAGER-001"])


class BlockchainResponse(BaseModel):
    success: bool
    message: str
    block_hash: Optional[str] = None
    data: Optional[Dict[str, Any]] = None


class ChainValidationResponse(BaseModel):
    is_valid: bool
    message: str
    block_count: int
    latest_hash: str


# ---------------------------------------------------------------------------
# Auth dependency shorthand
# ---------------------------------------------------------------------------

_AUTH = Depends(require_api_key)

# ---------------------------------------------------------------------------
# Health & status
# ---------------------------------------------------------------------------


@app.get("/", tags=["Status"])
@limiter.limit("60/minute")
async def root(request: Request):
    chain = _chain(request)
    return {
        "service": "Newton Insights DLT",
        "version": "1.1.0",
        "blockchain_length": len(chain),
        "active_batches": len(chain.batches),
    }


@app.get("/health", tags=["Status"])
@limiter.limit("120/minute")
async def health_check(request: Request):
    chain = _chain(request)
    is_valid, message = chain.validate_chain()
    return {
        "status": "healthy" if is_valid else "degraded",
        "chain_valid": is_valid,
        "chain_message": message,
        "block_count": len(chain),
    }


# ---------------------------------------------------------------------------
# Measurements
# ---------------------------------------------------------------------------


@app.post(
    "/measurements",
    response_model=BlockchainResponse,
    tags=["Measurements"],
    dependencies=[_AUTH],
)
@limiter.limit("120/minute")
async def create_measurement(
    request: Request,
    measurement: MeasurementCreate,
):
    """Record a spectroscopy measurement on the blockchain."""
    chain = _chain(request)
    lifecycle_contract = _lc(request)
    quality_contract = _qc(request)

    spectrum_hash = measurement.spectrum_hash
    if not spectrum_hash and measurement.raw_spectrum_data:
        spectrum_hash = hash_generator(measurement.raw_spectrum_data)
    elif not spectrum_hash:
        # Deterministic fallback: measurement_id + batch_id
        spectrum_hash = hash_generator(
            f"{measurement.measurement_id}:{measurement.batch_id}"
        )

    spectro = SpectroscopyMeasurement(
        measurement_id=measurement.measurement_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        batch_id=measurement.batch_id,
        instrument_id=measurement.instrument_id,
        operator_id=measurement.operator_id,
        spectrum_hash=spectrum_hash,
        wavelength_range=tuple(measurement.wavelength_range),
        predictions=measurement.predictions,
        confidence_scores=measurement.confidence_scores or {},
        sample_type=measurement.sample_type,
        location=measurement.location,
    )

    try:
        block = chain.record_measurement(spectro)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Persist block and updated batch
    with get_db_session() as db:
        save_block(db, BlockRecord(**block.to_dict()))
        save_batch(db, chain.batches[measurement.batch_id].to_dict())

    # Run lifecycle contract (quality checks + potential auto-release)
    lifecycle_result = lifecycle_contract.on_measurement(spectro)

    # Persist any new blocks, alerts, and CoAs produced by the contracts
    with get_db_session() as db:
        # New blocks since the measurement block
        for b in chain.chain[block.index + 1:]:
            save_block(db, BlockRecord(**b.to_dict()))
        save_batch(db, chain.batches[measurement.batch_id].to_dict())
        for alert in quality_contract.alerts:
            save_alert(db, alert.to_dict())
        rc = _rc(request)
        for coa in rc.coas_generated:
            save_coa(db, coa.to_dict())

    return BlockchainResponse(
        success=True,
        message="Measurement recorded on blockchain",
        block_hash=block.hash,
        data={
            "block_index": block.index,
            "measurement_id": measurement.measurement_id,
            "batch_id": measurement.batch_id,
            "lifecycle_actions": lifecycle_result.get("actions", []),
        },
    )


@app.get("/measurements/{measurement_id}", tags=["Measurements"], dependencies=[_AUTH])
@limiter.limit("120/minute")
async def get_measurement(request: Request, measurement_id: str):
    chain = _chain(request)
    for block in chain.chain:
        if block.data.get("measurement_id") == measurement_id:
            return {"success": True, "block": block.to_dict()}
    raise HTTPException(status_code=404, detail=f"Measurement {measurement_id} not found")


# ---------------------------------------------------------------------------
# Batches
# ---------------------------------------------------------------------------


@app.post(
    "/batches",
    response_model=BlockchainResponse,
    tags=["Batches"],
    dependencies=[_AUTH],
)
@limiter.limit("60/minute")
async def create_batch(request: Request, batch: BatchCreate):
    """Create a new manufacturing batch to track."""
    chain = _chain(request)
    try:
        block = chain.create_batch(
            batch_id=batch.batch_id,
            product_id=batch.product_id,
            product_name=batch.product_name,
            quality_specs=batch.quality_specs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    with get_db_session() as db:
        save_block(db, BlockRecord(**block.to_dict()))
        save_batch(db, chain.batches[batch.batch_id].to_dict())

    return BlockchainResponse(
        success=True,
        message=f"Batch {batch.batch_id} created",
        block_hash=block.hash,
        data={
            "block_index": block.index,
            "batch_id": batch.batch_id,
            "quality_specs": batch.quality_specs,
        },
    )


@app.get("/batches", tags=["Batches"], dependencies=[_AUTH])
@limiter.limit("120/minute")
async def list_batches(
    request: Request,
    status: Optional[str] = Query(None, description="Filter by status"),
):
    chain = _chain(request)
    batches = [
        b.to_dict()
        for b in chain.batches.values()
        if status is None or b.status.value == status
    ]
    return {"batches": batches, "count": len(batches)}


@app.get("/batches/{batch_id}", tags=["Batches"], dependencies=[_AUTH])
@limiter.limit("120/minute")
async def get_batch(request: Request, batch_id: str):
    chain = _chain(request)
    batch = chain.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    measurements = chain.get_batch_measurements(batch_id)
    return {
        "batch": batch.to_dict(),
        "measurement_count": len(measurements),
        "latest_measurement": measurements[-1].to_dict() if measurements else None,
    }


@app.put(
    "/batches/{batch_id}/status",
    response_model=BlockchainResponse,
    tags=["Batches"],
    dependencies=[_AUTH],
)
@limiter.limit("30/minute")
async def update_batch_status(
    request: Request, batch_id: str, update: BatchStatusUpdate
):
    """Manually update batch status (subject to state-machine validation)."""
    chain = _chain(request)
    try:
        new_status = BatchStatus(update.status)
    except ValueError:
        valid = [s.value for s in BatchStatus]
        raise HTTPException(
            status_code=400, detail=f"Invalid status. Valid options: {valid}"
        )

    try:
        block = chain.update_batch_status(batch_id, new_status, update.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    with get_db_session() as db:
        save_block(db, BlockRecord(**block.to_dict()))
        save_batch(db, chain.batches[batch_id].to_dict())

    return BlockchainResponse(
        success=True,
        message=f"Batch status updated to {new_status.value}",
        block_hash=block.hash,
        data={"batch_id": batch_id, "new_status": new_status.value},
    )


@app.get("/batches/{batch_id}/measurements", tags=["Batches"], dependencies=[_AUTH])
@limiter.limit("120/minute")
async def get_batch_measurements(request: Request, batch_id: str):
    chain = _chain(request)
    if not chain.get_batch(batch_id):
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    measurements = chain.get_batch_measurements(batch_id)
    return {
        "batch_id": batch_id,
        "measurements": [b.to_dict() for b in measurements],
        "count": len(measurements),
    }


@app.get("/batches/{batch_id}/audit", tags=["Batches"], dependencies=[_AUTH])
@limiter.limit("60/minute")
async def get_batch_audit_trail(request: Request, batch_id: str):
    """Return the complete audit trail for a batch (FDA 21 CFR Part 11)."""
    chain = _chain(request)
    if not chain.get_batch(batch_id):
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    audit_trail = chain.get_audit_trail(batch_id)
    return {
        "batch_id": batch_id,
        "audit_trail": audit_trail,
        "record_count": len(audit_trail),
        "chain_valid": chain.validate_chain()[0],
    }


# ---------------------------------------------------------------------------
# Release
# ---------------------------------------------------------------------------


@app.post(
    "/batches/{batch_id}/release",
    response_model=BlockchainResponse,
    tags=["Release"],
    dependencies=[_AUTH],
)
@limiter.limit("20/minute")
async def release_batch(request: Request, batch_id: str, release_req: ReleaseRequest):
    """
    Attempt to release a batch.

    All four conditions must be met:
    - Minimum measurements recorded
    - Recent measurements within spec
    - No active out-of-spec alerts
    - Valid batch status

    There is no ``force`` option. To override, use the status-update endpoint
    to revert to IN_PROGRESS, resolve the underlying issue, then retry.
    """
    chain = _chain(request)
    rc = _rc(request)

    if not chain.get_batch(batch_id):
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")

    can_release, details = rc.check_release_conditions(batch_id)
    if not can_release:
        return BlockchainResponse(
            success=False,
            message="Release conditions not met",
            data=details,
        )

    execution = rc.execute(batch_id, release_req.released_by)

    if execution.result == "RELEASED":
        coa = rc.coas_generated[-1] if rc.coas_generated else None
        with get_db_session() as db:
            for b in chain.chain:
                save_block(db, BlockRecord(**b.to_dict()))
            save_batch(db, chain.batches[batch_id].to_dict())
            if coa:
                save_coa(db, coa.to_dict())
        return BlockchainResponse(
            success=True,
            message="Batch released successfully",
            block_hash=chain.get_latest_block().hash,
            data={
                "batch_id": batch_id,
                "coa": coa.to_dict() if coa else None,
                "release_details": execution.details,
            },
        )

    return BlockchainResponse(
        success=False,
        message=f"Release failed: {execution.result}",
        data=execution.details,
    )


@app.get("/batches/{batch_id}/release-check", tags=["Release"], dependencies=[_AUTH])
@limiter.limit("120/minute")
async def check_release_conditions(request: Request, batch_id: str):
    """Check release eligibility without executing."""
    chain = _chain(request)
    if not chain.get_batch(batch_id):
        raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")
    rc = _rc(request)
    can_release, details = rc.check_release_conditions(batch_id)
    return {"batch_id": batch_id, "can_release": can_release, "details": details}


@app.get("/coas/{batch_id}", tags=["Release"], dependencies=[_AUTH])
@limiter.limit("60/minute")
async def get_certificate_of_analysis(request: Request, batch_id: str):
    """Retrieve the Certificate of Analysis for a released batch."""
    rc = _rc(request)
    for coa in rc.coas_generated:
        if coa.batch_id == batch_id:
            return {"coa": coa.to_dict()}
    raise HTTPException(status_code=404, detail=f"No CoA found for batch {batch_id}")


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------


@app.get("/alerts", tags=["Alerts"], dependencies=[_AUTH])
@limiter.limit("120/minute")
async def get_alerts(
    request: Request,
    batch_id: Optional[str] = None,
    severity: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000),
):
    qc = _qc(request)
    alerts = qc.alerts
    if batch_id:
        alerts = [a for a in alerts if a.batch_id == batch_id]
    if severity:
        alerts = [a for a in alerts if a.severity.value == severity]
    return {
        "alerts": [a.to_dict() for a in alerts[-limit:]],
        "count": len(alerts),
    }


# ---------------------------------------------------------------------------
# Blockchain
# ---------------------------------------------------------------------------


@app.get("/chain", tags=["Blockchain"], dependencies=[_AUTH])
@limiter.limit("60/minute")
async def get_chain(
    request: Request,
    start: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
):
    chain = _chain(request)
    blocks = chain.chain[start: start + limit]
    return {
        "blocks": [b.to_dict() for b in blocks],
        "total_blocks": len(chain),
        "start": start,
        "limit": limit,
    }


@app.get(
    "/chain/validate",
    response_model=ChainValidationResponse,
    tags=["Blockchain"],
    dependencies=[_AUTH],
)
@limiter.limit("30/minute")
async def validate_chain(request: Request):
    chain = _chain(request)
    is_valid, message = chain.validate_chain()
    return ChainValidationResponse(
        is_valid=is_valid,
        message=message,
        block_count=len(chain),
        latest_hash=chain.get_latest_block().hash,
    )


@app.get("/chain/export", tags=["Blockchain"], dependencies=[_AUTH])
@limiter.limit("10/minute")
async def export_chain(request: Request):
    chain = _chain(request)
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "block_count": len(chain),
        "chain": chain.export_chain(),
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "api:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=False,
    )
