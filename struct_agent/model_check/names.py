"""
Object names and object lists in model-check messages and reports (MODEL_CHECK_PLAN.md §3.2).

Every object is named through ``ModelReadReport.format_object`` (ETABS "label at story (unique name N)", SAP2000
names as they are). Lists of objects are built here from structured (kind, ID) data, never from ``str()`` of a
Python list.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

from struct_core import ModelReadReport, object_kind_nouns

# Presentation only: the number of object names a message or a report cell shows before "and N more".
OBJECT_LIST_LIMIT = 10

_DIGITS = re.compile(r"(\d+)")


def natural_key(text: str) -> Tuple[Tuple[int, int, str], ...]:
    """Sort key in natural order: 'UDCON5' before 'UDCON10', 'D2' before 'D10'."""
    parts = _DIGITS.split(str(text))
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in parts if p)


def program_names(read_report: ModelReadReport, kind: str, obj_ids: Sequence[str]) -> List[str]:
    """The program names of ``obj_ids`` (duplicates removed), in natural order."""
    names = {read_report.format_object(kind, oid) for oid in obj_ids}
    return sorted(names, key=natural_key)


def name_list_text(names: Sequence[str], nouns: Optional[Tuple[str, str]] = None) -> str:
    """'frame 12', or '310 frames: 1, 2, ..., 10 and 300 more' (at most ``OBJECT_LIST_LIMIT`` names).

    Without ``nouns`` the names stand alone ('EQx, EQy'); a count is shown only when names are left out.
    """
    shown = ", ".join(names[:OBJECT_LIST_LIMIT])
    rest = len(names) - OBJECT_LIST_LIMIT
    tail = f" and {rest} more" if rest > 0 else ""
    if nouns is None:
        return f"{len(names)} items: {shown}{tail}" if rest > 0 else shown
    if len(names) == 1:
        return f"{nouns[0]} {shown}"
    return f"{len(names)} {nouns[1]}: {shown}{tail}"


def objects_by_kind(
    read_report: ModelReadReport, objects: Sequence[Tuple[str, str]]
) -> List[Tuple[str, List[str]]]:
    """(kind, program names in natural order) for each kind of ``objects``, kinds in order of first appearance."""
    ids_by_kind: Dict[str, List[str]] = {}
    for kind, oid in objects:
        ids_by_kind.setdefault(str(kind), []).append(str(oid))
    return [(kind, program_names(read_report, kind, ids)) for kind, ids in ids_by_kind.items()]


def kind_names_text(read_report: ModelReadReport, kind: str, obj_ids: Sequence[str]) -> str:
    """Objects of one kind for a message: 'frame B5 at Story3 (unique name 96)' or '3 frames: ...'."""
    return name_list_text(program_names(read_report, kind, obj_ids), object_kind_nouns(kind))
