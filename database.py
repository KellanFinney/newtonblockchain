"""
Newton Insights DLT - Database Layer
SQLAlchemy ORM models and session management for persistent storage.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Generator

from sqlalchemy import (
    Column,
    Float,
    Integer,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

try:
    from sqlalchemy import JSON
except ImportError:  # SQLAlchemy < 1.4 fallback (shouldn't happen with >=2.0)
    from sqlalchemy import Text as JSON  # type: ignore

from config import settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ORM Base & Models
# ---------------------------------------------------------------------------


class Base(DeclarativeBase):
    pass


class BlockRecord(Base):
    """Persisted representation of a blockchain Block."""

    __tablename__ = "blocks"

    index = Column(Integer, primary_key=True)
    timestamp = Column(String(64), nullable=False)
    block_type = Column(String(32), nullable=False)
    data = Column(JSON, nullable=False)
    prev_hash = Column(String(64), nullable=False)
    hash = Column(String(64), nullable=False, index=True)
    hmac_signature = Column(String(64), nullable=False)


class BatchRecord(Base):
    """Persisted representation of a manufacturing Batch."""

    __tablename__ = "batches"

    batch_id = Column(String(128), primary_key=True)
    product_id = Column(String(128), nullable=False)
    product_name = Column(String(256), nullable=False)
    created_at = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False)
    quality_specs = Column(JSON, nullable=False)
    measurement_count = Column(Integer, default=0, nullable=False)
    latest_predictions = Column(JSON, nullable=True)
    released_at = Column(String(64), nullable=True)
    released_by = Column(String(128), nullable=True)
    coa_hash = Column(String(64), nullable=True)


class AlertRecord(Base):
    """Persisted quality alert."""

    __tablename__ = "alerts"

    alert_id = Column(String(64), primary_key=True)
    timestamp = Column(String(64), nullable=False)
    batch_id = Column(String(128), nullable=False, index=True)
    measurement_id = Column(String(128), nullable=False)
    severity = Column(String(32), nullable=False)
    parameter = Column(String(128), nullable=False)
    value = Column(Float, nullable=False)
    spec_min = Column(Float, nullable=False)
    spec_max = Column(Float, nullable=False)
    message = Column(Text, nullable=False)


class COARecord(Base):
    """Persisted Certificate of Analysis."""

    __tablename__ = "coas"

    coa_id = Column(String(128), primary_key=True)
    batch_id = Column(String(128), nullable=False, index=True)
    product_id = Column(String(128), nullable=False)
    product_name = Column(String(256), nullable=False)
    generated_at = Column(String(64), nullable=False)
    quality_results = Column(JSON, nullable=False)
    total_measurements = Column(Integer, nullable=False)
    measurement_period = Column(JSON, nullable=False)
    blockchain_hash = Column(String(64), nullable=False)
    batch_chain_root = Column(String(64), nullable=False)
    released_by = Column(String(128), nullable=False)
    release_method = Column(String(32), nullable=False)


# ---------------------------------------------------------------------------
# Engine & session factory
# ---------------------------------------------------------------------------

_connect_args: dict = (
    {"check_same_thread": False}
    if settings.DATABASE_URL.startswith("sqlite")
    else {}
)

engine = create_engine(settings.DATABASE_URL, connect_args=_connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db() -> None:
    """Create all tables if they do not already exist."""
    Base.metadata.create_all(bind=engine)
    logger.info("Database initialised", extra={"db_url": settings.DATABASE_URL})


@contextmanager
def get_db_session() -> Generator[Session, None, None]:
    """Context manager that yields a transactional DB session."""
    session: Session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------


def save_block(session: Session, block: "BlockRecord | dict") -> None:
    """Upsert a block record. Accepts either a BlockRecord or a plain dict."""
    if isinstance(block, dict):
        record = BlockRecord(**block)
    else:
        record = block
    session.merge(record)


def save_batch(session: Session, batch_dict: dict) -> None:
    """Upsert a batch record from a dict."""
    session.merge(BatchRecord(**batch_dict))


def save_alert(session: Session, alert_dict: dict) -> None:
    """Insert an alert record (alert_id is immutable once created)."""
    if not session.get(AlertRecord, alert_dict["alert_id"]):
        session.add(AlertRecord(**alert_dict))


def save_coa(session: Session, coa_dict: dict) -> None:
    """Upsert a CoA record."""
    session.merge(COARecord(**coa_dict))
