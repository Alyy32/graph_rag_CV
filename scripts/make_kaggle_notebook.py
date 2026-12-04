"""Turn kaggle_llm/benchmark.py (cells separated by `# %%`) into kaggle_llm/benchmark.ipynb.

    python scripts/make_kaggle_notebook.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys
SOURCE = ROOT / "kaggle_llm" / (sys.argv[1] if len(sys.argv) > 1 else "benchmark.py")
TARGET = SOURCE.with_suffix(".ipynb")


def cells(text: str):
    for block in re.split(r"(?m)^# %%", text):
        block = block.strip("\n")
        if not block.strip():
            continue
        if block.startswith(" [markdown]"):
            body = "\n".join(re.sub(r"^# ?", "", line) for line in block.splitlines()[1:])
            yield {"cell_type": "markdown", "metadata": {}, "source": body.strip().splitlines(keepends=True)}
        else:
            yield {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                   "source": block.strip().splitlines(keepends=True)}


notebook = {"cells": list(cells(SOURCE.read_text(encoding="utf-8"))),
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                         "language_info": {"name": "python"}},
            "nbformat": 4, "nbformat_minor": 5}
TARGET.write_text(json.dumps(notebook, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"{len(notebook['cells'])} cells -> {TARGET.relative_to(ROOT)}")
