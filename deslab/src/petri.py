"""Weighted place/transition nets and conversion from finite automata."""

from collections import Counter
from numbers import Integral
from types import MappingProxyType

import networkx as nx

from deslab.src import petri_analysis as analysis
from deslab.src.automatadefs import fsa
from deslab.src.def_const import epsilon
from deslab.src.exceptions import TransitionNotEnabledError


def _integer(value, minimum, field):
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{field} must be an integer, got {value!r}")
    if value < minimum:
        raise ValueError(f"{field} must be at least {minimum}, got {value!r}")
    return int(value)


def _node_limit(max_nodes):
    return None if max_nodes is None else _integer(max_nodes, 1, "max_nodes")


def _identifier(value, field):
    if value is None:
        raise ValueError(f"{field} cannot be None")
    try:
        hash(value)
    except TypeError as error:
        raise TypeError(f"{field} must be hashable, got {value!r}") from error


def _identifiers(values, field):
    if not isinstance(values, (list, tuple)):
        raise TypeError(f"{field} must be a list or tuple")
    result = tuple(values)
    seen = set()
    for value in result:
        _identifier(value, field)
        if value in seen:
            raise ValueError(f"Duplicate identifier in {field}: {value!r}")
        seen.add(value)
    return result


def _entries(values, length, field):
    if not isinstance(values, (list, tuple)):
        raise TypeError(f"{field} must be a list or tuple")
    for entry in values:
        if not isinstance(entry, (tuple, list)):
            raise TypeError(f"Each entry in {field} must be a list or tuple: {entry!r}")
        if len(entry) != length:
            raise ValueError(f"Each entry in {field} needs {length} elements: {entry!r}")
        yield tuple(entry)


def _member(value, index, field):
    _identifier(value, field)
    if value not in index:
        raise ValueError(f"Unknown identifier in {field}: {value!r}")


def _arcs(values, sources, targets, field):
    arcs = {}
    for source, target, weight in _entries(values, 3, field):
        _member(source, sources, f"{field} source")
        _member(target, targets, f"{field} target")
        edge = (source, target)
        if edge in arcs:
            raise ValueError(f"Duplicate arc in {field}: {edge!r}")
        arcs[edge] = _integer(weight, 1, f"{field} weight for {edge!r}")
    return arcs


