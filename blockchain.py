"""
Newton Insights DLT - Spectroscopy Blockchain
Immutable ledger for inline chemical manufacturing monitoring.

Security additions:
- HMAC-SHA256 signature on every block (tamper-evidence beyond hash chain)
- State-machine enforcement for Batch status transitions
"""

from __future__ import annotations

import hashlib
import hmac as _hmac
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set

from config import settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Hashing utilities
# ---------------------------------------------------------------------------


def hash_generator(data: str) -> str:
    """SHA-256 of an arbitrary string."""
    return hashlib.sha256(data.encode()).hexdigest()


def hash_dict(data: dict) -> str:
    """Deterministic SHA-256 of a dictionary."""
    json_str = json.dumps(data, sort_keys=True, default=str)
    return hash_generator(json_str)


def compute_hmac(content: str) -> str:
    """HMAC-SHA256 of *content* using the application SECRET_KEY."""
    return _hmac.new(
        settings.SECRET_KEY.encode(),
        content.encode(),
        hashlib.sha256,
    ).hexdigest()


# ---------------------------------------------------------------------------
# Merkle tree
# ---------------------------------------------------------------------------


def compute_merkle_root(hashes: List[str]) -> str:
    """
    Compute a proper binary Merkle root from a list of hex hashes.

    - Empty list  → hash of empty string
    - Single item → that item's hash (returned unchanged)
    - Odd count   → last element duplicated (standard Bitcoin convention)
    """
    if not hashes:
        return hash_generator("")
    if len(hashes) == 1:
        return hashes[0]
    # Pad to even
    if len(hashes) % 2 == 1:
        hashes = hashes + [hashes[-1]]
    next_level = [
        hash_generator(hashes[i] + hashes[i + 1])
        for i in range(0, len(hashes), 2)
    ]
    return compute_merkle_root(next_level)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class BlockType(Enum):
    GENESIS = "genesis"
    MEASUREMENT = "measurement"
    BATCH_CREATE = "batch_create"
    BATCH_UPDATE = "batch_update"
    BATCH_RELEASE = "batch_release"
    QUALITY_ALERT = "quality_alert"


class BatchStatus(Enum):
    IN_PROGRESS = "in_progress"
    PENDING_RELEASE = "pending_release"
    RELEASED = "released"
    REJECTED = "rejected"
    ON_HOLD = "on_hold"


# Valid state-machine transitions: {from_status: set_of_allowed_to_statuses}
_VALID_TRANSITIONS: Dict[BatchStatus, Set[BatchStatus]] = {
    BatchStatus.IN_PROGRESS: {
        BatchStatus.PENDING_RELEASE,
        BatchStatus.ON_HOLD,
        BatchStatus.REJECTED,
    },
    BatchStatus.PENDING_RELEASE: {
        BatchStatus.RELEASED,
        BatchStatus.IN_PROGRESS,  # revert if new OOS measurement arrives
        BatchStatus.ON_HOLD,
        BatchStatus.REJECTED,
    },
    BatchStatus.ON_HOLD: {
        BatchStatus.IN_PROGRESS,
        BatchStatus.REJECTED,
    },
    BatchStatus.RELEASED: set(),   # terminal
    BatchStatus.REJECTED: set(),   # terminal
}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class SpectroscopyMeasurement:
    """A single spectroscopy measurement from Newton Insights."""

    measurement_id: str
    timestamp: str
    batch_id: str
    instrument_id: str
    operator_id: Optional[str]
    spectrum_hash: str
    wavelength_range: tuple
    predictions: Dict[str, float]
    confidence_scores: Dict[str, float]
    sample_type: str
    location: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Batch:
    """A manufacturing batch being tracked on the ledger."""

    batch_id: str
    product_id: str
    product_name: str
    created_at: str
    status: BatchStatus
    quality_specs: Dict[str, Dict[str, float]]
    measurement_count: int = 0
    latest_predictions: Optional[Dict[str, float]] = None
    released_at: Optional[str] = None
    released_by: Optional[str] = None
    coa_hash: Optional[str] = None

    def __post_init__(self) -> None:
        if self.latest_predictions is None:
            self.latest_predictions = {}

    def to_dict(self) -> dict:
        data = asdict(self)
        data["status"] = self.status.value
        return data


# ---------------------------------------------------------------------------
# Block
# ---------------------------------------------------------------------------


