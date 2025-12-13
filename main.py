"""
Newton Insights DLT - Main Entry Point
======================================

This module provides the entry point for the Newton Insights
Distributed Ledger Technology (DLT) system.

Components:
- blockchain.py  : Core blockchain with spectroscopy-specific blocks
- contracts.py   : Smart contracts for quality monitoring & auto-release
- api.py         : FastAPI REST API for Newton Insights integration

Quick Start:
    1. Install dependencies: pip install -r requirements.txt
    2. Run API server: python api.py
    3. Open docs: http://localhost:8000/docs

Demo Mode:
    Run this file directly to see a demonstration of the DLT system.
"""

from datetime import datetime


def run_demo():
    """Run a complete demonstration of the Newton Insights DLT system."""
    
    # Import local modules
    from blockchain import NewtonBlockchain, SpectroscopyMeasurement, hash_generator
    from contracts import (
        QualityMonitorContract,
        AutoReleaseContract,
        BatchLifecycleContract
    )
    
    print("=" * 70)
    print("NEWTON INSIGHTS DLT - DEMONSTRATION")
    print("Spectroscopy Blockchain for Chemical Manufacturing")
    print("=" * 70)
    
    # Initialize blockchain
    chain = NewtonBlockchain()
    print(f"\n✓ Blockchain initialized: {chain}")
    
    # Initialize smart contracts
    quality_contract = QualityMonitorContract("QM-001", chain)
    release_contract = AutoReleaseContract("AR-001", chain, min_measurements=3)
    lifecycle_contract = BatchLifecycleContract(
        "LC-001", chain, quality_contract, release_contract
    )
    print("✓ Smart contracts deployed:")
    print("    - QualityMonitorContract (real-time quality checks)")
    print("    - AutoReleaseContract (automated batch release)")
    print("    - BatchLifecycleContract (orchestration)")
    
    # Create a batch
    print(f"\n{'─' * 70}")
    print("CREATING BATCH")
    print(f"{'─' * 70}")
    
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
    print("✓ Batch created: BATCH-2025-1201-A")
    print("  Product: Acetaminophen API")
    print("  Specs: purity ≥99%, moisture ≤0.5%, API content 98-102%")
    
    # Simulate inline spectroscopy measurements
    print(f"\n{'─' * 70}")
    print("RECORDING INLINE SPECTROSCOPY MEASUREMENTS")
    print(f"{'─' * 70}")
    
    measurements_data = [
        {"purity": 99.1, "moisture": 0.28, "api_content": 99.8},
        {"purity": 99.3, "moisture": 0.25, "api_content": 100.1},
        {"purity": 99.5, "moisture": 0.22, "api_content": 99.9},
    ]
    
    for i, predictions in enumerate(measurements_data, 1):
        measurement = SpectroscopyMeasurement(
            measurement_id=f"MEAS-{i:04d}",
            timestamp=datetime.utcnow().isoformat() + "Z",
            batch_id="BATCH-2025-1201-A",
            instrument_id="NIR-001",
            operator_id="OP-123",
            spectrum_hash=hash_generator(f"raw_spectrum_data_{i}"),
            wavelength_range=(900, 1700),
            predictions=predictions,
            confidence_scores={k: 0.95 for k in predictions},
            sample_type="inline",
            location="reactor_1"
        )
        
        # Record on blockchain
        block = chain.record_measurement(measurement)
        print(f"\n✓ Measurement {measurement.measurement_id} recorded")
        print(f"    Block #{block.index} | Hash: {block.hash[:24]}...")
        print(f"    Predictions: purity={predictions['purity']:.1f}%, "
              f"moisture={predictions['moisture']:.2f}%, "
              f"api_content={predictions['api_content']:.1f}%")
        
        # Run lifecycle contract
        result = lifecycle_contract.on_measurement(measurement)
        for action in result.get("actions", []):
            print(f"    → {action}")
    
    # Check batch status
    print(f"\n{'─' * 70}")
    print("BATCH STATUS")
    print(f"{'─' * 70}")
    
    batch = chain.get_batch("BATCH-2025-1201-A")
    print(f"  Status: {batch.status.value.upper()}")
    print(f"  Measurements: {batch.measurement_count}")
    
    # Show Certificate of Analysis if released
    if release_contract.coas_generated:
        coa = release_contract.coas_generated[-1]
        print(f"\n{'─' * 70}")
        print("📜 CERTIFICATE OF ANALYSIS")
        print(f"{'─' * 70}")
        print(f"  COA ID:        {coa.coa_id}")
        print(f"  Batch:         {coa.batch_id}")
        print(f"  Product:       {coa.product_name}")
        print(f"  Generated:     {coa.generated_at}")
        print(f"  Measurements:  {coa.total_measurements}")
        print(f"  Release:       {coa.release_method.upper()} by {coa.released_by}")
        print(f"\n  Quality Results:")
        for param, result in coa.quality_results.items():
            status = "✓ PASS" if result["pass"] else "✗ FAIL"
            print(f"    {param}: {result['value']:.2f} (range: {result['min']}-{result['max']}) {status}")
        print(f"\n  Blockchain Hash:  {coa.blockchain_hash[:48]}...")
        print(f"  Batch Chain Root: {coa.batch_chain_root[:48]}...")
    
    # Validate chain
    print(f"\n{'─' * 70}")
    print("BLOCKCHAIN VALIDATION")
    print(f"{'─' * 70}")
    
    is_valid, message = chain.validate_chain()
    print(f"  Chain integrity: {'✓ VALID' if is_valid else '✗ INVALID'}")
    print(f"  Total blocks: {len(chain)}")
    print(f"  Message: {message}")
    
    # Print full chain
    print(f"\n{'─' * 70}")
    print("FULL BLOCKCHAIN")
    print(f"{'─' * 70}")
    
    for block in chain.chain:
        print(f"\n  Block #{block.index} [{block.block_type.value}]")
        print(f"    Hash: {block.hash}")
        print(f"    Prev: {block.prev_hash}")
    
    print(f"\n{'=' * 70}")
    print("DEMO COMPLETE")
    print("=" * 70)
    print("\nTo start the REST API server, run:")
    print("    python api.py")
    print("\nThen open http://localhost:8000/docs for interactive documentation.")


if __name__ == "__main__":
    run_demo()

