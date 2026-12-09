from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from app.domain.models import RingReplacementRecord


class RingEquivalenceIndex:
    """Iterative Disjoint-Set (Union-Find) mapping ring replacements symmetrically.

    Handles multi-hop chains (A -> B -> C), out-of-order edges (B -> C before A -> B),
    and cycles (A -> B, B -> A) without recursion or infinite loops.
    """

    def __init__(self, replacements: Iterable[RingReplacementRecord] = ()) -> None:
        self._parent: dict[str, str] = {}
        for edge in replacements:
            self.add_edge(edge.old_ring, edge.new_ring)

    def add_edge(self, old_ring: str, new_ring: str) -> None:
        if old_ring == new_ring:
            self._ensure(old_ring)
            return
        root_a = self.find(old_ring)
        root_b = self.find(new_ring)
        if root_a == root_b:
            return
        # Deterministic canonical representative: lexicographically smallest ring
        if root_a < root_b:
            self._parent[root_b] = root_a
        else:
            self._parent[root_a] = root_b

    def _ensure(self, ring: str) -> None:
        if ring not in self._parent:
            self._parent[ring] = ring

    def find(self, ring: str) -> str:
        if ring not in self._parent:
            self._parent[ring] = ring
            return ring

        curr = ring
        trail: list[str] = []
        while self._parent[curr] != curr:
            trail.append(curr)
            curr = self._parent[curr]

        for node in trail:
            self._parent[node] = curr
        return curr

    def connected_groups(self) -> dict[str, tuple[str, ...]]:
        groups: dict[str, list[str]] = defaultdict(list)
        for ring in list(self._parent.keys()):
            groups[self.find(ring)].append(ring)
        return {root: tuple(sorted(members)) for root, members in groups.items()}