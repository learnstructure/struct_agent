"""
Project-level seismic design criteria tool (`set_seismic_criteria`) and seismic analysis run recording
(`Project.seismic_analysis`, replacing `SeismicDesignBasis`, `struct_core/SEISMIC_PARAMETERS_PLAN.md` D1-D6, D9).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from struct_core import (
    SeismicAnalysisRecord,
    SeismicCriteria,
    SeismicSite,
    SeismicSystem,
    SeismicValueSource,
    criteria_hash,
    node_elevation,
    parse_units,
)
from struct_core.seismic_criteria import IMPORTANCE_FACTORS, _roman_risk_category

from .. import defaults
from .base import AgentError, ToolResult
from .model_state import is_current

_USER_SOURCE = SeismicValueSource(kind="user", reference="user")
_TABLE_1_5_2 = SeismicValueSource(kind="table", reference="ASCE 7-22 Table 1.5-2 (p. 5)")
_RHO_SDC_BC = SeismicValueSource(kind="table", reference="ASCE 7-22 §12.3.4.1 item 1 (SDC B or C, p. 121)")
_RHO_SDC_A = SeismicValueSource(kind="table", reference="ASCE 7-22 §11.7 (SDC A: Chapter 12 does not apply, p. 108)")
_NO_SITE_SOURCE = SeismicValueSource(kind="user", reference="site values not given")
_UNAVAILABLE_WITHOUT_SITE = ["ELF", "design spectrum", "Seismic Design Category", "E_v"]
_UNAVAILABLE_WITHOUT_SYSTEM = [
    "ELF", "design-level RSA", "story drift and stability checks (C_d)", "overstrength combinations (Omega_0)", "ACI 318 Chapter 18",
]


def _table_12_2_1_source(system_type: str) -> SeismicValueSource:
    from struct_load import SYSTEM_HEIGHT_LIMITS

    row, page, _ = SYSTEM_HEIGHT_LIMITS[system_type]
    return SeismicValueSource(kind="table", reference=f"ASCE 7-22 Table 12.2-1 row {row} (p. {page})")


def _resolve_site(
    existing: Optional[SeismicCriteria],
    *,
    sds: Optional[float],
    sd1: Optional[float],
    s1: Optional[float],
    ss: Optional[float],
    tl: Optional[float],
    site_class: Optional[str],
    sources: Dict[str, SeismicValueSource],
) -> Optional[SeismicSite]:
    prev_site = existing.site if existing is not None else None
    prev_sources = existing.sources if existing is not None else {}
    inputs = {"sds": sds, "sd1": sd1, "s1": s1, "ss": ss, "tl": tl, "site_class": site_class}
    if all(v is None for v in inputs.values()) and prev_site is None:
        sources["site"] = _NO_SITE_SOURCE
        return None
    merged: Dict[str, Any] = {}
    for field, val in inputs.items():
        if val is not None:
            merged[field] = val
            sources[f"site.{field}"] = _USER_SOURCE
        elif prev_site is not None and getattr(prev_site, field) is not None:
            merged[field] = getattr(prev_site, field)
            sources[f"site.{field}"] = prev_sources[f"site.{field}"]
    if "sds" not in merged or "sd1" not in merged:
        raise ValueError(
            "Both sds and sd1 (design spectral accelerations S_DS and S_D1 in g, ASCE 7-22 §11.4.4) are required "
            "when site values are given."
        )
    return SeismicSite(**merged)


def _resolve_risk_and_ie(
    existing: Optional[SeismicCriteria],
    *,
    risk_category: Optional[str],
    importance_factor: Optional[float],
    sources: Dict[str, SeismicValueSource],
    applied_defaults: List[Any],
) -> Tuple[Optional[str], float]:
    from struct_load import seismic_importance_factor

    prev_sources = existing.sources if existing is not None else {}
    if risk_category is not None:
        rc: Optional[str] = _roman_risk_category(risk_category)
        sources["risk_category"] = _USER_SOURCE
        if importance_factor is not None:
            ie = float(importance_factor)
            sources["importance_factor"] = _USER_SOURCE
        else:
            ie = seismic_importance_factor(rc)
            sources["importance_factor"] = _TABLE_1_5_2
        return rc, ie

    if existing is not None:
        rc = existing.risk_category
        if rc is not None:
            sources["risk_category"] = prev_sources["risk_category"]
        if importance_factor is not None:
            ie = float(importance_factor)
            sources["importance_factor"] = _USER_SOURCE
        else:
            ie = float(existing.importance_factor)
            sources["importance_factor"] = prev_sources["importance_factor"]
        return rc, ie

    if importance_factor is not None:
        sources["importance_factor"] = _USER_SOURCE
        return None, float(importance_factor)

    rc = str(defaults.RISK_CATEGORY.value)
    applied_defaults.append(defaults.RISK_CATEGORY.record())
    sources["risk_category"] = SeismicValueSource(
        kind="default",
        reference=f"struct_agent defaults.RISK_CATEGORY ({defaults.RISK_CATEGORY.source})",
    )
    ie = seismic_importance_factor(rc)
    sources["importance_factor"] = _TABLE_1_5_2
    return rc, ie


def _resolve_dir_arg(
    name: str,
    both_val: Any,
    x_val: Any,
    y_val: Any,
    req_dirs: Tuple[str, ...],
) -> Dict[str, Any]:
    if "y" not in req_dirs and y_val is not None:
        raise ValueError(f"{name}_y is not applicable to a 2D model (horizontal direction 'x' only).")
    if both_val is not None and (x_val is not None or y_val is not None):
        raise ValueError(f"Pass either {name} (for all directions) or {name}_x / {name}_y, not both.")
    if both_val is not None:
        return {d: both_val for d in req_dirs}
    return {"x": x_val, "y": y_val} if "y" in req_dirs else {"x": x_val}


def _resolve_rho(
    direction: str,
    *,
    rho_val: Optional[float],
    prev_sys: Optional[SeismicSystem],
    prev_sources: Dict[str, SeismicValueSource],
    sdc: Optional[str],
    sdc_error: Optional[str],
    sources: Dict[str, SeismicValueSource],
) -> float:
    rho_path = f"systems.{direction}.redundancy_factor"
    if rho_val is not None:
        sources[rho_path] = _USER_SOURCE
        return float(rho_val)
    if (
        prev_sys is not None
        and prev_sys.redundancy_factor is not None
        and prev_sources[rho_path].kind in ("user", "program")
    ):
        sources[rho_path] = prev_sources[rho_path]
        return float(prev_sys.redundancy_factor)
    if sdc in ("B", "C"):
        sources[rho_path] = _RHO_SDC_BC
        return 1.0
    if sdc == "A":
        sources[rho_path] = _RHO_SDC_A
        return 1.0
    if sdc in ("D", "E", "F"):
        raise ValueError(
            f"redundancy_factor (rho = 1.0 or 1.3) is required for direction '{direction}' in Seismic Design "
            f"Category {sdc} (ASCE 7-22 §12.3.4.2, p. 121)."
        )
    raise ValueError(
        f"redundancy_factor (rho = 1.0 or 1.3) is required for direction '{direction}' when S_1 is not given "
        f"to determine the Seismic Design Category (ASCE 7-22 §11.6, §12.3.4): {sdc_error}"
    )


def _resolve_vertical_seismic_effect(
    existing: Optional[SeismicCriteria],
    site: Optional[SeismicSite],
    vertical_seismic_effect: Optional[str],
    sources: Dict[str, SeismicValueSource],
) -> Optional[str]:
    """Resolve and validate the E_v policy ('asce7' or 'omit' when site values are not given)."""
    prev_sources = existing.sources if existing is not None else {}
    if vertical_seismic_effect is not None:
        key = str(vertical_seismic_effect).strip().lower()
        if key not in ("asce7", "omit"):
            raise ValueError(
                f"vertical_seismic_effect={vertical_seismic_effect!r} is invalid; use 'asce7' or 'omit'."
            )
        resolved: Optional[str] = key
        sources["vertical_seismic_effect"] = _USER_SOURCE
    elif existing is not None and existing.vertical_seismic_effect is not None:
        resolved = existing.vertical_seismic_effect
        if resolved == "omit" and site is not None:
            raise ValueError(
                "Criteria previously set vertical_seismic_effect='omit' without site values; adding site values "
                "requires passing vertical_seismic_effect='asce7' (ASCE 7-22 §12.4.2.2, p. 122)."
            )
        sources["vertical_seismic_effect"] = prev_sources["vertical_seismic_effect"]
    else:
        resolved = None
    if site is not None and resolved == "omit":
        raise ValueError(
            "vertical_seismic_effect='omit' is allowed only when site values (sds/sd1) are not given: with site "
            "values given, ASCE 7-22 §12.4.2.2 (p. 122) governs E_v (0.2 S_DS D in SDC C-F, or 0 in SDC B under "
            "Exception 2(a)); omit vertical_seismic_effect or pass 'asce7'."
        )
    return resolved


def _resolve_direction_system(
    direction: str,
    *,
    existing: Optional[SeismicCriteria],
    has_site: bool,
    sdc: Optional[str],
    sdc_error: Optional[str],
    sys_type: Optional[str],
    r_val: Optional[float],
    omega_val: Optional[float],
    cd_val: Optional[float],
    rho_val: Optional[float],
    sources: Dict[str, SeismicValueSource],
    warnings: List[str],
) -> SeismicSystem:
    from struct_load import SEISMIC_SYSTEM_COEFFICIENTS, seismic_system_coefficients

    prev_sys = existing.systems.get(direction) if existing is not None else None
    prev_sources = existing.sources if existing is not None else {}

    if sys_type is not None:
        key = str(sys_type).strip().lower()
        if key not in SEISMIC_SYSTEM_COEFFICIENTS:
            raise ValueError(
                f"System {sys_type!r} is not in ASCE 7-22 Table 12.2-1; use one of "
                f"{sorted(SEISMIC_SYSTEM_COEFFICIENTS)}."
            )
        sources[f"systems.{direction}.system_type"] = _USER_SOURCE
    elif prev_sys is not None and prev_sys.system_type is not None:
        key = prev_sys.system_type
        sources[f"systems.{direction}.system_type"] = prev_sources[f"systems.{direction}.system_type"]
    elif not has_site:
        if any(v is not None for v in (r_val, omega_val, cd_val)):
            raise ValueError(
                f"system_type (or system_type_{direction}) is required when setting R, Omega_0, or C_d "
                f"(ASCE 7-22 §12.2.1, Table 12.2-1)."
            )
        rho = _resolve_rho(
            direction, rho_val=rho_val, prev_sys=prev_sys, prev_sources=prev_sources,
            sdc=sdc, sdc_error=sdc_error, sources=sources,
        )
        return SeismicSystem(redundancy_factor=rho)
    else:
        raise ValueError(
            f"system_type (or system_type_{direction}) is required: the seismic force-resisting system has no "
            f"default (ASCE 7-22 §12.2.1, Table 12.2-1); choose from {sorted(SEISMIC_SYSTEM_COEFFICIENTS)}."
        )

    r_tbl, om_tbl, cd_tbl = seismic_system_coefficients(key)
    tbl_src = _table_12_2_1_source(key)
    same_sys = prev_sys is not None and prev_sys.system_type == key

    resolved_coeffs: Dict[str, float] = {}
    for field, user_val, tbl_val, label in (
        ("r_factor", r_val, r_tbl, "R"),
        ("omega_0", omega_val, om_tbl, "Omega_0"),
        ("cd", cd_val, cd_tbl, "C_d"),
    ):
        path = f"systems.{direction}.{field}"
        if user_val is not None:
            val = float(user_val)
            resolved_coeffs[field] = val
            sources[path] = _USER_SOURCE
            if not math.isclose(val, tbl_val, rel_tol=1e-9):
                warnings.append(
                    f"Direction '{direction}': {label} = {val:g} differs from ASCE 7-22 Table 12.2-1 value "
                    f"{tbl_val:g} for {key!r} ({tbl_src.reference})."
                )
        elif same_sys and prev_sources[path].kind in ("user", "program"):
            resolved_coeffs[field] = float(getattr(prev_sys, field))
            sources[path] = prev_sources[path]
        else:
            resolved_coeffs[field] = float(tbl_val)
            sources[path] = tbl_src

    rho = _resolve_rho(
        direction, rho_val=rho_val, prev_sys=prev_sys, prev_sources=prev_sources,
        sdc=sdc, sdc_error=sdc_error, sources=sources,
    )
    return SeismicSystem(system_type=key, redundancy_factor=rho, **resolved_coeffs)


def _preliminary_sdc(
    site: Optional[SeismicSite], risk_category: Optional[str], importance_factor: float
) -> Tuple[Optional[str], Optional[str]]:
    if site is None:
        return None, "site values not given (S_DS, S_D1, and S_1 are required by ASCE 7-22 §11.6, p. 108)"
    if site.s1 is None:
        return None, "site.s1 is not set (required by ASCE 7-22 §11.6, p. 108)"
    from struct_load.codes.asce7_seismic import _sdc_from_tables

    risk_iv = (risk_category == "IV") if risk_category is not None else math.isclose(importance_factor, 1.5, rel_tol=1e-9)
    return _sdc_from_tables(site.sds, site.sd1, site.s1, risk_category_iv=risk_iv), None


def _building_height_model_units(model: Any) -> Optional[float]:
    from struct_load.engine.geometry import resolve_base_elevation

    if not getattr(model, "nodes", None):
        return None
    if model.base_elevation is None and not getattr(model, "supports", None):
        return None
    base = resolve_base_elevation(model)
    top = max(float(node_elevation(model, n)) for n in model.nodes)
    return (top - base) if top > base + 1e-9 else None


def _evaluate_limitations(
    criteria: SeismicCriteria,
    sdc: Optional[str],
    hn: Optional[float],
    units: Any,
) -> Tuple[Dict[str, Any], List[str]]:
    from struct_load import SYSTEM_HEIGHT_LIMITS, system_limitations

    if sdc is None:
        return {}, []
    out: Dict[str, Any] = {}
    warnings: List[str] = []
    for direction, sys_d in criteria.systems.items():
        if sys_d.system_type not in SYSTEM_HEIGHT_LIMITS:
            continue
        lim = system_limitations(sys_d.system_type, sdc, hn, units=units)
        entry: Dict[str, Any] = {
            "system_type": lim.system_type,
            "table_row": lim.table_row,
            "reference": lim.reference,
            "sdc": lim.sdc,
            "status": lim.status,
            "height_limit_ft": lim.height_limit_ft,
            "hn_ft": lim.hn_ft,
            "within_height_limit": lim.within_height_limit,
            "footnote": lim.footnote,
            "footnote_clause": lim.footnote_clause,
        }
        out[direction] = entry
        fn_note = f" (footnote {lim.footnote}, {lim.footnote_clause} may apply)" if lim.footnote else ""
        if lim.status == "not_permitted":
            warnings.append(
                f"Direction '{direction}': {lim.system_type} is NOT PERMITTED in SDC {sdc} per {lim.reference}"
                f"{fn_note}; recorded without refusing (D6)."
            )
        elif lim.status == "height_limit":
            if lim.within_height_limit is False:
                warnings.append(
                    f"Direction '{direction}': height h_n = {lim.hn_ft:.2f} ft exceeds Table 12.2-1 limit "
                    f"{lim.height_limit_ft:g} ft for {lim.system_type} in SDC {sdc}{fn_note}."
                )
            elif lim.footnote:
                warnings.append(
                    f"Direction '{direction}': {lim.system_type} in SDC {sdc} carries height limit "
                    f"{lim.height_limit_ft:g} ft with footnote {lim.footnote} ({lim.footnote_clause})."
                )
    return out, warnings


def _criteria_changes(existing: Optional[SeismicCriteria], updated: SeismicCriteria) -> List[str]:
    if existing is None:
        return []
    old_map = {p: _read_path(existing, p) for p in existing.value_paths()}
    new_map = {p: _read_path(updated, p) for p in updated.value_paths()}
    changed: List[str] = []
    for path in sorted(set(old_map) | set(new_map)):
        if old_map.get(path) != new_map.get(path):
            changed.append(f"{path}: {old_map.get(path)!r} -> {new_map.get(path)!r}")
    return changed


def _read_path(criteria: SeismicCriteria, path: str) -> Any:
    parts = path.split(".")
    if parts[0] == "site":
        return None if criteria.site is None else getattr(criteria.site, parts[1])
    if parts[0] == "systems":
        return getattr(criteria.systems[parts[1]], parts[2])
    return getattr(criteria, parts[0])


def _stale_outputs(project: Any, criteria: SeismicCriteria, was_current: Dict[str, bool]) -> Tuple[List[str], List[str]]:
    stale_results = [
        cid for cid, ok in was_current.items()
        if ok and cid in project.analysis_results and not is_current(project, project.analysis_results[cid])
    ]
    stale_elf: List[str] = []
    for lc in getattr(project.model, "load_cases", []) or []:
        rec = getattr(lc, "elf_record", None)
        if rec is not None and rec.criteria_hash is not None and rec.direction in criteria.systems:
            if rec.criteria_hash != criteria_hash(criteria, rec.direction):
                stale_elf.append(str(lc.id))
    return stale_results, stale_elf


def format_criteria_summary(project: Any, directions: Optional[List[str]] = None) -> Dict[str, Any]:
    """Structured summary of ``project.seismic_criteria``, SDC, and Table 12.2-1 limitations for tool outputs."""
    criteria = getattr(project, "seismic_criteria", None)
    if criteria is None:
        return {}
    from struct_load import EV_OMITTED_MESSAGE, EV_SDC_B_MESSAGE, seismic_design_category

    sdc: Optional[str] = None
    sdc_reason: Optional[str] = None
    ev_note: Optional[str] = None
    extra_warnings: List[str] = []
    if criteria.site is None:
        sdc_reason = "site values not given (S_DS, S_D1, and S_1 are required by ASCE 7-22 §11.6, p. 108)."
        extra_warnings.append(
            "Site values not given; unavailable without site values: ELF, the design spectrum, "
            "the Seismic Design Category, and E_v."
        )
        if criteria.vertical_seismic_effect == "omit":
            ev_note = EV_OMITTED_MESSAGE
            extra_warnings.append(EV_OMITTED_MESSAGE)
    elif criteria.site.s1 is not None:
        sdc = seismic_design_category(criteria)
        if sdc == "B":
            ev_note = EV_SDC_B_MESSAGE
    else:
        sdc_reason = "S_1 is not set (ASCE 7-22 §11.6 requires S_1)."
    units = parse_units(getattr(project, "units", None) or project.metadata.units)
    hn = _building_height_model_units(project.model)
    lims, lim_warnings = _evaluate_limitations(criteria, sdc, hn, units)
    missing_systems = [d for d in sorted(criteria.systems) if not criteria.systems[d].has_system]
    if missing_systems:
        extra_warnings.append(
            f"No seismic force-resisting system stated for direction(s) {missing_systems}; unavailable without "
            f"system_type: {', '.join(_UNAVAILABLE_WITHOUT_SYSTEM)}."
        )
    lim_warnings = [*extra_warnings, *lim_warnings]
    dirs = [str(d).lower() for d in (directions or list(criteria.systems))]
    systems_out = {
        d: {
            "system_type": criteria.systems[d].system_type,
            "r_factor": criteria.systems[d].r_factor,
            "omega_0": criteria.systems[d].omega_0,
            "cd": criteria.systems[d].cd,
            "redundancy_factor": criteria.systems[d].redundancy_factor,
        }
        for d in dirs if d in criteria.systems
    }
    return {
        "site": None if criteria.site is None else criteria.site.model_dump(exclude_none=True),
        **({"site_status": "site values not given", "unavailable_without_site": list(_UNAVAILABLE_WITHOUT_SITE)}
           if criteria.site is None else {}),
        "risk_category": criteria.risk_category,
        "importance_factor": criteria.importance_factor,
        "seismic_design_category": sdc,
        **({"sdc_reason": sdc_reason} if sdc_reason else {}),
        **({"vertical_seismic_effect": criteria.vertical_seismic_effect}
           if criteria.vertical_seismic_effect is not None else {}),
        **({"ev_note": ev_note} if ev_note else {}),
        **({"missing_systems": missing_systems} if missing_systems else {}),
        "systems": systems_out,
        "sources": {k: v.model_dump() for k, v in criteria.sources.items()},
        "system_limitations": lims,
        "warnings": lim_warnings,
    }


def _resolve_all_systems(
    req_dirs: Tuple[str, ...],
    *,
    existing: Optional[SeismicCriteria],
    has_site: bool,
    sdc: Optional[str],
    sdc_error: Optional[str],
    system_type: Optional[str],
    system_type_x: Optional[str],
    system_type_y: Optional[str],
    r_factor: Optional[float],
    r_factor_x: Optional[float],
    r_factor_y: Optional[float],
    omega_0: Optional[float],
    omega_0_x: Optional[float],
    omega_0_y: Optional[float],
    cd: Optional[float],
    cd_x: Optional[float],
    cd_y: Optional[float],
    redundancy_factor: Optional[float],
    redundancy_factor_x: Optional[float],
    redundancy_factor_y: Optional[float],
    sources: Dict[str, SeismicValueSource],
    warnings: List[str],
) -> Dict[str, SeismicSystem]:
    st_map = _resolve_dir_arg("system_type", system_type, system_type_x, system_type_y, req_dirs)
    r_map = _resolve_dir_arg("r_factor", r_factor, r_factor_x, r_factor_y, req_dirs)
    om_map = _resolve_dir_arg("omega_0", omega_0, omega_0_x, omega_0_y, req_dirs)
    cd_map = _resolve_dir_arg("cd", cd, cd_x, cd_y, req_dirs)
    rho_map = _resolve_dir_arg(
        "redundancy_factor", redundancy_factor, redundancy_factor_x, redundancy_factor_y, req_dirs
    )
    return {
        d: _resolve_direction_system(
            d, existing=existing, has_site=has_site, sdc=sdc, sdc_error=sdc_error,
            sys_type=st_map[d], r_val=r_map[d], omega_val=om_map[d],
            cd_val=cd_map[d], rho_val=rho_map[d], sources=sources, warnings=warnings,
        )
        for d in req_dirs
    }


def set_seismic_criteria(
    project: Any,
    *,
    sds: Optional[float] = None,
    sd1: Optional[float] = None,
    s1: Optional[float] = None,
    ss: Optional[float] = None,
    tl: Optional[float] = None,
    site_class: Optional[str] = None,
    risk_category: Optional[str] = None,
    importance_factor: Optional[float] = None,
    system_type: Optional[str] = None,
    system_type_x: Optional[str] = None,
    system_type_y: Optional[str] = None,
    r_factor: Optional[float] = None,
    r_factor_x: Optional[float] = None,
    r_factor_y: Optional[float] = None,
    omega_0: Optional[float] = None,
    omega_0_x: Optional[float] = None,
    omega_0_y: Optional[float] = None,
    cd: Optional[float] = None,
    cd_x: Optional[float] = None,
    cd_y: Optional[float] = None,
    redundancy_factor: Optional[float] = None,
    redundancy_factor_x: Optional[float] = None,
    redundancy_factor_y: Optional[float] = None,
    vertical_seismic_effect: Optional[str] = None,
) -> ToolResult:
    """
    Set or update ``Project.seismic_criteria`` (site values, Risk Category / I_e, E_v policy, and directional
    SFRS coefficients per ASCE 7-22 Chapter 11 and §12.2).
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "set_seismic_criteria",
            AgentError(error_type="missing_input", message="No valid Project provided to set_seismic_criteria."),
        )

    from struct_load.engine.geometry import detect_model_dimensionality

    is_3d = detect_model_dimensionality(project.model) == "3d"
    req_dirs: Tuple[str, ...] = ("x", "y") if is_3d else ("x",)
    existing: Optional[SeismicCriteria] = getattr(project, "seismic_criteria", None)
    sources: Dict[str, SeismicValueSource] = {}
    applied_defaults: List[Any] = []
    warnings: List[str] = []

    try:
        site = _resolve_site(existing, sds=sds, sd1=sd1, s1=s1, ss=ss, tl=tl, site_class=site_class, sources=sources)
        vse = _resolve_vertical_seismic_effect(existing, site, vertical_seismic_effect, sources)
        rc, ie = _resolve_risk_and_ie(
            existing, risk_category=risk_category, importance_factor=importance_factor,
            sources=sources, applied_defaults=applied_defaults,
        )
        sdc, sdc_error = _preliminary_sdc(site, rc, ie)
        systems = _resolve_all_systems(
            req_dirs, existing=existing, has_site=(site is not None), sdc=sdc, sdc_error=sdc_error,
            system_type=system_type, system_type_x=system_type_x, system_type_y=system_type_y,
            r_factor=r_factor, r_factor_x=r_factor_x, r_factor_y=r_factor_y,
            omega_0=omega_0, omega_0_x=omega_0_x, omega_0_y=omega_0_y,
            cd=cd, cd_x=cd_x, cd_y=cd_y,
            redundancy_factor=redundancy_factor, redundancy_factor_x=redundancy_factor_x,
            redundancy_factor_y=redundancy_factor_y, sources=sources, warnings=warnings,
        )
        new_criteria = SeismicCriteria(
            site=site, risk_category=rc, importance_factor=ie, systems=systems,
            vertical_seismic_effect=vse, sources=sources,
        )
    except ValueError as exc:
        return ToolResult.failure("set_seismic_criteria", AgentError(error_type="invalid_input", message=str(exc)))

    was_current = {cid: is_current(project, res) for cid, res in (project.analysis_results or {}).items()}
    changed = _criteria_changes(existing, new_criteria)
    project.seismic_criteria = new_criteria
    if applied_defaults and hasattr(project, "defaults_applied"):
        project.defaults_applied.extend(applied_defaults)

    stale_results, stale_elf = _stale_outputs(project, new_criteria, was_current)
    summary = format_criteria_summary(project)
    warnings.extend(summary.pop("warnings", []))
    data: Dict[str, Any] = {
        **summary,
        "updated": existing is not None,
        **({"changed": changed} if changed else {}),
        **({"stale_results": stale_results} if stale_results else {}),
        **({"stale_elf_cases": stale_elf} if stale_elf else {}),
        **({"warnings": warnings} if warnings else {}),
        **({"defaults_applied": [d.model_dump() for d in applied_defaults]} if applied_defaults else {}),
    }
    return ToolResult.success("set_seismic_criteria", data=data)


