#!/usr/bin/env python3
"""Structural Git merge, clean, diff, and pre-commit validation tools for Jupyter (.ipynb) files.

Uses only the Python 3 standard library so Git operations work reliably across
terminals, IDEs (VS Code), and machines even before creating a virtual environment.

Subcommands:
  clean                Read .ipynb from stdin and write canonical normalized .ipynb to stdout.
  merge <O> <A> <B>    3-way structural cell merge (base O, ours A, theirs B -> writes to A).
  diff <path>          Plain-text cell view for readable `git diff` (textconv).
  check <path>...      Validate .ipynb JSON integrity and ensure no conflict markers remain.
"""
from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

CONFLICT_RE = re.compile(r"^(<{7}(?: .*)?|={7}|>{7}(?: .*)?)$", re.MULTILINE)
VALID_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
VOLATILE_CELL_META = {
    "execution",
    "colab",
    "ExecuteTime",
    "collapsed",
    "scrolled",
    "vscode",
    "id",
    "outputId",
}


def _source_to_str(src: Any) -> str:
    if isinstance(src, list):
        return "".join(src)
    if isinstance(src, str):
        return src
    return ""


def _str_to_source_lines(text: str) -> list[str]:
    if not text:
        return []
    return text.splitlines(keepends=True)


def _is_stub_notebook(nb: dict[str, Any]) -> bool:
    """Detect trivial 0-cell or 1-cell '# Empty notebook' stubs (e.g., initial Colab commit)."""
    cells = nb.get("cells", [])
    if not cells:
        return True
    if len(cells) == 1:
        txt = _source_to_str(cells[0].get("source", "")).strip()
        if txt in ("", "# Empty notebook"):
            return True
    return False


def _deterministic_cell_id(cell_type: str, source_str: str, index: int, seen: set[str]) -> str:
    digest = hashlib.sha1(f"{cell_type}:{source_str}".encode("utf-8")).hexdigest()[:8]
    candidate = f"cell-{digest}"
    suffix = 1
    while candidate in seen:
        candidate = f"cell-{digest}-{suffix}"
        suffix += 1
    return candidate


def normalize_notebook_dict(nb: dict[str, Any]) -> dict[str, Any]:
    """Canonicalize notebook metadata, cell IDs, volatile metadata, stderr timestamps, and formatting."""
    out_nb: dict[str, Any] = {}
    cells_in = nb.get("cells", [])
    seen_ids: set[str] = set()
    norm_cells: list[dict[str, Any]] = []

    exec_counter = 1
    for idx, raw_cell in enumerate(cells_in):
        cell = copy.deepcopy(raw_cell)
        ctype = cell.get("cell_type", "code")
        src_str = _source_to_str(cell.get("source", ""))

        cid = cell.get("id")
        if not isinstance(cid, str) or not VALID_ID_RE.match(cid) or cid in seen_ids:
            cid = _deterministic_cell_id(ctype, src_str, idx, seen_ids)
        seen_ids.add(cid)

        raw_meta = cell.get("metadata") if isinstance(cell.get("metadata"), dict) else {}
        clean_meta = {k: v for k, v in raw_meta.items() if k not in VOLATILE_CELL_META}

        norm_cell: dict[str, Any] = {
            "cell_type": ctype,
            "id": cid,
            "metadata": clean_meta,
            "source": _str_to_source_lines(src_str),
        }

        if ctype == "code":
            cleaned_outputs = []
            for out in cell.get("outputs", []):
                if not isinstance(out, dict):
                    continue
                # Drop transient JVM/Spark stderr logs containing wall-clock timestamps
                if out.get("output_type") == "stream" and out.get("name") == "stderr":
                    continue
                out_copy = copy.deepcopy(out)
                if "metadata" in out_copy and isinstance(out_copy["metadata"], dict):
                    out_copy["metadata"] = {}
                if "text" in out_copy:
                    out_copy["text"] = _str_to_source_lines(_source_to_str(out_copy["text"]))
                cleaned_outputs.append(out_copy)

            if cell.get("execution_count") is not None or cleaned_outputs:
                norm_cell["execution_count"] = exec_counter
                exec_counter += 1
            else:
                norm_cell["execution_count"] = None
            norm_cell["outputs"] = cleaned_outputs

        norm_cells.append(norm_cell)

    out_nb["cells"] = norm_cells
    out_nb["metadata"] = {
        "kernelspec": {
            "display_name": "Python 3",
            "language": "python",
            "name": "python3",
        },
        "language_info": {
            "name": "python",
            "version": "3.11",
        },
    }
    out_nb["nbformat"] = int(nb.get("nbformat", 4))
    out_nb["nbformat_minor"] = max(int(nb.get("nbformat_minor", 5)), 5)
    return out_nb


