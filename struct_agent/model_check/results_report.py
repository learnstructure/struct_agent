"""
The results part of the model check report (``RESULTS_QUESTIONS_PLAN.md`` R4): what was read from the program and
the run status of its cases. ``report.py`` renders it with the results checks RC01-RC06 (findings by severity,
not-checked entries, and the applied defaults), in Markdown and HTML.

Rows are built from structured data (:class:`struct_core.ResultsReadReport`); the reasons of what was not read are
:meth:`struct_core.ResultsNotRead.reason`. Case and combination names are the program's.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

from struct_core import ModelCheckReport, ResultsReadReport

from .names import natural_key

_NOT_READ_NOUNS: Dict[str, str] = {
    "analysis_case": "Case",
    "combination": "Combination",
    "story_drifts": "Story drifts",
    "story_forces": "Story forces",
    "max_avg_drifts": "Edge drifts",
    "concrete_design": "Concrete design",
}


@dataclass(frozen=True)
class ResultsPart:
    """The results read from the program and the results checks run on them (``check_results``)."""

    results: ResultsReadReport
    checks: ModelCheckReport


def results_metadata(rr: ResultsReadReport) -> List[Tuple[str, str]]:
    locked = ("Yes (the results are current)" if rr.model_locked
              else "No (no results were read: CSI documents current results only for a locked model)")
    return [
        ("Program", rr.program),
        ("Version", rr.version if rr.version else "Not reported"),
        ("Units", rr.units),
        ("Read Time", rr.read_time),
        ("Model Locked", locked),
        ("Concrete Design Code", rr.concrete_design_code if rr.concrete_design_code else "Not read"),
    ]


def case_status_rows(rr: ResultsReadReport) -> List[Dict[str, str]]:
    """One row per analysis case: type, run status, and whether its results were read."""
    not_read = {e.name for e in rr.not_read if e.item == "analysis_case"}
    return [{"name": s.name, "case_type": s.case_type, "status": s.status.replace("_", " "),
             "read": "yes" if rr.model_locked and s.status == "finished" and s.name not in not_read else "no"}
            for s in rr.case_status]


def combination_names(rr: ResultsReadReport) -> Tuple[List[str], List[str]]:
    """(combinations whose results were read, combinations whose results were not), in natural order."""
    not_read = {e.name for e in rr.not_read if e.item == "combination"}
    read = [c.name for c in rr.combinations if rr.model_locked and c.name not in not_read]
    other = [c.name for c in rr.combinations if c.name not in read]
    return sorted(read, key=natural_key), sorted(other, key=natural_key)


def not_read_rows(rr: ResultsReadReport) -> List[Dict[str, object]]:
    """One row per entry not read, with its reason (each reason names its case or combination)."""
    return [{"title": f"{_NOT_READ_NOUNS[e.item]}: {e.name}", "objects": "", "appendix": None, "text": e.reason()}
            for e in rr.not_read]