def record_seismic_analysis(
    project: Any,
    *,
    procedure: str,
    lateral_case_ids: List[str],
    directions: List[str],
    note: Optional[str] = None,
) -> SeismicAnalysisRecord:
    """Record the run's procedure, lateral case IDs, and directions on ``Project.seismic_analysis``."""
    previous: Optional[SeismicAnalysisRecord] = getattr(project, "seismic_analysis", None)
    norm_dirs = [str(d).strip().lower() for d in directions]
    rec = SeismicAnalysisRecord(
        procedure=procedure,
        lateral_case_ids=[str(c) for c in lateral_case_ids],
        directions=norm_dirs,
        note=note,
    )
    if previous is not None and previous.procedure == rec.procedure:
        kept = [(c, d) for c, d in zip(previous.lateral_case_ids, previous.directions) if d not in rec.directions]
        rec = SeismicAnalysisRecord(
            procedure=rec.procedure,
            lateral_case_ids=[c for c, _ in kept] + rec.lateral_case_ids,
            directions=[d for _, d in kept] + rec.directions,
            elf_inputs=dict(previous.elf_inputs) if rec.procedure == "elf" else {},
            note=note,
        )
    project.seismic_analysis = rec
    return rec


def _check_rsa_site_args(
    criteria: SeismicCriteria,
    *,
    is_design_spectrum: bool,
    sds: Optional[float],
    sd1: Optional[float],
    s1: Optional[float],
) -> None:
    if is_design_spectrum and criteria.site is None:
        raise ValueError(
            "An ASCE 7 design spectrum requires site accelerations sds and sd1 (ASCE 7-22 §11.4.4); "
            "Project.seismic_criteria has no site values, so call set_seismic_criteria with sds and sd1."
        )
    for label, given, attr in (("sds", sds, "sds"), ("sd1", sd1, "sd1"), ("s1", s1, "s1")):
        if given is None:
            continue
        if criteria.site is None or getattr(criteria.site, attr) is None:
            raise ValueError(
                f"run_response_spectrum was given {label} = {float(given):g}, which is not set on "
                f"Project.seismic_criteria (criteria.site.{attr} is unset); call set_seismic_criteria to set it."
            )
        crit_val = float(getattr(criteria.site, attr))
        if not math.isclose(float(given), crit_val, rel_tol=1e-6):
            raise ValueError(
                f"run_response_spectrum {label} = {float(given):g} differs from "
                f"Project.seismic_criteria.site.{attr} = {crit_val:g}; call set_seismic_criteria to change it."
            )