def serialize_notebook(nb: dict[str, Any]) -> str:
    return json.dumps(normalize_notebook_dict(nb), indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def _cell_match_keys(cells: list[dict[str, Any]]) -> list[str]:
    """Assign matching keys to cells, preferring explicit cell IDs unless generated inconsistently."""
    keys: list[str] = []
    seen: set[str] = set()
    for idx, c in enumerate(cells):
        cid = c.get("id")
        if isinstance(cid, str) and cid and cid not in seen:
            key = f"id:{cid}"
        else:
            h = hashlib.sha1(f"{c.get('cell_type')}:{_source_to_str(c.get('source', ''))}".encode()).hexdigest()[:12]
            key = f"hash:{h}:{idx}"
        seen.add(key)
        keys.append(key)
    return keys


def _align_keys_by_content_if_disjoint(
    base_cells: list[dict[str, Any]],
    ours_cells: list[dict[str, Any]],
    theirs_cells: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[str], dict[str, dict[str, Any]], list[str], dict[str, dict[str, Any]], list[str]]:
    """Map cells across Base, Ours, and Theirs by ID when shared, falling back to content hashes
    when an external tool (such as Google Colab) rewrote all cell IDs."""
    b_keys = _cell_match_keys(base_cells)
    o_keys = _cell_match_keys(ours_cells)
    t_keys = _cell_match_keys(theirs_cells)

    shared_ot = set(o_keys) & set(t_keys)
    if not shared_ot and ours_cells and theirs_cells:
        def content_keys(cells: list[dict[str, Any]]) -> list[str]:
            counts: dict[str, int] = {}
            res: list[str] = []
            for c in cells:
                sig = hashlib.sha1(
                    f"{c.get('cell_type')}:{_source_to_str(c.get('source', '')).strip()}".encode("utf-8")
                ).hexdigest()[:12]
                occ = counts.get(sig, 0)
                counts[sig] = occ + 1
                res.append(f"csig:{sig}:{occ}")
            return res

        b_keys = content_keys(base_cells)
        o_keys = content_keys(ours_cells)
        t_keys = content_keys(theirs_cells)

    return (
        dict(zip(b_keys, base_cells)),
        b_keys,
        dict(zip(o_keys, ours_cells)),
        o_keys,
        dict(zip(t_keys, theirs_cells)),
        t_keys,
    )


def _merge_key_sequences(base: list[str], ours: list[str], theirs: list[str]) -> list[str]:
    """3-way ordered key sequence merge preserving additions and deletions from both sides."""
    if ours == base:
        return list(theirs)
    if theirs == base:
        return list(ours)
    if ours == theirs:
        return list(ours)

    deleted_in_ours = set(base) - set(ours)
    deleted_in_theirs = set(base) - set(theirs)

    merged: list[str] = []
    seen: set[str] = set()
    sm = difflib.SequenceMatcher(a=ours, b=theirs, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in ours[i1:i2]:
                if k not in seen:
                    merged.append(k)
                    seen.add(k)
        else:
            for k in ours[i1:i2]:
                if k not in deleted_in_theirs and k not in seen:
                    merged.append(k)
                    seen.add(k)
            for k in theirs[j1:j2]:
                if k not in deleted_in_ours and k not in seen:
                    merged.append(k)
                    seen.add(k)
    return merged


def _three_way_text_merge(base_txt: str, ours_txt: str, theirs_txt: str) -> tuple[str, bool]:
    """Use `git merge-file -p` on cell source strings; returns (merged_text, has_conflict)."""
    with tempfile.TemporaryDirectory() as tmp:
        p_base = Path(tmp) / "base.py"
        p_ours = Path(tmp) / "ours.py"
        p_theirs = Path(tmp) / "theirs.py"
        p_base.write_text(base_txt, encoding="utf-8")
        p_ours.write_text(ours_txt, encoding="utf-8")
        p_theirs.write_text(theirs_txt, encoding="utf-8")

        proc = subprocess.run(
            ["git", "merge-file", "-p", "-L", "ours", "-L", "base", "-L", "theirs", str(p_ours), str(p_base), str(p_theirs)],
            capture_output=True,
            text=True,
        )
        return proc.stdout, (proc.returncode != 0)


def cmd_clean() -> int:
    raw = sys.stdin.read()
    try:
        nb = json.loads(raw)
        if not isinstance(nb, dict) or "cells" not in nb:
            sys.stdout.write(raw)
            return 0
        sys.stdout.write(serialize_notebook(nb))
        return 0
    except Exception:
        sys.stdout.write(raw)
        return 0


def _load_nb_safe(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return {"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}
    return json.loads(raw)


def cmd_merge(base_path: str, ours_path: str, theirs_path: str) -> int:
    p_base, p_ours, p_theirs = Path(base_path), Path(ours_path), Path(theirs_path)
    nb_base = _load_nb_safe(p_base)
    nb_ours = _load_nb_safe(p_ours)
    nb_theirs = _load_nb_safe(p_theirs)

    # Stub shortcut: if one side is an empty/Colab stub and the other is populated, take the populated notebook
    if _is_stub_notebook(nb_ours) and not _is_stub_notebook(nb_theirs):
        p_ours.write_text(serialize_notebook(nb_theirs), encoding="utf-8")
        return 0
    if _is_stub_notebook(nb_theirs) and not _is_stub_notebook(nb_ours):
        p_ours.write_text(serialize_notebook(nb_ours), encoding="utf-8")
        return 0

    b_map, b_keys, o_map, o_keys, t_map, t_keys = _align_keys_by_content_if_disjoint(
        nb_base.get("cells", []), nb_ours.get("cells", []), nb_theirs.get("cells", [])
    )
    merged_keys = _merge_key_sequences(b_keys, o_keys, t_keys)

    merged_cells: list[dict[str, Any]] = []
    any_conflict = False

    for k in merged_keys:
        c_b = b_map.get(k)
        c_o = o_map.get(k)
        c_t = t_map.get(k)

        if c_o is not None and c_t is None:
            merged_cells.append(copy.deepcopy(c_o))
            continue
        if c_t is not None and c_o is None:
            merged_cells.append(copy.deepcopy(c_t))
            continue
        assert c_o is not None and c_t is not None

        src_b = _source_to_str(c_b.get("source", "")) if c_b else ""
        src_o = _source_to_str(c_o.get("source", ""))
        src_t = _source_to_str(c_t.get("source", ""))

        if src_o == src_t:
            chosen = copy.deepcopy(c_o)
            if chosen.get("cell_type") == "code" and not chosen.get("outputs") and c_t.get("outputs"):
                chosen["outputs"] = copy.deepcopy(c_t["outputs"])
                chosen["execution_count"] = c_t.get("execution_count")
            merged_cells.append(chosen)
        elif c_b is not None and src_t == src_b:
            merged_cells.append(copy.deepcopy(c_o))
        elif c_b is not None and src_o == src_b:
            merged_cells.append(copy.deepcopy(c_t))
        else:
            merged_txt, conflicted = _three_way_text_merge(src_b, src_o, src_t)
            chosen = copy.deepcopy(c_o)
            chosen["source"] = _str_to_source_lines(merged_txt)
            if chosen.get("cell_type") == "code":
                chosen["outputs"] = []
                chosen["execution_count"] = None
            merged_cells.append(chosen)
            if conflicted:
                any_conflict = True

    merged_nb = {
        "cells": merged_cells,
        "metadata": nb_ours.get("metadata") or nb_theirs.get("metadata") or {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    p_ours.write_text(serialize_notebook(merged_nb), encoding="utf-8")
    return 1 if any_conflict else 0


def cmd_diff(path_str: str) -> int:
    raw = Path(path_str).read_text(encoding="utf-8", errors="replace")
    try:
        nb = json.loads(raw)
    except Exception:
        sys.stdout.write(raw)
        return 0

    lines: list[str] = []
    for idx, cell in enumerate(nb.get("cells", [])):
        ctype = cell.get("cell_type", "unknown")
        cid = cell.get("id", f"idx-{idx}")
        has_out = " [has_outputs]" if cell.get("outputs") else ""
        lines.append(f"# %% [{ctype}] id={cid}{has_out}")
        lines.append(_source_to_str(cell.get("source", "")).rstrip("\n"))
        lines.append("")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def cmd_check(paths: list[str]) -> int:
    failed = False
    for p_str in paths:
        p = Path(p_str)
        if not p.exists():
            continue
        raw = p.read_text(encoding="utf-8", errors="replace")
        if CONFLICT_RE.search(raw):
            sys.stderr.write(f"[ipynb-check] ERROR: Git conflict markers detected in {p_str}\n")
            failed = True
            continue
        try:
            nb = json.loads(raw)
        except json.JSONDecodeError as exc:
            sys.stderr.write(f"[ipynb-check] ERROR: Invalid JSON in {p_str}: {exc}\n")
            failed = True
            continue
        if not isinstance(nb, dict) or not isinstance(nb.get("cells"), list) or int(nb.get("nbformat", 0)) < 4:
            sys.stderr.write(f"[ipynb-check] ERROR: Invalid nbformat v4 structure in {p_str}\n")
            failed = True
            continue
        for idx, cell in enumerate(nb["cells"]):
            src = _source_to_str(cell.get("source", ""))
            if CONFLICT_RE.search(src):
                cid = cell.get("id", f"#{idx}")
                sys.stderr.write(
                    f"[ipynb-check] ERROR: Unresolved conflict markers inside cell '{cid}' of {p_str}\n"
                )
                failed = True
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write(__doc__ or "")
        return 2
    sub = argv[1]
    if sub == "clean":
        return cmd_clean()
    if sub == "merge" and len(argv) == 5:
        return cmd_merge(argv[2], argv[3], argv[4])
    if sub == "diff" and len(argv) == 3:
        return cmd_diff(argv[2])
    if sub == "check":
        return cmd_check(argv[2:])
    sys.stderr.write(f"Unknown or malformed arguments: {argv[1:]}\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
