# DESLab

A Python library for discrete event systems modeled as automata or Petri nets, with language operations, supervisory control, diagnosis, and opacity analysis for automata and firing and marking analysis for Petri nets.

## Installation

Use Python 3.11 or later. Run the installation command from the repository directory.

On Windows, you can use the [Python 3.12 installer](programas/python-3.12.0-amd64.exe) in `programas`. Select **Add Python to PATH** during installation and open a new terminal. If the `python` command is not recognized, see [how to configure PATH](#configure-path-on-windows). Then run this command from the repository directory:

```bat
python -m pip install .
```

On macOS or Linux:

```sh
python3 -m pip install .
```

If you received a `.whl` file, replace `.` with its path in the commands above. Use the same Python installation as your scripts or notebooks. The dependencies needed for calculations and PDF generation are installed automatically.

For Python 3.8, 3.9, or 3.10, follow [Compatibility with older Python versions and the previous setup](#compatibility-with-older-python-versions-and-the-previous-setup) before running the examples.

## Examples

### Create and draw an automaton

This example defines three states, three events, one initial state, and two marked states. The table maps states and events to the labels displayed in the drawing.

```python
from deslab import *

syms('q1 q2 q3 a1 b1 e')

table = [
    (a1, r'\alpha_1'), (b1, r'\beta_1'),
    (q1, 'q_1'), (q2, 'q_2'), (q3, 'q_3'),
]
X = [q1, q2, q3]
Sigma = [a1, b1, e]
X0 = [q1]
Xm = [q1, q3]
T = [
    (q1, b1, q2),
    (q2, b1, q3),
    (q2, e, q3),
    (q3, a1, q1),
    (q2, a1, q2),
]

G1 = fsa(X, Sigma, T, X0, Xm, table, name='$G_1$ -- example 1')
draw(G1)
```

### Save the PDF

Using the same automaton, save a color version without opening the PDF viewer:

```python
draw(G1, 'figurecolor', output='G1.pdf', show=False)
```

`output` sets the PDF destination. By default, `draw()` opens the generated file. The automaton styles are `figure`, `figurecolor`, and `beamer`. Use `save_file=True` to also save the `Figure.tex` file.

### Create and draw a Petri net

```python
from deslab import PetriNet as PN
from deslab import draw, syms
from deslab.src.petri import Arc

syms('ready busy start finish started finished')
P = [ready, busy]
T = [start, finish]
pre = [Arc(source=ready, destination=start, weight=1), (busy, finish, 1)]
post = [(start, busy, 1), (finish, ready, 1)]
N = PN(P, T, pre, post, [1, 0],
       transition_labels=[(start, started), (finish, finished)],
       event_alphabet=[started, finished], acceptance_markings=[[1, 0]],
       drawing_labels={ready: r'p_{\mathrm{ready}}', start: r'\tau_1'})

assert N.fire(start) == (0, 1)
assert N.fire() == (0, 1)
assert N.is_transition_enabled(start)
assert N.fire_by_sequence([start, finish]) == (1, 0)
assert N.fire_by_event(started) == (0, 1)
assert N.fire_by_event_sequence([started, finished]) == (1, 0)
assert N.fire_by_vector([1, 1], check_executability=True) == (1, 0)
assert N.pre[0].weight == 1
assert N.get_neighbors(start).output_neighbors == (busy,)
assert N.get_observed_word([start, finish]) == (started, finished)
assert N.is_safe() and N.is_live()
draw(N, output='N.pdf', show=False)
```

Declare place, transition, and event names with `syms()`, as in the automaton example. `PetriNet` uses `Symbol` as an alias for `str` in its type annotations. The `deslab.src.petri` package exports `PetriNet`, its named records and its analysis exceptions. `PetriNet` remains available directly from `deslab` alongside `draw` and `syms`.

Ordered collections such as places, arcs, and conflict results are annotated as `Sequence` and returned as tuples. Markings have a tuple type so they can serve as graph nodes and set members.

Supply ordinary arcs as `Arc` records or as `(source, destination, weight)` triples. `pre` and `post` expose `Arc` records with these fields in the same order. A marking M lists token counts in place order. Omit the initial marking M₀ to define a structural net. Pass a marking directly to the operation, such as `get_enabled_transitions(marking=[1, 0])` for a net with two places. Give one nonnegative integer per place and respect any declared capacities. `is_transition_enabled(t, marking)` returns `False` immediately for a symbol outside the net's transition set. For a declared transition, it checks whether `t` belongs to the enabled list, using M₀ when the marking is omitted.

Firing starts from M₀ by default. Pass `marking` to choose another starting marking M. `fire(t)` fires one specified transition. With `t` omitted, `fire()` selects the first enabled transition in declaration order after applying the net rules, including priorities. It raises `ValueError` if none is enabled. `fire_by_sequence()` takes transition symbols and fires them one at a time.

A firing vector v gives one nonnegative count per transition in T order. By default, `fire_by_vector()` applies the state equation `M' = M + C v` and validates the resulting marking. Set `check_executability=True` to also check that an enabled firing order realizes those counts. `calculate_incidence_matrix()` returns C in place and transition order.

`get_neighbors(x)` returns a `Neighbors` record with the sequences `input_neighbors` and `output_neighbors` along ordinary arcs. Use `get_input_neighbors(x)` or `get_output_neighbors(x)` for one direction.

Conflict queries return sequences of named records. Read `conflict.place` and `conflict.transitions` or unpack those fields in that order. `structural_conflicts()` reports shared input places. `effective_conflicts(marking)` reports groups of enabled consumers whose joint input weight exceeds the tokens at a place. Each `EffectiveConflict` adds `marking` as its third field. `find_reachable_effective_conflicts()` uses the same type for conflicts at reachable markings. `get_effective_conflicts(marking)` returns only `place` and `transitions`.

`real_conflicts(marking, hypothesis=1)` checks the joint demand of enabled groups sharing a visible label. With `hypothesis=2`, a shared input place and an equal label, including the silent label, suffice for enabled transitions to conflict. Its entries contain `place` and `transitions`. `get_real_conflicts(marking, hypothesis=...)` adds `event` as the third field. The local queries use M₀ when the marking is omitted.

`transition_labels` defines the labeling function ℓ, which assigns each transition a visible event in `event_alphabet` (Σ) or the silent label `epsilon` (ε). `get_observed_word()` projects a transition sequence onto its visible events. `is_lambda_free()` checks whether every transition has a visible label. `acceptance_markings` defines the acceptance set Xₘ, the markings in which a run accepts the word it produced.

`G1.to_petri_net()` converts a finite automaton with textual event symbols to a Petri net with the same generated and marked languages. The places reuse state names, with unique text names for composite states. Each automaton arc becomes a distinctly named transition such as `t1`, carrying the original event symbol.

Draw one Petri net per `draw()` call. Use `draw(N, marking=[0, 1], show=False)` to show a different marking. By default, the drawing shows the initial marking, or the net structure without tokens when no initial marking is defined. Transitions are solid black vertical bars and standard places are circles of the same outer height. Solid arrows have filled, notched heads. Labels are centered below the symbols. A single letter with digits, such as `p1` or `t_2`, is set in Computer Modern math italic with the digits in subscript. Tokens appear inside places.

Use `drawing_labels` to customize the drawing labels. It takes the same format as `fsa`'s `table` argument, a dictionary or a list of `(symbol, label)` pairs. Write LaTeX math expressions without dollar delimiters. Omitted symbols use their default presentation. The labels apply to places and transitions in the net and to transition occurrences in marking diagrams. `transition_labels` supplies the event associated with each firing.

For nets with place capacities, `net.build_net_with_complementary_places()` returns a `ComplementaryNet` record with `net` and `complementary_places`. The latter maps each bounded place to its complementary place. Complementary places store free capacity, use names such as `p_free`, and extend the initial and acceptance markings.

The `capacities`, `priorities`, and `inhibitors` properties expose `PlaceCapacity(place, capacity)`, `TransitionPriority(higher, lower)`, and `Arc(source, destination, weight)` records. For an arc in `inhibitors`, `weight` is the inhibition threshold. The constructor also accepts plain tuples in the same order. `calculate_conservative_components()` returns a sequence of `ConservativeComponent(weights, total)` records. All these records can be unpacked as ordinary tuples.

`net.build_net_without_priorities_or_inhibitors()` returns the underlying P/T net with the same markings, labels, and alphabet. Removing either variant can enable additional firings. A net without priorities or inhibitor arcs is returned as is.

### Fire by visible event

`fire_by_event(event)` fires each enabled transition with that visible label once, all in the same step. The group is determined from the starting marking. Under hypothesis 1 in Barcelos's *Introdução a redes de Petri* (slide 53/67, PDF page 55), a real conflict occurs when a place has fewer tokens than the group jointly needs. The method checks the total input demand before applying the group's consumption and production. It also checks the resulting capacities.

`fire_by_event_sequence(events)` determines a new group at each step and returns the final marking. An empty sequence returns the starting marking. An event outside the visible alphabet, including `epsilon`, raises `KeyError`. An event with no enabled transition, a real conflict, or a capacity violation raises `ValueError`. An event step error includes its zero-based position.

```python
from deslab import PetriNet as PN
from deslab import syms

syms('stock done left right batch')
N = PN(
    [stock, done], [left, right],
    [(stock, left, 1), (stock, right, 1)],
    [(left, done, 1), (right, done, 1)],
    [2, 0], transition_labels=[(left, batch), (right, batch)],
)
assert N.fire_by_event(batch) == (0, 2)
assert N.get_enabled_transitions(marking=[1, 0]) == (left, right)
conflict, = N.effective_conflicts([1, 0])
place, transitions, marking = conflict
assert (place, transitions, marking) == (stock, (left, right), (1, 0))
assert conflict.marking == marking
assert N.real_conflicts([1, 0]) == ((stock, (left, right)),)
try:
    N.fire_by_event(batch, marking=[1, 0])
except ValueError as error:
    assert 'real conflict' in str(error)
else:
    raise AssertionError('Expected a real conflict over the single token')
```

Reachability and automaton conversion use individual transition firings. To project a sequence of transition symbols onto observed events, use `get_observed_word()`.

### Draw reachable and covering markings

```python
N.draw_reachability_graph(output='N-reachability-graph.pdf', show=False)
N.draw_reachability_tree(output='N-reachability-tree.pdf', show=False)
N.draw_coverability_tree(output='N-coverability-tree.pdf', show=False)
N.draw_coverability_graph(output='N-coverability-graph.pdf', show=False)
```

The reachability graph has one node per reachable marking. The trees retain separate occurrences and mark repeated leaves with an asterisk. For a marked P/T net, including one with capacities, `build_coverability_tree()` can use `OMEGA` to represent a token count that can grow without bound. The coverability graph merges nodes with equal marking vectors. It coincides with the reachability graph for bounded P/T nets. Use `build_reachability_graph()`, `build_reachability_tree()`, or `build_coverability_tree()` to inspect the corresponding structures in Python.

`has_deadlock()` checks the exact reachability graph for a reachable marking with no enabled transitions. A terminal acceptance marking also counts as a deadlock.

The exact marking graph and its behavioral analyses require a finite reachable set. Capacity, priorities, and inhibitor arcs are supplied separately via `capacities`, `priorities`, and `inhibitors`. Priority and inhibitor nets use exact exploration with a bounded P/T relaxation or an explicit `max_nodes` budget. Their coverability tree uses the finite exact markings when exploration completes. Exceeding the exploration budget raises `AnalysisLimitError`. PDF export for these structures supports up to 100 nodes.

## Compatibility with older Python versions and the previous setup

Use this section only if you are running Python 3.8, 3.9, or 3.10, or if you want to use native rendering engines as in earlier DESLab versions.

With Python 3.11 or later, the default rendering mode of `draw()` already includes the required dependencies. Follow the installation instructions and examples above.

To use native rendering, install Graphviz and TeX Live for your operating system:

### Windows

Use the installers in the `programas` directory:

1. Install [Graphviz 2.28](programas/graphviz-2.28.0.msi).
2. Install [TeX Live](programas/TEXLIVE-install-tl-windows.exe), keeping the installer's full package selection.
3. Follow the [PATH configuration instructions](#configure-path-on-windows) to add the Graphviz and TeX Live directories.

### macOS

With [Homebrew](https://brew.sh/) installed:

```sh
brew install graphviz
brew install --cask basictex
```

Close and reopen the terminal. Then install the required LaTeX packages:

```sh
sudo tlmgr update --self
sudo tlmgr install beamer pgf lm
```

### Linux — Ubuntu and Debian

```sh
sudo apt update
sudo apt install graphviz texlive-latex-extra texlive-fonts-recommended lmodern
```

### Verify the installation

On any operating system, check that both commands are available:

```sh
dot -V
pdflatex --version
```

### Select the rendering mode for draw()

Before drawing, enable native rendering. This call checks that `dot` and `pdflatex` are available on PATH:

```python
from deslab import use_native_draw

use_native_draw()
draw(G1, 'figure', output='G1.pdf', show=False)
```

To return to default rendering on Python 3.11 or later:

```python
from deslab import use_default_draw

use_default_draw()
```

The selected mode applies to subsequent `draw()` calls in the same Python session.

## Configure PATH on Windows

PATH lets you run programs by name in the terminal without entering their full paths.

1. Open **Control Panel → System → Advanced system settings**.
2. In the **Advanced** tab, click **Environment Variables**.
3. Under **User variables**, select **Path** and click **Edit**.
4. Click **New** and add the directory for each required program, one per entry, keeping the existing entries:

| Program | Directory to add |
| --- | --- |
| Python | The directory containing `python.exe`, for example, `C:\Users\YourUser\AppData\Local\Programs\Python\Python312\`. |
| Graphviz | The `bin` directory containing `dot.exe`, for example, `C:\Program Files (x86)\Graphviz2.28\bin\`. |
| TeX Live | The directory containing `pdflatex.exe` under `C:\texlive\<year>\bin\`. Depending on the installed version, the subdirectory may be named `windows` or `win32`. |

Paths depend on your installation. Add the **directory**, without the executable name: `C:\...\Python312\`, rather than `C:\...\Python312\python.exe`.

For the default installation, only Python needs to be on PATH. Graphviz and TeX Live are needed on PATH only if you choose native rendering.

Click **OK** to confirm the changes, then close and reopen the terminal or application where you run your scripts. Check the selected Python installation:

```bat
python --version
where python
```

If PATH contains more than one Python version, place the directory of the version you want to use before the other Python entries.
