"""
Deterministic model check MC11: the seismic definitions whose parameters differ from ``Project.seismic_criteria``
(D27 decision 2).

Each ELF load pattern, ASCE 7-22 two-period design spectrum function, and design-level response spectrum case holds
its own parameters; ``struct_core.seismic_definition_differences`` lists every field that differs from the project
criteria. The criteria govern the design (system limits, Chapter 18 frame type, rho, E_v, allowable drift), so
``run_design`` refuses a design whose combinations include such a case; MC11 reports them before that.
"""

from __future__ import annotations

from typing import List, Tuple

from struct_core import ModelCheckFinding, ModelReadReport, NotChecked, Project

_KIND_OBJECT = {"elf_pattern": "load_pattern", "spectrum_function": "spectrum_function",
                "response_spectrum_case": "analysis_case"}


def check_mc11(project: Project, read_report: ModelReadReport) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """MC11 — one warning per seismic definition whose parameters differ from the project criteria, naming each
    field with the definition value and the criteria value."""
    from struct_core import seismic_definition_differences

    rows = seismic_definition_differences(project)
    by_def: dict = {}
    for r in rows:
        by_def.setdefault((r.definition_kind, r.definition_id), []).append(r)
    findings: List[ModelCheckFinding] = []
    for (kind, def_id), items in by_def.items():
        fields = "; ".join(f"{r.field} = {r.definition_value!r} (criteria {r.criteria_field} = {r.criteria_value!r})"
                           for r in items)
        findings.append(ModelCheckFinding(
            check_id="MC11",
            severity="warning",
            objects=[(_KIND_OBJECT[kind], def_id)],
            clause="ASCE 7-22 §11.4, §12.2.1, Table 12.2-1 (project seismic criteria)",
            message=(f"{kind.replace('_', ' ')} {def_id!r} differs from Project.seismic_criteria: {fields}. "
                     "run_design refuses a design whose combinations include this case."),
        ))
    return findings, []
