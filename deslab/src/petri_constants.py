"""Fixed choices shared by Petri net construction, analysis and drawing."""

from enum import Enum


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
