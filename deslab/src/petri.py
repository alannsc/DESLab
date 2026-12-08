"""Weighted place/transition nets."""

from collections import Counter
from types import MappingProxyType
from typing import Iterable, Mapping, Optional, Sequence, Tuple, Union

import networkx as nx

from deslab.graphics.petri_drawing import draw_marking_structure
from deslab.src import petri_analysis as analysis
from deslab.src import validation
from deslab.src.def_const import epsilon
from deslab.src.exceptions import TransitionNotEnabledError, UnboundedNetError
from deslab.src.petri_constants import AnalysisStage, ArcKind, NodeKind
from deslab.src.symbols import Symbol


class PetriNet:
    """A weighted place/transition net with optional marking and event labels.

    Parameters
    ----------
    places : list or tuple of place symbols
        The place set P. Declare at least one place and use distinct symbols.
        The declaration order defines the coordinates of a marking M.
    transitions : list or tuple of transition symbols
        The transition set T, disjoint from P. Its declaration order defines
        the coordinates of a firing count vector v.
    pre : list or tuple of input arcs
        Entries ``(p, t, weight)`` for Pre(p, t), the token count consumed
        from place p when transition t fires. Declare positive weights.
    post : list or tuple of output arcs
        Entries ``(t, p, weight)`` for Post(p, t), the token count produced
        in place p when transition t fires. Declare positive weights.
    initial_marking : sequence of int, optional
        The initial marking M₀, with one nonnegative token count per place.
        ``None`` creates a structural net.
    transition_labels : list or tuple of ``(transition, event)`` entries, optional
        The labeling function ℓ assigns a visible event in Σ or the silent
        label ε to each transition. Use ``epsilon`` for ε. A missing entry
        defaults to the transition symbol.
    event_alphabet : list or tuple of event symbols, optional
        The visible alphabet Σ. It must include every visible transition label.
        The default lists the visible labels in first-occurrence order.
    acceptance_markings : list or tuple of markings, optional
        The acceptance set Xₘ. Each marking lists token counts in place order.
        ``None`` leaves acceptance unspecified. An empty sequence specifies an
        empty acceptance set. A supplied set of markings requires an initial marking.
    name : str, optional
        Display name for the net.
    capacities : list or tuple of ``(place, capacity)`` entries, optional
        Each capacity is a positive integer bound on tokens at the place.
    priorities : list or tuple of ``(higher, lower)`` entries, optional
        The higher and lower transition symbols form an acyclic
        relation. An enabled higher-priority transition suppresses lower ones.
    inhibitors : list or tuple of ``(place, transition, threshold)`` entries, optional
        The transition requires fewer tokens at the place than the positive
        integer threshold.
    drawing_labels : mapping or list of ``(symbol, label)`` entries, optional
        LaTeX labels for declared places and transitions, in math mode without
        dollar delimiters. Omitted symbols use the default drawing labels.

    Raises
    ------
    TypeError
        An argument has an incompatible type, such as a non-string symbol or
        a boolean token count.
    ValueError
        The model is invalid. The error identifies the offending argument or
        entry where applicable, such as ``pre[0][0]`` for a wrong arc origin.

    Notes
    -----
    The constructor accepts lists and tuples, including for individual entries.
    Places, transitions and events use string names such as those declared by
    ``syms``. The type annotations use ``Symbol`` as an alias for ``str``.
    Supplying a variant requires an initial marking. At most one variant may
    have entries.
    """

    def __init__(
        self,
        places: Sequence[Symbol],
        transitions: Sequence[Symbol],
        pre: Sequence[Tuple[Symbol, Symbol, int]],
        post: Sequence[Tuple[Symbol, Symbol, int]],
        initial_marking: Optional[Sequence[int]] = None,
        *,
        transition_labels: Optional[Sequence[Tuple[Symbol, Symbol]]] = None,
        event_alphabet: Optional[Sequence[Symbol]] = None,
        acceptance_markings: Optional[Sequence[Sequence[int]]] = None,
        name: Optional[str] = None,
        capacities: Optional[Sequence[Tuple[Symbol, int]]] = None,
        priorities: Optional[Sequence[Tuple[Symbol, Symbol]]] = None,
        inhibitors: Optional[Sequence[Tuple[Symbol, Symbol, int]]] = None,
        drawing_labels: Optional[Union[Mapping[Symbol, str], Sequence[Tuple[Symbol, str]]]] = None,
    ) -> None:
        """Initialize a net from places, transitions, arcs and optional markings.

        See the ``PetriNet`` class documentation for the input formats.
        """
        self._places = validation.ensure_unique_symbols(places, "places")
        self._transitions = validation.ensure_unique_symbols(transitions, "transitions")
        if not self._places:
            raise ValueError("places expected at least one place, got an empty sequence")
        self._place_index = {p: i for i, p in enumerate(self._places)}
        self._transition_index = {t: i for i, t in enumerate(self._transitions)}
        for index, transition in enumerate(self.transitions):
            if transition in self._place_index:
                place_index = self._place_index[transition]
                raise ValueError(f"transitions[{index}] expected a symbol distinct from "
                                 f"places[{place_index}], got {transition!r} in both")

        self._build_arc_indexes(pre, post)
        options = (capacities, priorities, inhibitors)
        if initial_marking is None and any(value is not None for value in options):
            supplied = ", ".join(field for field, value in
                                 zip(("capacities", "priorities", "inhibitors"), options)
                                 if value is not None)
            raise ValueError(f"initial_marking expected when {supplied} is supplied, got None")

        self._configure_capacities(capacities)
        self._configure_priorities(priorities)
        self._configure_inhibitors(inhibitors)

        variants = (
            ("capacities", self._capacities),
            ("priorities", self._priorities),
            ("inhibitors", self._inhibitors),
        )
        configured = [field for field, entries in variants if entries]
        if len(configured) > 1:
            raise ValueError(f"Expected at most one nonempty variant, got {', '.join(configured)}")

        self._configure_labels(transition_labels, event_alphabet)
        self._drawing_labels = self._build_drawing_labels(drawing_labels)

        validation.ensure_type(name, (str, type(None)), "name", "a string or None")
        self._name = name
        self._initial_marking = (None if initial_marking is None
                                 else self._normalize_marking(initial_marking, "initial_marking"))
        self._acceptance_markings = None
        if acceptance_markings is not None:
            if self._initial_marking is None:
                raise ValueError("acceptance_markings requires an initial marking, got initial_marking=None")
            validation.ensure_type(acceptance_markings, (list, tuple), "acceptance_markings", "a list or tuple")
            self._acceptance_markings = frozenset(
                self._normalize_marking(marking, f"acceptance_markings[{index}]")
                for index, marking in enumerate(acceptance_markings)
            )

    # Model properties

    @property
    def places(self):
        """Place set P as a tuple of place symbols in declaration order."""
        return self._places

    @property
    def transitions(self):
        """Transition set T as a tuple of transition symbols in declaration order."""
        return self._transitions

    @property
    def pre(self):
        """Input arcs ``(place, transition, weight)`` with weights given by Pre."""
        return self._pre

    @property
    def post(self):
        """Output arcs ``(transition, place, weight)`` with weights given by Post."""
        return self._post

    @property
    def initial_marking(self):
        """Initial marking M₀ as token counts in place order, or ``None``."""
        return self._initial_marking

    @property
    def transition_labels(self):
        """Read-only labeling function ℓ from transitions in T to events in Σ or ε."""
        return self._labels

    @property
    def event_alphabet(self):
        """Visible alphabet Σ as a tuple of event labels, excluding the silent label ε."""
        return self._alphabet

    @property
    def drawing_labels(self) -> Mapping[Symbol, str]:
        """Read-only mapping from place or transition symbols to LaTeX drawing labels."""
        return self._drawing_labels

    @property
    def acceptance_markings(self):
        """Acceptance set Xₘ as a frozenset of markings, or ``None``.

        Each marking is a tuple of token counts in place order. ``None`` leaves
        acceptance unspecified. An empty frozenset contains no acceptance markings.
        """
        return self._acceptance_markings

    @property
    def capacities(self):
        """Declared token bounds as ``(place, capacity)`` entries."""
        return self._capacities

    @property
    def priorities(self):
        """Declared transition priorities as ``(higher, lower)`` entries."""
        return self._priorities

    @property
    def inhibitors(self):
        """Declared inhibitor arcs as ``(place, transition, threshold)`` entries."""
        return self._inhibitors

    @property
    def name(self):
        """str or None: Display name supplied when constructing the net."""
        return self._name

    # Structure and neighborhoods

    def get_input_neighbors(self, x: Symbol):
        """Return the sources of ordinary arcs entering a node.

        Parameters
        ----------
        x : Symbol
            A declared place or transition symbol.

        Returns
        -------
        tuple of place or transition symbols
            Input transitions of a place or input places of a transition, in
            declaration order. An isolated node has an empty tuple.

        Raises
        ------
        TypeError
            The node symbol is not a string.
        KeyError
            The symbol does not belong to the net.
        """
        validation.ensure_symbol(x, "x")
        if x in self._place_index:
            return self._producers[x]
        if x in self._transition_index:
            return tuple(self._inputs[x])
        raise KeyError(f"x expected a declared place or transition, got {x!r}")

    def get_output_neighbors(self, x: Symbol):
        """Return the destinations of ordinary arcs leaving a node.

        Parameters
        ----------
        x : Symbol
            A declared place or transition symbol.

        Returns
        -------
        tuple of place or transition symbols
            Output transitions of a place or output places of a transition, in
            declaration order. An isolated node has an empty tuple.

        Raises
        ------
        TypeError
            The node symbol is not a string.
        KeyError
            The symbol does not belong to the net.
        """
        validation.ensure_symbol(x, "x")
        if x in self._place_index:
            return tuple(self._consumers[x])
        if x in self._transition_index:
            return tuple(self._outputs[x])
        raise KeyError(f"x expected a declared place or transition, got {x!r}")

    def get_neighbors(self, x: Symbol):
        """Return the incoming and outgoing neighbors along ordinary arcs.

        Parameters
        ----------
        x : Symbol
            A declared place or transition symbol.

        Returns
        -------
        (input_neighbors, output_neighbors)
            Each side is a tuple of symbols in declaration order. A place
            has transition neighbors, and a transition has place neighbors.

        Raises
        ------
        TypeError
            The node symbol is not a string.
        KeyError
            The symbol does not belong to the net.
        """
        return self.get_input_neighbors(x), self.get_output_neighbors(x)

    def calculate_incidence_matrix(self):
        """Calculate the net change in tokens for each firing.

        Returns
        -------
        incidence matrix C
            ``C = Post - Pre`` as a tuple of rows. Rows follow place order, and
            columns follow transition order. Each column gives one firing's effect.
        """
        return tuple(tuple(self._outputs[t].get(p, 0) - self._inputs[t].get(p, 0)
                           for t in self.transitions) for p in self.places)

    def is_ordinary(self):
        """Check the weights of the ordinary input and output arcs.

        Returns
        -------
        bool
            True if every ordinary arc has weight one.
        """
        return all(w == 1 for _, _, w in self.pre) and all(w == 1 for _, _, w in self.post)

    def is_pure(self):
        """Check for opposite ordinary arcs between a place and a transition.

        Returns
        -------
        bool
            True if no place is both an input and an output of the same transition.
        """
        return all(not (self._inputs[t].keys() & self._outputs[t].keys()) for t in self.transitions)

    def is_free_choice(self):
        """Check whether the net satisfies strict free choice.

        Returns
        -------
        bool
            True if each transition in a structural conflict has the shared place
            as its only ordinary input place.
        """
        return all(self.get_input_neighbors(t) == (p,)
                   for p, ts in self.structural_conflicts() for t in ts)

    def is_simple(self):
        """Check whether each transition belongs to at most one structural conflict.

        Returns
        -------
        bool
            True if no transition consumes tokens from two distinct shared input places.
        """
        counts = Counter(t for _, ts in self.structural_conflicts() for t in ts)
        return all(count == 1 for count in counts.values())

    def structural_conflicts(self):
        """Find places with multiple outgoing ordinary arcs.

        Returns
        -------
        tuple of ``(place, transitions)`` entries
            Each pair is ``(place, transitions)``, where ``transitions`` contains all
            transitions that consume tokens from the place, in declaration order.
        """
        outputs = ((p, self.get_output_neighbors(p)) for p in self.places)
        return tuple((p, ts) for p, ts in outputs if len(ts) >= 2)

    # Markings, firing and observation

    def normalize_marking(self, values):
        """Validate a concrete marking and standardize it as a tuple.

        Parameters
        ----------
        values : sequence of int
            List or tuple of nonnegative token counts, one per place.

        Returns
        -------
        marking M
            A tuple of integer token counts in place order.

        Raises
        ------
        TypeError
            The marking or an individual count has an incompatible type.
        ValueError
            The number of counts is wrong, a count is negative, or a capacity is exceeded.
        """
        return self._normalize_marking(values, "marking")

    def is_enabled(self, t: Symbol, marking=None):
        """Check whether a transition can fire at a marking.

        Parameters
        ----------
        t : Symbol
            The transition to test at M.
        marking : sequence of int, optional
            Marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        bool
            Whether the transition satisfies the input requirements and any variant rules.

        Raises
        ------
        TypeError
            The transition symbol is not a string, or the marking has a wrong type.
        KeyError
            The transition symbol is unknown.
        ValueError
            A required marking is missing or the marking is invalid.
        """
        self._check_transition(t, "t")
        return self._is_transition_enabled(t, self._get_starting_marking(marking))

    def get_enabled_transitions(self, marking=None):
        """List the transitions that can fire at a marking.

        Parameters
        ----------
        marking : sequence of int, optional
            Marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        tuple of transition symbols
            Transitions enabled at M, in declaration order.

        Raises
        ------
        ValueError
            A required marking is missing or the marking is invalid.
        """
        return self._find_enabled_transitions(self._get_starting_marking(marking))

    def fire(self, t: Symbol, marking=None):
        """Fire a transition and return the resulting marking.

        Parameters
        ----------
        t : Symbol
            The transition to fire from M.
        marking : sequence of int, optional
            Starting marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        successor marking M'
            A tuple of token counts after firing t from M.

        Raises
        ------
        TypeError
            The transition symbol is not a string, or the marking has a wrong type.
        KeyError
            The transition symbol is unknown.
        ValueError
            A required marking is missing or the marking is invalid.
        TransitionNotEnabledError
            The transition cannot fire at the starting marking.

        Notes
        -----
        The initial marking and the supplied marking are unchanged by firing.
        """
        marking = self._get_starting_marking(marking)
        self._check_transition(t, "t")
        if not self._is_transition_enabled(t, marking):
            raise TransitionNotEnabledError(t, marking)
        return self._compute_successor(t, marking)

    def fire_by_sequence(self, sequence: Iterable[Symbol], marking=None):
        """Fire transitions in the supplied order.

        Parameters
        ----------
        sequence : iterable of Symbol
            A list, tuple or other iterable of transition symbols.
        marking : sequence of int, optional
            Starting marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        final marking M'
            A tuple of token counts after the last firing. For an empty sequence,
            the result is the starting marking M.

        Raises
        ------
        TypeError
            The sequence is a single string or bytes, is not iterable, or
            contains a value other than a transition symbol.
        KeyError
            A step names an unknown transition.
        ValueError
            A required marking is missing or the marking is invalid.
        TransitionNotEnabledError
            A transition cannot fire at its step. The error includes the zero-based position.
        """
        marking = self._get_starting_marking(marking)
        transitions = validation.get_iterator(
            sequence, "sequence", "an iterable of transitions", excluded_types=(str, bytes)
        )
        for position, t in enumerate(transitions):
            self._check_transition(t, f"sequence[{position}]")
            if not self._is_transition_enabled(t, marking):
                raise TransitionNotEnabledError(t, marking, position)
            marking = self._compute_successor(t, marking)
        return marking

    def fire_by_vector(self, v, marking=None, *, check_executability=False):
        """Calculate the result of a vector of firing counts.

        Parameters
        ----------
        v : sequence of int
            Nonnegative firing counts, one per transition in declaration order.
        marking : sequence of int, optional
            Starting marking M as token counts in place order. Defaults to M₀.
        check_executability : bool, optional
            If true, search for an order that realizes exactly these counts using
            enabled firings. Defaults to false.

        Returns
        -------
        resulting marking M'
            A tuple of token counts obtained from the state equation
            ``M' = M + C v``, where ``C = Post - Pre``.

        Raises
        ------
        TypeError
            An argument has an incompatible type, such as a boolean firing count.
        ValueError
            The counts or a marking are invalid, the starting marking is missing,
            or the requested executability check finds no valid firing order.

        Notes
        -----
        The state equation can give a valid marking even when no firing order exists.
        """
        validation.ensure_type(check_executability, bool, "check_executability", "a boolean")
        counts = validation.ensure_counts(v, self.transitions, "v", NodeKind.TRANSITION.value)
        marking = self._get_starting_marking(marking, operation=PetriNet.fire_by_vector.__name__)
        candidate = list(marking)
        for transition, count in zip(self.transitions, counts):
            if count == 0:
                continue
            for place_index, change in self._calculate_transition_effect(transition):
                candidate[place_index] += change * count
        target = self._normalize_marking(candidate, "resulting marking")
        if check_executability and not self._can_execute_vector(marking, counts):
            raise ValueError(f"v={counts!r} has no executable firing sequence from marking {marking!r}")
        return target

    def get_observed_word(self, sequence: Iterable[Symbol]):
        """Map transition symbols to their visible events in sequence order.

        Parameters
        ----------
        sequence : iterable of Symbol
            Transition symbols. Use ``fire_by_sequence`` to check executability.

        Returns
        -------
        tuple of event labels
            The observed word produced by applying ℓ to the sequence and
            omitting silent labels ε.

        Raises
        ------
        TypeError
            The sequence is a single string or bytes, is not iterable, or
            contains a value other than a transition symbol.
        KeyError
            A step names an unknown transition.
        """
        transitions = validation.get_iterator(
            sequence, "sequence", "an iterable of transitions", excluded_types=(str, bytes)
        )
        events = []
        for position, t in enumerate(transitions):
            self._check_transition(t, f"sequence[{position}]")
            event = self.transition_labels[t]
            if event != epsilon:
                events.append(event)
        return tuple(events)

    def is_lambda_free(self):
        """Check whether every transition has a visible label.

        Returns
        -------
        bool
            True if the labeling function assigns no transition to ``epsilon``.
        """
        return epsilon not in self.transition_labels.values()

    def get_effective_conflicts(self, marking=None):
        """Find structural conflict groups with insufficient tokens for joint consumption.

        Parameters
        ----------
        marking : sequence of int, optional
            Marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        tuple of ``(place, transitions)`` entries
            Pairs ``(place, transitions)`` with at least two enabled transitions
            whose combined input weight at that place exceeds its available tokens.
            Event labels do not affect this test.

        Raises
        ------
        ValueError
            A required marking is missing or the marking is invalid.
        """
        marking = self._get_starting_marking(marking)
        enabled = set(self._find_enabled_transitions(marking))
        return self._find_effective_conflicts(marking, enabled)

    def get_real_conflicts(self, marking=None, *, hypothesis):
        """Find conflicts among enabled transitions with the same event label.

        Parameters
        ----------
        marking : sequence of int, optional
            Marking M as token counts in place order. Defaults to M₀.
        hypothesis : {1, 2}
            Rule 1 considers visible labels in Σ and requires insufficient tokens
            for joint consumption. Rule 2 checks for a shared input place and
            an equal label, including ε.

        Returns
        -------
        tuple of ``(place, event, transitions)`` entries
            The shared input place, the common event label and the enabled
            transitions in that conflict group.

        Raises
        ------
        TypeError
            The hypothesis is not an integer.
        ValueError
            The hypothesis is outside its allowed values or the marking is missing or invalid.
        """
        hypothesis = validation.ensure_integer(hypothesis, "hypothesis", expected="the integer 1 or 2")
        if hypothesis not in (1, 2):
            raise ValueError(f"hypothesis expected the integer 1 or 2, got {hypothesis!r}")
        marking = self._get_starting_marking(marking)
        enabled = set(self._find_enabled_transitions(marking))
        conflicts = []
        for place, transitions in self.structural_conflicts():
            groups = {}
            for transition in transitions:
                if transition in enabled:
                    event = self.transition_labels[transition]
                    groups.setdefault(event, []).append(transition)
            for event, group in groups.items():
                if len(group) < 2:
                    continue
                if hypothesis == 1:
                    demand = sum(self._consumers[place][t] for t in group)
                    if event not in self.event_alphabet or demand <= marking[self._place_index[place]]:
                        continue
                conflicts.append((place, event, tuple(group)))
        return tuple(conflicts)

    # Exploration and analysis

    def build_net_with_complementary_places(self):
        """Build a P/T net whose complementary places track free capacity.

        Returns
        -------
        net : PetriNet
            A net that reproduces firings from M₀. Each original marking M is
            extended by K(p) - M(p) tokens for every place p with capacity K(p).
            This rule applies to M₀ and to the acceptance set Xₘ. Original places
            come first, followed by complementary places in capacity declaration
            order. A net without variants is returned as is.
        complementary_places : dict
            Maps each place with a capacity to its complementary place symbol.
            Each symbol ends in ``_free``, with a numeric suffix when needed
            for uniqueness among places and transitions.

        Raises
        ------
        ValueError
            The net has priorities or inhibitors, or a required initial marking
            is missing.
        """
        if self.priorities or self.inhibitors:
            raise ValueError("build_net_with_complementary_places requires a net without "
                             "priorities or inhibitors")
        if not self.capacities:
            return self, {}

        initial = self._get_starting_marking(
            operation=PetriNet.build_net_with_complementary_places.__name__
        )
        used_symbols = set(self.places) | set(self.transitions)
        complementary_places = {}
        for p, _ in self.capacities:
            base = f"{p}_free"
            symbol = base
            suffix = 2
            while symbol in used_symbols:
                symbol = f"{base}_{suffix}"
                suffix += 1
            complementary_places[p] = symbol
            used_symbols.add(symbol)

        pre, post = list(self.pre), list(self.post)
        for t in self.transitions:
            for i, change in self._calculate_transition_effect(t):
                complementary_place = complementary_places.get(self.places[i])
                if complementary_place is None:
                    continue
                if change > 0:
                    pre.append((complementary_place, t, change))
                else:
                    post.append((t, complementary_place, -change))

        def extend_marking(marking):
            return marking + tuple(capacity - marking[self._place_index[p]]
                                   for p, capacity in self.capacities)

        acceptance_markings = self.acceptance_markings
        if acceptance_markings is not None:
            acceptance_markings = [extend_marking(marking) for marking in acceptance_markings]
        net = PetriNet(self.places + tuple(complementary_places.values()), self.transitions,
                       pre, post, extend_marking(initial),
                       transition_labels=list(self.transition_labels.items()),
                       event_alphabet=self.event_alphabet, acceptance_markings=acceptance_markings,
                       name=self.name, drawing_labels=self.drawing_labels)
        return net, complementary_places

    def build_net_without_priorities_or_inhibitors(self):
        """Build the P/T net obtained by removing priorities or inhibitor arcs.

        Returns
        -------
        net : PetriNet
            The underlying net with the same places, transitions, ordinary arcs,
            initial marking, name, event labels, alphabet, acceptance set, and drawing labels.
            If there are no priorities or inhibitor arcs, return this net as is,
            including any place capacities.

        Notes
        -----
        The underlying net allows every firing of the variant and may allow
        more. Boundedness of the underlying net implies boundedness of the
        variant. An unbounded underlying net leaves the question open.
        """
        if not (self.priorities or self.inhibitors):
            return self

        acceptance_markings = self.acceptance_markings
        if acceptance_markings is not None:
            acceptance_markings = list(acceptance_markings)
        return PetriNet(self.places, self.transitions, self.pre, self.post, self.initial_marking,
                        transition_labels=list(self.transition_labels.items()),
                        event_alphabet=self.event_alphabet, acceptance_markings=acceptance_markings,
                        name=self.name, drawing_labels=self.drawing_labels)

    def build_reachability_graph(self, *, max_nodes=None):
        """Build the finite graph of reachable markings from the initial marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each exploration stage. Defaults to no budget.

        Returns
        -------
        networkx.MultiDiGraph
            Nodes are reachable markings M, represented as token counts in place
            order. Each edge is keyed by the transition t that fired and stores
            its event ℓ(t) in ``label``.

        Raises
        ------
        ValueError
            There is no initial marking, or a priority or inhibitor net needs an
            explicit budget because its relaxation is unbounded.
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            Exploration exceeded the node budget before completion.
        """
        limit = self._validate_node_limit(max_nodes)
        self._get_starting_marking(operation=PetriNet.build_reachability_graph.__name__)
        return self._build_reachability(limit, AnalysisStage.REACHABILITY_GRAPH)

    def build_reachability_tree(self, *, max_nodes=None):
        """Build the finite tree of firing occurrences from the initial marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each exploration stage. Defaults to no budget.

        Returns
        -------
        networkx.DiGraph
            Nodes have a ``marking`` attribute. Only the first occurrence of each
            marking is expanded. Later occurrences have a ``duplicate_of`` attribute.

        Raises
        ------
        ValueError
            There is no initial marking, or a priority or inhibitor net needs an
            explicit budget because its relaxation is unbounded.
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            Exploration exceeded the node budget before completion.
        """
        limit = self._validate_node_limit(max_nodes)
        self._get_starting_marking(operation=PetriNet.build_reachability_tree.__name__)
        return self._build_reachability(limit, AnalysisStage.REACHABILITY_TREE)

    def build_coverability_tree(self, *, max_nodes=None):
        """Build a tree that represents markings the net can cover.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget, counting repeated occurrences. Defaults to no budget.

        Returns
        -------
        networkx.DiGraph
            Each node stores a covering marking in ``marking``. A token count of
            ``OMEGA`` represents ω, which denotes unbounded growth in that place.
            Repeated occurrences are retained and refer to an earlier node.

        Raises
        ------
        ValueError
            There is no initial marking, or a priority or inhibitor net needs an
            explicit budget because its relaxation is unbounded.
        AnalysisLimitError
            Exploration exceeded the node budget before completion.

        Notes
        -----
        P/T nets use Karp–Miller acceleration. Nets with priorities or inhibitors
        use finite exact exploration when it can be completed.
        """
        limit = self._validate_node_limit(max_nodes)
        self._get_starting_marking(operation=PetriNet.build_coverability_tree.__name__)
        if self.priorities or self.inhibitors:
            return self._build_reachability(limit, AnalysisStage.COVERABILITY_TREE)
        pt_net = self
        if self.capacities:
            pt_net, _ = self.build_net_with_complementary_places()
        tree = analysis.build_coverability_tree(pt_net, pt_net._generate_enabled_firings, limit)
        if self.capacities:
            for node in tree.nodes.values():
                node["marking"] = node["marking"][:len(self.places)]
        self._set_marking_metadata(tree)
        return tree

    def is_reachable(self, marking, *, max_nodes=None):
        """Check whether the exact marking is reachable from the initial marking.

        Parameters
        ----------
        marking : sequence of int
            Target token counts in place order.
        max_nodes : int, optional
            Positive node budget for exact exploration and its boundedness check.

        Returns
        -------
        bool
            Whether a finite firing sequence reaches every target count exactly.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        target = validation.ensure_counts(marking, self.places, "marking", NodeKind.PLACE.value)
        return target in self.build_reachability_graph(max_nodes=max_nodes)

    def is_coverable(self, marking, *, max_nodes=None):
        """Check whether a reachable marking meets or exceeds every target count.

        Parameters
        ----------
        marking : sequence of int
            Finite target token counts in place order.
        max_nodes : int, optional
            Positive node budget for exploration. Defaults to no budget.

        Returns
        -------
        bool
            Whether one reachable marking has at least the required number of tokens
            in each place simultaneously.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        target = validation.ensure_counts(marking, self.places, "marking", NodeKind.PLACE.value)
        return any(analysis.marking_covers(m, target) for m in self._get_covering_markings(max_nodes))

    def calculate_place_bounds(self, *, max_nodes=None):
        """Calculate finite per-place bounds or detect unbounded growth.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for exploration. Defaults to no budget.

        Returns
        -------
        tuple of place bounds
            In place order, each entry is the largest reachable token count
            or ``OMEGA`` (ω) for an unbounded place.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        bounds = [0] * len(self.places)
        for marking in self._get_covering_markings(max_nodes):
            for i, value in enumerate(marking):
                bounds[i] = max(bounds[i], value)
        return tuple(bounds)

    def is_bounded(self, k=None, *, max_nodes=None):
        """Check boundedness or a specified uniform bound on the number of tokens.

        Parameters
        ----------
        k : int, optional
            Nonnegative bound to check for every place. With ``None``, test whether
            each place has a finite bound of its own.
        max_nodes : int, optional
            Positive node budget for exploration. Defaults to no budget.

        Returns
        -------
        bool
            Whether every place satisfies the requested bound.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        if k is not None:
            k = validation.ensure_integer(k, "k", minimum=0)
        bounds = self.calculate_place_bounds(max_nodes=max_nodes)
        if k is None:
            return analysis.OMEGA not in bounds
        return all(bound <= k for bound in bounds)

    def is_safe(self, *, max_nodes=None):
        """Check whether every reachable marking has at most one token in each place.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for exploration. Defaults to no budget.

        Returns
        -------
        bool
            Whether the net is 1-bounded.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        return self.is_bounded(1, max_nodes=max_nodes)

    def find_fireable_transitions(self, *, max_nodes=None):
        """Find transitions that can fire at least once from the initial marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for exploration. Defaults to no budget.

        Returns
        -------
        tuple of transition symbols
            Transitions that can fire in some execution from M₀, in declaration order.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        if self.priorities or self.inhibitors:
            graph = self.build_reachability_graph(max_nodes=max_nodes)
        else:
            graph = self.build_coverability_tree(max_nodes=max_nodes)
        fireable = {edge["transition"] for _, _, edge in graph.edges(data=True)}
        return tuple(t for t in self.transitions if t in fireable)

    def has_deadlock(self, *, max_nodes=None):
        """Check whether the net can reach a marking with no enabled transitions.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        bool
            Whether a deadlock is reachable from the initial marking.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        return any(degree == 0 for _, degree in graph.out_degree())

    def is_nonblocking(self, *, max_nodes=None):
        """Check whether each reachable marking can reach an acceptance marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        bool
            Whether all reachable markings can reach the specified acceptance set.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        ValueError
            No acceptance set was specified.
        """
        if self.acceptance_markings is None:
            raise ValueError("is_nonblocking requires acceptance_markings")
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        targets = self.acceptance_markings.intersection(graph)
        return analysis.can_each_marking_reach_a_target(graph, targets)

    def find_home_markings(self, *, max_nodes=None):
        """Find markings reachable from every reachable marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        tuple of home markings
            Home markings in discovery order, or an empty tuple if there are none.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        condensation = nx.condensation(graph)
        sinks = [c for c, degree in condensation.out_degree() if degree == 0]
        if len(sinks) != 1:
            return ()
        members = condensation.nodes[sinks[0]]["members"]
        return tuple(m for m in graph if m in members)

    def is_reversible(self, *, max_nodes=None):
        """Check whether every reachable marking can return to the initial marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        bool
            Whether the initial marking is a home marking.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        return analysis.can_each_marking_reach_a_target(graph, (self.initial_marking,))

    def is_persistent(self, *, max_nodes=None):
        """Check whether firing preserves the enabling of other enabled transitions.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        bool
            Whether every enabled transition stays enabled whenever a
            different enabled transition fires.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        enabled = {m: {t for _, _, t in graph.out_edges(m, keys=True)} for m in graph}
        return all(enabled[m] - {t} <= enabled[n] for m, n, t in graph.edges(keys=True))

    def find_reachable_effective_conflicts(self, *, max_nodes=None):
        """Find effective conflicts at each reachable marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        tuple of ``(marking, place, transitions)`` entries
            The reachable marking M and the conflict group reported at M by
            ``get_effective_conflicts``.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        conflicts = []
        for marking in graph:
            enabled = {t for _, _, t in graph.out_edges(marking, keys=True)}
            for place, transitions in self._find_effective_conflicts(marking, enabled):
                conflicts.append((marking, place, transitions))
        return tuple(conflicts)

    def is_live(self, *, max_nodes=None):
        """Check whether all transitions are live at level L4.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        bool
            Whether every transition can eventually fire from every
            reachable marking.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        return analysis.check_liveness(graph, self.transitions)

    def calculate_liveness_levels(self, *, k=2, max_nodes=None):
        """Calculate the highest liveness level of each transition on the exact graph.

        Parameters
        ----------
        k : int, optional
            Required number of firings for level L2, at least two. Defaults to two.
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        dict mapping transitions to liveness levels
            Transition symbols mapped to levels 0 (dead) through 4 (live).

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        k = validation.ensure_integer(k, "k", minimum=2)
        return analysis.calculate_liveness_levels(
            self.build_reachability_graph(max_nodes=max_nodes), self.transitions, k
        )

    def calculate_place_invariants(self):
        """Find primitive nonnegative place invariants of minimal support.

        Returns
        -------
        tuple of place weight vectors
            Integer place weights in declaration order. Each vector preserves the
            weighted token sum under every transition of the net.
        """
        columns = zip(*self.calculate_incidence_matrix())
        return analysis.calculate_place_invariants(len(self.places), columns)

    def calculate_conservative_components(self, *, max_nodes=None):
        """Find conserved token sums along the executions of this marked net.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for finding the transitions that can fire.

        Returns
        -------
        tuple of ``(weights, total)`` entries
            ``(weights, total)`` pairs. Each place weight vector has minimal support
            and ``total`` is its positive weighted sum at the initial marking.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        fireable = set(self.find_fireable_transitions(max_nodes=max_nodes))
        columns = (col for t, col in zip(self.transitions, zip(*self.calculate_incidence_matrix()))
                   if t in fireable)
        return analysis.calculate_conservative_components(len(self.places), columns,
                                                          self.initial_marking)

    # PDF export

    def draw_reachability_graph(self, *, max_nodes=None, output=None, show=True):
        """Export the exact reachability graph to PDF.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget passed to ``build_reachability_graph``.
        output : str or os.PathLike, optional
            PDF destination. Defaults to an automatically named file in the current directory.
        show : bool, optional
            Open the PDF after export. Defaults to true.

        Returns
        -------
        str
            Absolute path of the PDF.

        Raises
        ------
        AnalysisLimitError
            The exploration budget was exceeded before a PDF could be generated.
        ValueError
            A required marking is missing or the structure contains more than 100 nodes.

        See Also
        --------
        build_reachability_graph
        """
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        return draw_marking_structure(self, graph, "Reachability graph", output=output, show=show)

    def draw_reachability_tree(self, *, max_nodes=None, output=None, show=True):
        """Export the exact reachability tree with repeated occurrences marked.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget passed to ``build_reachability_tree``.
        output : str or os.PathLike, optional
            PDF destination. Defaults to an automatically named file in the current directory.
        show : bool, optional
            Open the PDF after export. Defaults to true.

        Returns
        -------
        str
            Absolute path of the PDF.

        Raises
        ------
        AnalysisLimitError
            The exploration budget was exceeded before a PDF could be generated.
        ValueError
            A required marking is missing or the structure contains more than 100 nodes.

        See Also
        --------
        build_reachability_tree
        """
        tree = self.build_reachability_tree(max_nodes=max_nodes)
        return draw_marking_structure(self, tree, "Reachability tree", output=output, show=show)

    def draw_coverability_tree(self, *, max_nodes=None, output=None, show=True):
        """Export the coverability tree, showing unbounded counts as omega.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget passed to ``build_coverability_tree``.
        output : str or os.PathLike, optional
            PDF destination. Defaults to an automatically named file in the current directory.
        show : bool, optional
            Open the PDF after export. Defaults to true.

        Returns
        -------
        str
            Absolute path of the PDF.

        Raises
        ------
        AnalysisLimitError
            The exploration budget was exceeded before a PDF could be generated.
        ValueError
            A required marking is missing or the structure contains more than 100 nodes.

        See Also
        --------
        build_coverability_tree
        """
        tree = self.build_coverability_tree(max_nodes=max_nodes)
        return draw_marking_structure(self, tree, "Coverability tree", output=output, show=show)

    def draw_coverability_graph(self, *, max_nodes=None, output=None, show=True):
        """Export the coverability graph after merging equal markings.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget passed to ``build_coverability_tree``.
        output : str or os.PathLike, optional
            PDF destination. Defaults to an automatically named file in the current directory.
        show : bool, optional
            Open the PDF after export. Defaults to true.

        Returns
        -------
        str
            Absolute path of the PDF.

        Raises
        ------
        AnalysisLimitError
            The exploration budget was exceeded before a PDF could be generated.
        ValueError
            A required marking is missing or the structure contains more than 100 nodes.

        See Also
        --------
        build_coverability_tree
        """
        tree = self.build_coverability_tree(max_nodes=max_nodes)
        graph = analysis.build_coverability_graph(tree)
        return draw_marking_structure(self, graph, "Coverability graph", output=output, show=show)

    # Internal helpers

    def _validate_member(self, value, field, kind: NodeKind):
        validation.ensure_symbol(value, field)
        if kind is NodeKind.PLACE:
            declared, alternate, alternate_kind = self._place_index, self._transition_index, NodeKind.TRANSITION
        else:
            declared, alternate, alternate_kind = self._transition_index, self._place_index, NodeKind.PLACE
        if value not in declared:
            actual_kind = alternate_kind.value if value in alternate else "unknown symbol"
            raise ValueError(f"{field} expected a declared {kind.value}, got {actual_kind} {value!r}")

    def _validate_arcs(self, values, kind: ArcKind):
        field = kind.value
        validation.ensure_type(values, (list, tuple), field, "a list or tuple")
        if kind is ArcKind.POST:
            source_kind, target_kind = NodeKind.TRANSITION, NodeKind.PLACE
        else:
            source_kind, target_kind = NodeKind.PLACE, NodeKind.TRANSITION
        weight_field = "threshold" if kind is ArcKind.INHIBITOR else "weight"
        arcs = {}
        seen = {}
        fields = (source_kind.value, target_kind.value, weight_field)
        for index, entry in enumerate(values):
            location = f"{field}[{index}]"
            source, target, weight = validation.ensure_entry(entry, location, fields)
            self._validate_member(source, f"{location}[0] (source)", source_kind)
            self._validate_member(target, f"{location}[1] (destination)", target_kind)
            edge = (source, target)
            if edge in arcs:
                raise ValueError(f"{location} expected a unique arc, got {edge!r} "
                                 f"already declared at {seen[edge]}")
            seen[edge] = location
            arcs[edge] = validation.ensure_integer(weight, f"{location}[2] ({weight_field})", minimum=1)
        return arcs

    def _build_arc_indexes(self, pre, post):
        consumption = self._validate_arcs(pre, ArcKind.PRE)
        production = self._validate_arcs(post, ArcKind.POST)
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

        # Sparse Pre/Post indexes support both neighbor queries and firing.
        self._inputs = {t: dict(sorted(inputs[t].items(), key=lambda arc: self._place_index[arc[0]]))
                        for t in self._transitions}
        self._outputs = {t: dict(sorted(outputs[t].items(), key=lambda arc: self._place_index[arc[0]]))
                         for t in self._transitions}
        self._consumers = {p: dict(sorted(consumers[p].items(), key=lambda arc: self._transition_index[arc[0]]))
                           for p in self._places}
        self._producers = {p: tuple(sorted(producers[p], key=self._transition_index.__getitem__))
                           for p in self._places}

    def _configure_capacities(self, capacities):
        entries = () if capacities is None else capacities
        validation.ensure_type(entries, (list, tuple), "capacities", "a list or tuple")
        capacity = {}
        seen = {}
        for index, entry in enumerate(entries):
            location = f"capacities[{index}]"
            p, value = validation.ensure_entry(entry, location, ("place", "capacity"))
            self._validate_member(p, f"{location}[0] (place)", NodeKind.PLACE)
            if p in capacity:
                raise ValueError(f"{location}[0] expected a unique capacity, got {p!r} "
                                 f"already declared at {seen[p]}[0]")
            seen[p] = location
            capacity[p] = validation.ensure_integer(value, f"{location}[1] (capacity for {p!r})", minimum=1)
        self._capacities = tuple(capacity.items())

    def _configure_priorities(self, priorities):
        priority_entries = () if priorities is None else priorities
        validation.ensure_type(priority_entries, (list, tuple), "priorities", "a list or tuple")
        relation = nx.DiGraph()
        for index, entry in enumerate(priority_entries):
            location = f"priorities[{index}]"
            higher, lower = validation.ensure_entry(entry, location, ("higher", "lower"))
            self._validate_member(higher, f"{location}[0] (higher)", NodeKind.TRANSITION)
            self._validate_member(lower, f"{location}[1] (lower)", NodeKind.TRANSITION)
            if relation.has_edge(higher, lower):
                first = relation.edges[higher, lower]["location"]
                raise ValueError(f"{location} expected a unique priority, got "
                                 f"{(higher, lower)!r} already declared at {first}")
            relation.add_edge(higher, lower, location=location)
        if not nx.is_directed_acyclic_graph(relation):
            cycle = nx.find_cycle(relation)
            entries = ", ".join(f"{relation.edges[edge]['location']}={edge!r}" for edge in cycle)
            raise ValueError(f"priorities expected an acyclic relation, got a cycle at {entries}")
        self._priorities = tuple(relation.edges())
        self._higher = {t: nx.ancestors(relation, t) for t in relation if relation.in_degree(t)}

    def _configure_inhibitors(self, inhibitors):
        inhibitor_arcs = self._validate_arcs(() if inhibitors is None else inhibitors, ArcKind.INHIBITOR)
        self._inhibitors = tuple((p, t, w) for (p, t), w in inhibitor_arcs.items())

    def _configure_labels(self, transition_labels, event_alphabet):
        overrides = () if transition_labels is None else transition_labels
        validation.ensure_type(overrides, (list, tuple), "transition_labels", "a list or tuple")
        labels = {t: t for t in self._transitions}
        locations = {}
        for index, entry in enumerate(overrides):
            location = f"transition_labels[{index}]"
            t, event = validation.ensure_entry(entry, location, ("transition", "event"))
            self._validate_member(t, f"{location}[0] (transition)", NodeKind.TRANSITION)
            event = validation.ensure_symbol(event, f"{location}[1] (event for {t!r})")
            if t in locations:
                raise ValueError(f"{location}[0] expected a unique label assignment, got "
                                 f"{t!r} already declared at {locations[t]}[0]")
            locations[t] = location
            labels[t] = event

        self._labels = MappingProxyType(labels)  # Prevent label edits that could invalidate the alphabet.
        if event_alphabet is None:
            visible_events = []
            seen = set()
            for event in labels.values():
                if event != epsilon and event not in seen:
                    visible_events.append(event)
                    seen.add(event)
            self._alphabet = tuple(visible_events)
            return

        self._alphabet = validation.ensure_unique_symbols(event_alphabet, "event_alphabet")
        if epsilon in self._alphabet:
            index = self._alphabet.index(epsilon)
            raise ValueError(f"event_alphabet[{index}] expected a visible event, "
                             f"got {epsilon!r} reserved for silent steps")
        declared_events = set(self._alphabet)
        for t, event in labels.items():
            if event != epsilon and event not in declared_events:
                location = (f"{locations[t]}[1]" if t in locations
                            else f"transitions[{self._transition_index[t]}] (default event)")
                raise ValueError(f"{location} expected an event declared in event_alphabet, "
                                 f"got {event!r}")

    def _build_drawing_labels(self, drawing_labels):
        labels = {}
        if drawing_labels is None:
            return MappingProxyType(labels)
        if isinstance(drawing_labels, Mapping):
            entries = drawing_labels.items()
        else:
            validation.ensure_type(drawing_labels, (list, tuple), "drawing_labels",
                                   "a mapping or a list or tuple of pairs")
            entries = drawing_labels
        for index, entry in enumerate(entries):
            location = f"drawing_labels[{index}]"
            symbol, label = validation.ensure_entry(entry, location, ("symbol", "label"))
            symbol = validation.ensure_symbol(symbol, f"{location}[0]")
            if symbol not in self._place_index and symbol not in self._transition_index:
                raise ValueError(f"{location}[0] expected a declared place or transition, got {symbol!r}")
            if symbol in labels:
                raise ValueError(f"{location}[0] has a duplicate drawing label for {symbol!r}")
            validation.ensure_type(label, str, f"{location}[1] (label for {symbol!r})", "a LaTeX string")
            labels[symbol] = label
        return MappingProxyType(labels)

    def _normalize_marking(self, values, field):
        marking = validation.ensure_counts(values, self.places, field, NodeKind.PLACE.value)
        for p, capacity in self.capacities:
            i = self._place_index[p]
            if marking[i] > capacity:
                raise ValueError(f"{field}[{i}] (place {self.places[i]!r}) expected at most "
                                 f"{capacity} tokens (capacity), got {marking[i]}")
        return marking

    def _get_starting_marking(self, marking=None, *, operation="This operation"):
        if marking is not None:
            return self.normalize_marking(marking)
        if self.initial_marking is None:
            raise ValueError(f"{operation} requires an initial marking, got None")
        return self.initial_marking

    def _is_locally_enabled(self, t, marking):
        if not all(marking[self._place_index[p]] >= weight
                   for p, weight in self._inputs[t].items()):
            return False
        # Resolve arc targets with the same lookup used to validate transitions.
        transition_index = self._transition_index[t]
        if not all(marking[self._place_index[p]] < threshold
                   for p, target, threshold in self.inhibitors
                   if self._transition_index[target] == transition_index):
            return False
        for p, capacity in self.capacities:
            tokens = marking[self._place_index[p]]
            consumed = self._inputs[t].get(p, 0)
            produced = self._outputs[t].get(p, 0)
            if tokens - consumed + produced > capacity:
                return False
        return True

    def _is_transition_enabled(self, t, marking):
        return self._is_locally_enabled(t, marking) and not any(
            self._is_locally_enabled(higher, marking) for higher in self._higher.get(t, ())
        )

    def _find_enabled_transitions(self, marking):
        enabled = tuple(t for t in self.transitions if self._is_locally_enabled(t, marking))
        if not self._higher:
            return enabled
        available = set(enabled)
        return tuple(t for t in enabled if available.isdisjoint(self._higher.get(t, ())))

    def _calculate_transition_effect(self, t):
        """Return the nonzero entries of column t of Post minus Pre."""
        changes = dict(self._outputs[t])
        for place, consumed in self._inputs[t].items():
            changes[place] = changes.get(place, 0) - consumed
        return tuple((self._place_index[place], change) for place, change in changes.items() if change)

    def _compute_successor(self, t, marking):
        next_marking = list(marking)
        for i, change in self._calculate_transition_effect(t):
            if next_marking[i] != analysis.OMEGA:
                next_marking[i] += change
        return tuple(next_marking)

    def _generate_enabled_firings(self, marking):
        # The node budget or the first ω can stop exploration before later firings.
        for transition in self._find_enabled_transitions(marking):
            yield transition, self._compute_successor(transition, marking)

    def _check_transition(self, t, field):
        validation.ensure_symbol(t, field)
        if t not in self._transition_index:
            actual = NodeKind.PLACE.value if t in self._place_index else "unknown symbol"
            raise KeyError(f"{field} expected a declared transition, got {actual} {t!r}")

    def _can_execute_vector(self, marking, counts):
        initial = (marking, counts)
        pending = [initial]
        seen = {initial}
        while pending:
            current, remaining_counts = pending.pop()
            if not any(remaining_counts):
                return True
            for transition in self._find_enabled_transitions(current):
                index = self._transition_index[transition]
                if remaining_counts[index] == 0:
                    continue
                next_counts = list(remaining_counts)
                next_counts[index] -= 1
                state = (self._compute_successor(transition, current), tuple(next_counts))
                if state not in seen:
                    seen.add(state)
                    pending.append(state)
        return False

    def _find_effective_conflicts(self, marking, enabled):
        conflicts = []
        for p, transitions in self.structural_conflicts():
            group = tuple(t for t in transitions if t in enabled)
            consumption = sum(self._consumers[p][t] for t in group)
            if len(group) >= 2 and marking[self._place_index[p]] < consumption:
                conflicts.append((p, group))
        return tuple(conflicts)

    @staticmethod
    def _validate_node_limit(max_nodes):
        return None if max_nodes is None else validation.ensure_integer(max_nodes, "max_nodes", minimum=1)

    def _get_covering_markings(self, max_nodes):
        if self.priorities or self.inhibitors:
            return self.build_reachability_graph(max_nodes=max_nodes)
        tree = self.build_coverability_tree(max_nodes=max_nodes)
        return (node["marking"] for node in tree.nodes.values())

    def _set_marking_metadata(self, graph):
        graph.graph.update(initial_marking=self.initial_marking, places=self.places,
                           acceptance_markings=self.acceptance_markings)

    def _build_reachability(self, max_nodes, stage: AnalysisStage):
        restricted = self.priorities or self.inhibitors
        # A budget allows exact enumeration even if the unrestricted model grows.
        if not restricted or max_nodes is None:
            pt_net = self
            if restricted:
                pt_net = self.build_net_without_priorities_or_inhibitors()
            elif self.capacities:
                pt_net, _ = self.build_net_with_complementary_places()
            try:
                analysis.build_coverability_tree(
                    pt_net, pt_net._generate_enabled_firings, max_nodes, stop_on_omega=True
                )
            except UnboundedNetError as error:
                if not restricted:
                    raise
                raise ValueError("The P/T relaxation is unbounded; set max_nodes for exact "
                                 "exploration of the priority or inhibitor net") from error
        graph = analysis.build_reachability_structure(
            self, self._generate_enabled_firings, max_nodes, stage=stage
        )
        self._set_marking_metadata(graph)
        return graph
