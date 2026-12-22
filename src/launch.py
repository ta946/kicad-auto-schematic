"""Shared helpers for running straight from the checkout."""

import os
import sys
from pathlib import Path


def use_checkout():
    # Reconstruction also launches stages via python -m kicad_auto.
    src = str(Path(__file__).resolve().parent)
    sys.path.insert(0, src)
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [src, os.getenv("PYTHONPATH")]))


def fresh_folder(name):
    folder = Path(name)
    number = 1
    while folder.exists():
        number += 1
        folder = Path(f"{name}-{number}")
    return folder


def choose(title, patterns, directory=None):
    try:
        from tkinter import TclError, Tk, filedialog
    except ImportError:
        raise SystemExit("File picker unavailable. Pass file paths on the command line.")
    try:
        root = Tk()
    except TclError:
        raise SystemExit("File picker unavailable. Pass file paths on the command line.")
    root.withdraw()
    try:
        path = filedialog.askopenfilename(
            parent=root, title=title, initialdir=directory, filetypes=[("KiCad", patterns)]
        )
    finally:
        root.destroy()
    if not path:
        raise SystemExit(0)
    return Path(path)
