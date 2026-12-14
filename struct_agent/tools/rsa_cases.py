"""
Response spectrum analysis case definition and stored/paired run resolution helpers.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from .. import defaults
from .analysis_cases import _require_project_and_case_id
from .base import AgentError, ToolResult


def normalize_spectrum_points(points: Any) -> List[Tuple[float, float]]:
    """Validate and normalize tabulated ``(period [s], Sa [g])`` pairs into a list of 2-tuples."""
    if isinstance(points, dict) and "T" in points and "Sa" in points:
        ts, sas = points["T"], points["Sa"]
        if not isinstance(ts, (list, tuple)) or not isinstance(sas, (list, tuple)) or len(ts) != len(sas):
            raise ValueError("spectrum_points dict with 'T' and 'Sa' must hold equal-length lists.")
        raw_pairs = list(zip(ts, sas))
    elif isinstance(points, (list, tuple)):
        raw_pairs = list(points)
    else:
        raise ValueError(
            "spectrum_points must be a non-empty list of [period, Sa] pairs (or {'T': [...], 'Sa': [...]})."
        )
    if not raw_pairs:
        raise ValueError("spectrum_points must hold at least one [period, Sa] point.")
    cleaned: List[Tuple[float, float]] = []
    for entry in raw_pairs:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise ValueError(f"Each spectrum_points entry must be a [period, Sa] pair, got {entry!r}.")
        try:
            t_val, sa_val = float(entry[0]), float(entry[1])
        except (TypeError, ValueError):
            raise ValueError(f"spectrum_points entry ({entry[0]!r}, {entry[1]!r}) must contain numbers.") from None
        if not (math.isfinite(t_val) and math.isfinite(sa_val)) or t_val < 0.0 or sa_val < 0.0:
            raise ValueError(
                f"spectrum_points entry ({entry[0]!r}, {entry[1]!r}): period and acceleration must be finite and "
                "zero or positive (CSI Analysis Reference Manual §20.3)."
            )
        if cleaned and t_val <= cleaned[-1][0]:
            raise ValueError(
                f"spectrum_points periods must increase (CSI Analysis Reference Manual §18.10); "
                f"{t_val!r} follows {cleaned[-1][0]!r}."
            )
        cleaned.append((t_val, sa_val))
    return cleaned


def validate_diaphragm_ax_input(
    model: Any,
    diaphragm_ax: Optional[Dict[str, float]],
    *,
    eccentricity_ratio: float,
    z_diaphs: List[Any],
    rsa_messages: List[str],
    context: str,
) -> Dict[str, float]:
    """Validate or default ``diaphragm_ax`` for an RSA case with ``eccentricity_ratio``."""
    if eccentricity_ratio == 0.0:
        if diaphragm_ax:
            raise ValueError("diaphragm_ax requires eccentricity_ratio > 0.")
        return {}
    if diaphragm_ax is None:
        eff_ax = {str(d.id): 1.0 for d in z_diaphs}
        rsa_messages.append(
            f"{context}: diaphragm_ax was omitted, so Ax = 1.0 (unamplified; ASCE 7-22 §12.8.4.3 torsional "
            "amplification was not applied) was set for all rigid axis='Z' diaphragms."
        )
        return eff_ax
    if not isinstance(diaphragm_ax, dict):
        raise ValueError(f"diaphragm_ax must be a mapping of diaphragm ID to Ax in [1.0, 3.0], got {diaphragm_ax!r}.")
    cleaned: Dict[str, float] = {}
    for k, v in diaphragm_ax.items():
        if not isinstance(k, str) or not k.strip():
            raise ValueError(f"diaphragm_ax keys must be non-empty strings, got {k!r}.")
        try:
            fv = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"diaphragm_ax[{k!r}] must be a number in [1.0, 3.0], got {v!r}.") from None
        if not math.isfinite(fv) or fv < 1.0 or fv > 3.0:
            raise ValueError(
                f"diaphragm_ax[{k!r}] must be finite and in [1.0, 3.0] per ASCE 7-22 §12.8.4.3, got {v!r}."
            )
        cleaned[k.strip()] = fv
    z_ids = [str(d.id) for d in z_diaphs]
    unknown = sorted(set(cleaned) - set(z_ids))
    if unknown:
        raise ValueError(
            f"diaphragm_ax names unknown or non-rigid-Z diaphragm(s) {unknown} (rigid axis='Z' diaphragms: {z_ids})."
        )
    missing = [did for did in z_ids if did not in cleaned]
    if missing:
        raise ValueError(
            f"diaphragm_ax is missing rigid axis='Z' diaphragm(s) {missing} (write 1.0 explicitly where Ax "
            "amplification is not required)."
        )
    return cleaned


def _resolve_rsa_combo_and_damping(
    cid: str,
    *,
    combination: Optional[str],
    damping_ratio: Optional[float],
    applied_defaults: List[Any],
    overridden: set,
) -> Tuple[str, float]:
    from structdyn.mdf.analytical_methods.response_spectrum_analysis import validate_modal_damping

    if combination is None:
        eff_combo = str(defaults.MODAL_COMBINATION.value)
        applied_defaults.append(defaults.MODAL_COMBINATION.record(cid))
    else:
        if not isinstance(combination, str) or combination.strip().upper() not in ("CQC", "SRSS", "ABS"):
            raise ValueError(f"combination must be 'CQC', 'SRSS', or 'ABS', got {combination!r}.")
        eff_combo = combination.strip().upper()
        overridden.add((defaults.MODAL_COMBINATION.name, cid))

    if damping_ratio is None:
        eff_damp = float(defaults.MODAL_DAMPING_RATIO.value)
        applied_defaults.append(defaults.MODAL_DAMPING_RATIO.record(cid))
    else:
        try:
            damp_f = float(damping_ratio)
        except (TypeError, ValueError):
            raise ValueError(
                f"damping_ratio must be a finite number in [0.0, 1.0) (ASCE 7-22 §12.9.1.3), got {damping_ratio!r}."
            ) from None
        if not math.isfinite(damp_f) or not (0.0 <= damp_f < 1.0):
            raise ValueError(
                f"damping_ratio must be finite and in [0.0, 1.0) (ASCE 7-22 §12.9.1.3), got {damping_ratio!r}."
            )
        eff_damp = float(validate_modal_damping(damp_f, None))
        overridden.add((defaults.MODAL_DAMPING_RATIO.name, cid))
    return eff_combo, eff_damp


def _resolve_rsa_torsion_def(
    model: Any,
    cid: str,
    *,
    is_2d: bool,
    dir_norm: str,
    eccentricity_ratio: Optional[float],
    diaphragm_ax: Optional[Dict[str, float]],
    applied_defaults: List[Any],
    overridden: set,
    messages: List[str],
) -> Tuple[float, Dict[str, float]]:
    from .generated_loads import rigid_z_diaphragms
    from .loads import _NO_RIGID_DIAPHRAGM_TORSION_MESSAGE

    z_diaphs = rigid_z_diaphragms(model)
    if eccentricity_ratio is None:
        if not is_2d and dir_norm in ("X", "Y") and z_diaphs:
            eff_ecc = float(defaults.ECCENTRICITY_RATIO.value)
            applied_defaults.append(defaults.ECCENTRICITY_RATIO.record(cid))
        else:
            eff_ecc = 0.0
            overridden.add((defaults.ECCENTRICITY_RATIO.name, cid))
            messages.append(
                _NO_RIGID_DIAPHRAGM_TORSION_MESSAGE
                if not z_diaphs
                else "Accidental torsion (ASCE 7-22 §12.8.4.2 / §12.9.1.5) was not applied because vertical excitation has no horizontal accidental torsion."
            )
    else:
        try:
            eff_ecc = float(eccentricity_ratio)
        except (TypeError, ValueError):
            raise ValueError(
                f"eccentricity_ratio must be a finite number in [0.0, 0.15] (ASCE 7-22 §12.8.4.2), got {eccentricity_ratio!r}."
            ) from None
        if not math.isfinite(eff_ecc) or eff_ecc < 0.0 or eff_ecc > 0.15:
            raise ValueError(
                f"eccentricity_ratio must be finite and in [0.0, 0.15] (ASCE 7-22 §12.8.4.2 / §12.8.4.3), got {eccentricity_ratio!r}."
            )
        if eff_ecc > 0.0 and (is_2d or dir_norm == "Z" or not z_diaphs):
            raise ValueError(
                f"eccentricity_ratio={eff_ecc:g} cannot be applied (ASCE 7-22 §12.8.4.2 / §12.9.1.5 require horizontal "
                "excitation on a 3D model with rigid axis='Z' diaphragms)."
            )
        overridden.add((defaults.ECCENTRICITY_RATIO.name, cid))
    eff_ax = validate_diaphragm_ax_input(
        model, diaphragm_ax, eccentricity_ratio=eff_ecc, z_diaphs=z_diaphs,
        rsa_messages=messages, context=f"RSA case {cid!r}",
    )
    return eff_ecc, eff_ax


def _resolve_rsa_definition_options(
    model: Any,
    cid: str,
    *,
    direction: str,
    spectrum: str,
    modal_case_id: Optional[str],
    combination: Optional[str],
    damping_ratio: Optional[float],
    eccentricity_ratio: Optional[float],
    diaphragm_ax: Optional[Dict[str, float]],
    cracked_sections: bool,
) -> Dict[str, Any]:
    """Validate and resolve direction, spectrum, modal case, combination, damping, and torsion for RSA definition."""
    from struct_core import ModalAnalysis
    from struct_load import detect_model_dimensionality

    if not isinstance(direction, str) or not direction.strip():
        raise ValueError(f"direction must be 'X', 'Y', or 'Z', got {direction!r}.")
    dir_norm = direction.strip().upper()
    if dir_norm in ("BOTH", "XY", "BIDIRECTIONAL"):
        raise ValueError(
            "A stored ResponseSpectrumAnalysis case holds a single direction ('X', 'Y', or 'Z'). Define one 'X' case "
            "and one 'Y' case, then run them together with run_response_spectrum(analysis_case_id=<X>, paired_case_id=<Y>)."
        )
    if dir_norm not in ("X", "Y", "Z"):
        raise ValueError(f"direction must be 'X', 'Y', or 'Z', got {direction!r}.")
    is_2d = detect_model_dimensionality(model) == "2d"
    if is_2d and dir_norm == "Z":
        raise ValueError("direction='Z' is out of plane for a 2D model (2D models lie in the X-Y plane).")
    if not isinstance(spectrum, str) or spectrum.strip().lower() not in ("design", "user"):
        raise ValueError(f"spectrum must be 'design' or 'user', got {spectrum!r}.")
    spec_norm = spectrum.strip().lower()
    if not isinstance(cracked_sections, bool):
        raise ValueError(f"cracked_sections must be a boolean, got {cracked_sections!r}.")

    eff_modal_id: Optional[str] = None
    if modal_case_id is not None:
        if not isinstance(modal_case_id, str) or not modal_case_id.strip():
            raise ValueError(f"modal_case_id must be a non-empty string or None, got {modal_case_id!r}.")
        eff_modal_id = modal_case_id.strip()
        ac_by_id = {str(ac.id): ac for ac in (getattr(model, "analysis_cases", None) or [])}
        if eff_modal_id not in ac_by_id:
            raise ValueError(
                f"modal_case_id {eff_modal_id!r} references unknown analysis case (defined: {sorted(ac_by_id) or 'none'})."
            )
        if not isinstance(ac_by_id[eff_modal_id], ModalAnalysis):
            raise ValueError(
                f"modal_case_id {eff_modal_id!r} references {type(ac_by_id[eff_modal_id]).__name__}, not a ModalAnalysis case."
            )

    applied_defaults: List[Any] = []
    overridden: set = set()
    messages: List[str] = []
    eff_combo, eff_damp = _resolve_rsa_combo_and_damping(
        cid, combination=combination, damping_ratio=damping_ratio,
        applied_defaults=applied_defaults, overridden=overridden,
    )
    eff_ecc, eff_ax = _resolve_rsa_torsion_def(
        model, cid, is_2d=is_2d, dir_norm=dir_norm, eccentricity_ratio=eccentricity_ratio,
        diaphragm_ax=diaphragm_ax, applied_defaults=applied_defaults, overridden=overridden, messages=messages,
    )
    return {
        "direction": dir_norm,
        "spectrum": spec_norm,
        "modal_case_id": eff_modal_id,
        "combination": eff_combo,
        "damping_ratio": eff_damp,
        "eccentricity_ratio": eff_ecc,
        "diaphragm_ax": eff_ax,
        "applied_defaults": applied_defaults,
        "overridden": overridden,
        "messages": messages,
    }


def _resolve_rsa_definition_spectrum(
    project: Any,
    cid: str,
    *,
    dir_norm: str,
    spec_norm: str,
    design_level: Optional[bool],
    spectrum_points: Any,
    spectrum_scale: float,
) -> Tuple[bool, Optional[List[Tuple[float, float]]], float]:
    """Validate spectrum points, design_level, Project.seismic_criteria, and compute scale_factor."""
    from struct_core import parse_units
    from struct_load import check_rsa_design_scale_factor, criteria_system

    if design_level is not None and not isinstance(design_level, bool):
        raise ValueError(f"design_level must be a boolean or None, got {design_level!r}.")
    if spec_norm == "design":
        if design_level is False:
            raise ValueError(
                "spectrum='design' is always design-level (divided by R/I_e, ASCE 7-22 §12.9.1.2); "
                "design_level cannot be False."
            )
        if spectrum_points is not None:
            raise ValueError("spectrum='design' excludes spectrum_points; use spectrum='user' for tabulated points.")
        eff_design_level = True
        eff_points: Optional[List[Tuple[float, float]]] = None
    else:
        if spectrum_points is None:
            raise ValueError("spectrum='user' requires spectrum_points (a non-empty list of [period, Sa] pairs).")
        eff_points = normalize_spectrum_points(spectrum_points)
        eff_design_level = False if design_level is None else bool(design_level)

    try:
        sf_mult = float(spectrum_scale)
    except (TypeError, ValueError):
        raise ValueError(f"spectrum_scale must be a positive finite number, got {spectrum_scale!r}.") from None
    if not math.isfinite(sf_mult) or sf_mult <= 0.0:
        raise ValueError(f"spectrum_scale must be positive and finite, got {spectrum_scale!r}.")

    parsed_u = parse_units(project.metadata.units)
    g = float(parsed_u.gravity_acceleration)
    criteria = getattr(project, "seismic_criteria", None)
    if eff_design_level:
        if criteria is None:
            raise ValueError(
                "Project.seismic_criteria is not set; call set_seismic_criteria before defining a design-spectrum "
                "or design-level response spectrum case (ASCE 7-22 §11.4, §12.2.1)."
            )
        if spec_norm == "design" and criteria.site is None:
            raise ValueError(
                "An ASCE 7 design spectrum requires site accelerations sds and sd1 (ASCE 7-22 §11.4.4); "
                "Project.seismic_criteria has no site values, so call set_seismic_criteria with sds and sd1."
            )
        dir_low = dir_norm.lower()
        if dir_low not in ("x", "y"):
            raise ValueError(
                f"Design-level RSA requires a horizontal direction ('X' or 'Y'), got {dir_norm!r} "
                "(ASCE 7-22 §12.2.2, §12.9.1.2)."
            )
        sys_d = criteria_system(criteria, dir_low)
        if not sys_d.has_system or sys_d.r_factor is None:
            raise ValueError(
                f"Direction '{dir_low}' on Project.seismic_criteria has no seismic force-resisting system; "
                "design-level RSA requires R (ASCE 7-22 §12.2.1, Table 12.2-1)."
            )
        scale_factor = g * sf_mult * float(criteria.importance_factor) / float(sys_d.r_factor)
        check_rsa_design_scale_factor(criteria, dir_low, scale_factor, parsed_u, case_id=cid)
    else:
        scale_factor = g * sf_mult
    return eff_design_level, eff_points, scale_factor


def _build_validated_rsa_case(
    project: Any,
    cid: str,
    *,
    direction: str,
    spectrum: str,
    modal_case_id: Optional[str],
    combination: Optional[str],
    damping_ratio: Optional[float],
    eccentricity_ratio: Optional[float],
    diaphragm_ax: Optional[Dict[str, float]],
    spectrum_points: Optional[Any],
    design_level: Optional[bool],
    spectrum_scale: float,
    cracked_sections: bool,
    function_name: Optional[str],
    name: Optional[str],
) -> Tuple[Any, Dict[str, Any]]:
    from struct_core import (
        ResponseSpectrumAnalysis,
        rsa_accidental_torsion_errors,
        rsa_modal_case_errors,
        rsa_spectrum_errors,
    )

    model = project.model
    opts = _resolve_rsa_definition_options(
        model, cid, direction=direction, spectrum=spectrum, modal_case_id=modal_case_id,
        combination=combination, damping_ratio=damping_ratio, eccentricity_ratio=eccentricity_ratio,
        diaphragm_ax=diaphragm_ax, cracked_sections=cracked_sections,
    )
    eff_dl, eff_pts, scale_factor = _resolve_rsa_definition_spectrum(
        project, cid, dir_norm=opts["direction"], spec_norm=opts["spectrum"],
        design_level=design_level, spectrum_points=spectrum_points, spectrum_scale=spectrum_scale,
    )
    fn_clean = function_name.strip() if isinstance(function_name, str) and function_name.strip() else None
    name_clean = name.strip() if isinstance(name, str) and name.strip() else None
    rsa_case = ResponseSpectrumAnalysis(
        id=cid, name=name_clean, direction=opts["direction"], combination=opts["combination"],
        damping_ratio=opts["damping_ratio"], modal_case_id=opts["modal_case_id"],
        cracked_sections=cracked_sections, spectrum=opts["spectrum"], design_level=eff_dl,
        scale_factor=scale_factor, function_name=fn_clean, spectrum_points=eff_pts,
        eccentricity_ratio=opts["eccentricity_ratio"], diaphragm_ax=opts["diaphragm_ax"],
    )
    errs = (
        rsa_modal_case_errors(model, rsa_case)
        + rsa_accidental_torsion_errors(model, rsa_case)
        + rsa_spectrum_errors(rsa_case, criteria=getattr(project, "seismic_criteria", None))
    )
    if errs:
        raise ValueError("; ".join(errs))
    return rsa_case, opts


def define_response_spectrum_analysis(
    project: Any,
    case_id: str,
    direction: str,
    spectrum: str,
    *,
    modal_case_id: Optional[str] = None,
    combination: Optional[str] = None,
    damping_ratio: Optional[float] = None,
    eccentricity_ratio: Optional[float] = None,
    diaphragm_ax: Optional[Dict[str, float]] = None,
    spectrum_points: Optional[Any] = None,
    design_level: Optional[bool] = None,
    spectrum_scale: float = 1.0,
    cracked_sections: bool = False,
    function_name: Optional[str] = None,
    name: Optional[str] = None,
) -> ToolResult:
    """Create or replace a single-direction ``ResponseSpectrumAnalysis`` case on ``project.model.analysis_cases``.

    Applies documented conventional defaults from ``defaults.py`` for omitted ``combination`` (``'CQC'``),
    ``damping_ratio`` (``0.05``), and ``eccentricity_ratio`` (``0.05`` on 3D horizontal rigid-diaphragm models),
    reporting them in ``defaults_applied``.
    """
    from struct_core import ResponseSpectrumAnalysis

    from .model import merge_defaults_applied

    cid, err = _require_project_and_case_id("define_response_spectrum_analysis", project, case_id)
    if err is not None:
        return err

    model = project.model
    cases = list(getattr(model, "analysis_cases", None) or [])
    existing_idx = next((i for i, ac in enumerate(cases) if str(ac.id) == cid), None)
    if existing_idx is not None and not isinstance(cases[existing_idx], ResponseSpectrumAnalysis):
        msg = (
            f"Analysis case {cid!r} already exists as {type(cases[existing_idx]).__name__} "
            f"(type={cases[existing_idx].type!r}); cannot replace it with a ResponseSpectrumAnalysis case."
        )
        return ToolResult.failure("define_response_spectrum_analysis", AgentError(error_type="invalid_input", message=msg))

    try:
        rsa_case, opts = _build_validated_rsa_case(
            project, cid, direction=direction, spectrum=spectrum, modal_case_id=modal_case_id,
            combination=combination, damping_ratio=damping_ratio, eccentricity_ratio=eccentricity_ratio,
            diaphragm_ax=diaphragm_ax, spectrum_points=spectrum_points, design_level=design_level,
            spectrum_scale=spectrum_scale, cracked_sections=cracked_sections, function_name=function_name, name=name,
        )
    except ValueError as exc:
        msg = str(exc)
        missing = "is not set" in msg or "has no site values" in msg or "requires spectrum_points" in msg
        err_kind = "missing_input" if missing else "invalid_input"
        return ToolResult.failure("define_response_spectrum_analysis", AgentError(error_type=err_kind, message=msg))

    if existing_idx is not None:
        action = "replaced"
        cases[existing_idx] = rsa_case
    else:
        action = "created"
        cases.append(rsa_case)
    model.analysis_cases = cases
    merge_defaults_applied(project, opts["applied_defaults"], opts["overridden"])

    data: Dict[str, Any] = {
        "case_id": cid, "action": action, "direction": rsa_case.direction, "spectrum": rsa_case.spectrum,
        "design_level": rsa_case.design_level, "modal_case_id": rsa_case.modal_case_id,
        "combination": rsa_case.combination, "damping_ratio": rsa_case.damping_ratio,
        "eccentricity_ratio": rsa_case.eccentricity_ratio, "diaphragm_ax": dict(rsa_case.diaphragm_ax),
        "scale_factor": rsa_case.scale_factor, "cracked_sections": rsa_case.cracked_sections,
        "function_name": rsa_case.function_name, "name": rsa_case.name, "messages": opts["messages"],
    }
    if rsa_case.spectrum_points is not None:
        data["n_spectrum_points"] = len(rsa_case.spectrum_points)
    if opts["applied_defaults"]:
        data["defaults_applied"] = [d.model_dump() for d in opts["applied_defaults"]]
    return ToolResult.success("define_response_spectrum_analysis", data=data)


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
    from struct_load import check_rsa_design_scale_factor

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
    if case_x.scale_factor is None or case_y.scale_factor is None:
        raise ValueError(f"Paired RSA cases {case_x.id!r} and {case_y.id!r} must both define scale_factor.")
    if case_x.design_level:
        check_rsa_design_scale_factor(criteria, "x", float(case_x.scale_factor), units, case_id=str(case_x.id))
        check_rsa_design_scale_factor(criteria, "y", float(case_y.scale_factor), units, case_id=str(case_y.id))
    elif not math.isclose(float(case_x.scale_factor), float(case_y.scale_factor), rel_tol=1e-6, abs_tol=1e-12):
        raise ValueError(
            f"Paired RSA cases {case_x.id!r} and {case_y.id!r} differ in scale_factor: "
            f"{case_x.scale_factor:g} vs {case_y.scale_factor:g}."
        )
    return case_x, case_y


def _check_stored_spectrum_conflicts(
    primary: Any,
    *,
    paired: Optional[Any],
    criteria: Any,
    units: Any,
    explicit: Dict[str, Any],
) -> None:
    from struct_core import parse_units
    from struct_load import criteria_system

    if explicit.get("spectrum") is not None and str(explicit["spectrum"]).strip().lower() != primary.spectrum:
        raise ValueError(
            f"Conflicting spectrum: stored case {primary.id!r} has spectrum={primary.spectrum!r}, "
            f"vs spectrum={explicit['spectrum']!r}."
        )
    if explicit.get("design_level") is not None and bool(explicit["design_level"]) != bool(primary.design_level):
        raise ValueError(
            f"Conflicting design_level: stored case {primary.id!r} has design_level={primary.design_level!r}, "
            f"vs design_level={explicit['design_level']!r}."
        )
    if explicit.get("spectrum_curve") is not None:
        if primary.spectrum != "user":
            raise ValueError(
                f"Conflicting spectrum_curve: stored case {primary.id!r} uses spectrum='design' and has no spectrum_points."
            )
        pts = normalize_spectrum_points(explicit["spectrum_curve"])
        if not _pairs_close(pts, primary.spectrum_points):
            raise ValueError(
                f"Conflicting spectrum_curve: points do not match stored case {primary.id!r} spectrum_points."
            )
    if explicit.get("spectrum_scale") is not None:
        g = float(parse_units(units).gravity_acceleration)
        sf_mult = float(explicit["spectrum_scale"])
        cases_to_check = [primary] + ([paired] if paired is not None else [])
        for c in cases_to_check:
            if c.design_level:
                sys_d = criteria_system(criteria, c.direction.lower())
                expected_sf = g * sf_mult * float(criteria.importance_factor) / float(sys_d.r_factor)
            else:
                expected_sf = g * sf_mult
            if not math.isclose(expected_sf, float(c.scale_factor), rel_tol=1e-6, abs_tol=1e-12):
                raise ValueError(
                    f"Conflicting spectrum_scale: stored case {c.id!r} has scale_factor={float(c.scale_factor):g}, "
                    f"vs spectrum_scale={sf_mult:g} (scale_factor={expected_sf:g})."
                )


def _check_stored_torsion_conflicts(primary: Any, explicit: Dict[str, Any]) -> None:
    if explicit.get("eccentricity_ratio") is not None:
        try:
            exp_ecc = float(explicit["eccentricity_ratio"])
        except (TypeError, ValueError):
            raise ValueError(f"eccentricity_ratio must be a number, got {explicit['eccentricity_ratio']!r}.") from None
        if not math.isclose(exp_ecc, float(primary.eccentricity_ratio), rel_tol=1e-9, abs_tol=1e-12):
            raise ValueError(
                f"Conflicting eccentricity_ratio: stored case {primary.id!r} has "
                f"eccentricity_ratio={primary.eccentricity_ratio:g}, vs eccentricity_ratio={exp_ecc:g}."
            )
    if explicit.get("diaphragm_ax") is not None:
        raw_ax = explicit["diaphragm_ax"]
        if not isinstance(raw_ax, dict):
            raise ValueError(f"diaphragm_ax must be a mapping, got {raw_ax!r}.")
        exp_ax = {str(k).strip(): float(v) for k, v in raw_ax.items()}
        if not _diaphragm_ax_equal(exp_ax, dict(primary.diaphragm_ax)):
            raise ValueError(
                f"Conflicting diaphragm_ax: stored case {primary.id!r} has diaphragm_ax={dict(primary.diaphragm_ax)}, "
                f"vs diaphragm_ax={exp_ax}."
            )


def check_stored_rsa_conflicts(
    primary: Any,
    *,
    paired: Optional[Any],
    modal_case: Optional[Any],
    criteria: Any,
    units: Any,
    explicit: Dict[str, Any],
) -> None:
    """Refuse any explicit ``run_response_spectrum`` argument that conflicts with a stored RSA case."""
    for ad_hoc_key in ("ground_motion", "component", "Sa", "Sd"):
        if explicit.get(ad_hoc_key) is not None:
            raise ValueError(
                f"Stored RSA case {primary.id!r} cannot be given ad hoc argument {ad_hoc_key}; "
                "use a new analysis_case_id for ad hoc runs."
            )
    if explicit.get("direction") is not None:
        raw_dir = str(explicit["direction"]).strip()
        if paired is not None:
            if raw_dir.lower() not in ("both", "xy", "bidirectional"):
                raise ValueError(
                    f"Conflicting direction for paired RSA cases {primary.id!r} + {paired.id!r}: "
                    f"paired runs use 'both', got direction={explicit['direction']!r}."
                )
        elif raw_dir.upper() != primary.direction:
            hint = " Pass paired_case_id to run an X+Y pair." if raw_dir.lower() in ("both", "xy", "bidirectional") else ""
            raise ValueError(
                f"Conflicting direction: stored case {primary.id!r} has direction={primary.direction!r}, "
                f"vs direction={explicit['direction']!r}.{hint}"
            )
    if explicit.get("modal_case_id") is not None:
        exp_mc = str(explicit["modal_case_id"]).strip()
        if primary.modal_case_id is None or exp_mc != str(primary.modal_case_id):
            raise ValueError(
                f"Conflicting modal_case_id: stored case {primary.id!r} has modal_case_id={primary.modal_case_id!r}, "
                f"vs modal_case_id={explicit['modal_case_id']!r}."
            )
    if explicit.get("n_modes") is not None:
        if isinstance(explicit["n_modes"], bool) or not isinstance(explicit["n_modes"], int):
            raise ValueError(f"n_modes must be an integer, got {explicit['n_modes']!r}.")
        n_m = int(explicit["n_modes"])
        if modal_case is None:
            raise ValueError(
                f"Conflicting n_modes={n_m}: stored case {primary.id!r} has no modal_case_id (uses all solver modes)."
            )
        if n_m != int(modal_case.num_modes):
            raise ValueError(
                f"Conflicting mode counts: modal_case_id={modal_case.id!r} has num_modes={modal_case.num_modes} "
                f"vs n_modes={n_m}."
            )
    if explicit.get("combination") is not None and str(explicit["combination"]).strip().upper() != primary.combination.strip().upper():
        raise ValueError(
            f"Conflicting combination: stored case {primary.id!r} has combination={primary.combination!r}, "
            f"vs combination={explicit['combination']!r}."
        )
    if explicit.get("damping_ratio") is not None:
        try:
            exp_damp = float(explicit["damping_ratio"])
        except (TypeError, ValueError):
            raise ValueError(f"damping_ratio must be a number, got {explicit['damping_ratio']!r}.") from None
        if not math.isclose(exp_damp, float(primary.damping_ratio), rel_tol=1e-9, abs_tol=1e-12):
            raise ValueError(
                f"Conflicting damping_ratio: stored case {primary.id!r} has damping_ratio={primary.damping_ratio:g}, "
                f"vs damping_ratio={exp_damp:g}."
            )
    if explicit.get("cracked_sections") is not None and bool(explicit["cracked_sections"]) != bool(primary.cracked_sections):
        raise ValueError(
            f"Conflicting cracked_sections: stored case {primary.id!r} has cracked_sections={primary.cracked_sections!r}, "
            f"vs cracked_sections={explicit['cracked_sections']!r}."
        )
    _check_stored_torsion_conflicts(primary, explicit)
    _check_stored_spectrum_conflicts(primary, paired=paired, criteria=criteria, units=units, explicit=explicit)


def _lookup_stored_rsa_cases(model: Any, analysis_case_id: str, paired_case_id: Optional[str]) -> Tuple[Any, Optional[Any]]:
    from struct_core import ResponseSpectrumAnalysis
    from struct_load import detect_model_dimensionality

    ac_by_id = {str(ac.id): ac for ac in (getattr(model, "analysis_cases", None) or [])}
    primary = ac_by_id.get(str(analysis_case_id))
    if paired_case_id is not None:
        if not isinstance(paired_case_id, str) or not paired_case_id.strip():
            raise ValueError(f"paired_case_id must be a non-empty string or None, got {paired_case_id!r}.")
        pid = paired_case_id.strip()
        if pid == str(analysis_case_id):
            raise ValueError(f"paired_case_id {pid!r} cannot equal analysis_case_id.")
        if primary is None:
            raise ValueError(f"Unknown analysis_case_id {analysis_case_id!r} for paired RSA run.")
        if pid not in ac_by_id:
            raise ValueError(f"Unknown paired_case_id {pid!r} (defined cases: {sorted(ac_by_id) or 'none'}).")
        paired = ac_by_id[pid]
        if not isinstance(primary, ResponseSpectrumAnalysis):
            raise ValueError(
                f"Analysis case {analysis_case_id!r} is a {type(primary).__name__} (type={primary.type!r}), "
                "not a ResponseSpectrumAnalysis case."
            )
        if not isinstance(paired, ResponseSpectrumAnalysis):
            raise ValueError(
                f"Paired case {pid!r} is a {type(paired).__name__} (type={paired.type!r}), "
                "not a ResponseSpectrumAnalysis case."
            )
        if detect_model_dimensionality(model) == "2d":
            raise ValueError("Paired X and Y RSA cases require a 3D model (2D models lie in the X-Y plane).")
        return primary, paired
    if primary is None:
        return None, None
    if not isinstance(primary, ResponseSpectrumAnalysis):
        raise ValueError(
            f"Analysis case {analysis_case_id!r} is a {type(primary).__name__} (type={primary.type!r}), "
            "not a ResponseSpectrumAnalysis case."
        )
    return primary, None
def _resolve_modal_for_stored_rsa(model: Any, primary: Any) -> Tuple[Optional[Any], Optional[str]]:
    """Resolve the ``ModalAnalysis`` case for a stored RSA case (explicit ID, else single modal case, else None)."""
    from struct_core import ModalAnalysis, rsa_modal_case_errors

    errs = rsa_modal_case_errors(model, primary)
    if errs:
        raise ValueError("; ".join(errs))
    modal_cases = [ac for ac in (getattr(model, "analysis_cases", None) or []) if isinstance(ac, ModalAnalysis)]
    if primary.modal_case_id is not None:
        mc = next(m for m in modal_cases if str(m.id) == str(primary.modal_case_id))
        return mc, str(mc.id)
    if len(modal_cases) == 1:
        return modal_cases[0], str(modal_cases[0].id)
    if len(modal_cases) > 1:
        ids = [str(m.id) for m in modal_cases]
        raise ValueError(
            f"ResponseSpectrumAnalysis {primary.id!r} needs modal_case_id because the model has multiple "
            f"ModalAnalysis cases ({ids})."
        )
    return None, None


def resolve_stored_rsa_run(
    project: Any,
    *,
    analysis_case_id: str,
    paired_case_id: Optional[str],
    explicit: Dict[str, Any],
    rsa_messages: List[str],
) -> Optional[Dict[str, Any]]:
    """Resolve settings when ``analysis_case_id`` (and optional ``paired_case_id``) names stored RSA case(s), else None."""
    from struct_core import parse_units, rsa_accidental_torsion_errors, rsa_spectrum_errors
    from struct_load import check_rsa_design_scale_factor

    from .generated_loads import rigid_z_diaphragms

    model = project.model
    primary, paired = _lookup_stored_rsa_cases(model, analysis_case_id, paired_case_id)
    if primary is None:
        return None

    criteria = getattr(project, "seismic_criteria", None)
    units = parse_units(project.metadata.units)
    modal_case, eff_modal_id = _resolve_modal_for_stored_rsa(model, primary)
    cases_to_check = [primary] + ([paired] if paired is not None else [])
    for c in cases_to_check:
        errs = rsa_spectrum_errors(c, criteria=criteria) + rsa_accidental_torsion_errors(model, c)
        if errs:
            raise ValueError("; ".join(errs))
        if c.design_level:
            check_rsa_design_scale_factor(criteria, c.direction.lower(), float(c.scale_factor), units, case_id=str(c.id))

    if paired is not None:
        case_x, case_y = validate_rsa_pair(primary, paired, criteria=criteria, units=units)
        dirs_to_run = ["x", "y"]
        eff_direction = "both"
        sf_by_dir = {"x": float(case_x.scale_factor), "y": float(case_y.scale_factor)}
    else:
        dirs_to_run = [primary.direction.lower()]
        eff_direction = primary.direction.lower()
        sf_by_dir = {primary.direction.lower(): float(primary.scale_factor)}

    check_stored_rsa_conflicts(
        primary, paired=paired, modal_case=modal_case, criteria=criteria, units=units, explicit=explicit
    )
    z_diaphs = rigid_z_diaphragms(model)
    if float(primary.eccentricity_ratio) == 0.0 and not z_diaphs:
        from .loads import _NO_RIGID_DIAPHRAGM_TORSION_MESSAGE

        rsa_messages.append(_NO_RIGID_DIAPHRAGM_TORSION_MESSAGE)
    return {
        "primary": primary,
        "paired": paired,
        "modal_case": modal_case,
        "eff_modal_id": eff_modal_id,
        "eff_n_modes": int(modal_case.num_modes) if modal_case is not None else None,
        "dirs_to_run": dirs_to_run,
        "eff_direction": eff_direction,
        "eff_combination": primary.combination.strip().upper(),
        "eff_damping": float(primary.damping_ratio),
        "eff_ecc": float(primary.eccentricity_ratio),
        "eff_diaph_ax": dict(primary.diaphragm_ax),
        "z_diaphs": z_diaphs,
        "spec_mode": primary.spectrum,
        "is_design_level": bool(primary.design_level),
        "eff_cracked": bool(primary.cracked_sections),
        "criteria": criteria,
        "sf_by_dir": sf_by_dir,
        "spectrum_points": list(primary.spectrum_points) if primary.spectrum_points is not None else None,
        "function_name": primary.function_name,
    }
