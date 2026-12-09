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
    root_id = 0
    tree: nx.DiGraph = nx.DiGraph(root=root_id)
    tree.add_node(root_id, marking=net.initial_marking)
    pending_ids = deque([root_id])
    while pending_ids:
        parent_id = pending_ids.popleft()
        marking: CoveringMarking = tree.nodes[parent_id]["marking"]
        branch_ancestors = _get_branch_ancestors(tree, parent_id)

        tree.nodes[parent_id]["terminal"] = True
        for transition, raw_successor in iter_firings(marking):
            _check_node_budget(len(tree), max_nodes, AnalysisStage.COVERABILITY_TREE)
            tree.nodes[parent_id]["terminal"] = False

            accelerated_marking = _accelerate_marking(
                raw_successor, (ancestor_marking for _, ancestor_marking in branch_ancestors)
            )
            if stop_on_omega and OMEGA in accelerated_marking:
                raise UnboundedNetError("Karp–Miller found an unbounded place")

            child_id = len(tree)
            tree.add_node(child_id, marking=accelerated_marking)
            tree.add_edge(parent_id, child_id, transition=transition, label=net.transition_labels[transition])
            matching_ancestor_id = next(
                (ancestor_id for ancestor_id, ancestor_marking in branch_ancestors
                 if ancestor_marking == accelerated_marking),
                None,
            )
            if matching_ancestor_id is None:
                pending_ids.append(child_id)
            else:
                tree.nodes[child_id]["duplicate_of"] = matching_ancestor_id
    return tree


def build_reachability_graph(
    net: _ExplorationNet,
    iter_firings: Callable[[Marking], Iterable[Tuple[Symbol, Marking]]],
    max_nodes: Optional[int],
) -> nx.MultiDiGraph:
    """Discover reachable markings in breadth-first order and keep each firing edge."""
    initial_marking = cast(Marking, net.initial_marking)
    graph: nx.MultiDiGraph = nx.MultiDiGraph()
    graph.add_node(initial_marking)
    pending_markings = deque([initial_marking])
    while pending_markings:
        marking = pending_markings.popleft()
        for transition, successor_marking in iter_firings(marking):
            if successor_marking not in graph:
                _check_node_budget(len(graph), max_nodes, AnalysisStage.REACHABILITY_GRAPH)
                graph.add_node(successor_marking)
                pending_markings.append(successor_marking)
            graph.add_edge(
                marking, successor_marking, key=transition,
                transition=transition, label=net.transition_labels[transition],
            )
    return graph


def build_reachability_tree(
    net: _ExplorationNet,
    iter_firings: Callable[[Marking], Iterable[Tuple[Symbol, Marking]]],
    max_nodes: Optional[int],
    *,
    stage: AnalysisStage,
) -> nx.DiGraph:
    """Record each arrival in breadth-first order and expand only the first per marking."""
    initial_marking = cast(Marking, net.initial_marking)
    root_id = 0
    tree: nx.DiGraph = nx.DiGraph(root=root_id)
    tree.add_node(root_id, marking=initial_marking)
    first_occurrence_id_by_marking = {initial_marking: root_id}
    pending_ids = deque([root_id])
    while pending_ids:
        parent_id = pending_ids.popleft()
        marking: Marking = tree.nodes[parent_id]["marking"]
        tree.nodes[parent_id]["terminal"] = True
        for transition, successor_marking in iter_firings(marking):
            _check_node_budget(len(tree), max_nodes, stage)
            tree.nodes[parent_id]["terminal"] = False
            child_id = len(tree)
            tree.add_node(child_id, marking=successor_marking)
            tree.add_edge(parent_id, child_id, transition=transition, label=net.transition_labels[transition])
            first_occurrence_id = first_occurrence_id_by_marking.get(successor_marking)
            if first_occurrence_id is None:
                first_occurrence_id_by_marking[successor_marking] = child_id
                pending_ids.append(child_id)
            else:
                tree.nodes[child_id]["duplicate_of"] = first_occurrence_id
    return tree


def build_coverability_graph(tree: nx.DiGraph) -> nx.MultiDiGraph:
    """Merge equal marking vectors and keep all transition identities."""
    graph: nx.MultiDiGraph = nx.MultiDiGraph(**tree.graph)
    del graph.graph["root"]
    marking_by_occurrence_id = nx.get_node_attributes(tree, "marking")
    graph.add_nodes_from(marking_by_occurrence_id.values())
    for source_id, target_id, edge_attributes in tree.edges(data=True):
        source_marking = marking_by_occurrence_id[source_id]
        target_marking = marking_by_occurrence_id[target_id]
        graph.add_edge(source_marking, target_marking, key=edge_attributes["transition"], **edge_attributes)
    return graph


def check_deadlock(
    initial_marking: Marking,
    iter_firings: Callable[[Marking], Iterable[Tuple[Symbol, Marking]]],
    max_nodes: Optional[int],
) -> bool:
    """Search concrete markings in breadth-first order for a marking with no firings."""
    discovered = {initial_marking}
    pending_markings = deque([initial_marking])
    while pending_markings:
        marking = pending_markings.popleft()
        has_enabled_transition = False
        for _, successor_marking in iter_firings(marking):
            has_enabled_transition = True
            if successor_marking not in discovered:
                _check_node_budget(len(discovered), max_nodes, AnalysisStage.REACHABILITY_GRAPH)
                discovered.add(successor_marking)
                pending_markings.append(successor_marking)
        if not has_enabled_transition:
            return True
    return False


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


def check_liveness(
    graph: nx.MultiDiGraph, transitions: Iterable[Symbol], *, level: int, k: int
) -> bool:
    """Check the requested liveness criterion for the given transitions."""
    if level in (2, 3):
        levels = calculate_liveness_levels(graph, transitions, k)
        return all(highest_level >= level for highest_level in levels.values())

    edges_by_transition = _group_edges_by_transition(graph, transitions)
    if level == 0:
        return not any(edges_by_transition.values())
    if level == 1:
        return all(edges_by_transition.values())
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


def _check_node_budget(node_count: int, max_nodes: Optional[int], stage: AnalysisStage) -> None:
    if max_nodes is not None and node_count >= max_nodes:
        raise AnalysisLimitError(stage.value, max_nodes)


def _get_branch_ancestors(
    tree: nx.DiGraph, parent_id: int
) -> List[Tuple[int, CoveringMarking]]:
    """Return (occurrence ID, marking) pairs from the parent back to the root."""
    ancestors = []
    ancestor_id: Optional[int] = parent_id
    while ancestor_id is not None:
        ancestors.append((ancestor_id, tree.nodes[ancestor_id]["marking"]))
        ancestor_id = next(tree.predecessors(ancestor_id), None)
    return ancestors


def _accelerate_marking(
    raw_successor: CoveringMarking, ancestor_markings: Iterable[CoveringMarking]
) -> CoveringMarking:
    growing_place_indices: Set[int] = set()
    for ancestor_marking in ancestor_markings:
        if marking_covers(raw_successor, ancestor_marking):
            growing_place_indices.update(
                place_index
                for place_index, (ancestor_tokens, successor_tokens) in enumerate(
                    zip(ancestor_marking, raw_successor)
                )
                if ancestor_tokens < successor_tokens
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
        if transition in edges:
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
