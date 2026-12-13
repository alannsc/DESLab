"""Draw bipartite Petri nets and adapt their marking structures for draw."""

import json
import re
from pathlib import Path
from subprocess import CalledProcessError, PIPE, check_output
from unicodedata import normalize

import pydot

from deslab.src.graphics.config import FIGURE_STYLE, NATIVE_DRAW_MODE, get_draw_mode
from deslab.src.graphics.working.dot2tex_deslab import escape_texchars
from deslab.src.def_const import epsilon
from deslab.src.exceptions import deslabError

from deslab.src.petri.constants import OMEGA
from deslab.src.petri.validation import ensure_marking

from . import common, draw


try:
    import wasi_graphviz
except ImportError:  # Native drawing works without the portable dependency.
    wasi_graphviz = None


def _normalize_text(value):
    return " ".join(str(value).split())


def _escape_tex_text(text):
    return escape_texchars(text).replace("~", r"\textasciitilde{}")


def _format_tex_node_name(name):
    identifier = re.fullmatch(r"([A-Za-z])(?:_?([0-9]+))?", name)
    if identifier is None:
        return rf"\scalebox{{.9}}{{\textit{{{_escape_tex_text(name)}}}}}"
    letter, index = identifier.groups()
    subscript = rf"_{{\petriindex{{{index}}}}}" if index else ""
    return rf"\petriid{{\petriletter{{{letter}}}{subscript}}}"


def _get_node_label(symbol, drawing_labels):
    if symbol in drawing_labels:
        label = drawing_labels[symbol]
        return _normalize_text(label), rf"\petriid{{{label}}}"
    name = _normalize_text(symbol)
    return name, _format_tex_node_name(name)


def _make_dot_label(text, tex, attribute="label"):
    # DOT quoting protects identifiers with quotes or backslashes. The texlbl
    # replacement is already escaped for TeX and retains LaTeX backslashes.
    return {attribute: json.dumps(text, ensure_ascii=False),
            "texlbl": '"' + tex.replace('"', r'{\char34}') + '"'}


def _format_marking_edge_label(name):
    # TeX accents survive the legacy renderer's conversion to TikZ in both modes.
    accents = {"\u0300": r"\`", "\u0301": r"\'", "\u0302": r"\^", "\u0303": r"\~",
               "\u0304": r"\=", "\u0306": r"\u", "\u0307": r"\.",
               "\u030a": r"\r", "\u030b": r"\H", "\u030c": r"\v", "\u0327": r"\c",
               "\u0328": r"\k"}
    parts = []
    for char in normalize("NFC", name):
        if char in "ÄËÏÖÜŸäëïöüÿ":
            glyph = {"Ÿ": 152, "ÿ": 184}.get(char, ord(char))  # T1 slots
            parts.append(rf"\symbol{{{glyph}}}")
            continue
        base, *marks = normalize("NFD", char)
        if marks and base.isascii() and all(mark in accents for mark in marks):
            for mark in marks:
                base = f"{accents[mark]}{{{base}}}"
            parts.append(base)
        else:
            parts.append(_escape_tex_text(char).replace('"', r'{\char34}').replace(':', r'{\char58}')
                         .replace(r'$\backslash$', r'\textbackslash{}'))
    return r"\text{" + "".join(parts) + "}"


