"""Export models using the automaton or Petri net renderer."""

import shutil
import tempfile
from pathlib import Path

from deslab.src.graphics.config import _render_lock, get_draw_mode, use_default_draw, use_native_draw
from deslab.src.exceptions import deslabError

from . import automata, common
from .automata import (
    BEAMERPREAMBLE, BEAMER_TEMPLATE, COLOR_TEMPLATE, DOTINTERFACE, EMPTY_AUTOMATON,
    FIGUREPREAMBLE, FIGURE_TEMPLATE, PAGEPREAMBLE, PREAMBLE_DIC, STATE_LAYOUT,
    adjust_label_dot, auto2dot, automaton2page, automaton2tikfig, create_digraph,
    determine_size, graphic, write_texfile, write_texfile_here,
)
from .common import (
    MAX_AUTOMATON_DRAW_STATES, OUTPUT, TEXFILES, TEXPAGEOUT, VIEWER, VIEWERS, WORKING,
    dir_path, openviewer, setupdir, tex2pdf,
)

# Keep the original module path in saved automata that contain graphic options.
graphic.__module__ = __name__.replace(".src.", ".", 1)

__all__ = [
    "draw", "graphic", "get_draw_mode", "use_default_draw", "use_native_draw",
    "BEAMERPREAMBLE", "BEAMER_TEMPLATE", "COLOR_TEMPLATE", "DOTINTERFACE", "EMPTY_AUTOMATON",
    "FIGUREPREAMBLE", "FIGURE_TEMPLATE", "PAGEPREAMBLE", "PREAMBLE_DIC", "STATE_LAYOUT",
    "MAX_AUTOMATON_DRAW_STATES", "OUTPUT", "TEXFILES", "TEXPAGEOUT", "VIEWER", "VIEWERS", "WORKING",
    "adjust_label_dot", "auto2dot", "automaton2page", "automaton2tikfig", "create_digraph",
    "determine_size", "dir_path", "openviewer", "setupdir", "tex2pdf", "write_texfile", "write_texfile_here",
]


def draw(*automatavars, save_file=False, output=None, show=True, marking=None):
    """Export an automaton or Petri net PDF, optionally opening the viewer.

    For a single Petri net, ``marking`` gives token counts in place order and
    must respect the declared capacities. If omitted, the drawing uses the
    initial marking, or shows the structure without tokens when none was set.

    ``output`` selects the PDF destination; by default it is saved in the current
    directory. ``show=False`` supports notebooks, CI and machines without a GUI.
    Portable Graphviz and TeX are the default, installed with DESlab. Call
    ``use_native_draw()`` once to use installed Graphviz and pdfLaTeX instead.
    ``use_default_draw()`` selects the portable engines again.
    """
    if not automatavars:
        raise deslabError('Pass at least one automaton to draw')
    # PetriNet imports its drawing adapter, which also uses draw.
    from deslab.src.petri import PetriNet

    petri = isinstance(automatavars[0], PetriNet)
    if petri and len(automatavars) != 1:
        raise TypeError('Draw one Petri net at a time')
    if marking is not None and not petri:
        raise TypeError('marking is only available when drawing a Petri net')
    # The legacy converter and figure counters are shared; serialize draw calls
    # while isolating every invocation's temporary files and restoring helpers.
    with _render_lock, tempfile.TemporaryDirectory(prefix='deslab-draw-') as workspace:
        previous_paths = common.dir_path.copy()
        try:
            common.setupdir(workspace)
            if petri:
                from .petri import write_petri_document

                tex_file = write_petri_document(automatavars[0], marking, save_file)
            else:
                tex_file = automata.write_automata_document(automatavars, save_file)
            pdf_name = common.tex2pdf(tex_file)
            destination = Path(output) if output is not None else Path.cwd() / pdf_name
            destination = destination.expanduser().resolve()
            destination.parent.mkdir(parents=True, exist_ok=True)
            source = Path(common.dir_path[OUTPUT]) / pdf_name
            if source.resolve() != destination:
                shutil.copy2(source, destination)
            if show:
                common.openviewer(str(destination))
            return str(destination)
        finally:
            common.dir_path.clear()
            common.dir_path.update(previous_paths)
