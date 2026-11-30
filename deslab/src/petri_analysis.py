"""Exploration and invariants for weighted Petri nets."""

from collections import deque
from functools import reduce
from math import gcd, inf

import networkx as nx

from deslab.src.exceptions import AnalysisLimitError, UnboundedNetError


OMEGA = inf


def _check_budget(graph, limit, stage):
    if limit is not None and len(graph) >= limit:
        raise AnalysisLimitError(stage, limit)


def _dominates(marking, other):
    return all(value >= target for value, target in zip(marking, other))


def _coverability_tree(net, max_nodes, *, stop_on_omega=False):
    """Build the Karp–Miller tree, with duplicate detection on each branch."""
    initial = net._start()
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
            current = next(iter(tree.predecessors(current)), None)

        enabled = net._enabled_transitions(marking)
        tree.nodes[parent]["terminal"] = not enabled
        for transition in enabled:
            _check_budget(tree, max_nodes, "coverability_tree")
            successor = net._successor(transition, marking)
            growing = set()
            for _, ancestor in ancestors:
                if _dominates(successor, ancestor):
                    growing.update(i for i, (a, b) in enumerate(zip(ancestor, successor)) if a < b)
            accelerated = tuple(OMEGA if i in growing else n for i, n in enumerate(successor))
            if stop_on_omega and OMEGA in accelerated:
                raise UnboundedNetError("Karp–Miller found an unbounded place")

            child = len(tree)
            tree.add_node(child, marking=accelerated)
            tree.add_edge(parent, child, transition=transition, label=net.labels[transition])
            duplicate = next((node for node, a in ancestors if a == accelerated), None)
            if duplicate is None:
                pending.append(child)
            else:
                tree.nodes[child]["duplicate_of"] = duplicate
    return tree


def _bounded_for_exact(net, max_nodes):
    net._start()
    if net.priorities or net.inhibitors:
        # With a budget, enumerate the actual variant directly. An unbounded
        # relaxation cannot determine whether the restricted net is bounded.
        if max_nodes is not None:
            return
        try:
            _coverability_tree(net._as_pt_net(), None, stop_on_omega=True)
        except UnboundedNetError as error:
            raise ValueError("The P/T relaxation is unbounded; set max_nodes for exact "
                             "exploration of the priority or inhibitor net") from error
    else:
        _coverability_tree(net._as_pt_net(), max_nodes, stop_on_omega=True)


def _reachability(net, max_nodes, *, stage="reachability_graph"):
    """Enumerate concrete markings, expanding each distinct marking once."""
    _bounded_for_exact(net, max_nodes)
    initial = net.initial_marking
    tree = stage != "reachability_graph"
    if tree:
        graph = nx.DiGraph(root=0)
        root = 0
        graph.add_node(root, marking=initial)
    else:
        graph = nx.MultiDiGraph(
            initial_marking=initial, places=net.places, marked_markings=net.marked_markings
        )
        root = initial
        graph.add_node(root)

    seen = {initial: root}
    pending = deque([(root, initial)])
    while pending:
        parent, marking = pending.popleft()
        enabled = net._enabled_transitions(marking)
        if tree:
            graph.nodes[parent]["terminal"] = not enabled
        for transition in enabled:
            successor = net._successor(transition, marking)
            new_marking = successor not in seen
            if tree or new_marking:
                _check_budget(graph, max_nodes, stage)
            if tree:
                child = len(graph)
                attributes = {"marking": successor}
                if not new_marking:
                    attributes["duplicate_of"] = seen[successor]
                graph.add_node(child, **attributes)
                graph.add_edge(parent, child, transition=transition, label=net.labels[transition])
            else:
                child = successor
                graph.add_edge(parent, child, key=transition, transition=transition,
                               label=net.labels[transition])
            if new_marking:
                seen[successor] = child
                pending.append((child, successor))
    return graph


def _backward_reachable(graph, targets):
    reached = set(targets)
    pending = list(reached)
    while pending:
        for predecessor in graph.predecessors(pending.pop()):
            if predecessor not in reached:
                reached.add(predecessor)
                pending.append(predecessor)
    return reached


def _transition_edges(graph, transitions):
    edges = {t: [] for t in transitions}
    for source, target, transition in graph.edges(keys=True):
        edges[transition].append((source, target))
    return edges


def _can_always_enable(graph, edges):
    return len(_backward_reachable(graph, (source for source, _ in edges))) == len(graph)


def _liveness_levels(graph, transitions, k):
    components = nx.condensation(graph)
    component = components.graph["mapping"]
    order = tuple(nx.topological_sort(components))
    levels = {}
    for t, edges in _transition_edges(graph, transitions).items():
        if not edges:
            levels[t] = 0
        elif _can_always_enable(graph, edges):
            levels[t] = 4
        else:
            crossings = {(component[m], component[n]) for m, n in edges}
            if any(a == b for a, b in crossings):
                levels[t] = 3
                continue

            # All components are reachable from the initial component. Each
            # crossing tagged with t can contribute one firing to the path.
            count = dict.fromkeys(components, 0)
            for source in order:
                for target in components.successors(source):
                    count[target] = max(count[target], count[source] + ((source, target) in crossings))
            levels[t] = 2 if max(count.values()) >= k else 1
    return levels


def _dot(weights, column):
    return sum(w * x for w, x in zip(weights, column))


def _minimal_invariants(number_of_places, columns):
    """Intersect the nonnegative cone with one integer equation at a time."""
    vectors = {tuple(int(i == j) for j in range(number_of_places))
               for i in range(number_of_places)}
    for column in columns:
        positive, negative, candidates = [], [], set()
        for vector in vectors:
            product = _dot(vector, column)
            if product > 0:
                positive.append((vector, product))
            elif product < 0:
                negative.append((vector, product))
            else:
                candidates.add(vector)

        for u, a in positive:
            for v, b in negative:
                candidate = tuple(a * y - b * x for x, y in zip(u, v))
                divisor = reduce(gcd, candidate)
                candidates.add(tuple(x // divisor for x in candidate))

        supports = {vector: frozenset(i for i, x in enumerate(vector) if x)
                    for vector in candidates}
        vectors = {vector for vector, support in supports.items()
                   if not any(other < support for other in supports.values())}
    return tuple(sorted(vectors))