class PetriNet:
    """A discrete weighted Petri net with optional initial marking and labels.

    Arcs are (source, destination, weight) triples. Markings returned by the
    operations are tuples in place order. Transition identities and event
    labels are separate, so several transitions may produce the same event.
    """

    def __init__(
        self, places, transitions, pre, post, initial_marking=None, *,
        labels=None, alphabet=None, marked_markings=None, name=None,
        capacities=None, priorities=None, inhibitors=None,
    ):
        self._places = _identifiers(places, "places")
        self._transitions = _identifiers(transitions, "transitions")
        if not self._places:
            raise ValueError("At least one place is required")
        self._place_index = {p: i for i, p in enumerate(self._places)}
        self._transition_index = {t: i for i, t in enumerate(self._transitions)}
        overlap = self._place_index.keys() & self._transition_index.keys()
        if overlap:
            raise ValueError(f"Places and transitions must be disjoint: {overlap!r}")

        consumption = _arcs(pre, self._place_index, self._transition_index, "pre")
        production = _arcs(post, self._transition_index, self._place_index, "post")
        self._pre = tuple((p, t, w) for (p, t), w in consumption.items())
        self._post = tuple((t, p, w) for (t, p), w in production.items())

        inputs = {t: {} for t in self._transitions}
        outputs = {t: {} for t in self._transitions}
        consumers = {p: {} for p in self._places}
        producers = {p: {} for p in self._places}
        for (p, t), w in consumption.items():
            inputs[t][p] = w
            consumers[p][t] = w
        for (t, p), w in production.items():
            outputs[t][p] = w
            producers[p][t] = w

        # Sparse, ordered neighborhoods serve both structural queries and firing.
        self._inputs = {t: dict(sorted(inputs[t].items(), key=lambda arc: self._place_index[arc[0]]))
                        for t in self._transitions}
        self._outputs = {t: dict(sorted(outputs[t].items(), key=lambda arc: self._place_index[arc[0]]))
                         for t in self._transitions}
        self._consumers = {p: dict(sorted(consumers[p].items(), key=lambda arc: self._transition_index[arc[0]]))
                           for p in self._places}
        self._producers = {p: tuple(sorted(producers[p], key=self._transition_index.__getitem__))
                           for p in self._places}
        self._requirements = {t: tuple((self._place_index[p], w) for p, w in self._inputs[t].items())
                              for t in self._transitions}
        self._changes = {}
        for t in self._transitions:
            changes = dict(self._outputs[t])
            for p, w in self._inputs[t].items():
                changes[p] = changes.get(p, 0) - w
            self._changes[t] = tuple((self._place_index[p], w) for p, w in changes.items() if w)

        options = (capacities, priorities, inhibitors)
        if initial_marking is None and any(value is not None for value in options):
            raise ValueError("Capacities, priorities and inhibitors require an initial marking")
        capacity = {}
        for p, value in _entries(() if capacities is None else capacities, 2, "capacities"):
            _member(p, self._place_index, "capacities place")
            if p in capacity:
                raise ValueError(f"Duplicate capacity for {p!r}")
            capacity[p] = _integer(value, 1, f"Capacity for {p!r}")
        self._capacities = tuple(capacity.items())
        self._capacity_by_index = {self._place_index[p]: value for p, value in self._capacities}

        relation = nx.DiGraph()
        for higher, lower in _entries(() if priorities is None else priorities, 2, "priorities"):
            _member(higher, self._transition_index, "higher priority transition")
            _member(lower, self._transition_index, "lower priority transition")
            if relation.has_edge(higher, lower):
                raise ValueError(f"Duplicate priority {(higher, lower)!r}")
            relation.add_edge(higher, lower)
        if not nx.is_directed_acyclic_graph(relation):
            raise ValueError(f"Priority relation contains a cycle: {nx.find_cycle(relation)!r}")
        self._priorities = tuple(relation.edges())
        self._higher = {t: nx.ancestors(relation, t) for t in relation if relation.in_degree(t)}

        inhibitor_arcs = _arcs(() if inhibitors is None else inhibitors,
                               self._place_index, self._transition_index, "inhibitors")
        self._inhibitors = tuple((p, t, w) for (p, t), w in inhibitor_arcs.items())
        self._inhibitor_tests = {t: [] for t in self._transitions}
        for p, t, w in self._inhibitors:
            self._inhibitor_tests[t].append((self._place_index[p], w))
        if sum(map(bool, (self._capacities, self._priorities, self._inhibitors))) > 1:
            raise ValueError("Supply at most one of capacities, priorities and inhibitors")

        assigned = {}
        if labels is not None:
            for t, event in _entries(labels, 2, "labels"):
                _member(t, self._transition_index, "labels transition")
                _identifier(event, f"label for {t!r}")
                if t in assigned:
                    raise ValueError(f"Duplicate label assignment for {t!r}")
                assigned[t] = event
        self._labels = MappingProxyType({t: assigned.get(t, t) for t in self._transitions})
        visible = tuple(dict.fromkeys(event for event in self._labels.values() if event != epsilon))
        self._alphabet = visible if alphabet is None else _identifiers(alphabet, "alphabet")
        if epsilon in self._alphabet:
            raise ValueError("epsilon is reserved for silent steps and must be omitted from alphabet")
        missing = set(visible).difference(self._alphabet)
        if missing:
            raise ValueError(f"Labels missing from alphabet: {missing!r}")

        if name is not None and not isinstance(name, str):
            raise TypeError("name must be a string")
        self._name = name
        self._initial_marking = None if initial_marking is None else self.marking(initial_marking)
        self._marked_markings = None
        if marked_markings is not None:
            if self._initial_marking is None:
                raise ValueError("marked_markings requires an initial marking")
            if not isinstance(marked_markings, (list, tuple)):
                raise TypeError("marked_markings must be a list or tuple")
            self._marked_markings = frozenset(self.marking(m) for m in marked_markings)

    @property
    def places(self):
        return self._places

    @property
    def transitions(self):
        return self._transitions

    @property
    def pre(self):
        return self._pre

    @property
    def post(self):
        return self._post

    @property
    def labels(self):
        return self._labels

    @property
    def alphabet(self):
        return self._alphabet

    @property
    def initial_marking(self):
        return self._initial_marking

    @property
    def marked_markings(self):
        return self._marked_markings

    @property
    def name(self):
        return self._name

    @property
    def capacities(self):
        return self._capacities

    @property
    def priorities(self):
        return self._priorities

    @property
    def inhibitors(self):
        return self._inhibitors

    def marking(self, values):
        """Validate and return a marking in canonical form."""
        marking = self._marking_values(values)
        for i, capacity in self._capacity_by_index.items():
            if marking[i] > capacity:
                raise ValueError(f"Marking of {self.places[i]!r} exceeds its capacity {capacity}")
        return marking

    def _marking_values(self, values):
        if not isinstance(values, (list, tuple)):
            raise TypeError("A marking must be a list or tuple")
        if len(values) != len(self.places):
            raise ValueError(f"A marking needs {len(self.places)} entries, got {len(values)}")
        return tuple(_integer(n, 0, f"Tokens for {p!r}") for p, n in zip(self.places, values))

    def _start(self, marking=None):
        if marking is not None:
            return self.marking(marking)
        if self.initial_marking is None:
            raise ValueError("This operation requires a marking or an initial marking")
        return self.initial_marking

    def input_places(self, t):
        return tuple(self._inputs[t])

    def output_places(self, t):
        return tuple(self._outputs[t])

    def input_transitions(self, p):
        return self._producers[p]

    def output_transitions(self, p):
        return tuple(self._consumers[p])

    def incidence_matrix(self):
        """Return Post minus Pre, with one row per place and column per transition."""
        return tuple(tuple(self._outputs[t].get(p, 0) - self._inputs[t].get(p, 0)
                           for t in self.transitions) for p in self.places)

    def _locally_enabled(self, t, marking):
        return (
            all(marking[i] >= weight for i, weight in self._requirements[t])
            and all(marking[i] < threshold for i, threshold in self._inhibitor_tests[t])
            and all(marking[i] + change <= self._capacity_by_index[i]
                    for i, change in self._changes[t] if i in self._capacity_by_index)
        )

    def _enabled(self, t, marking):
        return self._locally_enabled(t, marking) and not any(
            self._locally_enabled(higher, marking) for higher in self._higher.get(t, ())
        )

    def _enabled_transitions(self, marking):
        enabled = tuple(t for t in self.transitions if self._locally_enabled(t, marking))
        if not self._higher:
            return enabled
        available = set(enabled)
        return tuple(t for t in enabled if available.isdisjoint(self._higher.get(t, ())))

    def is_enabled(self, t, marking=None):
        """Test whether the transition can fire at the given or initial marking."""
        return self._enabled(t, self._start(marking))

    def enabled_transitions(self, marking=None):
        """Return enabled transition identities in model order."""
        return self._enabled_transitions(self._start(marking))

    def _successor(self, t, marking):
        next_marking = list(marking)
        for i, change in self._changes[t]:
            if next_marking[i] != analysis.OMEGA:
                next_marking[i] += change
        return tuple(next_marking)

    def fire(self, t, marking=None):
        """Fire a transition and return its successor marking."""
        marking = self._start(marking)
        if not self._enabled(t, marking):
            raise TransitionNotEnabledError(t, marking)
        return self._successor(t, marking)

    def fire_sequence(self, sequence, marking=None):
        """Fire the sequence, reporting the zero-based position of a disabled step."""
        marking = self._start(marking)
        for position, t in enumerate(sequence):
            if not self._enabled(t, marking):
                raise TransitionNotEnabledError(t, marking, position)
            marking = self._successor(t, marking)
        return marking

    def word(self, sequence):
        """Project a transition sequence onto events, omitting epsilon."""
        return tuple(event for event in (self.labels[t] for t in sequence) if event != epsilon)


    def is_ordinary(self):
        """Return whether all ordinary arcs have unit weight."""
        return all(w == 1 for _, _, w in self.pre) and all(w == 1 for _, _, w in self.post)

    def is_pure(self):
        """Return whether no place is both an input and output of a transition."""
        return all(not (self._inputs[t].keys() & self._outputs[t].keys()) for t in self.transitions)

    def structural_conflicts(self):
        """Return each shared input place and all of its consuming transitions."""
        return tuple((p, tuple(ts)) for p, ts in self._consumers.items() if len(ts) >= 2)

    def is_free_choice(self):
        """Test strict free choice on the support of the ordinary arcs."""
        return all(self.input_places(t) == (p,) for p, ts in self.structural_conflicts() for t in ts)

    def is_simple(self):
        """Return whether each transition belongs to at most one conflict group."""
        counts = Counter(t for _, ts in self.structural_conflicts() for t in ts)
        return all(count == 1 for count in counts.values())

    def effective_conflicts(self, marking=None):
        """Return enabled groups whose combined consumption exceeds available tokens."""
        return self._effective_conflicts(self._start(marking))

    def _effective_conflicts(self, marking):
        enabled = set(self._enabled_transitions(marking))
        conflicts = []
        for p, transitions in self.structural_conflicts():
            group = tuple(t for t in transitions if t in enabled)
            consumption = sum(self._consumers[p][t] for t in group)
            if len(group) >= 2 and marking[self._place_index[p]] < consumption:
                conflicts.append((p, group))
        return tuple(conflicts)

    def _as_pt_net(self):
        """Remove priority/inhibition or encode capacity with complementary places."""
        initial = self._start()
        if not (self.capacities or self.priorities or self.inhibitors):
            return self
        # These places are internal and must be distinct from all caller IDs.
        complement = {self._place_index[p]: object() for p, _ in self.capacities}
        pre, post = list(self.pre), list(self.post)
        for t in self.transitions:
            for i, change in self._changes[t]:
                if i in complement:
                    if change > 0:
                        pre.append((complement[i], t, change))
                    else:
                        post.append((t, complement[i], -change))
        return PetriNet(self.places + tuple(complement.values()), self.transitions, pre, post,
                        initial + tuple(self._capacity_by_index[i] - initial[i] for i in complement),
                        labels=list(self.labels.items()))

    def coverability_tree(self, *, max_nodes=None):
        """Return the coverability tree with a separate node for each occurrence."""
        limit = _node_limit(max_nodes)
        if self.priorities or self.inhibitors:
            return analysis._reachability(self, limit, stage="coverability_tree")
        tree = analysis._coverability_tree(self._as_pt_net(), limit)
        if self.capacities:
            for node in tree.nodes.values():
                node["marking"] = node["marking"][:len(self.places)]
        return tree

    def _covering_markings(self, max_nodes):
        if self.priorities or self.inhibitors:
            return self.reachability_graph(max_nodes=max_nodes)
        tree = self.coverability_tree(max_nodes=max_nodes)
        return (node["marking"] for node in tree.nodes.values())

    def is_coverable(self, marking, *, max_nodes=None):
        """Return whether a reachable marking dominates the given finite vector."""
        target = self._marking_values(marking)
        return any(analysis._dominates(m, target) for m in self._covering_markings(max_nodes))

    def place_bounds(self, *, max_nodes=None):
        """Return the exact per-place suprema in place order, including OMEGA."""
        bounds = [0] * len(self.places)
        for marking in self._covering_markings(max_nodes):
            for i, value in enumerate(marking):
                bounds[i] = max(bounds[i], value)
        return tuple(bounds)

    def is_bounded(self, k=None, *, max_nodes=None):
        """Test boundedness or a specified uniform bound on every place."""
        bound = analysis.OMEGA if k is None else _integer(k, 0, "k")
        values = self.place_bounds(max_nodes=max_nodes)
        return all(value != analysis.OMEGA and value <= bound for value in values)

    def is_safe(self, *, max_nodes=None):
        """Return whether each place holds at most one token in every reachable marking."""
        return self.is_bounded(1, max_nodes=max_nodes)

    def fireable_transitions(self, *, max_nodes=None):
        """Return the transition identities that can fire at least once."""
        if self.priorities or self.inhibitors:
            graph = self.reachability_graph(max_nodes=max_nodes)
        else:
            graph = self.coverability_tree(max_nodes=max_nodes)
        fireable = {edge["transition"] for _, _, edge in graph.edges(data=True)}
        return tuple(t for t in self.transitions if t in fireable)

    def reachability_graph(self, *, max_nodes=None):
        """Return the finite exact marking graph, with an edge key per transition."""
        return analysis._reachability(self, _node_limit(max_nodes))

    def reachability_tree(self, *, max_nodes=None):
        """Return the finite exact tree, expanding the first occurrence of each marking."""
        return analysis._reachability(self, _node_limit(max_nodes), stage="reachability_tree")

    def is_reachable(self, marking, *, max_nodes=None):
        """Return whether the exact marking is reached by a finite firing sequence."""
        target = self._marking_values(marking)
        return target in self.reachability_graph(max_nodes=max_nodes)

    def has_deadlock(self, *, max_nodes=None):
        """Return whether some reachable marking has no enabled transition."""
        graph = self.reachability_graph(max_nodes=max_nodes)
        return any(degree == 0 for _, degree in graph.out_degree())

    def is_nonblocking(self, *, max_nodes=None):
        """Return whether each reachable marking can reach an acceptance marking."""
        if self.marked_markings is None:
            raise ValueError("is_nonblocking requires marked_markings")
        graph = self.reachability_graph(max_nodes=max_nodes)
        targets = self.marked_markings.intersection(graph)
        return len(analysis._backward_reachable(graph, targets)) == len(graph)

    def home_markings(self, *, max_nodes=None):
        """Return the markings reachable from every reachable marking."""
        graph = self.reachability_graph(max_nodes=max_nodes)
        condensation = nx.condensation(graph)
        sinks = [c for c, degree in condensation.out_degree() if degree == 0]
        if len(sinks) != 1:
            return ()
        members = condensation.nodes[sinks[0]]["members"]
        return tuple(m for m in graph if m in members)

    def is_reversible(self, *, max_nodes=None):
        """Return whether every reachable marking can return to the initial marking."""
        graph = self.reachability_graph(max_nodes=max_nodes)
        reached = analysis._backward_reachable(graph, (self.initial_marking,))
        return len(reached) == len(graph)

    def is_persistent(self, *, max_nodes=None):
        """Test whether a firing can disable another enabled transition."""
        graph = self.reachability_graph(max_nodes=max_nodes)
        enabled = {m: {t for _, _, t in graph.out_edges(m, keys=True)} for m in graph}
        return all(enabled[m] - {t} <= enabled[n] for m, n, t in graph.edges(keys=True))

    def reachable_effective_conflicts(self, *, max_nodes=None):
        """Return each reachable marking, its conflicted place and enabled group."""
        graph = self.reachability_graph(max_nodes=max_nodes)
        return tuple((m, p, ts) for m in graph for p, ts in self._effective_conflicts(m))

    def is_live(self, *, max_nodes=None):
        """Test L4 liveness for every transition in the net."""
        graph = self.reachability_graph(max_nodes=max_nodes)
        edges = analysis._transition_edges(graph, self.transitions)
        return all(analysis._can_always_enable(graph, ts) for ts in edges.values())

    def liveness_levels(self, *, k=2, max_nodes=None):
        """Return the highest level (0–4) per transition, with a fixed L2 count k."""
        k = _integer(k, 2, "k")
        return analysis._liveness_levels(self.reachability_graph(max_nodes=max_nodes),
                                         self.transitions, k)

    def place_invariants(self):
        """Return primitive nonnegative place invariants of minimal support."""
        columns = zip(*self.incidence_matrix())
        return analysis._minimal_invariants(len(self.places), columns)

    def conservative_components(self, *, max_nodes=None):
        """Return minimal place weights and their positive conserved token totals."""
        fireable = set(self.fireable_transitions(max_nodes=max_nodes))
        columns = (col for t, col in zip(self.transitions, zip(*self.incidence_matrix()))
                   if t in fireable)
        weights = analysis._minimal_invariants(len(self.places), columns)
        totals = ((y, analysis._dot(y, self.initial_marking)) for y in weights)
        return tuple((y, total) for y, total in totals if total > 0)


