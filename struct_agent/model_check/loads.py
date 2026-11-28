"""
Deterministic model checks MC05 and MC07 (self-weight patterns and recognized load pattern program types).
"""

from __future__ import annotations

from typing import List, Tuple

from struct_core import ModelCheckFinding, ModelReadReport, NotChecked, Project
from struct_link.backends.csi.mapping import load_type_from_csi

from .common import _ZERO_TOL, _dropped_by_kinds, _format_dropped_sample


def check_mc05(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC05 — Self-weight load patterns, from ``read_report.inventory.load_patterns`` as the program states them.

    - Warning if no load pattern carries self-weight (``self_weight_multiplier != 0``).
    - Error if more than one load pattern carries self-weight (counted more than once in combinations that include
      multiple self-weight patterns).
    """
    # ASCE 7-22 §2.3 (p. 7; PDF p. 68) and §3.1.1 (p. 11; PDF p. 72): dead load D includes the weight of all materials
    # of construction incorporated into the building.
    del project  # MC05 evaluates the program-stated load-pattern inventory directly.
    dropped = read_report.dropped_items
    dropped_lp = _dropped_by_kinds(dropped, ("load_pattern",))
    inv_patterns = read_report.inventory.load_patterns
    sw_patterns = [lp for lp in inv_patterns if abs(float(lp.self_weight_multiplier)) > _ZERO_TOL]

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []

    if len(sw_patterns) > 1:
        names = ", ".join(f"'{lp.name}' ({lp.self_weight_multiplier:g})" for lp in sw_patterns)
        findings.append(
            ModelCheckFinding(
                check_id="MC05",
                severity="error",
                objects=[("load_pattern", lp.name) for lp in sw_patterns],
                clause="ASCE 7-22 §2.3, §3.1.1",
                message=(
                    f"More than one load pattern carries self-weight ({names}); self-weight is counted more than "
                    "once in any load combination that includes more than one of them."
                ),
            )
        )
        if dropped_lp:
            sample = _format_dropped_sample(dropped_lp)
            not_checked.append(
                NotChecked(
                    item="MC05 (dropped load patterns)",
                    reason=f"Additional load pattern(s) were dropped on import and not checked ({sample}).",
                )
            )
        return findings, not_checked

    if dropped_lp:
        sample = _format_dropped_sample(dropped_lp)
        not_checked.append(
            NotChecked(
                item="MC05",
                reason=(
                    "Load pattern(s) were dropped on import, so self-weight pattern coverage cannot be verified "
                    f"({sample})."
                ),
            )
        )
        return [], not_checked

    if not sw_patterns:
        findings.append(
            ModelCheckFinding(
                check_id="MC05",
                severity="warning",
                objects=[],
                clause="ASCE 7-22 §2.3, §3.1.1",
                message="No load pattern carries self-weight (self_weight_multiplier != 0).",
            )
        )

    return findings, not_checked


def check_mc07(
    project: Project,
    read_report: ModelReadReport,
) -> Tuple[List[ModelCheckFinding], List[NotChecked]]:
    """
    MC07 — Unrecognized load pattern program types in ``read_report.inventory.load_patterns``.

    Checks ``load_type_from_csi(lp.program_type)`` for each load pattern stated in the CSI program. Unrecognized
    or blank program types cannot be mapped to an ASCE 7-22 §2.3.1 load type (D, L, Lr, S, W, E) for load
    combinations and are imported as ``'other'``.
    """
    # ASCE 7-22 §2.3.1 (p. 7; PDF p. 68): strength design load combinations pair dead (D), live (L), roof live
    # (Lr), snow (S), wind (W), and earthquake (E) loads by load type.
    del project  # MC07 inspects CSI-stated program_type directly from read_report.inventory.load_patterns.
    dropped = read_report.dropped_items
    dropped_lp = _dropped_by_kinds(dropped, ("load_pattern",))
    inv_patterns = read_report.inventory.load_patterns

    findings: List[ModelCheckFinding] = []
    not_checked: List[NotChecked] = []

    if dropped_lp:
        sample = _format_dropped_sample(dropped_lp)
        if not inv_patterns:
            return (
                [],
                [
                    NotChecked(
                        item="MC07",
                        reason=(
                            "Load pattern(s) were dropped on import and none appear in the inventory, so program load "
                            f"types were not checked ({sample})."
                        ),
                    )
                ],
            )
        not_checked.append(
            NotChecked(
                item="MC07 (dropped load patterns)",
                reason=f"Dropped load pattern(s) were not checked for program type ({sample}).",
            )
        )

    for lp in inv_patterns:
        raw_type = lp.program_type
        if raw_type is None or not str(raw_type).strip():
            findings.append(
                ModelCheckFinding(
                    check_id="MC07",
                    severity="warning",
                    objects=[("load_pattern", lp.name)],
                    clause="ASCE 7-22 §2.3.1",
                    message=(
                        f"Load pattern '{lp.name}' states no CSI program load type (blank/omitted), so it cannot "
                        "be mapped to an ASCE 7-22 load type for combinations (imported as 'other')."
                    ),
                )
            )
            continue
        _mapped, recognized = load_type_from_csi(raw_type)
        if not recognized:
            findings.append(
                ModelCheckFinding(
                    check_id="MC07",
                    severity="warning",
                    objects=[("load_pattern", lp.name)],
                    clause="ASCE 7-22 §2.3.1",
                    message=(
                        f"Load pattern '{lp.name}' has unrecognized CSI program type {raw_type!r}, which does not "
                        "map to a standard ASCE 7-22 load type for combinations (imported as 'other')."
                    ),
                )
            )

    return findings, not_checked
