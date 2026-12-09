"""Exploration and invariants for weighted Petri nets."""

from collections import deque
from functools import reduce
from math import gcd, inf
from typing import (
    AbstractSet, Callable, Dict, Iterable, List, Mapping, Optional, Protocol,
    Sequence, Set, Tuple, Union, cast,
)

import networkx as nx

from deslab.src.exceptions import AnalysisLimitError, UnboundedNetError
from deslab.src.petri_constants import AnalysisStage
from deslab.src.symbols import Symbol


Marking = Tuple[int, ...]
CoveringMarking = Tuple[Union[int, float], ...]

# In a covering marking, ω denotes an unbounded token count.
OMEGA = inf


class _ExplorationNet(Protocol):
    @property
    def initial_marking(self) -> Optional[Marking]: ...

    @property
    def transition_labels(self) -> Mapping[Symbol, Symbol]: ...


def marking_covers(marking: CoveringMarking, other: CoveringMarking) -> bool:
    """Check componentwise coverage in place order."""
    return all(tokens >= required for tokens, required in zip(marking, other))


def build_coverability_tree(
    net: _ExplorationNet,
    iter_firings: Callable[[CoveringMarking], Iterable[Tuple[Symbol, CoveringMarking]]],
    max_nodes: Optional[int],
    *,
    stop_on_omega: bool = False,
) -> nx.DiGraph:
    """Build the Karp–Miller tree of a marked net, detecting repeats on each branch."""
    initial = cast(Marking, net.initial_marking)
    tree: nx.DiGraph = nx.DiGraph(root=0)
    tree.add_node(0, marking=initial)
    pending = deque([0])
    while pending:
        parent = pending.popleft()
        marking = tree.nodes[parent]["marking"]
        ancestors = _get_branch_ancestors(tree, parent)

        tree.nodes[parent]["terminal"] = True
        for transition, raw_successor in iter_firings(marking):
            tree.nodes[parent]["terminal"] = False
            _check_budget(tree, max_nodes, AnalysisStage.COVERABILITY_TREE)

            accelerated = _accelerate_marking(raw_successor, (ancestor for _, ancestor in ancestors))
            if stop_on_omega and OMEGA in accelerated:
                raise UnboundedNetError("Karp–Miller found an unbounded place")

            child = len(tree)
            tree.add_node(child, marking=accelerated)
            tree.add_edge(parent, child, transition=transition, label=net.transition_labels[transition])
            duplicate = next((node for node, ancestor in ancestors if ancestor == accelerated), None)
            if duplicate is None:
                pending.append(child)
            else:
                tree.nodes[child]["duplicate_of"] = duplicate
    return tree


def build_reachability_structure(
    net: _ExplorationNet,
    iter_firings: Callable[[Marking], Iterable[Tuple[Symbol, Marking]]],
    max_nodes: Optional[int],
    *,
    stage: AnalysisStage,
) -> nx.DiGraph:
    """Enumerate concrete markings of a marked net, expanding each distinct marking once."""
    initial = cast(Marking, net.initial_marking)
    is_tree = stage is not AnalysisStage.REACHABILITY_GRAPH
    graph: nx.DiGraph
    root: Union[int, Marking]
    if is_tree:
        graph = nx.DiGraph(root=0)
        root = 0
        graph.add_node(root, marking=initial)
    else:
        graph = nx.MultiDiGraph()
        root = initial
        graph.add_node(root)

    first_node_by_marking = {initial: root}
    pending = deque([(root, initial)])
    while pending:
        parent, marking = pending.popleft()
        if is_tree:
            graph.nodes[parent]["terminal"] = True
        for transition, successor in iter_firings(marking):
            is_first_occurrence = successor not in first_node_by_marking
            if is_tree or is_first_occurrence:
                _check_budget(graph, max_nodes, stage)

            child: Union[int, Marking]
            if is_tree:
                graph.nodes[parent]["terminal"] = False
                child = len(graph)
                attributes: Dict[str, Union[int, Marking]] = {"marking": successor}
                if not is_first_occurrence:
                    attributes["duplicate_of"] = first_node_by_marking[successor]
                graph.add_node(child, **attributes)
                graph.add_edge(parent, child, transition=transition, label=net.transition_labels[transition])
            else:
                child = successor
                graph.add_edge(parent, child, key=transition, transition=transition,
                               label=net.transition_labels[transition])

            if is_first_occurrence:
                first_node_by_marking[successor] = child
                pending.append((child, successor))
    return graph


def build_coverability_graph(tree: nx.DiGraph) -> nx.MultiDiGraph:
    """Merge equal marking vectors and keep all transition identities."""
    graph: nx.MultiDiGraph = nx.MultiDiGraph(**tree.graph)
    del graph.graph["root"]
    marking_by_node = nx.get_node_attributes(tree, "marking")
    graph.add_nodes_from(marking_by_node.values())
    for source, target, edge_attributes in tree.edges(data=True):
        transition = edge_attributes["transition"]
        graph.add_edge(marking_by_node[source], marking_by_node[target], key=transition, **edge_attributes)
    return graph


def can_each_marking_reach_a_target(graph: nx.DiGraph, targets: Iterable[Marking]) -> bool:
    """Check whether every marking can reach at least one target marking."""
    reached = set(targets)
    pending = list(reached)
    while pending:
        marking = pending.pop()
        for predecessor in graph.predecessors(marking):
            if predecessor not in reached:
                reached.add(predecessor)
                pending.append(predecessor)
    return len(reached) == len(graph)


def check_liveness(graph: nx.MultiDiGraph, transitions: Iterable[Symbol]) -> bool:
    """Check whether every transition is live in the reachability graph."""
    edges_by_transition = _group_edges_by_transition(graph, transitions)
    return all(_is_transition_live(graph, edges) for edges in edges_by_transition.values())


