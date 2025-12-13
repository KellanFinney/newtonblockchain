"""
Newton Insights DLT - Spectroscopy Blockchain
Immutable ledger for inline chemical manufacturing monitoring
"""

import hashlib
import json
from datetime import datetime
from typing import Optional, Dict, List, Any
from dataclasses import dataclass, asdict
from enum import Enum


def hash_generator(data: str) -> str:
    """Generate SHA-256 hash from string data."""
    return hashlib.sha256(data.encode()).hexdigest()


def hash_dict(data: dict) -> str:
    """Generate SHA-256 hash from dictionary (deterministic JSON serialization)."""
    json_str = json.dumps(data, sort_keys=True, default=str)
    return hash_generator(json_str)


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


@dataclass
class SpectroscopyMeasurement:
    """Represents a single spectroscopy measurement from Newton Insights."""
    measurement_id: str
    timestamp: str
    batch_id: str
    instrument_id: str
    operator_id: Optional[str]
    
    # Spectroscopy data
    spectrum_hash: str  # Hash of raw spectrum data (stored externally)
    wavelength_range: tuple  # e.g., (900, 1700) nm for NIR
    
    # ML Predictions from Newton Insights models
    predictions: Dict[str, float]  # e.g., {"purity": 99.2, "moisture": 0.3, "api_content": 98.5}
    confidence_scores: Dict[str, float]  # Model confidence for each prediction
    
    # Metadata
    sample_type: str  # e.g., "inline", "at-line", "raw_material"
    location: str  # e.g., "reactor_1", "dryer_outlet"
    
    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Batch:
    """Represents a manufacturing batch being tracked."""
    batch_id: str
    product_id: str
    product_name: str
    created_at: str
    status: BatchStatus
    
    # Quality specifications
    quality_specs: Dict[str, Dict[str, float]]  # e.g., {"purity": {"min": 99.0, "max": 100.0}}
    
    # Aggregated measurements
    measurement_count: int = 0
    latest_predictions: Dict[str, float] = None
    
    # Release info
    released_at: Optional[str] = None
    released_by: Optional[str] = None
    coa_hash: Optional[str] = None
    
    def __post_init__(self):
        if self.latest_predictions is None:
            self.latest_predictions = {}
    
    def to_dict(self) -> dict:
        data = asdict(self)
        data['status'] = self.status.value
        return data


class Block:
    """A block in the Newton Insights blockchain."""
    
    def __init__(
        self,
        index: int,
        timestamp: str,
        block_type: BlockType,
        data: dict,
        prev_hash: str,
        block_hash: Optional[str] = None
    ):
        self.index = index
        self.timestamp = timestamp
        self.block_type = block_type
        self.data = data
        self.prev_hash = prev_hash
        self.hash = block_hash or self._calculate_hash()
    
    def _calculate_hash(self) -> str:
        """Calculate the hash of this block."""
        block_content = {
            "index": self.index,
            "timestamp": self.timestamp,
            "block_type": self.block_type.value,
            "data": self.data,
            "prev_hash": self.prev_hash
        }
        return hash_dict(block_content)
    
    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "block_type": self.block_type.value,
            "data": self.data,
            "prev_hash": self.prev_hash,
            "hash": self.hash
        }
    
    def __repr__(self):
        return f"Block(index={self.index}, type={self.block_type.value}, hash={self.hash[:16]}...)"