def _check_rsa_system_args(
    criteria: SeismicCriteria,
    *,
    dirs_to_run: List[str],
    system_type: Optional[str],
    r_factor: Optional[float],
    importance_factor: Optional[float],
    risk_category: Optional[str],
) -> None:
    if risk_category is not None:
        norm_rc = _roman_risk_category(risk_category)
        if criteria.risk_category is None or norm_rc != criteria.risk_category:
            raise ValueError(
                f"run_response_spectrum risk_category = {norm_rc!r} differs from "
                f"Project.seismic_criteria.risk_category = {criteria.risk_category!r}; "
                "call set_seismic_criteria to change it."
            )
    if importance_factor is not None and not math.isclose(
        float(importance_factor), float(criteria.importance_factor), rel_tol=1e-6
    ):
        raise ValueError(
            f"run_response_spectrum importance_factor = {float(importance_factor):g} differs from "
            f"Project.seismic_criteria.importance_factor = {float(criteria.importance_factor):g}; "
            "call set_seismic_criteria to change it."
        )
    norm_sys = None
    if system_type is not None:
        from struct_load import normalize_system_type

        norm_sys = normalize_system_type(system_type)
    for d in [x for x in dirs_to_run if x in ("x", "y")]:
        if d not in criteria.systems:
            raise ValueError(
                f"Project.seismic_criteria gives no system for direction '{d}' (systems['{d}']); "
                "call set_seismic_criteria first (ASCE 7-22 §12.2.2)."
            )
        sys_d = criteria.systems[d]
        if not sys_d.has_system:
            raise ValueError(
                f"Direction '{d}' on Project.seismic_criteria has no seismic force-resisting system; "
                "design-level or design-spectrum RSA requires system_type (ASCE 7-22 §12.2.1, Table 12.2-1)."
            )
        if norm_sys is not None and (sys_d.system_type is None or norm_sys != sys_d.system_type):
            raise ValueError(
                f"run_response_spectrum system_type = {norm_sys!r} differs from "
                f"Project.seismic_criteria.systems['{d}'].system_type = {sys_d.system_type!r}; "
                "call set_seismic_criteria to change it."
            )
        if r_factor is not None and not math.isclose(float(r_factor), float(sys_d.r_factor), rel_tol=1e-6):
            raise ValueError(
                f"run_response_spectrum r_factor = {float(r_factor):g} differs from "
                f"Project.seismic_criteria.systems['{d}'].r_factor = {float(sys_d.r_factor):g}; "
                "call set_seismic_criteria to change it."
            )