def automaton_to_petri(G):
    """Convert a nonempty finite automaton to a language-equivalent Petri net."""
    if not isinstance(G, fsa):
        raise TypeError("automaton_to_petri expects a finite automaton (fsa)")
    if G.empty:
        raise ValueError("Cannot convert the empty fsa")
    states = tuple(G.X)
    state_set = set(states)
    initials, marked, alphabet = set(G.X0), set(G.Xm), set(G.Sigma)
    if not initials or not initials <= state_set or not marked <= state_set:
        raise ValueError("Automaton initial and marked states must belong to its state set")

    place = {q: ("state", q) for q in states}
    places = list(place.values())
    transitions, pre, post, labels = [], [], [], []
    for q, a, r in G.transitions():
        if q not in state_set or r not in state_set or a not in alphabet:
            raise ValueError(f"Automaton arc outside its states or alphabet: {(q, a, r)!r}")
        t = ("edge", q, a, r)
        transitions.append(t)
        pre.append((place[q], t, 1))
        post.append((t, place[r], 1))
        labels.append((t, a))

    if len(initials) == 1:
        initial_place = place[next(iter(initials))]
    else:
        initial_place = ("initial",)
        places.append(initial_place)
        for q in states:
            if q in initials:
                t = ("choose_initial", q)
                transitions.append(t)
                pre.append((initial_place, t, 1))
                post.append((t, place[q], 1))
                labels.append((t, epsilon))

    return PetriNet(
        places, transitions, pre, post,
        [int(p == initial_place) for p in places],
        labels=labels, alphabet=[a for a in G.Sigma if a != epsilon],
        marked_markings=[[int(p == place[q]) for p in places] for q in states if q in marked],
        name=None if G.name is None else str(G.name),
    )