def draw_marking_structure(net, graph, name, *, output, show):
    """Render an exploration as an fsa using transition and occurrence identities."""
    # The automaton class also imports drawing options from this package.
    from deslab.src.automata.automaton import fsa

    if len(graph) > common.MAX_AUTOMATON_DRAW_STATES:
        raise ValueError(f"{name} has {len(graph)} nodes; draw supports at most "
                         f"{common.MAX_AUTOMATON_DRAW_STATES} states")
    is_tree = "root" in graph.graph
    root = graph.graph["root"] if is_tree else net.initial_marking
    states = {node: f"s{index}" for index, node in enumerate(graph)}
    acceptance = net.acceptance_markings or ()
    marked, table = [], []
    for node, attributes in graph.nodes(data=True):
        marking = attributes["marking"] if is_tree else node
        values = ", ".join(r"\omega" if n == OMEGA else str(n) for n in marking)
        duplicate = "^{*}" if "duplicate_of" in attributes else ""
        table.append((states[node], f"({values}){duplicate}"))
        if marking in acceptance:
            marked.append(states[node])

    transitions = {t: f"f{index}" for index, t in enumerate(net.transitions)}
    edges = [(states[source], transitions[edge["transition"]], states[target])
             for source, target, edge in graph.edges(data=True)]
    events = {event for _, event, _ in edges}
    for transition, event in transitions.items():
        if event in events:
            label = net.drawing_labels.get(transition)
            if label is None:
                label = _format_marking_edge_label(_normalize_text(transition))
            table.append((event, label))

    # A declared but unused event keeps an isolated root representable in fsa.
    automaton = fsa(list(states.values()), sorted(events) or ["unused"], edges,
                    [states[root]], marked, table=table, name=name)
    return draw(automaton, FIGURE_STYLE, output=output, show=show)


def petri_to_dot(net, marking):
    """Describe the places, transition identities and declared arcs."""
    graph = pydot.Dot("petri", graph_type="digraph", rankdir="LR",
                      nodesep="0.65", charset="UTF-8")
    graph.set_node_defaults(fontsize="18", fontname="Helvetica", margin="0.09,0.07")
    graph.set_edge_defaults(fontsize="14", fontname="Helvetica", arrowsize="0.65")
    place_ids = {p: f"p{i}" for i, p in enumerate(net.places)}
    transition_ids = {t: f"t{i}" for i, t in enumerate(net.transitions)}
    transition_drawing_labels = {t: _get_node_label(t, net.drawing_labels) for t in net.transitions}
    capacities = dict(net.capacities)
    label_lengths = []

    for i, p in enumerate(net.places):
        name, tex = _get_node_label(p, net.drawing_labels)
        label_lengths.append(len(name))
        if p in capacities:
            capacity = f"(K={capacities[p]})"
            label_lengths.append(len(capacity))
            name += f"\n{capacity}"
            tex = rf"\shortstack{{{tex}\\\scalebox{{.72}}{{{_escape_tex_text(capacity)}}}}}"
        label = ""
        tokens = ""
        diameter = 30 / 72
        if marking is not None and marking[i]:
            count = marking[i]
            if count == 4:
                # Two rows fit inside a small place without touching its border.
                label = "• •\n• •"
                tokens = r"\scalebox{.72}{\shortstack{$\bullet\,\bullet$\\$\bullet\,\bullet$}}"
            elif count < 4:
                # A trailing space keeps a single bullet quoted in laid-out DOT.
                label = "• " * count
                tokens = r"\scalebox{.72}{$" + r"\, ".join([r"\bullet"] * count) + "$}"
            else:
                label = tokens = str(count)
                diameter = max(diameter, (8 * len(label) + 8) / 72)
        graph.add_node(pydot.Node(place_ids[p], shape="circle", fixedsize="true",
                                  width=diameter, height=diameter, margin="0",
                                  label=json.dumps(label, ensure_ascii=False),
                                  tokens_tex=f'"{tokens}"',
                                  **_make_dot_label(name, tex, "xlabel")))

    for t in net.transitions:
        name, tex = transition_drawing_labels[t]
        event = net.transition_labels[t]
        if event == epsilon:
            name += " / e"
            tex = rf"\scalebox{{.80}}{{{tex} / $\varepsilon$}}"
        elif event != t:
            name += f" / {_normalize_text(event)}"
            tex = rf"\scalebox{{.80}}{{{tex} / {_format_tex_node_name(_normalize_text(event))}}}"
        label_lengths.append(len(name))
        graph.add_node(pydot.Node(transition_ids[t], shape="box", width=6 / 72,
                                  height=30 / 72, fixedsize="true", label='""',
                                  style="filled", fillcolor="black",
                                  **_make_dot_label(name, tex, "xlabel")))

    # A 42 bp gap gives 60 bp between adjacent place and transition centers.
    # Allow room for descriptive labels, which are centered across the ranks.
    inputs = {(p, t) for p, t, _ in net.pre}
    inhibitors = {(p, t) for p, t, _ in net.inhibitors}
    outputs = {(p, t) for t, p, _ in net.post}
    # Reciprocal arcs need extra width to pass beside the place labels.
    arc_gap = 78 if inputs & outputs else 42
    graph.set("ranksep", max(arc_gap, 8 * max(label_lengths) - 6) / 72)

    for p, t, weight in net.pre:
        graph.add_edge(pydot.Edge(place_ids[p], transition_ids[t],
                                  label=str(weight) if weight > 1 else '""'))
    for t, p, weight in net.post:
        # Keep a returning arc clear of the open inhibitor circle.
        ports = {"tailport": "n", "headport": "n"} if (p, t) in inhibitors else {}
        graph.add_edge(pydot.Edge(transition_ids[t], place_ids[p],
                                  label=str(weight) if weight > 1 else '""', **ports))
    for p, t, threshold in net.inhibitors:
        graph.add_edge(pydot.Edge(place_ids[p], transition_ids[t], arrowhead="odot",
                                  label=str(threshold) if threshold > 1 else '""'))

    legend = _normalize_text(net.name) if net.name else ""
    legend_tex = _escape_tex_text(legend).replace(">", r"$>$")
    if net.priorities:
        legend_labels = {t: tex if t in net.drawing_labels else _escape_tex_text(name).replace(">", r"$>$")
                         for t, (name, tex) in transition_drawing_labels.items()}
        relations = ", ".join(f"{transition_drawing_labels[a][0]} > {transition_drawing_labels[b][0]}"
                              for a, b in net.priorities)
        relations_tex = ", ".join(f"{legend_labels[a]} $>$ {legend_labels[b]}"
                                  for a, b in net.priorities)
        legend = "   ".join(part for part in (legend, f"Priority: {relations}") if part)
        legend_tex = "   ".join(part for part in (legend_tex, f"Priority: {relations_tex}") if part)
    if legend:
        graph.set("labelloc", "t")
        for attr, value in _make_dot_label(legend, legend_tex).items():
            graph.set(attr, value)
    return graph.to_string()