class NewtonBlockchain:
    """
    Newton Insights Spectroscopy Blockchain
    
    Immutable ledger for:
    - Spectroscopy measurements
    - Batch tracking
    - Quality release decisions
    - Audit trails for FDA 21 CFR Part 11 compliance
    """
    
    def __init__(self):
        self.chain: List[Block] = []
        self.batches: Dict[str, Batch] = {}  # In-memory batch state
        self.pending_measurements: List[SpectroscopyMeasurement] = []
        
        # Create genesis block
        self._create_genesis_block()
    
    def _create_genesis_block(self):
        """Create the first block in the chain."""
        genesis_data = {
            "message": "Newton Insights DLT Genesis Block",
            "version": "1.0.0",
            "created_by": "Newton Insights Platform"
        }
        genesis = Block(
            index=0,
            timestamp=datetime.utcnow().isoformat() + "Z",
            block_type=BlockType.GENESIS,
            data=genesis_data,
            prev_hash="0" * 64
        )
        self.chain.append(genesis)
    
    def get_latest_block(self) -> Block:
        """Get the most recent block in the chain."""
        return self.chain[-1]
    
    def add_block(self, block_type: BlockType, data: dict) -> Block:
        """Add a new block to the chain."""
        new_block = Block(
            index=len(self.chain),
            timestamp=datetime.utcnow().isoformat() + "Z",
            block_type=block_type,
            data=data,
            prev_hash=self.get_latest_block().hash
        )
        self.chain.append(new_block)
        return new_block
    
    # ==================== MEASUREMENT OPERATIONS ====================
    
    def record_measurement(self, measurement: SpectroscopyMeasurement) -> Block:
        """
        Record a spectroscopy measurement on the blockchain.
        This creates an immutable record of the measurement.
        """
        # Validate batch exists
        if measurement.batch_id not in self.batches:
            raise ValueError(f"Batch {measurement.batch_id} does not exist")
        
        batch = self.batches[measurement.batch_id]
        if batch.status in [BatchStatus.RELEASED, BatchStatus.REJECTED]:
            raise ValueError(f"Cannot add measurements to {batch.status.value} batch")
        
        # Add block to chain
        block = self.add_block(
            block_type=BlockType.MEASUREMENT,
            data=measurement.to_dict()
        )
        
        # Update batch state
        batch.measurement_count += 1
        batch.latest_predictions = measurement.predictions
        
        return block
    
    # ==================== BATCH OPERATIONS ====================
    
    def create_batch(
        self,
        batch_id: str,
        product_id: str,
        product_name: str,
        quality_specs: Dict[str, Dict[str, float]]
    ) -> Block:
        """
        Create a new manufacturing batch to track.
        
        quality_specs example:
        {
            "purity": {"min": 99.0, "max": 100.0},
            "moisture": {"min": 0.0, "max": 0.5},
            "api_content": {"min": 98.0, "max": 102.0}
        }
        """
        if batch_id in self.batches:
            raise ValueError(f"Batch {batch_id} already exists")
        
        batch = Batch(
            batch_id=batch_id,
            product_id=product_id,
            product_name=product_name,
            created_at=datetime.utcnow().isoformat() + "Z",
            status=BatchStatus.IN_PROGRESS,
            quality_specs=quality_specs
        )
        
        self.batches[batch_id] = batch
        
        block = self.add_block(
            block_type=BlockType.BATCH_CREATE,
            data=batch.to_dict()
        )
        
        return block
    
    def update_batch_status(self, batch_id: str, new_status: BatchStatus, reason: str = "") -> Block:
        """Update the status of a batch."""
        if batch_id not in self.batches:
            raise ValueError(f"Batch {batch_id} does not exist")
        
        batch = self.batches[batch_id]
        old_status = batch.status
        batch.status = new_status
        
        block = self.add_block(
            block_type=BlockType.BATCH_UPDATE,
            data={
                "batch_id": batch_id,
                "old_status": old_status.value,
                "new_status": new_status.value,
                "reason": reason
            }
        )
        
        return block
    
    def get_batch(self, batch_id: str) -> Optional[Batch]:
        """Get batch information."""
        return self.batches.get(batch_id)
    
    def get_batch_measurements(self, batch_id: str) -> List[Block]:
        """Get all measurement blocks for a specific batch."""
        return [
            block for block in self.chain
            if block.block_type == BlockType.MEASUREMENT
            and block.data.get("batch_id") == batch_id
        ]
    
    # ==================== CHAIN VALIDATION ====================
    
    def validate_chain(self) -> tuple[bool, str]:
        """
        Validate the entire blockchain integrity.
        Returns (is_valid, message)
        """
        for i in range(1, len(self.chain)):
            current = self.chain[i]
            previous = self.chain[i - 1]
            
            # Check hash integrity
            if current.hash != current._calculate_hash():
                return False, f"Block {i} hash is invalid"
            
            # Check chain linkage
            if current.prev_hash != previous.hash:
                return False, f"Block {i} prev_hash doesn't match block {i-1} hash"
        
        return True, "Chain is valid"
    
    # ==================== AUDIT & EXPORT ====================
    
    def get_audit_trail(self, batch_id: Optional[str] = None) -> List[dict]:
        """
        Get complete audit trail, optionally filtered by batch.
        Suitable for FDA 21 CFR Part 11 compliance.
        """
        trail = []
        for block in self.chain:
            if batch_id is None or block.data.get("batch_id") == batch_id:
                trail.append(block.to_dict())
        return trail
    
    def export_chain(self) -> List[dict]:
        """Export the entire chain as JSON-serializable list."""
        return [block.to_dict() for block in self.chain]
    
    def __len__(self):
        return len(self.chain)
    
    def __repr__(self):
        return f"NewtonBlockchain(blocks={len(self.chain)}, batches={len(self.batches)})"


# ==================== DEMO ====================

if __name__ == "__main__":
    # Initialize blockchain
    chain = NewtonBlockchain()
    print(f"Initialized: {chain}")
    
    # Create a batch
    chain.create_batch(
        batch_id="BATCH-2025-1201-A",
        product_id="PROD-001",
        product_name="Acetaminophen API",
        quality_specs={
            "purity": {"min": 99.0, "max": 100.0},
            "moisture": {"min": 0.0, "max": 0.5},
            "api_content": {"min": 98.0, "max": 102.0}
        }
    )
    print(f"Created batch: BATCH-2025-1201-A")
    
    # Record some measurements
    for i in range(3):
        measurement = SpectroscopyMeasurement(
            measurement_id=f"MEAS-{i+1:04d}",
            timestamp=datetime.utcnow().isoformat() + "Z",
            batch_id="BATCH-2025-1201-A",
            instrument_id="NIR-001",
            operator_id="OP-123",
            spectrum_hash=hash_generator(f"raw_spectrum_data_{i}"),
            wavelength_range=(900, 1700),
            predictions={"purity": 99.2 + i*0.1, "moisture": 0.3, "api_content": 99.5},
            confidence_scores={"purity": 0.95, "moisture": 0.92, "api_content": 0.94},
            sample_type="inline",
            location="reactor_1"
        )
        chain.record_measurement(measurement)
        print(f"Recorded: {measurement.measurement_id}")
    
    # Validate chain
    is_valid, message = chain.validate_chain()
    print(f"\nChain validation: {message}")
    
    # Print chain
    print(f"\n{'='*60}")
    print("BLOCKCHAIN STATE")
    print(f"{'='*60}")
    for block in chain.chain:
        print(f"\n{block}")
        print(f"  Type: {block.block_type.value}")
        print(f"  Hash: {block.hash}")
        print(f"  Prev: {block.prev_hash[:32]}...")

