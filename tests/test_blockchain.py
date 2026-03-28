"""
Unit tests for NewtonBlockchain – core chain, HMAC signing, and state machine.
"""

from __future__ import annotations

import pytest

from blockchain import (
    BatchStatus,
    Block,
    BlockType,
    NewtonBlockchain,
    SpectroscopyMeasurement,
    compute_merkle_root,
    compute_hmac,
    hash_generator,
)
from tests.conftest import make_measurement


# ---------------------------------------------------------------------------
# Genesis block
# ---------------------------------------------------------------------------


def test_genesis_block_created(chain: NewtonBlockchain):
    assert len(chain) == 1
    assert chain.chain[0].block_type == BlockType.GENESIS
    assert chain.chain[0].index == 0
    assert chain.chain[0].prev_hash == "0" * 64


def test_genesis_block_hmac_valid(chain: NewtonBlockchain):
    genesis = chain.chain[0]
    assert genesis.verify_hmac()


# ---------------------------------------------------------------------------
# Chain integrity
# ---------------------------------------------------------------------------


def test_add_block_increments_index(chain: NewtonBlockchain):
    chain.create_batch(
        "B-001", "PROD-001", "Test", {"purity": {"min": 99.0, "max": 100.0}}
    )
    assert chain.chain[-1].index == 1


def test_chain_links_correctly(chain: NewtonBlockchain):
    chain.create_batch(
        "B-001", "PROD-001", "Test", {"purity": {"min": 99.0, "max": 100.0}}
    )
    chain.create_batch(
        "B-002", "PROD-001", "Test 2", {"purity": {"min": 99.0, "max": 100.0}}
    )
    for i in range(1, len(chain.chain)):
        assert chain.chain[i].prev_hash == chain.chain[i - 1].hash


def test_validate_chain_passes(chain_with_batch: NewtonBlockchain):
    is_valid, msg = chain_with_batch.validate_chain()
    assert is_valid, msg


def test_validate_chain_detects_data_tampering(chain_with_batch: NewtonBlockchain):
    chain_with_batch.chain[1].data["product_name"] = "TAMPERED"
    is_valid, msg = chain_with_batch.validate_chain()
    assert not is_valid
    assert "hash" in msg.lower()


def test_validate_chain_detects_hmac_tampering(chain_with_batch: NewtonBlockchain):
    chain_with_batch.chain[1].hmac_signature = "00" * 32
    is_valid, msg = chain_with_batch.validate_chain()
    assert not is_valid
    assert "hmac" in msg.lower()


# ---------------------------------------------------------------------------
# HMAC
# ---------------------------------------------------------------------------


def test_hmac_deterministic():
    sig1 = compute_hmac("test-data")
    sig2 = compute_hmac("test-data")
    assert sig1 == sig2


def test_hmac_changes_with_content():
    assert compute_hmac("data-A") != compute_hmac("data-B")


# ---------------------------------------------------------------------------
# Merkle tree
# ---------------------------------------------------------------------------


def test_merkle_empty():
    root = compute_merkle_root([])
    assert root == hash_generator("")


def test_merkle_single():
    h = hash_generator("a")
    assert compute_merkle_root([h]) == h


def test_merkle_even():
    h1 = hash_generator("a")
    h2 = hash_generator("b")
    root = compute_merkle_root([h1, h2])
    expected = hash_generator(h1 + h2)
    assert root == expected


def test_merkle_odd_pads():
    h1 = hash_generator("a")
    h2 = hash_generator("b")
    h3 = hash_generator("c")
    # Should not raise and should return a 64-char hex string
    root = compute_merkle_root([h1, h2, h3])
    assert len(root) == 64


def test_merkle_deterministic():
    hashes = [hash_generator(str(i)) for i in range(8)]
    assert compute_merkle_root(hashes) == compute_merkle_root(hashes)


def test_merkle_order_matters():
    h1, h2 = hash_generator("x"), hash_generator("y")
    assert compute_merkle_root([h1, h2]) != compute_merkle_root([h2, h1])


