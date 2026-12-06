"""Exploration and invariants for weighted Petri nets."""

from collections import deque
from functools import reduce
from math import gcd, inf

import networkx as nx

from deslab.src.exceptions import AnalysisLimitError, UnboundedNetError
from deslab.src.petri_constants import AnalysisStage


# In a covering marking, ω denotes an unbounded token count.
OMEGA = inf


def _check_budget(graph, limit, stage: AnalysisStage):
    if limit is not None and len(graph) >= limit:
        raise AnalysisLimitError(stage.value, limit)


def marking_covers(marking, other):
    return all(value >= target for value, target in zip(marking, other))


def build_coverability_tree(net, iter_firings, max_nodes, *, stop_on_omega=False):
    """Build the Karp–Miller tree, with duplicate detection on each branch."""
    initial = net.initial_marking
    tree = nx.DiGraph(root=0)
    tree.add_node(0, marking=initial)
    pending = deque([0])
    while pending:
        parent = pending.popleft()
        marking = tree.nodes[parent]["marking"]
        ancestors = []
        current = parent
        while current is not None:
            ancestors.append((current, tree.nodes[current]["marking"]))
            current = next(tree.predecessors(current), None)

        tree.nodes[parent]["terminal"] = True
        for transition, raw_successor in iter_firings(marking):
            tree.nodes[parent]["terminal"] = False
            _check_budget(tree, max_nodes, AnalysisStage.COVERABILITY_TREE)
            growing_place_indices = set()
            for _, ancestor in ancestors:
                # Accelerate only components that grew along this branch.
                if marking_covers(raw_successor, ancestor):
                    growing_place_indices.update(
                        i for i, (a, b) in enumerate(zip(ancestor, raw_successor)) if a < b
                    )
            accelerated = tuple(OMEGA if i in growing_place_indices else n
                                for i, n in enumerate(raw_successor))
            if stop_on_omega and OMEGA in accelerated:
                raise UnboundedNetError("Karp–Miller found an unbounded place")

            child = len(tree)
            tree.add_node(child, marking=accelerated)
            tree.add_edge(parent, child, transition=transition, label=net.transition_labels[transition])
            duplicate = next((node for node, a in ancestors if a == accelerated), None)
            if duplicate is None:
                pending.append(child)
            else:
                tree.nodes[child]["duplicate_of"] = duplicate
    return tree


def build_reachability_structure(net, iter_firings, max_nodes, *, stage: AnalysisStage):
    """Enumerate concrete markings, expanding each distinct marking once."""
    initial = net.initial_marking
    tree = stage is not AnalysisStage.REACHABILITY_GRAPH
    if tree:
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
        if tree:
            graph.nodes[parent]["terminal"] = True
        for transition, successor in iter_firings(marking):
            is_first_occurrence = successor not in first_node_by_marking
            if tree or is_first_occurrence:
                _check_budget(graph, max_nodes, stage)
            if tree:
                graph.nodes[parent]["terminal"] = False
                child = len(graph)
                attributes = {"marking": successor}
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


def build_coverability_graph(tree):
    """Identify equal marking vectors and keep all transition identities."""
    graph = nx.MultiDiGraph(**tree.graph)
    del graph.graph["root"]
    markings = nx.get_node_attributes(tree, "marking")
    graph.add_nodes_from(markings.values())
    for source, target, edge in tree.edges(data=True):
        graph.add_edge(markings[source], markings[target], key=edge["transition"], **edge)
    return graph


def can_each_marking_reach_a_target(graph, targets):
    """Check whether every marking can reach at least one of the targets."""
    reached = set(targets)
    pending = list(reached)
    while pending:
        for predecessor in graph.predecessors(pending.pop()):
            if predecessor not in reached:
                reached.add(predecessor)
                pending.append(predecessor)
    return len(reached) == len(graph)


def _group_edges_by_transition(graph, transitions):
    edges = {t: [] for t in transitions}
    for source, target, transition in graph.edges(keys=True):
        edges[transition].append((source, target))
    return edges


def _is_transition_live(graph, edges):
    enabling_markings = (source for source, _ in edges)
    return can_each_marking_reach_a_target(graph, enabling_markings)


def check_liveness(graph, transitions):
    edges = _group_edges_by_transition(graph, transitions)
    return all(_is_transition_live(graph, ts) for ts in edges.values())


def calculate_liveness_levels(graph, transitions, k):
    components = nx.condensation(graph)
    component = components.graph["mapping"]
    order = tuple(nx.topological_sort(components))
    levels = {}
    for t, edges in _group_edges_by_transition(graph, transitions).items():
        if not edges:
            levels[t] = 0
        elif _is_transition_live(graph, edges):
            levels[t] = 4
        else:
            crossings = {(component[m], component[n]) for m, n in edges}
            if any(a == b for a, b in crossings):
                levels[t] = 3
                continue

            # All components are reachable from the initial component. Each
            # crossing tagged with t can contribute one firing to the path.
            max_firings_by_component = dict.fromkeys(components, 0)
            for source in order:
                for target in components.successors(source):
                    crossing_weight = 1 if (source, target) in crossings else 0
                    max_firings_by_component[target] = max(
                        max_firings_by_component[target],
                        max_firings_by_component[source] + crossing_weight,
                    )
            levels[t] = 2 if max(max_firings_by_component.values()) >= k else 1
    return levels


def _calculate_dot_product(weights, column):
    return sum(w * x for w, x in zip(weights, column))


def calculate_place_invariants(number_of_places, columns):
    """Intersect the nonnegative cone with one integer equation at a time."""
    vectors = {tuple(int(i == j) for j in range(number_of_places))
               for i in range(number_of_places)}
    for column in columns:
        positive, negative, candidates = [], [], set()
        for vector in vectors:
            weighted_change = _calculate_dot_product(vector, column)
            if weighted_change > 0:
                positive.append((vector, weighted_change))
            elif weighted_change < 0:
                negative.append((vector, weighted_change))
            else:
                candidates.add(vector)

        for u, a in positive:
            for v, b in negative:
                candidate = tuple((-b) * u_i + a * v_i for u_i, v_i in zip(u, v))
                divisor = reduce(gcd, candidate)
                candidates.add(tuple(x // divisor for x in candidate))

        supports = {vector: frozenset(i for i, x in enumerate(vector) if x)
                    for vector in candidates}
        vectors = {vector for vector, support in supports.items()
                   if not any(other < support for other in supports.values())}
    return tuple(sorted(vectors))


def calculate_conservative_components(number_of_places, columns, initial_marking):
    weights = calculate_place_invariants(number_of_places, columns)
    totals = ((y, _calculate_dot_product(y, initial_marking)) for y in weights)
    return tuple((y, total) for y, total in totals if total > 0)
