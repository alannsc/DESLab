"""Build the bipartite DOT representation used by draw for Petri nets."""

import json
import re
from subprocess import CalledProcessError, PIPE, check_output

import pydot

from deslab.graphics.config import get_draw_mode
from deslab.graphics.working.dot2tex_deslab import escape_texchars
from deslab.src.def_const import epsilon
from deslab.src.exceptions import deslabError


try:
    import wasi_graphviz
except ImportError:  # Native drawing works without the portable dependency.
    wasi_graphviz = None


def _text(value):
    return " ".join(str(value).split())


def _place_name(place):
    if isinstance(place, tuple):
        if len(place) == 2 and place[0] == "state":
            return _text(place[1])
        if place == ("initial",):
            return "initial choice"
    return _text(place)


def _transition_name(transition, index):
    if isinstance(transition, tuple):
        if len(transition) == 4 and transition[0] == "edge":
            return f"t{index + 1}"
        if len(transition) == 2 and transition[0] == "choose_initial":
            return f"choose {_text(transition[1])}"
    return _text(transition)


def _tex_text(text):
    return escape_texchars(text).replace("~", r"\textasciitilde{}")


def _tex_node_name(name):
    identifier = re.fullmatch(r"([A-Za-z])(?:_?([0-9]+))?", name)
    if identifier is None:
        return rf"\scalebox{{.9}}{{\textit{{{_tex_text(name)}}}}}"
    letter, index = identifier.groups()
    subscript = rf"_{{\petriindex{{{index}}}}}" if index else ""
    return rf"\petriid{{\petriletter{{{letter}}}{subscript}}}"


def _label(text, tex, attribute="label"):
    # DOT quoting protects identifiers with quotes or backslashes. The texlbl
    # replacement is already escaped for TeX and retains LaTeX backslashes.
    return {attribute: json.dumps(text, ensure_ascii=False),
            "texlbl": '"' + tex.replace('"', r'{\char34}') + '"'}


def petri_to_dot(net, marking):
    """Describe the places, transition identities and declared arcs."""
    graph = pydot.Dot("petri", graph_type="digraph", rankdir="LR",
                      nodesep="0.65", charset="UTF-8")
    graph.set_node_defaults(fontsize="18", fontname="Helvetica", margin="0.09,0.07")
    graph.set_edge_defaults(fontsize="14", fontname="Helvetica", arrowsize="0.65")
    place_ids = {p: f"p{i}" for i, p in enumerate(net.places)}
    transition_ids = {t: f"t{i}" for i, t in enumerate(net.transitions)}
    transition_names = {t: _transition_name(t, i) for i, t in enumerate(net.transitions)}
    capacities = dict(net.capacities)
    label_lengths = []

    for i, p in enumerate(net.places):
        name = _place_name(p)
        tex = _tex_node_name(name)
        label_lengths.append(len(name))
        if p in capacities:
            capacity = f"(K={capacities[p]})"
            label_lengths.append(len(capacity))
            name += f"\n{capacity}"
            tex = rf"\shortstack{{{tex}\\\scalebox{{.72}}{{{_tex_text(capacity)}}}}}"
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
                                  **_label(name, tex, "xlabel")))

    for t in net.transitions:
        name, event = transition_names[t], net.labels[t]
        tex = _tex_node_name(name)
        if event == epsilon:
            name += " / e"
            tex = rf"\scalebox{{.80}}{{{tex} / $\varepsilon$}}"
        elif event != t:
            name += f" / {_text(event)}"
            tex = rf"\scalebox{{.80}}{{{tex} / {_tex_node_name(_text(event))}}}"
        label_lengths.append(len(name))
        graph.add_node(pydot.Node(transition_ids[t], shape="box", width=6 / 72,
                                  height=30 / 72, fixedsize="true", label='""',
                                  style="filled", fillcolor="black",
                                  **_label(name, tex, "xlabel")))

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

    legend = _text(net.name) if net.name else ""
    if net.priorities:
        relations = ", ".join(f"{transition_names[a]} > {transition_names[b]}"
                              for a, b in net.priorities)
        legend = "   ".join(part for part in (legend, f"Priority: {relations}") if part)
    if legend:
        graph.set("labelloc", "t")
        for attr, value in _label(legend, _tex_text(legend).replace(">", r"$>$")).items():
            graph.set(attr, value)
    return graph.to_string()


def _layout(source, workspace):
    if get_draw_mode() == "native":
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


def _label_at(position, text, *, below=False):
    position = position.strip('"')
    text = text.strip('"')
    if below:
        return rf"\node[below=4.42bp,inner sep=0pt,outer sep=0pt,font=\rmfamily\small] at ({position}) {{{text}}};"
    return rf"\node at ({position}) {{{text}}};"


def _edge_paths(edge):
    # Graphviz lists an optional arrow tip before the cubic control points.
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
        yield rf"\draw{arrow} {path};"

    if edge.get_lp():
        yield _label_at(edge.get_lp(), edge.get_label())


def petri_document(net, marking, workspace):
    """Write Petri-specific TikZ from Graphviz positions and dimensions."""
    graph = _layout(petri_to_dot(net, marking), workspace)
    paths = []
    for edge in graph.get_edges():
        paths.extend(_edge_paths(edge))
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
                paths.append(_label_at(position, node.get("tokens_tex")))
        else:
            lower = f"({x - half_width:.4f},{y - half_height:.4f})"
            upper = f"({x + half_width:.4f},{y + half_height:.4f})"
            paths.append(rf"\filldraw {lower} rectangle {upper};")
        label_position = f"{x:.4f},{y - half_height:.4f}"
        paths.append(_label_at(label_position, node.get("texlbl") or "", below=True))

    for attributes in graph.get_graph_defaults():
        if "lp" in attributes and "texlbl" in attributes:
            paths.append(_label_at(attributes["lp"], attributes["texlbl"]))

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