# ---------------------------------------------------------------------------
# Batch creation
# ---------------------------------------------------------------------------


def test_create_batch(chain: NewtonBlockchain):
    chain.create_batch("B-001", "P-001", "Test", {"purity": {"min": 99.0, "max": 100.0}})
    batch = chain.get_batch("B-001")
    assert batch is not None
    assert batch.status == BatchStatus.IN_PROGRESS
    assert batch.product_name == "Test"


def test_create_duplicate_batch_raises(chain: NewtonBlockchain):
    chain.create_batch("B-001", "P-001", "Test", {})
    with pytest.raises(ValueError, match="already exists"):
        chain.create_batch("B-001", "P-001", "Test", {})


def test_get_nonexistent_batch_returns_none(chain: NewtonBlockchain):
    assert chain.get_batch("NO-SUCH-BATCH") is None


# ---------------------------------------------------------------------------
# Measurement recording
# ---------------------------------------------------------------------------


def test_record_measurement(chain_with_batch: NewtonBlockchain):
    m = make_measurement()
    block = chain_with_batch.record_measurement(m)
    assert block.block_type == BlockType.MEASUREMENT
    batch = chain_with_batch.get_batch("BATCH-TEST-001")
    assert batch.measurement_count == 1
    assert batch.latest_predictions == m.predictions


def test_record_measurement_unknown_batch(chain: NewtonBlockchain):
    m = make_measurement(batch_id="NO-SUCH")
    with pytest.raises(ValueError, match="does not exist"):
        chain.record_measurement(m)


def test_cannot_add_measurement_to_released_batch(chain_with_batch: NewtonBlockchain):
    # Force-set status to RELEASED by bypassing state machine
    chain_with_batch.batches["BATCH-TEST-001"].status = BatchStatus.RELEASED
    m = make_measurement()
    with pytest.raises(ValueError, match="released"):
        chain_with_batch.record_measurement(m)


def test_get_batch_measurements(chain_with_batch: NewtonBlockchain):
    for i in range(3):
        chain_with_batch.record_measurement(make_measurement(measurement_id=f"M-{i}"))
    blocks = chain_with_batch.get_batch_measurements("BATCH-TEST-001")
    assert len(blocks) == 3


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------


def test_valid_transition_in_progress_to_on_hold(chain_with_batch: NewtonBlockchain):
    block = chain_with_batch.update_batch_status(
        "BATCH-TEST-001", BatchStatus.ON_HOLD, "manual hold"
    )
    assert block is not None
    assert chain_with_batch.get_batch("BATCH-TEST-001").status == BatchStatus.ON_HOLD


def test_invalid_transition_raises(chain_with_batch: NewtonBlockchain):
    with pytest.raises(ValueError, match="not allowed"):
        chain_with_batch.update_batch_status(
            "BATCH-TEST-001", BatchStatus.RELEASED, "skip steps"
        )


def test_terminal_state_no_transitions(chain_with_batch: NewtonBlockchain):
    chain_with_batch.update_batch_status("BATCH-TEST-001", BatchStatus.ON_HOLD)
    chain_with_batch.update_batch_status("BATCH-TEST-001", BatchStatus.REJECTED)
    with pytest.raises(ValueError, match="not allowed"):
        chain_with_batch.update_batch_status(
            "BATCH-TEST-001", BatchStatus.IN_PROGRESS, "try to reopen"
        )


# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------


def test_audit_trail_full(chain_with_batch: NewtonBlockchain):
    chain_with_batch.record_measurement(make_measurement())
    trail = chain_with_batch.get_audit_trail("BATCH-TEST-001")
    # genesis excluded because its data has no batch_id match,
    # but batch_create and measurement blocks are included
    types = {b["block_type"] for b in trail}
    assert "batch_create" in types
    assert "measurement" in types


def test_export_chain_length(chain_with_batch: NewtonBlockchain):
    exported = chain_with_batch.export_chain()
    assert len(exported) == len(chain_with_batch.chain)
