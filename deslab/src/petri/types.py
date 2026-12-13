"""Data records and vectors used by Petri nets."""

from os import PathLike
from typing import TYPE_CHECKING, Dict, NamedTuple, Tuple, TypeVar, Union

from deslab.src.symbols import Symbol

if TYPE_CHECKING:
    from .petri_net import PetriNet


# Constructor inputs also accept plain tuples with these shapes.
ArcInput = Tuple[Symbol, Symbol, int]
CapacityInput = Tuple[Symbol, int]
PriorityInput = Tuple[Symbol, Symbol]
Marking = Tuple[int, ...]
CoveringMarking = Tuple[Union[int, float], ...]
OutputPath = Union[str, PathLike]
TokenCount = TypeVar("TokenCount", int, float)


class Arc(NamedTuple):
    """An arc whose weight is a token count or an inhibition threshold."""

    source: Symbol
    destination: Symbol
    weight: int


class PlaceCapacity(NamedTuple):
    """A place and its upper token bound."""

    place: Symbol
    capacity: int


class TransitionPriority(NamedTuple):
    """A declared precedence between two transitions."""

    higher: Symbol
    lower: Symbol


class Neighbors(NamedTuple):
    """The input and output neighbors along ordinary arcs."""

    input_neighbors: Tuple[Symbol, ...]
    output_neighbors: Tuple[Symbol, ...]


class PlaceConflict(NamedTuple):
    """A shared input place and its transitions in the conflict group."""

    place: Symbol
    transitions: Tuple[Symbol, ...]


class EffectiveConflict(NamedTuple):
    """Individually enabled transitions with insufficient tokens for joint firing."""

    place: Symbol
    transitions: Tuple[Symbol, ...]
    marking: Marking


class LabeledConflict(NamedTuple):
    """A conflict group with the common event label of its transitions."""

    place: Symbol
    transitions: Tuple[Symbol, ...]
    event: Symbol


class ConservativeComponent(NamedTuple):
    """Place weights and their conserved weighted token sum."""

    weights: Tuple[int, ...]
    total: int


class ComplementaryNet(NamedTuple):
    """A net with free-capacity places and the original-to-complement place map."""

    net: "PetriNet"
    complementary_places: Dict[Symbol, Symbol]