def calculate_liveness_levels(
    graph: nx.MultiDiGraph, transitions: Iterable[Symbol], k: int
) -> Dict[Symbol, int]:
    """Find each transition's highest liveness level on the exact graph."""
    components = nx.condensation(graph)
    component_by_marking = components.graph["mapping"]
    topological_order = tuple(nx.topological_sort(components))

    levels = {}
    for transition, edges in _group_edges_by_transition(graph, transitions).items():
        if not edges:
            levels[transition] = 0
            continue
        if _is_transition_live(graph, edges):
            levels[transition] = 4
            continue

        component_crossings = {
            (component_by_marking[source], component_by_marking[target])
            for source, target in edges
        }
        if any(source == target for source, target in component_crossings):
            levels[transition] = 3
            continue

        max_firings = _calculate_max_firings_through_components(
            components, topological_order, component_crossings
        )
        levels[transition] = 2 if max_firings >= k else 1
    return levels


def calculate_place_invariants(
    number_of_places: int, columns: Iterable[Sequence[int]]
) -> Tuple[Tuple[int, ...], ...]:
    """Intersect the nonnegative cone with one incidence column at a time."""
    vectors = {
        tuple(int(place == coordinate) for coordinate in range(number_of_places))
        for place in range(number_of_places)
    }
    for column in columns:
        vectors = _intersect_nonnegative_cone(vectors, column)
    return tuple(sorted(vectors))


def calculate_conservative_components(
    number_of_places: int, columns: Iterable[Sequence[int]], initial_marking: Marking
) -> Tuple[Tuple[Tuple[int, ...], int], ...]:
    """Return the invariant weights whose initial weighted token sum is positive."""
    components = []
    for weights in calculate_place_invariants(number_of_places, columns):
        total = _calculate_dot_product(weights, initial_marking)
        if total > 0:
            components.append((weights, total))
    return tuple(components)


def _check_budget(graph: nx.DiGraph, limit: Optional[int], stage: AnalysisStage) -> None:
    if limit is not None and len(graph) >= limit:
        raise AnalysisLimitError(stage.value, limit)


def _get_branch_ancestors(
    tree: nx.DiGraph, parent: int
) -> List[Tuple[int, CoveringMarking]]:
    """Return (node, marking) pairs from the parent back to the root."""
    ancestors = []
    node: Optional[int] = parent
    while node is not None:
        ancestors.append((node, tree.nodes[node]["marking"]))
        node = next(tree.predecessors(node), None)
    return ancestors


def _accelerate_marking(
    raw_successor: CoveringMarking, ancestor_markings: Iterable[CoveringMarking]
) -> CoveringMarking:
    growing_place_indices: Set[int] = set()
    for ancestor in ancestor_markings:
        if marking_covers(raw_successor, ancestor):
            growing_place_indices.update(
                place_index
                for place_index, (previous, current) in enumerate(zip(ancestor, raw_successor))
                if previous < current
            )
    return tuple(
        OMEGA if place_index in growing_place_indices else tokens
        for place_index, tokens in enumerate(raw_successor)
    )


def _group_edges_by_transition(
    graph: nx.MultiDiGraph, transitions: Iterable[Symbol]
) -> Dict[Symbol, List[Tuple[Marking, Marking]]]:
    edges: Dict[Symbol, List[Tuple[Marking, Marking]]] = {transition: [] for transition in transitions}
    for source, target, transition in graph.edges(keys=True):
        edges[transition].append((source, target))
    return edges


def _is_transition_live(graph: nx.MultiDiGraph, edges: Iterable[Tuple[Marking, Marking]]) -> bool:
    enabling_markings = (source for source, _ in edges)
    return can_each_marking_reach_a_target(graph, enabling_markings)


def _calculate_max_firings_through_components(
    components: nx.DiGraph,
    topological_order: Iterable[int],
    component_crossings: AbstractSet[Tuple[int, int]],
) -> int:
    # Every component is reachable from the initial component.
    max_firings_by_component = dict.fromkeys(components, 0)
    for source in topological_order:
        for target in components.successors(source):
            crossing_weight = 1 if (source, target) in component_crossings else 0
            max_firings_by_component[target] = max(
                max_firings_by_component[target],
                max_firings_by_component[source] + crossing_weight,
            )
    return max(max_firings_by_component.values())


def _calculate_dot_product(weights: Iterable[int], column: Iterable[int]) -> int:
    return sum(weight * value for weight, value in zip(weights, column))


def _intersect_nonnegative_cone(
    vectors: AbstractSet[Tuple[int, ...]], column: Sequence[int]
) -> Set[Tuple[int, ...]]:
    positive_changes = []
    negative_changes = []
    candidates = set()
    for vector in vectors:
        weighted_change = _calculate_dot_product(vector, column)
        if weighted_change > 0:
            positive_changes.append((vector, weighted_change))
        elif weighted_change < 0:
            negative_changes.append((vector, weighted_change))
        else:
            candidates.add(vector)

    for positive_vector, positive_change in positive_changes:
        for negative_vector, negative_change in negative_changes:
            candidate = tuple(
                -negative_change * positive_weight + positive_change * negative_weight
                for positive_weight, negative_weight in zip(positive_vector, negative_vector)
            )
            divisor = reduce(gcd, candidate)
            candidates.add(tuple(weight // divisor for weight in candidate))

    supports = {
        vector: frozenset(place_index for place_index, weight in enumerate(vector) if weight)
        for vector in candidates
    }
    return {
        vector for vector, support in supports.items()
        if not any(other < support for other in supports.values())
    }
