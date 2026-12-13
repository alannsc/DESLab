"""Shared workspace and PDF compilation for both drawing backends."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from subprocess import CalledProcessError, call, check_call

from deslab.src.graphics.config import DEFAULT_DRAW_MODE, get_draw_mode
from deslab.src.graphics.portable_tex import compile_pdf
from deslab.src.exceptions import deslabError


VIEWERS = {'evince': 'evince', 'acrobat reader': 'acroread'}
VIEWER = VIEWERS['evince']
TEXPAGEOUT = 'TexOutput.tex'
WORKING = 'working'
OUTPUT = 'output'
TEXFILES = 'texfiles'
MAX_AUTOMATON_DRAW_STATES = 100
dir_path = {WORKING: '', OUTPUT: '', TEXFILES: ''}
fig_counter = 1
window_counter = 0
_helper_workspace = None


def setupdir(workspace=None):
    """Create writable drawing directories outside the installed package."""
    global _helper_workspace
    if workspace is None:
        if _helper_workspace is None:
            _helper_workspace = tempfile.TemporaryDirectory(prefix='deslab-helpers-')
        workspace = _helper_workspace.name
    for key in (WORKING, OUTPUT, TEXFILES):
        directory = Path(workspace).resolve() / key
        directory.mkdir(parents=True, exist_ok=True)
        dir_path[key] = str(directory)


def tex2pdf(tex_filename):
    """Compile an exported LaTeX document in the active workspace."""
    global window_counter
    window_counter += 1
    pdf_outputname = 'Figure-'+str(window_counter)+str(fig_counter)
    if get_draw_mode() == DEFAULT_DRAW_MODE:
        compile_pdf(Path(dir_path[WORKING]) / tex_filename,
                    Path(dir_path[OUTPUT]) / (pdf_outputname + '.pdf'))
        return pdf_outputname + '.pdf'
    command = ['pdflatex', '-interaction=batchmode', '-halt-on-error', '-no-shell-escape',
               '-output-directory', dir_path[OUTPUT], '-jobname', pdf_outputname, tex_filename]
    try:
        check_call(command, cwd=dir_path[WORKING])
    except FileNotFoundError as error:
        raise deslabError('pdflatex was not found. A LaTeX distribution is required for PDF export.') from error
    except CalledProcessError as error:
        log_file = Path(dir_path[OUTPUT]) / (pdf_outputname + '.log')
        details = log_file.read_text(errors='replace')[-2500:] if log_file.exists() else ''
        raise deslabError('PDF generation failed. Check pdflatex and the required LaTeX packages.\n' + details) from error
    return pdf_outputname+'.pdf'


def openviewer(filepdf):
    # absolute path of the output of the pdf
    filepath = os.path.join(dir_path[OUTPUT], filepdf)
    if sys.platform.startswith('darwin'): # mac system
        call(('open', filepath))
    elif os.name == 'nt': # Windows system
        os.startfile(filepath)
    elif os.name == 'posix': # Linux
        try:
            subprocess.Popen(['xdg-open', filepath], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            raise deslabError('Could not open the PDF viewer. Use draw(..., show=False) to export only.') from error
    return
