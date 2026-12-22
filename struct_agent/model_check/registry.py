"""
Registry and runner for deterministic model checks MC01–MC11.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence

from struct_core import AppliedDefault, ModelCheckFinding, ModelCheckReport, ModelReadReport, NotChecked, Project

from .combinations import check_mc08
from .common import CheckSpec, _dropped_by_kinds
from .joints import check_mc01, check_mc02, check_mc03, check_mc04
from .loads import check_mc05, check_mc07
from .mass import check_mc06
from .seismic_definitions import check_mc11
from .stiffness import check_mc09, check_mc10

CHECK_REGISTRY: Dict[str, CheckSpec] = {
    "MC01": CheckSpec(
        check_id="MC01",
        title="Model integrity",
        basis="Model consistency (struct_core.validate_structural_model)",
        func=check_mc01,
    ),
    "MC02": CheckSpec(
        check_id="MC02",
        title="Coincident unconnected joints",
        basis="Modeling error (members meant to meet do not)",
        func=check_mc02,
    ),
    "MC03": CheckSpec(
        check_id="MC03",
        title="Unconnected orphan joints",
        basis="Modeling error (joint with no element, support, or mass)",
        func=check_mc03,
    ),
    "MC04": CheckSpec(
        check_id="MC04",
        title="Support restraints",
        basis="Structural stability (global translational restraints UX, UY, UZ)",
        func=check_mc04,
    ),
    "MC05": CheckSpec(
        check_id="MC05",
        title="Self-weight load patterns",
        basis="ASCE 7-22 §2.3, §3.1.1 (dead load D)",
        func=check_mc05,
    ),
    "MC06": CheckSpec(
        check_id="MC06",
        title="Mass source definition",
        basis="ASCE 7-22 §12.7.2 (effective seismic weight W)",
        func=check_mc06,
    ),
    "MC07": CheckSpec(
        check_id="MC07",
        title="Recognized load pattern types",
        basis="ASCE 7-22 §2.3.1 (program load pattern types map to D, L, Lr, S, W, E)",
        func=check_mc07,
    ),
    "MC08": CheckSpec(
        check_id="MC08",
        title="ASCE 7-22 load combinations",
        basis="ASCE 7-22 §2.3.1, §2.3.6, §12.4.2 (strength combinations)",
        func=check_mc08,
    ),
    "MC09": CheckSpec(
        check_id="MC09",
        title="Concrete frame cracked-section stiffness",
        basis="ASCE 7-22 §12.7.3; ACI 318-25 §6.6.3.1.1 / Table 6.6.3.1.1(a)",
        func=check_mc09,
    ),
    "MC10": CheckSpec(
        check_id="MC10",
        title="Rigid diaphragm assumption",
        basis="ASCE 7-22 §12.3.1.2, Table 12.3-1",
        func=check_mc10,
    ),
    "MC11": CheckSpec(
        check_id="MC11",
        title="Seismic definitions and the project criteria",
        basis="D27 decision 2: each ELF pattern, design spectrum function, and design-level response spectrum case "
              "holds its own parameters; ASCE 7-22 §11.4, §12.2.1 (project criteria)",
        func=check_mc11,
    ),
}


def run_checks(
    project: Project,
    read_report: ModelReadReport,
    *,
    check_ids: Optional[Sequence[str]] = None,
    coincident_tolerance: Optional[float] = None,
    combination_factor_tolerance: Optional[float] = None,
    defaults_applied: Optional[List[AppliedDefault]] = None,
) -> ModelCheckReport:
    """
    Run registered deterministic model checks (all checks when ``check_ids`` is ``None``) and return a
    :class:`struct_core.ModelCheckReport`.
    """
    if check_ids is None:
        selected_ids = list(CHECK_REGISTRY.keys())
    else:
        selected_ids = [str(cid).strip().upper() for cid in check_ids]
        unknown = [cid for cid in selected_ids if cid not in CHECK_REGISTRY]
        if unknown:
            raise ValueError(
                f"Unknown model check ID(s): {unknown}. Available checks: {list(CHECK_REGISTRY.keys())}."
            )

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []
    applied_local: List[AppliedDefault] = []
    for cid in selected_ids:
        spec = CHECK_REGISTRY[cid]
        if cid == "MC02":
            c_findings, c_not_checked = check_mc02(
                project,
                read_report,
                coincident_tolerance=coincident_tolerance,
                defaults_applied=applied_local,
            )
        elif cid == "MC08":
            c_findings, c_not_checked = check_mc08(
                project,
                read_report,
                combination_factor_tolerance=combination_factor_tolerance,
                defaults_applied=applied_local,
            )
        else:
            c_findings, c_not_checked = spec.func(project, read_report)
        findings.extend(c_findings)
        not_checked.extend(c_not_checked)

    if defaults_applied is not None:
        defaults_applied.extend(applied_local)

    for item in _dropped_by_kinds(read_report.dropped_items, ("unclassified",)):
        not_checked.append(
            NotChecked(
                item=f"Unclassified table ({item.label})",
                reason=(
                    f"'{item.label}' was not read and is not classified, so the checks may miss data it holds "
                    f"({item.reason})."
                ),
            )
        )

    return ModelCheckReport(
        read_report=read_report,
        findings=findings,
        not_checked=not_checked,
        defaults_applied=applied_local,
    )