def _lay_out_petri_graph(source, workspace):
    if get_draw_mode() == NATIVE_DRAW_MODE:
        try:
            output = check_output(["dot", "-Tdot"], input=source.encode("utf-8"),
                                  cwd=workspace, stderr=PIPE)
        except FileNotFoundError as error:
            raise deslabError("Graphviz was not found. Check the native installation on PATH.") from error
        except CalledProcessError as error:
            raise deslabError("Graphviz could not lay out the Petri net.") from error
    else:
        if wasi_graphviz is None:
            raise deslabError("Portable drawing requires Python 3.11+ and the DESLab dependencies.")
        try:
            output = wasi_graphviz.render(source, format="dot", engine="dot", backend="wasmtime")
        except wasi_graphviz.WasiGraphvizError as error:
            raise deslabError("Portable Graphviz could not lay out the Petri net.") from error
    # DOT ignores escaped physical newlines. Keep them out of the TeX labels.
    layout = output.decode("utf-8").replace("\\\r\n", "").replace("\\\n", "")
    graph, = pydot.graph_from_dot_data(layout)
    return graph


def _place_tex_label(position, text, *, below=False):
    position = position.strip('"')
    text = text.strip('"')
    if below:
        return rf"\node[below=4.42bp,inner sep=0pt,outer sep=0pt,font=\rmfamily\small] at ({position}) {{{text}}};"
    return rf"\node at ({position}) {{{text}}};"


