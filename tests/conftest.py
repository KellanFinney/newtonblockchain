"""
Shared pytest fixtures for Newton Insights DLT tests.
"""

from __future__ import annotations

import os
import pytest
from datetime import datetime, timezone
from fastapi.testclient import TestClient

# Use in-memory SQLite for all tests so they don't touch production DB
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "test-secret-key-do-not-use-in-production")
os.environ.setdefault("API_KEY", "test-api-key")
os.environ.setdefault("MIN_MEASUREMENTS", "3")
os.environ.setdefault("LOOKBACK_MEASUREMENTS", "2")
os.environ.setdefault("LOG_FORMAT", "text")

from blockchain import (
    BatchStatus,
    NewtonBlockchain,
    SpectroscopyMeasurement,
    hash_generator,
)
from contracts import (
    AutoReleaseContract,
    BatchLifecycleContract,
    QualityMonitorContract,
)


# ---------------------------------------------------------------------------
# Blockchain / contract fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def chain() -> NewtonBlockchain:
    """Fresh in-memory blockchain."""
    return NewtonBlockchain()


@pytest.fixture
def quality_specs() -> dict:
    return {
        "purity": {"min": 99.0, "max": 100.0},
        "moisture": {"min": 0.0, "max": 0.5},
    }


@pytest.fixture
def chain_with_batch(chain, quality_specs) -> NewtonBlockchain:
    """Blockchain pre-loaded with one batch."""
    chain.create_batch(
        batch_id="BATCH-TEST-001",
        product_id="PROD-001",
        product_name="Test API",
        quality_specs=quality_specs,
    )
    return chain


@pytest.fixture
def quality_contract(chain) -> QualityMonitorContract:
    return QualityMonitorContract("QM-TEST", chain)


@pytest.fixture
def release_contract(chain, quality_contract) -> AutoReleaseContract:
    return AutoReleaseContract(
        "AR-TEST", chain, quality_contract, min_measurements=3, lookback_measurements=2
    )


@pytest.fixture
def lifecycle_contract(
    chain, quality_contract, release_contract
) -> BatchLifecycleContract:
    return BatchLifecycleContract("LC-TEST", chain, quality_contract, release_contract)


def make_measurement(
    batch_id: str = "BATCH-TEST-001",
    measurement_id: str = "MEAS-0001",
    predictions: dict | None = None,
) -> SpectroscopyMeasurement:
    """Helper to construct a SpectroscopyMeasurement."""
    return SpectroscopyMeasurement(
        measurement_id=measurement_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        batch_id=batch_id,
        instrument_id="NIR-001",
        operator_id="OP-TEST",
        spectrum_hash=hash_generator(measurement_id),
        wavelength_range=(900, 1700),
        predictions=predictions or {"purity": 99.5, "moisture": 0.2},
        confidence_scores={"purity": 0.95, "moisture": 0.92},
        sample_type="inline",
        location="reactor_1",
    )


# ---------------------------------------------------------------------------
# API client fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def api_client():
    """
    TestClient wired to a fresh in-memory blockchain and in-memory database.
    The lifespan is executed so contracts and DB tables are initialised.
    """
    # Import here so env vars are already set
    from api import app
    from database import Base, engine

    # Create tables in the in-memory engine
    Base.metadata.create_all(bind=engine)

    with TestClient(app, raise_server_exceptions=True) as client:
        yield client

    # Tear down tables after each test
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def auth_headers() -> dict:
    return {"X-API-Key": "test-api-key"}