def validate_rsa_against_criteria(
    project: Any,
    *,
    dirs_to_run: List[str],
    is_design_spectrum: bool,
    sds: Optional[float],
    sd1: Optional[float],
    s1: Optional[float],
    system_type: Optional[str],
    r_factor: Optional[float],
    importance_factor: Optional[float],
    risk_category: Optional[str],
) -> Optional[SeismicCriteria]:
    """Read and check ``Project.seismic_criteria`` for ``run_response_spectrum`` (never writes criteria)."""
    criteria: Optional[SeismicCriteria] = getattr(project, "seismic_criteria", None)
    needs_criteria = is_design_spectrum or (r_factor is not None) or (system_type is not None)
    if criteria is None:
        if needs_criteria:
            raise ValueError(
                "Project.seismic_criteria is not set; call set_seismic_criteria before running a "
                "design-spectrum or design-level response spectrum analysis (ASCE 7-22 §11.4, §12.2.1)."
            )
        return None
    _check_rsa_site_args(criteria, is_design_spectrum=is_design_spectrum, sds=sds, sd1=sd1, s1=s1)
    _check_rsa_system_args(
        criteria, dirs_to_run=dirs_to_run, system_type=system_type, r_factor=r_factor,
        importance_factor=importance_factor, risk_category=risk_category,
    )
    return criteria