def _render_edge_paths(edge):
    # Graphviz lists an optional arrow tip before the cubic control points.
    paths = []
    position = edge.get_pos().strip('"')
    for spline in position.split(";"):
        start, *controls = spline.split()
        tip = None
        if start.startswith("e,"):
            tip = start[2:]
            start, *controls = controls

        path = f"({start})"
        for first, second, end in zip(controls[::3], controls[1::3], controls[2::3]):
            path += f" .. controls ({first}) and ({second}) .. ({end})"
        arrow = ""
        if tip is not None:
            tip_style = "-o" if edge.get_arrowhead() == "odot" else "->"
            # Graphviz clips to the shape. Keep the thicker ink at its border.
            arrow = f"[{tip_style},shorten <=.22bp,shorten >=.27bp]"
            path += f" -- ({tip})"
        paths.append(rf"\draw{arrow} {path};")

    if edge.get_lp():
        paths.append(_place_tex_label(edge.get_lp(), edge.get_label()))
    return paths


def petri_document(net, marking, workspace):
    """Write Petri-specific TikZ from Graphviz positions and dimensions."""
    graph = _lay_out_petri_graph(petri_to_dot(net, marking), workspace)
    paths = []
    for edge in graph.get_edges():
        paths.extend(_render_edge_paths(edge))
    for node in graph.get_nodes():
        if node.get_pos() is None:
            continue  # Graphviz default attributes are included as pseudo-nodes.
        position = node.get_pos().strip('"')
        x, y = map(float, position.split(","))
        half_width = 36 * float(node.get_width())
        half_height = 36 * float(node.get_height())
        if node.get_shape() == "circle":
            paths.append(rf"\draw ({position}) ellipse ({half_width:.4f} and {half_height:.4f});")
            if node.get("tokens_tex") not in (None, '""'):
                paths.append(_place_tex_label(position, node.get("tokens_tex")))
        else:
            lower = f"({x - half_width:.4f},{y - half_height:.4f})"
            upper = f"({x + half_width:.4f},{y + half_height:.4f})"
            paths.append(rf"\filldraw {lower} rectangle {upper};")
        label_position = f"{x:.4f},{y - half_height:.4f}"
        paths.append(_place_tex_label(label_position, node.get("texlbl") or "", below=True))

    for attributes in graph.get_graph_defaults():
        if "lp" in attributes and "texlbl" in attributes:
            paths.append(_place_tex_label(attributes["lp"], attributes["texlbl"]))

    picture = "\n".join(paths)
    # In these units a 30 bp Graphviz node becomes the 5 mm symbol used by
    # the reference. Scale the whole picture to preserve strokes and fonts.
    return r"""\documentclass{beamer}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage{tikz}
\usetikzlibrary{arrows}
\DeclareMathAlphabet{\petriletter}{OML}{cmm}{m}{it}
\DeclareMathAlphabet{\petriindex}{OT1}{cmr}{m}{n}
\newcommand{\petriid}[1]{{\fontsize{10.95}{13}\selectfont $#1$}}
\setbeamertemplate{navigation symbols}{}
\begin{document}
\begin{frame}[plain]
\centering
\fontsize{8}{9}\selectfont
\sbox0{\scalebox{2.1167}{\begin{tikzpicture}[x=.166667mm,y=.166667mm,>=stealth,line width=.8pt]
""" + picture + r"""
\end{tikzpicture}}}
\ifdim\wd0>\textwidth
  \sbox0{\resizebox{\textwidth}{!}{\usebox0}}
\fi
\ifdim\dimexpr\ht0+\dp0\relax>.9\textheight
  \sbox0{\resizebox*{!}{.9\textheight}{\usebox0}}
\fi
\usebox0
\end{frame}
\end{document}"""


def write_petri_document(net, marking, save_file):
    """Validate the marking and write the LaTeX document for one net."""
    common.fig_counter = 1
    if marking is None:
        marking = net.initial_marking
    else:
        marking = ensure_marking(marking, net.places, net.capacities, "marking")

    workspace = Path(common.dir_path[common.WORKING])
    document = petri_document(net, marking, workspace)
    (workspace / common.TEXPAGEOUT).write_text(document, encoding="utf-8")
    if save_file:
        Path("Figure.tex").write_text(document, encoding="utf-8")
    return common.TEXPAGEOUT
