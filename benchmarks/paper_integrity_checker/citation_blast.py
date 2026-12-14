"""Citation blast radius with polynomial provenance witnesses.

An edge ``(citer, cited)`` means ``citer`` references ``cited``. The blast
radius of a flagged paper is the set of other papers that reach it by
walking those edges backward, up to two hops. Each witness is a monomial

    finding_type * seed_paper * path(seed>...>paper)

and the dossier stores the sum of the distinct monomials. Duplicate edges
and duplicate paths collapse to one witness.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence


@dataclass(frozen=True)
class Witness:
    """WhyHowPoly-style provenance triple: seed, finding, and the hop path."""

    seed_paper: str
    finding_type: str
    hop_path: tuple[str, ...]

    def monomial(self) -> str:
        path = ">".join(self.hop_path)
        return f"{self.finding_type}*{self.seed_paper}*path({path})"

    def as_dict(self) -> dict:
        return {
            "seed_paper": self.seed_paper,
            "finding_type": self.finding_type,
            "hop_path": list(self.hop_path),
            "monomial": self.monomial(),
        }


def witness_polynomial(witnesses: Iterable[Witness]) -> str:
    """Stable sum of distinct witness monomials. The empty set is ``0``."""
    terms = sorted({witness.monomial() for witness in witnesses})
    if not terms:
        return "0"
    return " + ".join(terms)


@dataclass(frozen=True)
class BlastRadius:
    hop_counts: dict[int, int]
    papers_by_hop: dict[int, tuple[str, ...]]
    witnesses: tuple[Witness, ...]
    witnesses_by_paper: dict[str, tuple[Witness, ...]]
    polynomial: str

    def as_dict(self) -> dict:
        return {
            "hop_counts": {str(hop): count for hop, count in sorted(self.hop_counts.items())},
            "papers_by_hop": {
                str(hop): list(papers) for hop, papers in sorted(self.papers_by_hop.items())
            },
            "witnesses": [witness.as_dict() for witness in self.witnesses],
            "witnesses_by_paper": {
                paper: [witness.as_dict() for witness in group]
                for paper, group in sorted(self.witnesses_by_paper.items())
            },
            "polynomial": self.polynomial,
        }


class CitationGraph:
    """Directed citation graph. Downstream means papers that cite a seed."""

    def __init__(self, edges: Iterable[tuple[str, str]]):
        citers: dict[str, list[str]] = defaultdict(list)
        seen_edge: set[tuple[str, str]] = set()
        nodes: set[str] = set()
        for citer, cited in edges:
            citer_s = str(citer)
            cited_s = str(cited)
            nodes.add(citer_s)
            nodes.add(cited_s)
            key = (citer_s, cited_s)
            if key in seen_edge or citer_s == cited_s:
                continue
            seen_edge.add(key)
            citers[cited_s].append(citer_s)
        self.nodes = frozenset(nodes)
        self._citers = {paper: tuple(citers.get(paper, ())) for paper in nodes}

    def citers_of(self, paper: str) -> tuple[str, ...]:
        return self._citers.get(str(paper), ())

    def blast_radius(self, flagged: Mapping[str, Sequence[str]], *, max_hops: int = 2) -> BlastRadius:
        """Papers within ``max_hops`` citations of a flagged seed, with witnesses.

        ``flagged`` maps a seed paper id to the finding types established on
        that seed. A paper is not recorded as downstream of itself. When
        several paths exist, the hop label is the shortest path and every
        distinct ``(seed, finding, path)`` witness is kept once.
        """
        if isinstance(max_hops, bool) or not isinstance(max_hops, int) or max_hops < 1:
            raise ValueError("max_hops must be a positive integer")
        by_paper: dict[str, set[Witness]] = defaultdict(set)
        distance: dict[str, int] = {}
        queue: deque[tuple[str, int, tuple[str, ...], str, str]] = deque()
        for seed, finding_types in flagged.items():
            seed_s = str(seed)
            for finding in finding_types:
                queue.append((seed_s, 0, (seed_s,), seed_s, str(finding)))
        expanded: set[tuple[str, str, str]] = set()
        while queue:
            node, hop, path, seed, finding = queue.popleft()
            state = (node, seed, finding)
            # The first time a (node, seed, finding) triple is dequeued is a
            # shortest path, because the queue is breadth-first. Later paths
            # are still recorded as extra witnesses.
            if hop > 0 and node != seed:
                witness = Witness(seed, finding, path)
                by_paper[node].add(witness)
                previous = distance.get(node)
                if previous is None or hop < previous:
                    distance[node] = hop
            if hop >= max_hops:
                continue
            if state in expanded:
                continue
            expanded.add(state)
            for nxt in self._citers.get(node, ()):
                if nxt in path:
                    continue
                queue.append((nxt, hop + 1, path + (nxt,), seed, finding))
        hop_values = (1, 2) if max_hops >= 2 else tuple(range(1, max_hops + 1))
        papers_by_hop = {
            hop: tuple(sorted(paper for paper, dist in distance.items() if dist == hop))
            for hop in hop_values
        }
        # Include any extra distances the caller asked for above 2.
        for hop in range(1, max_hops + 1):
            papers_by_hop.setdefault(
                hop,
                tuple(sorted(paper for paper, dist in distance.items() if dist == hop)),
            )
        witnesses = tuple(
            sorted(
                (witness for group in by_paper.values() for witness in group),
                key=lambda item: (item.seed_paper, item.finding_type, item.hop_path),
            )
        )
        grouped = {
            paper: tuple(sorted(group, key=lambda item: (item.seed_paper, item.finding_type, item.hop_path)))
            for paper, group in sorted(by_paper.items())
        }
        return BlastRadius(
            hop_counts={hop: len(papers) for hop, papers in papers_by_hop.items()},
            papers_by_hop=papers_by_hop,
            witnesses=witnesses,
            witnesses_by_paper=grouped,
            polynomial=witness_polynomial(witnesses),
        )
