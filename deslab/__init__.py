"""
DESlab
========

    DESlab a scientific computing program written in python
    for the development of algorithms for analysis and synthesis
    of discrete event systems (DES) modeled as automata.
    The main objective of DESlab is to provide a unified tool 
    that integrates automata, graph algorithms, and numerical
    calculations. DESlab also allows the definition of symbolic
    variables of type automaton and incorporates concise
    instructions to manipulate, operate, analyze and visualize
    these variables, with a syntax and an abstraction level close
    to the notation used in DES theory

    http://www.dee.ufrj.br/controle_automatico/

Using
-----

    Just write in Python

    >>> from deslab import *
    >>> syms('q1 q2 q3 a1 b1 e')
    >>> table = [(a1,'\alpha_1'),(b1,'\beta_1'),(q1,'q_1'),(q2,'q_2'),(q3,'q_3')]
    >>> X = [q1,q2,q3]
    >>> Sigma = [a1,b1,e]
    >>> X0 = [q1]
    >>> Xm = [q1,q3]
    >>> T =[(q1,b1,q2),(q2,b1,q3),(q2,e,q3),(q3,a1,q1),(q2,a1,q2)]
    >>> G1 = fsa(X,Sigma,T,X0,Xm,table,name='$G_1$ -- example 1')
    >>> draw(G1)
"""
#    Copyright (C) 2011-2012 by
#    Leonardo Bermeo <lbermeoc@unal.edu.co>
#    Joao Carlos Basilio <basilio@poli.ufrj.br>
#    BSD license.


import sys as _sys

from deslab.version import __version__

# adding source code
import deslab.src
from deslab.src.automata.automaton import *
from deslab.src.utilities import *
from deslab.src.exceptions import *
from deslab.src.automata.algorithms import *
from deslab.src.automata.structure import *
from deslab.src.automata.comparison import *
from deslab.src.graphs import *

# adding graphics
from deslab.src import graphics
from deslab.src.graphics.drawing import *

from deslab.src.graphics.working import *

# adding toolboxes
from deslab.src import toolboxes
from deslab.src.toolboxes.diagnosis import *
from deslab.src.toolboxes.supervisory import *
from deslab.src.toolboxes.opacity_verifier import *
from deslab.src.toolboxes.opacity_enforcement import *
from deslab.src.toolboxes.ti_functions import *
from deslab.src.toolboxes.ti_diagnosis import *
from deslab.src.toolboxes.ti_opacity_verifier import *

# adding readwrite
from deslab.src import readwrite
from deslab.src.readwrite.inputoutput import *

from deslab.src.petri import AnalysisLimitError, OMEGA, PetriNet, TransitionNotEnabledError, UnboundedNetError
from deslab.src.symbols import Symbol

# Old imports and saved automata must resolve to the same module objects.
_source_prefix = f"{__name__}.src."
for _module_name, _module in tuple(_sys.modules.items()):
    if _module_name.startswith(_source_prefix):
        _relative_name = _module_name[len(_source_prefix):]
        if _relative_name.split(".", 1)[0] in {"graphics", "readwrite", "toolboxes"}:
            _sys.modules[f"{__name__}.{_relative_name}"] = _module
