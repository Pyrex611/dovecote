from app.domain.models import RingReplacementRecord
from app.domain.rings import RingEquivalenceIndex


def test_ring_chain_and_out_of_order_resolution() -> None:
    index = RingEquivalenceIndex(
        [
            RingReplacementRecord(old_ring="R2", new_ring="R3"),
            RingReplacementRecord(old_ring="R1", new_ring="R2"),
        ]
    )
    assert index.find("R1") == index.find("R2") == index.find("R3")


def test_ring_cycle_and_self_loop_safety() -> None:
    index = RingEquivalenceIndex(
        [
            RingReplacementRecord(old_ring="A", new_ring="B"),
            RingReplacementRecord(old_ring="B", new_ring="A"),
            RingReplacementRecord(old_ring="C", new_ring="C"),
        ]
    )
    assert index.find("A") == index.find("B")
    assert index.find("C") == "C"