def build_rsa_analysis_record(
    project: Any,
    criteria: Optional[SeismicCriteria],
    *,
    analysis_case_id: str,
    dirs_to_run: List[str],
    r_factor: Optional[float],
    system_type: Optional[str],
) -> Dict[str, Any]:
    """Record RSA ``SeismicAnalysisRecord`` without modifying ``Project.seismic_criteria``."""
    horiz_dirs = [d for d in dirs_to_run if d in ("x", "y")]
    case_ids = [f"{analysis_case_id}_E{d.upper()}" for d in horiz_dirs]
    if criteria is None:
        note = "elastic: no R/I_e reduction, no design spectrum"
        if horiz_dirs:
            record_seismic_analysis(project, procedure="rsa", lateral_case_ids=case_ids, directions=horiz_dirs, note=note)
        return {"recorded": True, "procedure": "rsa", "elastic": True, "note": note}
    if r_factor is None:
        note = "elastic: no R/I_e reduction"
        if horiz_dirs:
            record_seismic_analysis(project, procedure="rsa", lateral_case_ids=case_ids, directions=horiz_dirs, note=note)
        return {"recorded": True, "procedure": "rsa", "elastic": True, "note": note}
    from struct_load import normalize_system_type, seismic_design_category, seismic_system_coefficients

    systems_summary: Dict[str, Dict[str, Any]] = {}
    notes: List[str] = []
    for d in horiz_dirs or list(criteria.systems):
        if d not in criteria.systems or not criteria.systems[d].has_system:
            continue
        sys_d = criteria.systems[d]
        systems_summary[d] = {
            "system": sys_d.system_type,
            "R": float(sys_d.r_factor),
            "Omega_0": float(sys_d.omega_0),
            "Cd": float(sys_d.cd),
            "rho": float(sys_d.redundancy_factor),
        }
        key = normalize_system_type(system_type) if system_type is not None else sys_d.system_type
        if key is not None:
            r_table, _, _ = seismic_system_coefficients(key)
            if not math.isclose(float(sys_d.r_factor), r_table, rel_tol=1e-9):
                notes.append(
                    f"Direction '{d}': R = {sys_d.r_factor:g} differs from ASCE 7-22 Table 12.2-1 value "
                    f"{r_table:g} for {key}."
                )
    if horiz_dirs:
        record_seismic_analysis(project, procedure="rsa", lateral_case_ids=case_ids, directions=horiz_dirs)
    sdc = (
        seismic_design_category(criteria)
        if criteria.site is not None and criteria.site.s1 is not None
        else None
    )
    out: Dict[str, Any] = {
        "recorded": True,
        "procedure": "rsa",
        "systems": systems_summary,
        "seismic_design_category": sdc,
    }
    distinct = {(v["system"], v["R"], v["Omega_0"], v["Cd"]) for v in systems_summary.values()}
    if len(distinct) == 1:
        only = next(iter(systems_summary.values()))
        out.update(system=only["system"], R=only["R"], Omega_0=only["Omega_0"], Cd=only["Cd"])
    if notes:
        out["note"] = "; ".join(notes)
    return out