class Block:
    """An immutable entry in the Newton Insights blockchain.

    Each block carries:
    - A SHA-256 hash over its content (standard chain integrity).
    - An HMAC-SHA256 signature over that hash (authenticity / tamper-evidence).
    """

    def __init__(
        self,
        index: int,
        timestamp: str,
        block_type: BlockType,
        data: dict,
        prev_hash: str,
        block_hash: Optional[str] = None,
        hmac_signature: Optional[str] = None,
    ) -> None:
        self.index = index
        self.timestamp = timestamp
        self.block_type = block_type
        self.data = data
        self.prev_hash = prev_hash
        self.hash = block_hash or self._calculate_hash()
        self.hmac_signature = hmac_signature or compute_hmac(self.hash)

    def _calculate_hash(self) -> str:
        block_content = {
            "index": self.index,
            "timestamp": self.timestamp,
            "block_type": self.block_type.value,
            "data": self.data,
            "prev_hash": self.prev_hash,
        }
        return hash_dict(block_content)

    def verify_hmac(self) -> bool:
        """Return True if the stored HMAC matches the current SECRET_KEY."""
        expected = compute_hmac(self.hash)
        return _hmac.compare_digest(expected, self.hmac_signature)

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "block_type": self.block_type.value,
            "data": self.data,
            "prev_hash": self.prev_hash,
            "hash": self.hash,
            "hmac_signature": self.hmac_signature,
        }

    def __repr__(self) -> str:
        return (
            f"Block(index={self.index}, "
            f"type={self.block_type.value}, "
            f"hash={self.hash[:16]}...)"
        )


# ---------------------------------------------------------------------------
# Blockchain
# ---------------------------------------------------------------------------


