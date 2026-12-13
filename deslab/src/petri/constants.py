"""Fixed choices shared by Petri net construction, analysis and drawing."""

from enum import Enum
from math import inf
from typing import NewType


# In a covering marking, ω denotes an unbounded token count.
Infinity = NewType("Infinity", float)
OMEGA = Infinity(inf)


class NodeKind(Enum):
    PLACE = "place"
    TRANSITION = "transition"


class ArcKind(Enum):
    PRE = "pre"
    POST = "post"
    INHIBITOR = "inhibitors"


class AnalysisStage(Enum):
    REACHABILITY_GRAPH = "reachability_graph"
    REACHABILITY_TREE = "reachability_tree"
    COVERABILITY_TREE = "coverability_tree"
