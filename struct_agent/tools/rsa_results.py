"""
The record a response spectrum run stores beside its results (``AnalysisResult.rsa_summary``, studio plan Phase 3 M3):
built from the values ``run_response_spectrum`` reports in its data (``elf_scaling``, ``story_results``, the
acceleration factors, R and I_e), so that a saved project shows the same values without a run.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def rsa_drift_check_status(
    *, design: bool, flexure: Any, criteria: Any, story_response: Dict[str, Any]
) -> str:
    """Why the story drift checks of a response spectrum run ran or not (``struct_core.RSA_DRIFT_CHECK_TEXT``), in
    the order of the conditions ``run_response_spectrum`` tests. ``design``: the case has a design block (C_d and
    I_e of the drift); ``criteria`` give the system of the allowable drift (Table 12.12-1, §12.12.1.1)."""
    if not design:
        return "elastic_spectrum"
    if flexure.status != "cracked":
        from .modifiers import stiffness_refusal
        return stiffness_refusal(flexure)[0]
    if criteria is None or not all(d in criteria.systems and criteria.systems[d].has_system for d in story_response):
        return "no_system"
    if not any(story_response.values()):
        return "no_frame_stories"
    return "checked"


def _scaling(info: Dict[str, Any]) -> Any:
    from struct_core import RsaDirectionScaling

    return RsaDirectionScaling(
        system_type=info["system_type"], r_factor=info["r_factor"], modal_period=info["modal_period"],
        ta=info["ta"], cu=info["cu"], period_used=info["period_used"], period_basis=info["period_basis"],
        cs=info["cs"], seismic_weight=info["seismic_weight"], modal_base_shear=info["modal_base_shear"],
        elf_base_shear=info["elf_base_shear"], force_scale_factor=info["scale_factor"],
        cs_eq_12_8_7=info["cs_eq_12_8_7"], cs_w_eq_12_8_7=info["cs_w_eq_12_8_7"],
        drift_scale_factor=info["drift_scale_factor"], drift_scaling_applied=info["drift_scale_factor"] > 1.0,
    )


def build_rsa_run_summary(
    project: Any,
    *,
    function_id: Optional[str],
    function_kind: str,
    design: bool,
    spectrum_scale: float,
    importance_factor: Optional[float],
    modal_combination: str,
    mass_source_desc: str,
    elf_scaling: Dict[str, Any],
    story_results: Dict[str, Any],
    base_shear_by_direction: Dict[str, float],
    acceleration_factors: Dict[str, float],
    r_by_direction: Dict[str, float],
    modes: List[Any],
    drift_check: str,
    displacement_basis: str,
) -> Any:
    """The ``struct_core.RsaRunSummary`` of one run, from the values the run reports (one direction per entry of
    ``base_shear_by_direction``). The cumulative participation of each horizontal direction is
    ``modal_participation`` of the run's modes (the §12.9.1.1 check of ``data["story_results"]``)."""
    from struct_core import RsaDirectionSummary, RsaElfPatternWeight, RsaRunSummary, RsaStoryResult

    from .analysis import modal_participation

    applied = bool(elf_scaling["applied"])  # the scaling keys exist exactly when §12.9.1.4 ran
    checks = modal_participation(project, modes)["asce7_12_9_1_1"]["directions"] if modes else {}
    directions = []
    for d, base_shear in base_shear_by_direction.items():
        check = checks.get(d)
        entry = story_results.get(d)
        directions.append(RsaDirectionSummary(
            direction=d, base_shear=float(base_shear), acceleration_factor=float(acceleration_factors[d]),
            r_factor=r_by_direction.get(d),
            scaling=_scaling(elf_scaling["directions"][d]) if applied and d in elf_scaling["directions"] else None,
            cumulative_mass_participation=None if check is None else float(check["cumulative"]),
            mass_participation_90pct_met=None if check is None else bool(check["exception_90pct_met"]),
            stories=[] if entry is None else [RsaStoryResult(**row) for row in entry["stories"]],
        ))
    return RsaRunSummary(
        function_id=function_id, function_kind=function_kind, design=design, spectrum_scale=float(spectrum_scale),
        importance_factor=importance_factor, modal_combination=modal_combination,
        mass_source_id=mass_source_desc,
        scaling_applied=applied, scaling_reason=elf_scaling["reason"],
        base_elevation=elf_scaling["base_elevation"] if applied else None, hn=elf_scaling["hn"] if applied else None,
        elf_patterns=[RsaElfPatternWeight(**rec) for rec in elf_scaling["elf_patterns"]] if applied else [],
        notes=list(elf_scaling["messages"]) if applied else [], drift_check=drift_check,
        displacement_basis=displacement_basis, directions=directions,
    )