class NewtonBlockchain:
    """
    Newton Insights Spectroscopy Blockchain.

    Provides an immutable ledger for:
    - Spectroscopy measurements
    - Batch lifecycle tracking
    - Quality release decisions
    - Audit trails for FDA 21 CFR Part 11 compliance
    """

    def __init__(self) -> None:
        self.chain: List[Block] = []
        self.batches: Dict[str, Batch] = {}
        self._create_genesis_block()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _create_genesis_block(self) -> None:
        genesis_data: Dict[str, Any] = {
            "message": "Newton Insights DLT Genesis Block",
            "version": "1.1.0",
            "created_by": "Newton Insights Platform",
        }
        genesis = Block(
            index=0,
            timestamp=datetime.now(timezone.utc).isoformat(),
            block_type=BlockType.GENESIS,
            data=genesis_data,
            prev_hash="0" * 64,
        )
        self.chain.append(genesis)

    def get_latest_block(self) -> Block:
        return self.chain[-1]

    def add_block(self, block_type: BlockType, data: dict) -> Block:
        """Append a new signed block to the chain."""
        new_block = Block(
            index=len(self.chain),
            timestamp=datetime.now(timezone.utc).isoformat(),
            block_type=block_type,
            data=data,
            prev_hash=self.get_latest_block().hash,
        )
        self.chain.append(new_block)
        logger.debug(
            "Block added",
            extra={"block_index": new_block.index, "block_type": block_type.value},
        )
        return new_block

    # ------------------------------------------------------------------
    # Measurement operations
    # ------------------------------------------------------------------

    def record_measurement(self, measurement: SpectroscopyMeasurement) -> Block:
        """Record a spectroscopy measurement on the blockchain."""
        if measurement.batch_id not in self.batches:
            raise ValueError(f"Batch {measurement.batch_id} does not exist")

        batch = self.batches[measurement.batch_id]
        if batch.status in {BatchStatus.RELEASED, BatchStatus.REJECTED}:
            raise ValueError(
                f"Cannot add measurements to a {batch.status.value} batch"
            )

        block = self.add_block(
            block_type=BlockType.MEASUREMENT,
            data=measurement.to_dict(),
        )
        batch.measurement_count += 1
        batch.latest_predictions = measurement.predictions
        logger.info(
            "Measurement recorded",
            extra={
                "batch_id": measurement.batch_id,
                "measurement_id": measurement.measurement_id,
                "block_index": block.index,
            },
        )
        return block

    # ------------------------------------------------------------------
    # Batch operations
    # ------------------------------------------------------------------

    def create_batch(
        self,
        batch_id: str,
        product_id: str,
        product_name: str,
        quality_specs: Dict[str, Dict[str, float]],
    ) -> Block:
        """Create and record a new manufacturing batch."""
        if batch_id in self.batches:
            raise ValueError(f"Batch {batch_id} already exists")

        batch = Batch(
            batch_id=batch_id,
            product_id=product_id,
            product_name=product_name,
            created_at=datetime.now(timezone.utc).isoformat(),
            status=BatchStatus.IN_PROGRESS,
            quality_specs=quality_specs,
        )
        self.batches[batch_id] = batch

        block = self.add_block(
            block_type=BlockType.BATCH_CREATE,
            data=batch.to_dict(),
        )
        logger.info("Batch created", extra={"batch_id": batch_id})
        return block

    def update_batch_status(
        self,
        batch_id: str,
        new_status: BatchStatus,
        reason: str = "",
        _bypass_state_machine: bool = False,
    ) -> Block:
        """
        Update batch status, enforcing valid state-machine transitions.

        Raises ValueError for invalid batches or disallowed transitions.
        Pass ``_bypass_state_machine=True`` only during chain reload from DB.
        """
        if batch_id not in self.batches:
            raise ValueError(f"Batch {batch_id} does not exist")

        batch = self.batches[batch_id]
        old_status = batch.status

        if not _bypass_state_machine:
            allowed = _VALID_TRANSITIONS.get(old_status, set())
            if new_status not in allowed:
                raise ValueError(
                    f"Transition {old_status.value} → {new_status.value} is not allowed. "
                    f"Valid transitions: {[s.value for s in allowed]}"
                )

        batch.status = new_status
        block = self.add_block(
            block_type=BlockType.BATCH_UPDATE,
            data={
                "batch_id": batch_id,
                "old_status": old_status.value,
                "new_status": new_status.value,
                "reason": reason,
            },
        )
        logger.info(
            "Batch status updated",
            extra={
                "batch_id": batch_id,
                "old_status": old_status.value,
                "new_status": new_status.value,
                "reason": reason,
            },
        )
        return block

    def get_batch(self, batch_id: str) -> Optional[Batch]:
        return self.batches.get(batch_id)

    def get_batch_measurements(self, batch_id: str) -> List[Block]:
        return [
            b for b in self.chain
            if b.block_type == BlockType.MEASUREMENT
            and b.data.get("batch_id") == batch_id
        ]

    # ------------------------------------------------------------------
    # Chain validation
    # ------------------------------------------------------------------

    def validate_chain(self) -> tuple[bool, str]:
        """
        Full chain integrity check:
        1. Re-computes SHA-256 hashes and checks linkage.
        2. Verifies HMAC signatures on every block.
        """
        for i in range(1, len(self.chain)):
            current = self.chain[i]
            previous = self.chain[i - 1]

            if current.hash != current._calculate_hash():
                return False, f"Block {i} content hash is invalid"

            if current.prev_hash != previous.hash:
                return False, f"Block {i} prev_hash does not match block {i - 1} hash"

            if not current.verify_hmac():
                return False, f"Block {i} HMAC signature is invalid"

        return True, "Chain is valid"

    # ------------------------------------------------------------------
    # Audit & export
    # ------------------------------------------------------------------

    def get_audit_trail(self, batch_id: Optional[str] = None) -> List[dict]:
        """Full audit trail, optionally filtered by batch."""
        return [
            b.to_dict() for b in self.chain
            if batch_id is None or b.data.get("batch_id") == batch_id
        ]

    def export_chain(self) -> List[dict]:
        return [b.to_dict() for b in self.chain]

    def __len__(self) -> int:
        return len(self.chain)

    def __repr__(self) -> str:
        return (
            f"NewtonBlockchain(blocks={len(self.chain)}, "
            f"batches={len(self.batches)})"
        )


# ---------------------------------------------------------------------------
# Demo
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    chain = NewtonBlockchain()
    print(f"Initialised: {chain}")

    chain.create_batch(
        batch_id="BATCH-2025-1201-A",
        product_id="PROD-001",
        product_name="Acetaminophen API",
        quality_specs={
            "purity": {"min": 99.0, "max": 100.0},
            "moisture": {"min": 0.0, "max": 0.5},
        },
    )

    for i in range(3):
        m = SpectroscopyMeasurement(
            measurement_id=f"MEAS-{i + 1:04d}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            batch_id="BATCH-2025-1201-A",
            instrument_id="NIR-001",
            operator_id="OP-123",
            spectrum_hash=hash_generator(f"raw_spectrum_data_{i}"),
            wavelength_range=(900, 1700),
            predictions={"purity": 99.2 + i * 0.1, "moisture": 0.3},
            confidence_scores={"purity": 0.95, "moisture": 0.92},
            sample_type="inline",
            location="reactor_1",
        )
        chain.record_measurement(m)

    is_valid, message = chain.validate_chain()
    print(f"Chain validation: {message}")
    print(f"Total blocks: {len(chain)}")
