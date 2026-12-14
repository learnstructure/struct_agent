"""
Pairs of stored response spectrum cases for the 100%-30% combination of ASCE 7-22 §12.5.1.2(a) (p. 122): one 'X' and
one 'Y' ``ResponseSpectrumAnalysis`` case that name each other (``paired_case_id``) and run together.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple


def resolve_pair_request(model: Any, cid: str, existing: Optional[Any], paired_case_id: Optional[str]) -> Optional[str]:
    """The ``paired_case_id`` the defined case stores: the stored pairing of a redefined case when None is given,
    else the named case, which must be a stored ResponseSpectrumAnalysis case not paired with another case, on a 3D
    model (ASCE 7-22 §12.5.1.2(a): one 'X' and one 'Y' case)."""
    from struct_core import ResponseSpectrumAnalysis
    from struct_load import detect_model_dimensionality

    kept = None if existing is None else existing.paired_case_id  # existing: a stored RSA case
    if paired_case_id is None:
        return kept
    if not isinstance(paired_case_id, str) or not paired_case_id.strip():
        raise ValueError(f"paired_case_id must be a non-empty string or None, got {paired_case_id!r}.")
    pid = paired_case_id.strip()
    if pid == cid:
        raise ValueError(f"paired_case_id {pid!r} cannot equal case_id.")
    if kept is not None and kept != pid:
        raise ValueError(
            f"RSA case {cid!r} is paired with {kept!r}; delete {kept!r} to unpair it before pairing it with {pid!r}."
        )
    partner = next((ac for ac in model.analysis_cases if str(ac.id) == pid), None)
    if partner is None:
        raise ValueError(f"paired_case_id {pid!r} names no analysis case (defined: "
                         f"{sorted(str(ac.id) for ac in model.analysis_cases) or 'none'}).")
    if not isinstance(partner, ResponseSpectrumAnalysis):
        raise ValueError(f"paired_case_id {pid!r} is a {type(partner).__name__}, not a ResponseSpectrumAnalysis case.")
    if partner.paired_case_id is not None and str(partner.paired_case_id) != cid:
        raise ValueError(f"RSA case {pid!r} is already paired with {partner.paired_case_id!r}.")
    if detect_model_dimensionality(model) == "2d":
        raise ValueError("Paired X and Y RSA cases require a 3D model (2D models lie in the X-Y plane).")
    return pid


def check_pair_directions(case: Any, partner: Any) -> None:
    if {case.direction, partner.direction} != {"X", "Y"}:
        raise ValueError(
            f"Paired RSA cases must be one 'X' and one 'Y' case (ASCE 7-22 §12.5.1.2(a)); {case.id!r} has direction "
            f"{case.direction!r} and {partner.id!r} has direction {partner.direction!r}."
        )


def link_partner(cases: List[Any], rsa_case: Any, messages: List[str]) -> None:
    """Make the partner of the defined ``rsa_case`` in ``cases`` name it back (ASCE 7-22 §12.5.1.2(a)); a message
    when the two differ in a setting the paired run needs equal (the run refuses until they match)."""
    if rsa_case.paired_case_id is None:
        return
    cid = str(rsa_case.id)
    p_idx = next(i for i, ac in enumerate(cases) if str(ac.id) == rsa_case.paired_case_id)
    cases[p_idx] = cases[p_idx].model_copy(update={"paired_case_id": cid})
    try:
        validate_rsa_pair(rsa_case, cases[p_idx], criteria=None, units=None)
    except ValueError as exc:
        messages.append(
            f"{exc} The paired run of {cid!r} and {rsa_case.paired_case_id!r} is refused until they match: "
            f"redefine {rsa_case.paired_case_id!r} with the same settings."
        )


def _pairs_close(a: Any, b: Any, *, rel_tol: float = 1e-9, abs_tol: float = 1e-12) -> bool:
    if a is None or b is None or len(a) != len(b):
        return False
    return all(
        math.isclose(float(t1), float(t2), rel_tol=rel_tol, abs_tol=abs_tol)
        and math.isclose(float(s1), float(s2), rel_tol=rel_tol, abs_tol=abs_tol)
        for (t1, s1), (t2, s2) in zip(a, b)
    )


def _diaphragm_ax_equal(ax_a: Dict[str, float], ax_b: Dict[str, float]) -> bool:
    if set(ax_a) != set(ax_b):
        return False
    return all(math.isclose(float(ax_a[k]), float(ax_b[k]), rel_tol=1e-9, abs_tol=1e-12) for k in ax_a)


def validate_rsa_pair(case_a: Any, case_b: Any, *, criteria: Any, units: Any) -> Tuple[Any, Any]:
    """Verify two stored ``ResponseSpectrumAnalysis`` cases form a valid orthogonal X+Y pair; return ``(case_x, case_y)``."""
    dirs = {case_a.direction, case_b.direction}
    if dirs != {"X", "Y"}:
        raise ValueError(
            f"paired_case_id requires one 'X' and one 'Y' ResponseSpectrumAnalysis case; got "
            f"{case_a.id!r} (direction={case_a.direction!r}) and {case_b.id!r} (direction={case_b.direction!r})."
        )
    case_x, case_y = (case_a, case_b) if case_a.direction == "X" else (case_b, case_a)
    for field in ("spectrum", "design_level", "modal_case_id", "cracked_sections"):
        if getattr(case_x, field) != getattr(case_y, field):
            raise ValueError(
                f"Paired RSA cases {case_x.id!r} and {case_y.id!r} differ in {field}: "
                f"{getattr(case_x, field)!r} vs {getattr(case_y, field)!r}."
            )
    if case_x.combination.strip().upper() != case_y.combination.strip().upper():
        raise ValueError(
            f"Paired RSA cases {case_x.id!r} and {case_y.id!r} differ in combination: "
            f"{case_x.combination!r} vs {case_y.combination!r}."
        )
    if not math.isclose(float(case_x.damping_ratio), float(case_y.damping_ratio), rel_tol=1e-9, abs_tol=1e-12):
        raise ValueError(
            f"Paired RSA cases {case_x.id!r} and {case_y.id!r} differ in damping_ratio: "
            f"{case_x.damping_ratio:g} vs {case_y.damping_ratio:g}."
        )
    if not math.isclose(float(case_x.eccentricity_ratio), float(case_y.eccentricity_ratio), rel_tol=1e-9, abs_tol=1e-12):
        raise ValueError(
            f"Paired RSA cases {case_x.id!r} and {case_y.id!r} differ in eccentricity_ratio: "
            f"{case_x.eccentricity_ratio:g} vs {case_y.eccentricity_ratio:g}."
        )
    if not _diaphragm_ax_equal(dict(case_x.diaphragm_ax), dict(case_y.diaphragm_ax)):
        raise ValueError(
            f"Paired RSA cases {case_x.id!r} and {case_y.id!r} differ in diaphragm_ax: "
            f"{dict(case_x.diaphragm_ax)} vs {dict(case_y.diaphragm_ax)}."
        )
    if case_x.spectrum == "user" and not _pairs_close(case_x.spectrum_points, case_y.spectrum_points):
        raise ValueError(f"Paired RSA cases {case_x.id!r} and {case_y.id!r} differ in spectrum_points.")
    if not math.isclose(float(case_x.spectrum_scale), float(case_y.spectrum_scale), rel_tol=1e-9, abs_tol=1e-12):
        raise ValueError(
            f"Paired RSA cases {case_x.id!r} and {case_y.id!r} differ in spectrum_scale: "
            f"{case_x.spectrum_scale:g} vs {case_y.spectrum_scale:g}."
        )
    return case_x, case_y
