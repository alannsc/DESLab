"""Weighted place/transition nets."""

from collections import Counter
from types import MappingProxyType
from typing import (
    AbstractSet, Dict, FrozenSet, Iterable, Iterator, List, Mapping, Optional, Sequence,
    Tuple, Union, cast,
)

import networkx as nx

from deslab.graphics.petri_drawing import draw_marking_structure
from deslab.src import validation
from deslab.src.def_const import epsilon
from deslab.src.exceptions import TransitionNotEnabledError, UnboundedNetError
from deslab.src.symbols import Symbol, allocate_unique_symbol

from . import analysis
from .constants import OMEGA, AnalysisStage, ArcKind, Infinity, NodeKind
from .types import (
    Arc, ArcInput, CapacityInput, ComplementaryNet, ConservativeComponent,
    EffectiveConflict, LabeledConflict, Marking, Neighbors,
    OutputPath, PlaceCapacity, PlaceConflict, PriorityInput, TransitionPriority,
)
from .validation import ensure_marking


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
        from place p when transition t fires. Accepts ``Arc`` entries.
        Declare positive weights.
    post : list or tuple of output arcs
        Entries ``(t, p, weight)`` for Post(p, t), the token count produced
        in place p when transition t fires. Accepts ``Arc`` entries.
        Declare positive weights.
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
        pre: Sequence[ArcInput],
        post: Sequence[ArcInput],
        initial_marking: Optional[Sequence[Union[int, Infinity]]] = None,
        *,
        transition_labels: Optional[Sequence[Tuple[Symbol, Symbol]]] = None,
        event_alphabet: Optional[Sequence[Symbol]] = None,
        acceptance_markings: Optional[Sequence[Sequence[Union[int, Infinity]]]] = None,
        name: Optional[str] = None,
        capacities: Optional[Sequence[CapacityInput]] = None,
        priorities: Optional[Sequence[PriorityInput]] = None,
        inhibitors: Optional[Sequence[ArcInput]] = None,
        drawing_labels: Optional[Union[Mapping[Symbol, str], Sequence[Tuple[Symbol, str]]]] = None,
    ) -> None:
        """Initialize a net from places, transitions, arcs and optional markings.

        See the ``PetriNet`` class documentation for the input formats.
        """
        self._configure_places_and_transitions(places, transitions)
        self._configure_ordinary_arcs(pre, post)
        self._configure_variants(capacities, priorities, inhibitors, initial_marking)
        self._configure_labels(transition_labels, event_alphabet)
        self._drawing_labels = self._build_drawing_labels(drawing_labels)

        validation.ensure_type(name, (str, type(None)), "name", "a string or None")
        self._name = name
        self._configure_markings(initial_marking, acceptance_markings)

    # Model properties

    @property
    def places(self) -> Sequence[Symbol]:
        """Place symbols in P, in declaration order."""
        return self._places

    @property
    def transitions(self) -> Sequence[Symbol]:
        """Transition symbols in T, in declaration order."""
        return self._transitions

    @property
    def pre(self) -> Sequence[Arc]:
        """Input arcs with a place as source and a weight given by Pre."""
        return self._pre

    @property
    def post(self) -> Sequence[Arc]:
        """Output arcs with a transition as source and a weight given by Post."""
        return self._post

    @property
    def initial_marking(self) -> Optional[Tuple[int, ...]]:
        """Initial marking M₀ as token counts in place order, or ``None``."""
        return self._initial_marking

    @property
    def transition_labels(self) -> Mapping[Symbol, Symbol]:
        """Read-only labeling function ℓ from transitions in T to events in Σ or ε."""
        return self._labels

    @property
    def event_alphabet(self) -> Sequence[Symbol]:
        """Visible event labels in Σ."""
        return self._alphabet

    @property
    def drawing_labels(self) -> Mapping[Symbol, str]:
        """Read-only mapping from place or transition symbols to LaTeX drawing labels."""
        return self._drawing_labels

    @property
    def acceptance_markings(self) -> Optional[FrozenSet[Tuple[int, ...]]]:
        """Acceptance set Xₘ as a frozenset of markings, or ``None``.

        Each marking is a tuple of token counts in place order. ``None`` leaves
        acceptance unspecified. An empty frozenset contains no acceptance markings.
        """
        return self._acceptance_markings

    @property
    def capacities(self) -> Sequence[PlaceCapacity]:
        """Declared token bounds with fields ``place`` and ``capacity``."""
        return self._capacities

    @property
    def priorities(self) -> Sequence[TransitionPriority]:
        """Declared transition priorities with fields ``higher`` and ``lower``."""
        return self._priorities

    @property
    def inhibitors(self) -> Sequence[Arc]:
        """Inhibitor arcs whose ``weight`` is the place's inhibition threshold."""
        return self._inhibitors

    @property
    def name(self) -> Optional[str]:
        """str or None: Display name supplied when constructing the net."""
        return self._name

    # Structure and neighborhoods

    def get_input_neighbors(self, x: Symbol) -> Sequence[Symbol]:
        """Return the sources of ordinary arcs entering a node.

        Parameters
        ----------
        x : Symbol
            A declared place or transition symbol.

        Returns
        -------
        sequence of place or transition symbols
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
        if x in self._position_by_place:
            return self._producers[x]
        if x in self._position_by_transition:
            return tuple(self._inputs[x])
        raise KeyError(f"x expected a declared place or transition, got {x!r}")

    def get_output_neighbors(self, x: Symbol) -> Sequence[Symbol]:
        """Return the destinations of ordinary arcs leaving a node.

        Parameters
        ----------
        x : Symbol
            A declared place or transition symbol.

        Returns
        -------
        sequence of place or transition symbols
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
        if x in self._position_by_place:
            return tuple(self._consumers[x])
        if x in self._position_by_transition:
            return tuple(self._outputs[x])
        raise KeyError(f"x expected a declared place or transition, got {x!r}")

    def get_neighbors(self, x: Symbol) -> Neighbors:
        """Return the incoming and outgoing neighbors along ordinary arcs.

        Parameters
        ----------
        x : Symbol
            A declared place or transition symbol.

        Returns
        -------
        Neighbors
            Can be unpacked as ``(input_neighbors, output_neighbors)``. Each
            side is a sequence of symbols in declaration order. A place has
            transition neighbors, and a transition has place neighbors.

        Raises
        ------
        TypeError
            The node symbol is not a string.
        KeyError
            The symbol does not belong to the net.
        """
        return Neighbors(self.get_input_neighbors(x), self.get_output_neighbors(x))

    def calculate_incidence_matrix(self) -> Sequence[Sequence[int]]:
        """Calculate the net change in tokens for each firing.

        Returns
        -------
        incidence matrix C
            ``C = Post - Pre`` as a sequence of rows. Rows follow place order, and
            columns follow transition order. Each column gives one firing's effect.
        """
        rows = []
        for place in self.places:
            row = tuple(
                self._outputs[transition].get(place, 0) - self._inputs[transition].get(place, 0)
                for transition in self.transitions
            )
            rows.append(row)
        return tuple(rows)

    def is_ordinary(self) -> bool:
        """Check the weights of the ordinary input and output arcs.

        Returns
        -------
        bool
            True if every ordinary arc has weight one.
        """
        return all(weight == 1 for _, _, weight in self.pre) and all(
            weight == 1 for _, _, weight in self.post
        )

    def is_pure(self) -> bool:
        """Check for opposite ordinary arcs between a place and a transition.

        Returns
        -------
        bool
            True if no place is both an input and an output of the same transition.
        """
        for transition in self.transitions:
            if self._inputs[transition].keys() & self._outputs[transition].keys():
                return False
        return True

    def is_free_choice(self) -> bool:
        """Check whether the net satisfies strict free choice.

        Returns
        -------
        bool
            True if each transition in a structural conflict has the shared place
            as its only ordinary input place.
        """
        for place, transitions in self.structural_conflicts():
            for transition in transitions:
                if self.get_input_neighbors(transition) != (place,):
                    return False
        return True

    def is_simple(self) -> bool:
        """Check whether each transition belongs to at most one structural conflict.

        Returns
        -------
        bool
            True if no transition consumes tokens from two distinct shared input places.
        """
        conflicts_by_transition: Counter[Symbol] = Counter()
        for _, transitions in self.structural_conflicts():
            conflicts_by_transition.update(transitions)
        return all(count == 1 for count in conflicts_by_transition.values())

    def structural_conflicts(self) -> Sequence[PlaceConflict]:
        """Find places with multiple outgoing ordinary arcs.

        Returns
        -------
        sequence of PlaceConflict
            Each entry can be unpacked as ``(place, transitions)``. The
            transitions that consume tokens from the place are in declaration order.
        """
        conflicts = []
        for place in self.places:
            transitions = self.get_output_neighbors(place)
            if len(transitions) >= 2:
                conflicts.append(PlaceConflict(place, transitions))
        return tuple(conflicts)

    # Markings, firing and observation

    def is_transition_enabled(
        self, t: Symbol, marking: Optional[Sequence[Union[int, Infinity]]] = None
    ) -> bool:
        """Check whether t belongs to the enabled transitions at M.

        Parameters
        ----------
        t : Symbol
            The transition symbol to look up.
        marking : sequence of int, optional
            Marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        bool
            Whether t is in ``get_enabled_transitions(marking)``. A symbol
            outside the net's transition set T returns False before the
            marking is read or validated.

        Raises
        ------
        TypeError
            The symbol or marking has an incompatible type.
        ValueError
            A required marking is missing or the marking is invalid.
        """
        validation.ensure_symbol(t, "t")
        if t not in self._position_by_transition:
            return False
        return t in self.get_enabled_transitions(marking)

    def is_enabled(self, t: Symbol, marking: Optional[Sequence[Union[int, Infinity]]] = None) -> bool:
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
        marking = self._get_starting_marking(marking)
        return self._is_transition_enabled(t, marking)

    def get_enabled_transitions(
        self, marking: Optional[Sequence[Union[int, Infinity]]] = None
    ) -> Sequence[Symbol]:
        """List the transitions that can fire at a marking.

        Parameters
        ----------
        marking : sequence of int, optional
            Marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        sequence of transition symbols
            Transitions enabled at M, in declaration order.

        Raises
        ------
        ValueError
            A required marking is missing or the marking is invalid.
        """
        marking = self._get_starting_marking(marking)
        return self._find_enabled_transitions(marking)

    def fire(
        self, t: Optional[Symbol] = None, marking: Optional[Sequence[Union[int, Infinity]]] = None
    ) -> Marking:
        """Fire one transition and return the resulting marking.

        Parameters
        ----------
        t : Symbol, optional
            The transition to fire from M. Defaults to the first enabled
            transition in declaration order, after applying the net rules.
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
            A required marking is missing, the marking is invalid, or no
            transition is enabled when t is omitted.
        TransitionNotEnabledError
            The specified transition cannot fire at the starting marking.

        Notes
        -----
        The initial marking and the supplied marking are unchanged by firing.
        """
        marking = self._get_starting_marking(marking)
        if t is None:
            enabled = self._find_enabled_transitions(marking)
            if not enabled:
                raise ValueError(f"fire() found no enabled transitions at marking {marking!r}")
            t = enabled[0]
        else:
            self._check_transition(t, "t")
            if not self._is_transition_enabled(t, marking):
                raise TransitionNotEnabledError(t, marking)
        return self._compute_successor(t, marking)

    def fire_by_sequence(
        self, sequence: Iterable[Symbol], marking: Optional[Sequence[Union[int, Infinity]]] = None
    ) -> Marking:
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
        current_marking: Marking = self._get_starting_marking(marking)
        for position, transition in self._iter_sequence_transitions(sequence):
            if not self._is_transition_enabled(transition, current_marking):
                raise TransitionNotEnabledError(transition, current_marking, position)
            current_marking = self._compute_successor(transition, current_marking)
        return current_marking

    def fire_by_event(
        self, event: Symbol, marking: Optional[Sequence[Union[int, Infinity]]] = None
    ) -> Marking:
        """Fire together all enabled transitions labeled with one visible event.

        Parameters
        ----------
        event : Symbol
            A visible event in the net's alphabet Σ.
        marking : sequence of int, optional
            Starting marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        successor marking M'
            The marking after each transition in the group fires once.

        Raises
        ------
        TypeError
            The event is not a string, or the marking has an incompatible type.
        KeyError
            The event is outside the visible alphabet, which excludes epsilon.
        ValueError
            A starting marking is missing or invalid, the event has no enabled
            transition, the group needs more input tokens than are available,
            or its resulting marking exceeds a place capacity.

        Notes
        -----
        The group is chosen at the starting marking using the net's enabling
        rules. All input weights are checked together before applying the
        group's production, as in hypothesis 1 for real conflicts.
        """
        marking = self._get_starting_marking(marking, operation=PetriNet.fire_by_event.__name__)
        return self._fire_event(event, marking, "event")

    def fire_by_event_sequence(
        self, events: Iterable[Symbol], marking: Optional[Sequence[Union[int, Infinity]]] = None
    ) -> Marking:
        """Apply visible events in order, firing one group per event.

        Parameters
        ----------
        events : iterable of Symbol
            A list, tuple or other iterable of visible event symbols in Σ.
        marking : sequence of int, optional
            Starting marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        final marking M'
            The marking after the last event. An empty sequence returns M.

        Raises
        ------
        TypeError
            The events argument is a string, bytes, or is not iterable, a step
            is not a string, or the starting marking has an incompatible type.
        KeyError
            A step names an event outside the visible alphabet.
        ValueError
            The starting marking is missing or invalid, or an event step has
            no enabled transition, a real conflict, or a capacity violation.

        Notes
        -----
        The group for each event is selected at the previous step's marking.
        Errors in a step identify its zero-based position in events.
        """
        marking = self._get_starting_marking(marking, operation=PetriNet.fire_by_event_sequence.__name__)
        event_iterator = validation.get_iterator(
            events, "events", "an iterable of events", excluded_types=(str, bytes)
        )
        for position, event in enumerate(event_iterator):
            marking = self._fire_event(event, marking, f"events[{position}]")
        return marking

    def fire_by_vector(
        self, v: Sequence[int], marking: Optional[Sequence[Union[int, Infinity]]] = None,
        *, check_executability: bool = False,
    ) -> Marking:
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
        firing_counts = validation.ensure_counts(v, self.transitions, "v", NodeKind.TRANSITION.value)
        marking = self._get_starting_marking(marking, operation=PetriNet.fire_by_vector.__name__)

        candidate_marking = list(marking)
        for transition, count in zip(self.transitions, firing_counts):
            if count == 0:
                continue
            for place_index, change in self._calculate_transition_effect(transition):
                candidate_marking[place_index] += change * count
        resulting_marking = ensure_marking(
            candidate_marking, self.places, self.capacities, "resulting marking"
        )

        if check_executability and not self._can_execute_vector(marking, firing_counts):
            raise ValueError(
                f"v={firing_counts!r} has no executable firing sequence from marking {marking!r}"
            )
        return resulting_marking

    def get_observed_word(self, sequence: Iterable[Symbol]) -> Sequence[Symbol]:
        """Map transition symbols to their visible events in sequence order.

        Parameters
        ----------
        sequence : iterable of Symbol
            Transition symbols. Use ``fire_by_sequence`` to check executability.

        Returns
        -------
        sequence of event labels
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
        events = []
        for _, transition in self._iter_sequence_transitions(sequence):
            event = self.transition_labels[transition]
            if event != epsilon:
                events.append(event)
        return tuple(events)

    def is_lambda_free(self) -> bool:
        """Check whether every transition has a visible label.

        Returns
        -------
        bool
            True if the labeling function assigns no transition to ``epsilon``.
        """
        return epsilon not in self.transition_labels.values()

    def effective_conflicts(
        self, marking: Optional[Sequence[Union[int, Infinity]]] = None
    ) -> Sequence[EffectiveConflict]:
        """Find structural conflict groups with insufficient tokens for joint consumption.

        Parameters
        ----------
        marking : sequence of int, optional
            Marking M as token counts in place order. Defaults to M₀.

        Returns
        -------
        sequence of EffectiveConflict
            Each entry can be unpacked as ``(place, transitions, marking)``.
            The enabled consumers appear in declaration order. A place is
            reported when their joint input weight exceeds its tokens at M.

        Raises
        ------
        TypeError
            The marking has an incompatible type.
        ValueError
            A required marking is missing or the marking is invalid.
        """
        marking = self._get_starting_marking(marking)
        enabled = set(self._find_enabled_transitions(marking))
        return self._find_effective_conflicts(marking, enabled)

    def real_conflicts(
        self, marking: Optional[Sequence[Union[int, Infinity]]] = None, *, hypothesis: int = 1
    ) -> Sequence[PlaceConflict]:
        """Find conflicts among enabled transitions with the same event label.

        Parameters
        ----------
        marking : sequence of int, optional
            Marking M as token counts in place order. Defaults to M₀.
        hypothesis : {1, 2}, optional
            Rule 1 (default) considers visible labels in Σ and requires
            insufficient tokens for joint consumption. Rule 2 checks for a
            shared input place and an equal label, including ε.

        Returns
        -------
        sequence of PlaceConflict
            Each entry can be unpacked as ``(place, transitions)``. The
            transitions are enabled and share a label ℓ(t), and appear in
            declaration order.

        Raises
        ------
        TypeError
            The hypothesis is not an integer or the marking has an incompatible type.
        ValueError
            The hypothesis is outside its allowed values or the marking is missing or invalid.
        """
        expected = "the integer 1 or 2"
        hypothesis = validation.ensure_integer(hypothesis, "hypothesis", expected=expected)
        if hypothesis not in (1, 2):
            raise ValueError(f"hypothesis expected {expected}, got {hypothesis!r}")

        marking = self._get_starting_marking(marking)
        enabled = set(self._find_enabled_transitions(marking))
        conflicts = []
        for place, transitions in self.structural_conflicts():
            transitions_by_event: Dict[Symbol, List[Symbol]] = {}
            for transition in transitions:
                if transition in enabled:
                    event = self.transition_labels[transition]
                    transitions_by_event.setdefault(event, []).append(transition)

            for event, same_event_transitions in transitions_by_event.items():
                if len(same_event_transitions) < 2:
                    continue
                if hypothesis == 1:
                    demand = sum(
                        self._consumers[place][transition] for transition in same_event_transitions
                    )
                    if (
                        event not in self.event_alphabet
                        or demand <= marking[self._position_by_place[place]]
                    ):
                        continue
                conflicts.append(PlaceConflict(place, tuple(same_event_transitions)))
        return tuple(conflicts)

    def get_effective_conflicts(
        self, marking: Optional[Sequence[Union[int, Infinity]]] = None
    ) -> Sequence[PlaceConflict]:
        """Find effective conflicts as ``(place, transitions)`` pairs.

        Parameters
        ----------
        marking : sequence of int, optional
            Marking M in place order. Defaults to M₀.

        Returns
        -------
        sequence of PlaceConflict
            The shared place and its enabled consumers in each conflict.
            Each entry can be unpacked as ``(place, transitions)``.
            See ``effective_conflicts`` for the criterion and marking errors.
        """
        return tuple(
            PlaceConflict(conflict.place, conflict.transitions)
            for conflict in self.effective_conflicts(marking)
        )

    def get_real_conflicts(
        self, marking: Optional[Sequence[Union[int, Infinity]]] = None, *, hypothesis: int
    ) -> Sequence[LabeledConflict]:
        """Find real conflicts and include their event labels.

        Parameters
        ----------
        marking : sequence of int, optional
            Marking M in place order. Defaults to M₀.
        hypothesis : {1, 2}
            The conflict rule. See ``real_conflicts`` for both rules and
            input errors.

        Returns
        -------
        sequence of LabeledConflict
            Each entry can be unpacked as ``(place, transitions, event)``.
            The event is the common label of the enabled transitions in the group.
        """
        return tuple(
            LabeledConflict(place, transitions, self.transition_labels[transitions[0]])
            for place, transitions in self.real_conflicts(marking, hypothesis=hypothesis)
        )

    # Exploration and analysis

    def build_net_with_complementary_places(self) -> ComplementaryNet:
        """Build a P/T net whose complementary places track free capacity.

        Returns
        -------
        ComplementaryNet
            Can be unpacked as ``(net, complementary_places)``. The net
            reproduces firings from M₀. Each original marking M is extended
            by K(p) - M(p) tokens for each place p with capacity K(p), including
            M₀ and the acceptance markings in Xₘ. Original places come first,
            followed by complementary places in capacity declaration order.
            A net without variants is returned as is with an empty map.
            The map gives the complementary symbol for each place with a
            capacity. Symbols end in ``_free`` with a numeric suffix when
            needed for uniqueness among places and transitions.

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
            return ComplementaryNet(self, {})

        initial = self._get_starting_marking(
            operation=PetriNet.build_net_with_complementary_places.__name__
        )
        complementary_places = self._build_complementary_place_map()

        pre, post = list(self.pre), list(self.post)
        for transition in self.transitions:
            for place_index, change in self._calculate_transition_effect(transition):
                place = self.places[place_index]
                complementary_place = complementary_places.get(place)
                if complementary_place is None:
                    continue
                if change > 0:
                    pre.append(Arc(complementary_place, transition, change))
                else:
                    post.append(Arc(transition, complementary_place, -change))

        def extend_marking(marking: Tuple[int, ...]) -> Tuple[int, ...]:
            free_capacity = tuple(
                capacity - marking[self._position_by_place[place]]
                for place, capacity in self.capacities
            )
            return marking + free_capacity

        acceptance_markings = self.acceptance_markings
        extended_acceptance_markings = (
            [extend_marking(marking) for marking in acceptance_markings]
            if acceptance_markings is not None else None
        )

        net = PetriNet(
            (*self.places, *complementary_places.values()),
            self.transitions,
            pre,
            post,
            extend_marking(initial),
            transition_labels=list(self.transition_labels.items()),
            event_alphabet=self.event_alphabet,
            acceptance_markings=extended_acceptance_markings,
            name=self.name,
            drawing_labels=self.drawing_labels,
        )
        return ComplementaryNet(net, complementary_places)

    def build_net_without_priorities_or_inhibitors(self) -> "PetriNet":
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
        acceptance_entries = list(acceptance_markings) if acceptance_markings is not None else None
        return PetriNet(
            self.places,
            self.transitions,
            self.pre,
            self.post,
            self.initial_marking,
            transition_labels=list(self.transition_labels.items()),
            event_alphabet=self.event_alphabet,
            acceptance_markings=acceptance_entries,
            name=self.name,
            drawing_labels=self.drawing_labels,
        )

    def build_reachability_graph(self, *, max_nodes: Optional[int] = None) -> nx.MultiDiGraph:
        """Build the finite graph of reachable markings from the initial marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each exploration stage. Defaults to no budget.

        Returns
        -------
        networkx.MultiDiGraph
            Nodes are reachable markings M, represented as token counts in place
            order and discovered in breadth-first order. Each edge is keyed by the
            transition t that fired and stores its event ℓ(t) in ``label``.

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
        self._check_boundedness_for_reachability(limit)
        graph = analysis.build_reachability_graph(self, self._generate_enabled_firings, limit)
        self._set_marking_metadata(graph)
        return graph

    def build_reachability_tree(self, *, max_nodes: Optional[int] = None) -> nx.DiGraph:
        """Build the finite tree of firing occurrences from the initial marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each exploration stage. Defaults to no budget.

        Returns
        -------
        networkx.DiGraph
            Nodes are integer occurrence IDs with a ``marking`` attribute. Only the
            first occurrence of each marking in breadth-first order is expanded.
            Later occurrences point to that ID in ``duplicate_of``. Expanded
            occurrences have ``terminal=True`` if no transition is enabled.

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
        return self._build_exact_tree(limit, stage=AnalysisStage.REACHABILITY_TREE)

    def build_coverability_tree(self, *, max_nodes: Optional[int] = None) -> nx.DiGraph:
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
            Repeated occurrences refer to an earlier occurrence ID in
            ``duplicate_of``. Expanded occurrences have ``terminal=True`` if no
            transition is enabled.

        Raises
        ------
        ValueError
            There is no initial marking, or a priority or inhibitor net needs an
            explicit budget because its relaxation is unbounded.
        AnalysisLimitError
            Exploration exceeded the node budget before completion.

        Notes
        -----
        P/T nets use Karp–Miller acceleration and look for repetitions on the
        current branch. Nets with priorities or inhibitors use exact exploration
        with global duplicate detection when the search can be completed.
        """
        limit = self._validate_node_limit(max_nodes)
        self._get_starting_marking(operation=PetriNet.build_coverability_tree.__name__)
        if self.priorities or self.inhibitors:
            return self._build_exact_tree(limit, stage=AnalysisStage.COVERABILITY_TREE)
        pt_net = self
        if self.capacities:
            pt_net, _ = self.build_net_with_complementary_places()
        tree = analysis.build_coverability_tree(pt_net, pt_net._generate_enabled_firings, limit)
        if self.capacities:
            original_place_count = len(self.places)
            for node in tree.nodes.values():
                node["marking"] = node["marking"][:original_place_count]
        self._set_marking_metadata(tree)
        return tree

    def is_reachable(
        self, marking: Sequence[Union[int, Infinity]], *, max_nodes: Optional[int] = None
    ) -> bool:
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

    def is_coverable(
        self, marking: Sequence[Union[int, Infinity]], *, max_nodes: Optional[int] = None
    ) -> bool:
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
        return any(
            analysis.marking_covers(candidate, target)
            for candidate in self._get_covering_markings(max_nodes)
        )

    def calculate_place_bounds(self, *, max_nodes: Optional[int] = None) -> Sequence[Union[int, Infinity]]:
        """Calculate finite per-place bounds or detect unbounded growth.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for exploration. Defaults to no budget.

        Returns
        -------
        sequence of place bounds
            In place order, each entry is the largest reachable token count
            or ``OMEGA`` (ω) for an unbounded place.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        bounds: List[Union[int, Infinity]] = [0] * len(self.places)
        for marking in self._get_covering_markings(max_nodes):
            for place_index, tokens in enumerate(marking):
                bounds[place_index] = max(bounds[place_index], tokens)
        return tuple(bounds)

    def is_bounded(self, k: Optional[int] = None, *, max_nodes: Optional[int] = None) -> bool:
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
            return OMEGA not in bounds
        return all(bound <= k for bound in bounds)

    def is_safe(self, *, max_nodes: Optional[int] = None) -> bool:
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

    def find_fireable_transitions(self, *, max_nodes: Optional[int] = None) -> Sequence[Symbol]:
        """Find transitions that can fire at least once from the initial marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for exploration. Defaults to no budget.

        Returns
        -------
        sequence of transition symbols
            Transitions that can fire in some execution from M₀, in declaration order.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        graph: nx.DiGraph
        if self.priorities or self.inhibitors:
            graph = self.build_reachability_graph(max_nodes=max_nodes)
        else:
            graph = self.build_coverability_tree(max_nodes=max_nodes)
        fireable = {edge["transition"] for _, _, edge in graph.edges(data=True)}
        return tuple(transition for transition in self.transitions if transition in fireable)

    def has_deadlock(self, *, max_nodes: Optional[int] = None) -> bool:
        """Check whether the net can reach a marking with no enabled transitions.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage. The exact search counts distinct
            markings, including the initial marking. Defaults to no budget.

        Returns
        -------
        bool
            Whether a deadlock is reachable from the initial marking.
            A reachable acceptance marking can also be a deadlock.

        Raises
        ------
        TypeError
            The node budget is not an integer.
        ValueError
            The initial marking is missing, the budget is nonpositive, or a
            priority or inhibitor net with an unbounded P/T relaxation needs a budget.
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.

        Notes
        -----
        The same boundedness check as for the exact reachability graph runs first.
        The breadth-first search then stops as soon as it examines a marking with
        no enabled transitions. It returns false after the queue is exhausted.
        """
        limit = self._validate_node_limit(max_nodes)
        initial_marking = self._get_starting_marking(operation=PetriNet.has_deadlock.__name__)
        self._check_boundedness_for_reachability(limit)
        return analysis.check_deadlock(initial_marking, self._generate_enabled_firings, limit)

    def find_home_markings(self, *, max_nodes: Optional[int] = None) -> Sequence[Marking]:
        """Find markings reachable from every reachable marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        sequence of home markings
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
        sink_components = [component for component, degree in condensation.out_degree() if degree == 0]
        if len(sink_components) != 1:
            return ()
        home_markings = condensation.nodes[sink_components[0]]["members"]
        return tuple(marking for marking in graph if marking in home_markings)

    def is_reversible(self, *, max_nodes: Optional[int] = None) -> bool:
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
        initial_marking = cast(Marking, self.initial_marking)
        return analysis.can_each_marking_reach_a_target(graph, (initial_marking,))

    def is_persistent(self, *, max_nodes: Optional[int] = None) -> bool:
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
        enabled_by_marking = {
            marking: {transition for _, _, transition in graph.out_edges(marking, keys=True)}
            for marking in graph
        }
        for marking, successor, transition in graph.edges(keys=True):
            other_enabled = enabled_by_marking[marking] - {transition}
            if not other_enabled.issubset(enabled_by_marking[successor]):
                return False
        return True

    def find_reachable_effective_conflicts(
        self, *, max_nodes: Optional[int] = None
    ) -> Sequence[EffectiveConflict]:
        """Find effective conflicts at each reachable marking.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration.

        Returns
        -------
        sequence of EffectiveConflict
            Each entry can be unpacked as ``(place, transitions, marking)``,
            as in ``effective_conflicts``. Markings are visited in graph
            discovery order.

        Raises
        ------
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        conflicts: List[EffectiveConflict] = []
        for marking in graph:
            enabled = {transition for _, _, transition in graph.out_edges(marking, keys=True)}
            conflicts.extend(self._find_effective_conflicts(marking, enabled))
        return tuple(conflicts)

    def is_transition_live(
        self, t: Symbol, *, level: int = 4, k: int = 2, max_nodes: Optional[int] = None
    ) -> bool:
        """Check whether a transition satisfies a requested liveness level.

        Parameters
        ----------
        t : Symbol
            Declared transition symbol.
        level : int, optional
            Liveness criterion from 0 to 4. Level 0 tests whether the transition
            is dead. Levels 1 through 4 require at least the requested level.
            The default is 4, which requires an eventual firing from every
            reachable marking.
        k : int, optional
            Minimum number of firings in some executable sequence from M₀ for L2.
            Must be at least two for all queries. Defaults to two.
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration. Defaults
            to no budget.

        Returns
        -------
        bool
            Whether the transition satisfies the requested criterion.

        Raises
        ------
        TypeError
            A transition symbol or integer argument has the wrong type.
        KeyError
            The symbol is not a declared transition.
        ValueError
            A parameter is outside its allowed range, the initial marking is
            missing, or a priority or inhibitor net needs an explicit budget.
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.

        Notes
        -----
        This predicate answers the requested level. ``calculate_liveness_levels``
        reports the highest level attained by each transition for the chosen k.
        The algorithm requires a complete, finite exact reachability graph.
        Exceeding ``max_nodes`` leaves the result inconclusive.
        """
        self._check_transition(t, "t")
        level, k = self._validate_liveness_request(level, k)
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        return analysis.check_liveness(graph, (t,), level=level, k=k)

    def is_live(
        self, *, level: int = 4, k: int = 2, max_nodes: Optional[int] = None
    ) -> bool:
        """Check whether every transition satisfies a requested liveness level.

        Parameters
        ----------
        level : int, optional
            Liveness criterion from 0 to 4. Level 0 requires all transitions
            to be dead. Levels 1 through 4 require at least the requested level
            for each transition. The default is 4, which requires an eventual
            firing of each transition from every reachable marking.
        k : int, optional
            Minimum number of firings in an executable sequence from M₀ for L2.
            Each transition can use a different sequence. Must be at least two
            for all queries. Defaults to two.
        max_nodes : int, optional
            Positive node budget for each stage of exact exploration. Defaults
            to no budget.

        Returns
        -------
        bool
            Whether every transition satisfies the criterion. True for a marked
            net with no transitions.

        Raises
        ------
        TypeError
            An integer argument has the wrong type.
        ValueError
            A parameter is outside its allowed range, the initial marking is
            missing, or a priority or inhibitor net needs an explicit budget.
        UnboundedNetError
            The P/T net is provably unbounded.
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.

        Notes
        -----
        This predicate answers the requested level. ``calculate_liveness_levels``
        reports the highest level attained by each transition for the chosen k.
        The algorithm requires a complete, finite exact reachability graph.
        Exceeding ``max_nodes`` leaves the result inconclusive.
        """
        level, k = self._validate_liveness_request(level, k)
        graph = self.build_reachability_graph(max_nodes=max_nodes)
        return analysis.check_liveness(graph, self.transitions, level=level, k=k)

    def calculate_liveness_levels(
        self, *, k: int = 2, max_nodes: Optional[int] = None
    ) -> Dict[Symbol, int]:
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

        Notes
        -----
        The levels are reported for the chosen k. Use ``is_transition_live`` or
        ``is_live`` to test a requested level for a transition or the whole net.
        The algorithm requires a complete, finite exact reachability graph.
        Exceeding ``max_nodes`` leaves the result inconclusive.
        """
        k = validation.ensure_integer(k, "k", minimum=2)
        return analysis.calculate_liveness_levels(
            self.build_reachability_graph(max_nodes=max_nodes), self.transitions, k
        )

    def calculate_place_invariants(self) -> Sequence[Sequence[int]]:
        """Find primitive nonnegative place invariants of minimal support.

        Returns
        -------
        sequence of place weight vectors
            Integer place weights in declaration order. Each vector preserves the
            weighted token sum under every transition of the net.
        """
        columns = zip(*self.calculate_incidence_matrix())
        return analysis.calculate_place_invariants(len(self.places), columns)

    def calculate_conservative_components(
        self, *, max_nodes: Optional[int] = None
    ) -> Sequence[ConservativeComponent]:
        """Find conserved token sums along the executions of this marked net.

        Parameters
        ----------
        max_nodes : int, optional
            Positive node budget for finding the transitions that can fire.

        Returns
        -------
        sequence of ConservativeComponent
            Each entry can be unpacked as ``(weights, total)``. The place
            weight vector has minimal support, and ``total`` is its positive
            weighted sum at the initial marking.

        Raises
        ------
        AnalysisLimitError
            The node budget was exceeded and the result is inconclusive.
        """
        fireable = set(self.find_fireable_transitions(max_nodes=max_nodes))
        columns = zip(*self.calculate_incidence_matrix())
        fireable_columns = (
            column for transition, column in zip(self.transitions, columns) if transition in fireable
        )
        return analysis.calculate_conservative_components(
            len(self.places), fireable_columns, cast(Tuple[int, ...], self.initial_marking)
        )

    # PDF export

    def draw_reachability_graph(
        self, *, max_nodes: Optional[int] = None,
        output: Optional[OutputPath] = None, show: bool = True,
    ) -> str:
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

    def draw_reachability_tree(
        self, *, max_nodes: Optional[int] = None,
        output: Optional[OutputPath] = None, show: bool = True,
    ) -> str:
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

    def draw_coverability_tree(
        self, *, max_nodes: Optional[int] = None,
        output: Optional[OutputPath] = None, show: bool = True,
    ) -> str:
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

    def draw_coverability_graph(
        self, *, max_nodes: Optional[int] = None,
        output: Optional[OutputPath] = None, show: bool = True,
    ) -> str:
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

    def _configure_places_and_transitions(
        self, places: Sequence[Symbol], transitions: Sequence[Symbol]
    ) -> None:
        self._places = validation.ensure_unique_symbols(places, "places")
        self._transitions = validation.ensure_unique_symbols(transitions, "transitions")
        if not self._places:
            raise ValueError("places expected at least one place, got an empty sequence")

        self._position_by_place = {place: index for index, place in enumerate(self._places)}
        self._position_by_transition = {
            transition: index for index, transition in enumerate(self._transitions)
        }
        for index, transition in enumerate(self.transitions):
            if transition in self._position_by_place:
                place_index = self._position_by_place[transition]
                raise ValueError(f"transitions[{index}] expected a symbol distinct from "
                                 f"places[{place_index}], got {transition!r} in both")

    def _validate_member(self, symbol: Symbol, input_path: str, kind: NodeKind) -> None:
        validation.ensure_symbol(symbol, input_path)
        if kind is NodeKind.PLACE:
            declared = self._position_by_place
            other_nodes = self._position_by_transition
            other_kind = NodeKind.TRANSITION
        else:
            declared = self._position_by_transition
            other_nodes = self._position_by_place
            other_kind = NodeKind.PLACE

        if symbol not in declared:
            actual_kind = other_kind.value if symbol in other_nodes else "unknown symbol"
            raise ValueError(
                f"{input_path} expected a declared {kind.value}, got {actual_kind} {symbol!r}"
            )

    def _validate_arcs(
        self, entries: Sequence[ArcInput], kind: ArcKind
    ) -> Dict[Tuple[Symbol, Symbol], int]:
        field = kind.value
        validation.ensure_list_or_tuple(entries, field)

        if kind is ArcKind.POST:
            source_kind, target_kind = NodeKind.TRANSITION, NodeKind.PLACE
        else:
            source_kind, target_kind = NodeKind.PLACE, NodeKind.TRANSITION
        weight_field = "threshold" if kind is ArcKind.INHIBITOR else "weight"
        fields = (source_kind.value, target_kind.value, weight_field)

        arc_weights = {}
        arc_positions: Dict[Tuple[Symbol, Symbol], int] = {}
        for index, arc in enumerate(entries):
            input_path = f"{field}[{index}]"
            source, target, raw_weight = validation.ensure_entry_shape(arc, input_path, fields)
            self._validate_member(source, f"{input_path}[0] (source)", source_kind)
            self._validate_member(target, f"{input_path}[1] (destination)", target_kind)

            edge = (source, target)
            if edge in arc_weights:
                previous_index = arc_positions[edge]
                raise ValueError(
                    f"{input_path} expected a unique arc, got {edge!r} "
                    f"already declared at {field}[{previous_index}]"
                )

            arc_positions[edge] = index
            arc_weights[edge] = validation.ensure_integer(
                raw_weight, f"{input_path}[2] ({weight_field})", minimum=1
            )
        return arc_weights

    def _configure_ordinary_arcs(self, pre: Sequence[ArcInput], post: Sequence[ArcInput]) -> None:
        consumption = self._validate_arcs(pre, ArcKind.PRE)
        production = self._validate_arcs(post, ArcKind.POST)
        self._pre = tuple(
            Arc(place, transition, weight) for (place, transition), weight in consumption.items()
        )
        self._post = tuple(
            Arc(transition, place, weight) for (transition, place), weight in production.items()
        )

        inputs_in_arc_order: Dict[Symbol, Dict[Symbol, int]] = {
            transition: {} for transition in self._transitions
        }
        outputs_in_arc_order: Dict[Symbol, Dict[Symbol, int]] = {
            transition: {} for transition in self._transitions
        }
        consumers_in_arc_order: Dict[Symbol, Dict[Symbol, int]] = {
            place: {} for place in self._places
        }
        producers_in_arc_order: Dict[Symbol, Dict[Symbol, int]] = {
            place: {} for place in self._places
        }
        for (place, transition), weight in consumption.items():
            inputs_in_arc_order[transition][place] = weight
            consumers_in_arc_order[place][transition] = weight
        for (transition, place), weight in production.items():
            outputs_in_arc_order[transition][place] = weight
            producers_in_arc_order[place][transition] = weight

        # Sparse Pre/Post maps support both neighbor queries and firing.
        self._inputs = {
            transition: dict(sorted(arcs.items(), key=lambda arc: self._position_by_place[arc[0]]))
            for transition, arcs in inputs_in_arc_order.items()
        }
        self._outputs = {
            transition: dict(sorted(arcs.items(), key=lambda arc: self._position_by_place[arc[0]]))
            for transition, arcs in outputs_in_arc_order.items()
        }
        self._consumers = {
            place: dict(sorted(arcs.items(), key=lambda arc: self._position_by_transition[arc[0]]))
            for place, arcs in consumers_in_arc_order.items()
        }
        self._producers = {
            place: tuple(sorted(arcs, key=self._position_by_transition.__getitem__))
            for place, arcs in producers_in_arc_order.items()
        }

    def _configure_variants(
        self,
        capacities: Optional[Sequence[CapacityInput]],
        priorities: Optional[Sequence[PriorityInput]],
        inhibitors: Optional[Sequence[ArcInput]],
        initial_marking: Optional[Sequence[Union[int, Infinity]]],
    ) -> None:
        if initial_marking is None:
            declared_variants = (
                ("capacities", capacities),
                ("priorities", priorities),
                ("inhibitors", inhibitors),
            )
            supplied = ", ".join(field for field, value in declared_variants if value is not None)
            if supplied:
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

    def _configure_capacities(self, capacities: Optional[Sequence[CapacityInput]]) -> None:
        if capacities is None:
            capacities = ()
        validation.ensure_list_or_tuple(capacities, "capacities")

        capacity_by_place = {}
        capacity_positions: Dict[Symbol, int] = {}
        for index, capacity_pair in enumerate(capacities):
            input_path = f"capacities[{index}]"
            place, capacity = validation.ensure_entry_shape(
                capacity_pair, input_path, ("place", "capacity")
            )
            self._validate_member(place, f"{input_path}[0] (place)", NodeKind.PLACE)

            if place in capacity_positions:
                previous_index = capacity_positions[place]
                raise ValueError(
                    f"{input_path}[0] expected a unique capacity, got {place!r} "
                    f"already declared at capacities[{previous_index}][0]"
                )

            capacity_positions[place] = index
            capacity_by_place[place] = validation.ensure_integer(
                capacity, f"{input_path}[1] (capacity for {place!r})", minimum=1
            )
        self._capacities = tuple(
            PlaceCapacity(place, capacity) for place, capacity in capacity_by_place.items()
        )

    def _configure_priorities(self, priorities: Optional[Sequence[PriorityInput]]) -> None:
        if priorities is None:
            priorities = ()
        validation.ensure_list_or_tuple(priorities, "priorities")

        relation: nx.DiGraph = nx.DiGraph()
        for index, priority_pair in enumerate(priorities):
            input_path = f"priorities[{index}]"
            higher, lower = validation.ensure_entry_shape(
                priority_pair, input_path, ("higher", "lower")
            )
            self._validate_member(higher, f"{input_path}[0] (higher)", NodeKind.TRANSITION)
            self._validate_member(lower, f"{input_path}[1] (lower)", NodeKind.TRANSITION)

            if relation.has_edge(higher, lower):
                previous_path = relation.edges[higher, lower]["input_path"]
                raise ValueError(
                    f"{input_path} expected a unique priority, got "
                    f"{(higher, lower)!r} already declared at {previous_path}"
                )
            relation.add_edge(higher, lower, input_path=input_path)

        if not nx.is_directed_acyclic_graph(relation):
            cycle = nx.find_cycle(relation)
            cycle_entries = ", ".join(
                f"{relation.edges[edge]['input_path']}={edge!r}" for edge in cycle
            )
            raise ValueError(f"priorities expected an acyclic relation, got a cycle at {cycle_entries}")

        self._priorities = tuple(TransitionPriority(higher, lower) for higher, lower in relation.edges())
        self._higher = {
            transition: nx.ancestors(relation, transition)
            for transition in relation
            if relation.in_degree(transition)
        }

    def _configure_inhibitors(self, inhibitors: Optional[Sequence[ArcInput]]) -> None:
        if inhibitors is None:
            inhibitors = ()
        inhibitor_arcs = self._validate_arcs(inhibitors, ArcKind.INHIBITOR)
        self._inhibitors = tuple(
            Arc(place, transition, threshold)
            for (place, transition), threshold in inhibitor_arcs.items()
        )

    def _configure_labels(
        self,
        transition_labels: Optional[Sequence[Tuple[Symbol, Symbol]]],
        event_alphabet: Optional[Sequence[Symbol]],
    ) -> None:
        if transition_labels is None:
            transition_labels = ()
        validation.ensure_list_or_tuple(transition_labels, "transition_labels")

        labels = {transition: transition for transition in self._transitions}
        label_positions: Dict[Symbol, int] = {}
        for index, label_pair in enumerate(transition_labels):
            input_path = f"transition_labels[{index}]"
            validation.ensure_list_or_tuple(label_pair, input_path)
            if len(label_pair) != 2:
                raise ValueError(
                    f"{input_path} expected 2 elements (transition, event), "
                    f"got {len(label_pair)}: {label_pair!r}"
                )

            transition, event = label_pair
            self._validate_member(transition, f"{input_path}[0] (transition)", NodeKind.TRANSITION)
            validation.ensure_symbol(event, f"{input_path}[1] (event for {transition!r})")

            if transition in label_positions:
                previous_index = label_positions[transition]
                raise ValueError(
                    f"{input_path}[0] expected a unique label assignment, got "
                    f"{transition!r} already declared at transition_labels[{previous_index}][0]"
                )

            label_positions[transition] = index
            labels[transition] = event

        self._labels = MappingProxyType(labels)  # Prevent label edits that could invalidate the alphabet.

        self._alphabet = self._build_event_alphabet(event_alphabet, labels, label_positions)

    def _build_event_alphabet(
        self,
        event_alphabet: Optional[Sequence[Symbol]],
        labels: Mapping[Symbol, Symbol],
        label_positions: Mapping[Symbol, int],
    ) -> Sequence[Symbol]:
        if event_alphabet is None:
            visible_events = []
            seen = set()
            for event in labels.values():
                if event != epsilon and event not in seen:
                    visible_events.append(event)
                    seen.add(event)
            return tuple(visible_events)

        alphabet = validation.ensure_unique_symbols(event_alphabet, "event_alphabet")
        if epsilon in alphabet:
            event_index = alphabet.index(epsilon)
            raise ValueError(f"event_alphabet[{event_index}] expected a visible event, "
                             f"got {epsilon!r} reserved for silent steps")

        declared_events = set(alphabet)
        for transition, event in labels.items():
            if event == epsilon or event in declared_events:
                continue

            if transition in label_positions:
                label_index = label_positions[transition]
                input_path = f"transition_labels[{label_index}][1]"
            else:
                transition_index = self._position_by_transition[transition]
                input_path = f"transitions[{transition_index}] (default event)"
            raise ValueError(f"{input_path} expected an event declared in event_alphabet, "
                             f"got {event!r}")
        return alphabet

    def _build_drawing_labels(
        self, drawing_labels: Optional[Union[Mapping[Symbol, str], Sequence[Tuple[Symbol, str]]]]
    ) -> Mapping[Symbol, str]:
        labels: Dict[Symbol, str] = {}
        if drawing_labels is None:
            return MappingProxyType(labels)
        entries: Iterable[Tuple[Symbol, str]]
        if isinstance(drawing_labels, Mapping):
            entries = drawing_labels.items()
        else:
            validation.ensure_type(drawing_labels, (list, tuple), "drawing_labels",
                                   "a mapping or a list or tuple of pairs")
            entries = drawing_labels

        for index, label_pair in enumerate(entries):
            input_path = f"drawing_labels[{index}]"
            symbol, latex_label = validation.ensure_entry_shape(
                label_pair, input_path, ("symbol", "label")
            )
            validation.ensure_symbol(symbol, f"{input_path}[0]")
            if symbol not in self._position_by_place and symbol not in self._position_by_transition:
                raise ValueError(f"{input_path}[0] expected a declared place or transition, got {symbol!r}")
            if symbol in labels:
                raise ValueError(f"{input_path}[0] has a duplicate drawing label for {symbol!r}")

            validation.ensure_type(
                latex_label, str, f"{input_path}[1] (label for {symbol!r})", "a LaTeX string"
            )
            labels[symbol] = latex_label
        return MappingProxyType(labels)

    def _configure_markings(
        self,
        initial_marking: Optional[Sequence[Union[int, Infinity]]],
        acceptance_markings: Optional[Sequence[Sequence[Union[int, Infinity]]]],
    ) -> None:
        validated_initial_marking = None
        if initial_marking is not None:
            validated_initial_marking = ensure_marking(
                initial_marking, self.places, self.capacities, "initial_marking"
            )
        self._initial_marking = validated_initial_marking

        self._acceptance_markings = None
        if acceptance_markings is None:
            return
        if self._initial_marking is None:
            raise ValueError("acceptance_markings requires an initial marking, got initial_marking=None")

        validation.ensure_list_or_tuple(acceptance_markings, "acceptance_markings")
        self._acceptance_markings = frozenset(
            ensure_marking(
                acceptance_marking, self.places, self.capacities, f"acceptance_markings[{index}]"
            )
            for index, acceptance_marking in enumerate(acceptance_markings)
        )

    def _get_starting_marking(
        self, marking: Optional[Sequence[Union[int, Infinity]]] = None, *, operation: str = "This operation"
    ) -> Tuple[int, ...]:
        if marking is not None:
            return ensure_marking(marking, self.places, self.capacities, "marking")
        if self.initial_marking is None:
            raise ValueError(f"{operation} requires an initial marking, got None")
        return self.initial_marking

    def _is_locally_enabled(self, transition: Symbol, marking: Marking) -> bool:
        if not all(
            marking[self._position_by_place[place]] >= weight
            for place, weight in self._inputs[transition].items()
        ):
            return False

        # Resolve arc targets with the same lookup used to validate transitions.
        transition_index = self._position_by_transition[transition]
        if not all(
            marking[self._position_by_place[place]] < threshold
            for place, target_transition, threshold in self.inhibitors
            if self._position_by_transition[target_transition] == transition_index
        ):
            return False

        for place, capacity in self.capacities:
            tokens = marking[self._position_by_place[place]]
            consumed = self._inputs[transition].get(place, 0)
            produced = self._outputs[transition].get(place, 0)
            if tokens - consumed + produced > capacity:
                return False
        return True

    def _is_transition_enabled(self, transition: Symbol, marking: Marking) -> bool:
        return self._is_locally_enabled(transition, marking) and not any(
            self._is_locally_enabled(higher, marking) for higher in self._higher.get(transition, ())
        )

    def _find_enabled_transitions(self, marking: Marking) -> Sequence[Symbol]:
        locally_enabled = tuple(
            transition for transition in self.transitions if self._is_locally_enabled(transition, marking)
        )
        if not self._higher:
            return locally_enabled
        locally_enabled_set = set(locally_enabled)
        return tuple(
            transition for transition in locally_enabled
            if locally_enabled_set.isdisjoint(self._higher.get(transition, ()))
        )

    def _fire_event(self, event: Symbol, marking: Marking, input_path: str) -> Marking:
        validation.ensure_symbol(event, input_path)
        if event not in self.event_alphabet:
            raise KeyError(f"{input_path} expected an event in the visible alphabet, got {event!r}")

        enabled_event_transitions = tuple(
            transition for transition in self._find_enabled_transitions(marking)
            if self.transition_labels[transition] == event
        )
        if not enabled_event_transitions:
            raise ValueError(f"{input_path} {event!r} has no enabled transitions at marking {marking!r}")

        consumption: Counter[Symbol] = Counter()
        for transition in enabled_event_transitions:
            consumption.update(self._inputs[transition])

        for place, tokens in zip(self.places, marking):
            demand = consumption[place]
            if demand > tokens:
                raise ValueError(
                    f"{input_path} {event!r} has a real conflict at marking {marking!r}. "
                    f"Place {place!r} needs {demand} tokens for transitions "
                    f"{enabled_event_transitions!r}, got {tokens}"
                )

        production: Counter[Symbol] = Counter()
        for transition in enabled_event_transitions:
            production.update(self._outputs[transition])
        candidate_marking = [
            tokens - consumption[place] + production[place]
            for place, tokens in zip(self.places, marking)
        ]
        return ensure_marking(
            candidate_marking, self.places, self.capacities, f"{input_path} {event!r} resulting marking"
        )

    def _calculate_transition_effect(self, transition: Symbol) -> Sequence[Tuple[int, int]]:
        """Return the nonzero entries of the transition's column of Post minus Pre."""
        changes = dict(self._outputs[transition])
        for place, consumed in self._inputs[transition].items():
            changes[place] = changes.get(place, 0) - consumed
        return tuple((self._position_by_place[place], change) for place, change in changes.items() if change)

    def _compute_successor(self, transition: Symbol, marking: Marking) -> Marking:
        successor = list(marking)
        for place_index, change in self._calculate_transition_effect(transition):
            tokens = successor[place_index]
            if isinstance(tokens, int):
                successor[place_index] = tokens + change
        return tuple(successor)

    def _generate_enabled_firings(self, marking: Marking) -> Iterator[Tuple[Symbol, Marking]]:
        # The node budget or the first ω can stop exploration before later firings.
        for transition in self._find_enabled_transitions(marking):
            yield transition, self._compute_successor(transition, marking)

    def _check_transition(self, transition: Symbol, input_path: str) -> None:
        validation.ensure_symbol(transition, input_path)
        if transition not in self._position_by_transition:
            actual_kind = NodeKind.PLACE.value if transition in self._position_by_place else "unknown symbol"
            raise KeyError(f"{input_path} expected a declared transition, got {actual_kind} {transition!r}")

    def _iter_sequence_transitions(self, sequence: Iterable[Symbol]) -> Iterator[Tuple[int, Symbol]]:
        sequence_iterator = validation.get_iterator(
            sequence, "sequence", "an iterable of transitions", excluded_types=(str, bytes)
        )
        for position, transition in enumerate(sequence_iterator):
            self._check_transition(transition, f"sequence[{position}]")
            yield position, transition

    def _can_execute_vector(self, marking: Marking, counts: Tuple[int, ...]) -> bool:
        initial_state = (marking, counts)
        pending = [initial_state]
        visited = {initial_state}
        while pending:
            current_marking, remaining_counts = pending.pop()
            if not any(remaining_counts):
                return True
            for transition in self._find_enabled_transitions(current_marking):
                transition_index = self._position_by_transition[transition]
                if remaining_counts[transition_index] == 0:
                    continue
                next_counts = list(remaining_counts)
                next_counts[transition_index] -= 1
                successor = self._compute_successor(transition, current_marking)
                next_state = (successor, tuple(next_counts))
                if next_state not in visited:
                    visited.add(next_state)
                    pending.append(next_state)
        return False

    def _find_effective_conflicts(
        self, marking: Marking, enabled: AbstractSet[Symbol]
    ) -> Sequence[EffectiveConflict]:
        conflicts = []
        for place, transitions in self.structural_conflicts():
            enabled_group = tuple(transition for transition in transitions if transition in enabled)
            if len(enabled_group) < 2:
                continue
            demand = sum(self._consumers[place][transition] for transition in enabled_group)
            available_tokens = marking[self._position_by_place[place]]
            if demand > available_tokens:
                conflicts.append(EffectiveConflict(place, enabled_group, marking))
        return tuple(conflicts)

    def _build_complementary_place_map(self) -> Dict[Symbol, Symbol]:
        used_symbols = set(self.places) | set(self.transitions)
        complementary_places = {}
        for place, _ in self.capacities:
            complementary_places[place] = allocate_unique_symbol(f"{place}_free", used_symbols)
        return complementary_places

    @staticmethod
    def _validate_node_limit(max_nodes: Optional[int]) -> Optional[int]:
        return None if max_nodes is None else validation.ensure_integer(max_nodes, "max_nodes", minimum=1)

    @staticmethod
    def _validate_liveness_request(level: int, k: int) -> Tuple[int, int]:
        level = validation.ensure_integer(level, "level", minimum=0)
        if level > 4:
            raise ValueError(f"level must be at most 4, got {level!r}")
        return level, validation.ensure_integer(k, "k", minimum=2)

    def _get_covering_markings(self, max_nodes: Optional[int]) -> Iterable[Marking]:
        if self.priorities or self.inhibitors:
            return self.build_reachability_graph(max_nodes=max_nodes)
        tree = self.build_coverability_tree(max_nodes=max_nodes)
        return (node["marking"] for node in tree.nodes.values())

    def _set_marking_metadata(self, graph: nx.DiGraph) -> None:
        graph.graph.update(initial_marking=self.initial_marking, places=self.places,
                           acceptance_markings=self.acceptance_markings)

    def _build_exact_tree(self, max_nodes: Optional[int], *, stage: AnalysisStage) -> nx.DiGraph:
        self._check_boundedness_for_reachability(max_nodes)
        tree = analysis.build_reachability_tree(
            self, self._generate_enabled_firings, max_nodes, stage=stage
        )
        self._set_marking_metadata(tree)
        return tree

    def _check_boundedness_for_reachability(self, max_nodes: Optional[int]) -> None:
        has_restrictions = bool(self.priorities or self.inhibitors)
        # A budget allows exact enumeration even if the unrestricted model grows.
        if has_restrictions and max_nodes is not None:
            return

        pt_net = self
        if has_restrictions:
            pt_net = self.build_net_without_priorities_or_inhibitors()
        elif self.capacities:
            pt_net, _ = self.build_net_with_complementary_places()

        try:
            analysis.build_coverability_tree(
                pt_net, pt_net._generate_enabled_firings, max_nodes, stop_on_omega=True
            )
        except UnboundedNetError as error:
            if not has_restrictions:
                raise
            raise ValueError("The P/T relaxation is unbounded; set max_nodes for exact "
                             "exploration of the priority or inhibitor net") from error
