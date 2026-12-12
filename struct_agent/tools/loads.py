"""
Loads tools for struct_agent.

Wraps ``struct_load`` into validated, deterministic ToolResult calls.
The agent decides *what* to load (occupancy, criteria); the tools deterministically calculate *how*.
"""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Union
from .. import defaults
from .base import AgentError, ToolResult


def _has_eccentric_seismic_cases(model: Any) -> bool:
    """Return True if ``model.load_cases`` contains any eccentric seismic load case."""
    for lc in getattr(model, "load_cases", None) or []:
        ecc_ratio = getattr(lc, "eccentricity_ratio", None)
        ecc_axis = getattr(lc, "eccentricity_axis", None)
        ecc_sign = getattr(lc, "eccentricity_sign", None)
        if (
            ecc_ratio is not None
            and float(ecc_ratio) > 0.0
            and ecc_axis in ("x", "y")
            and ecc_sign in (1, -1)
        ):
            return True
    return False


def _rigid_z_diaphragms(model: Any) -> list[Any]:
    """Return horizontal (``axis == 'Z'``) rigid diaphragms on 3D models, else ``[]``."""
    from struct_load import detect_model_dimensionality

    if detect_model_dimensionality(model) != "3d":
        return []
    return [d for d in model.diaphragms if d.axis == "Z"]


def _given(**target_ids: Optional[str]) -> dict[str, str]:
    """The target pattern IDs the caller gave; omitted ones are left to the generator's own IDs."""
    return {name: cid for name, cid in target_ids.items() if cid is not None}


_NO_RIGID_DIAPHRAGM_TORSION_MESSAGE = (
    "Accidental torsion (ASCE 7-22 §12.8.4.2) was not applied because the model has no horizontal rigid diaphragm "
    "(define_rigid_diaphragms defines them on named stories)."
)


def apply_gravity_loads(
    project: Any,
    *,
    occupancy: str,
    superimposed_dead: float,
    tributary_width: Optional[float] = None,
    one_way_span: Optional[Literal["x", "y"]] = None,
    include_self_weight: bool = True,
    custom_live_load: Optional[float] = None,
    two_way: Optional[bool] = None,
    partition_weight: Optional[float] = None,
    allow_partial_floor: bool = False,
    dead_case_id: Optional[str] = None,
    live_case_id: Optional[str] = None,
    partition_case_id: Optional[str] = None,
) -> ToolResult:
    """
    Apply code-compliant Dead and Live gravity loads to a Project's structural model.
    Automatically senses 2D (wy) vs 3D (wz) geometry and infers units from project metadata.
    In 3D, uses two-way floor panel yield-line distribution unless tributary_width is specified.

    Parameters
    ----------
    project : Project
        The project container holding the structural model.
    occupancy : str
        Building occupancy type per ASCE 7 / IBC (e.g. 'office', 'residential', 'classroom').
    tributary_width : float, optional
        Tributary framing width in the model length unit: required for one-way distribution (every 2D frame);
        in 3D, omitted means two-way floor panels.
    superimposed_dead : float
        Superimposed dead load pressure for finishes and MEP, in the model's pressure unit
        (kPa for 'kN, m'; ksf for 'kip, ft'; psf for 'lbf, ft'); 0 for none. Required.
    include_self_weight : bool
        Whether to calculate element self-weight from sections and density.
    custom_live_load : float, optional
        Custom live load pressure override, model pressure unit.
    two_way : bool, optional
        Explicitly force two-way floor panel distribution in 3D frames.
    partition_weight : float, optional
        Partition weight for the effective seismic weight (ASCE 7-22 §12.7.2 item 2), model pressure
        unit. A given value > 0 is a provision for partitions, and so is the §4.3.2 requirement for an
        occupancy with a partition allowance (offices) whose specified live load (Table 4.3-1,
        without the partition allowance, or ``custom_live_load``) is below 80 psf (3.83 kPa). Where either applies, the weight is the
        greater of the given value and the §12.7.2 item 2 minimum of 10 psf (0.48 kPa), the minimum
        when omitted, and ``messages`` reports when the minimum is used; elsewhere none is included.
        Stored as the seismic-weight-only case ``partition_case_id``.
    dead_case_id, live_case_id, partition_case_id : str, optional
        Target load patterns, as in ``struct_load.LoadGenerator.apply_gravity_loads`` (its IDs 'Dead',
        'Live', and 'PartitionWeight' when omitted). A new ID creates the pattern. An existing pattern must
        have the same load type (dead loads may go into a 'super_dead' pattern, which keeps its type) and
        is replaced only when it holds no loads or only loads of an earlier run of this tool.

    Every value is in the model's units (one unit rule: no tool takes a unit argument).
    Pressures above 50 kPa (about 1,040 psf) are rejected: no floor load is that large, so such a value
    is a unit mistake (e.g. 105 psf entered in a ksf model).

    Returns
    -------
    ToolResult
        Success result with load cases information, or structured AgentError.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "apply_gravity_loads",
            AgentError(
                error_type="missing_input",
                message="No valid Project or StructuralModel provided to apply_gravity_loads.",
            ),
        )

    try:
        from struct_core import conversion_factor, parse_units
        from struct_load import LoadGenerator
    except ImportError as exc:
        return ToolResult.failure(
            "apply_gravity_loads",
            AgentError(
                error_type="dependency_error",
                message=f"struct_load is unavailable: {exc}",
                possible_causes=["struct_load is not installed in the active conda environment"],
            ),
        )

    from ..unit_text import unit_label

    model_units = parse_units(getattr(project, "units", None) or getattr(project.metadata, "units", None) or defaults.UNITS.value)
    pressures = {"superimposed_dead": superimposed_dead, "custom_live_load": custom_live_load,
                 "partition_weight": partition_weight}
    to_kpa = conversion_factor(model_units, "kN, m", "pressure")
    for name, value in pressures.items():
        if value is not None and abs(value) * to_kpa > _MAX_FLOOR_PRESSURE_KPA:
            unit = unit_label(model_units, "pressure")
            return ToolResult.failure("apply_gravity_loads", AgentError(
                error_type="invalid_input",
                message=(f"{name} = {value:g} {unit} ({abs(value) * to_kpa:,.0f} kPa) is not a floor pressure. Values "
                         f"must strictly be given in the model pressure unit ({unit}).")))

    targets = _given(dead_case_id=dead_case_id, live_case_id=live_case_id, partition_case_id=partition_case_id)
    try:
        generator = LoadGenerator(units=model_units)
        dead_case, live_case = generator.apply_gravity_loads(
            project,
            occupancy=occupancy,
            tributary_width=tributary_width,
            one_way_span=one_way_span,
            superimposed_dead=superimposed_dead,
            include_self_weight=include_self_weight,
            custom_live_load=custom_live_load,
            two_way=two_way,
            partition_weight=partition_weight,
            allow_partial_floor=allow_partial_floor,
            **targets,
        )
    except Exception as exc:
        return ToolResult.failure(
            "apply_gravity_loads",
            AgentError(
                error_type="load_generation_failure",
                message=f"Failed to generate gravity loads: {exc}",
            ),
        )

    partition_case_id = generator.partition_case.id if generator.partition_case is not None else None
    totals = {
        "total_dead_load": _case_total(project, dead_case.id),
        "total_live_load": _case_total(project, live_case.id),
    }
    if partition_case_id is not None:
        totals["total_partition_weight"] = _case_total(project, partition_case_id)
    messages = list(generator.messages)
    if dead_case.load_type == "super_dead":
        carried = "the superimposed dead load and the member self-weight" if include_self_weight else (
            "the superimposed dead load")
        messages.append(f"Load pattern {dead_case.id!r} keeps its load type super_dead and now carries the dead "
                        f"loads: {carried}.")
    return ToolResult.success(
        "apply_gravity_loads",
        data={
            "occupancy": occupancy,
            "tributary_width": tributary_width,
            "dead_case_id": dead_case.id,
            "live_case_id": live_case.id,
            "n_dead_loads": len(dead_case.element_loads),
            "n_live_loads": len(live_case.element_loads),
            "partition_weight_case_id": partition_case_id,
            "loaded_floor_area": getattr(generator, "loaded_floor_area", {}),
            "unloaded_beams": getattr(generator, "unloaded_beams", []),
            # Resultant of each case (dead load includes the member self-weight entries), model force unit
            **totals,
            "force_unit": str(parse_units(getattr(project.metadata, "units", None) or "kN, m").force),
            **({"messages": messages} if messages else {}),
        },
        next_suggested_stage="LOADS_APPLIED",
    )


_MAX_FLOOR_PRESSURE_KPA = 50.0


def _case_total(project: Any, case_id: str) -> float:
    """Total vertical load of one load case (sum of its loads, in the model force unit)."""
    from struct_core import MassSource, MassSourceFactor
    from struct_load.engine.mass_source import calculate_mass_source

    source = MassSource(
        id=f"total_{case_id}", factors=[MassSourceFactor(load_case_id=case_id, factor=1.0)],
        include_element_mass=False, include_added_mass=False,
    )
    res = calculate_mass_source(project, mass_source=source)
    return round(res.total_mass["X"] * res.gravity_accel, 3)


def apply_lateral_loads(
    project: Any,
    *,
    code: str = "ASCE7-22",
    mass_source: Optional[Any] = None,
    distribution: str = "face",
    wind_speed: Optional[float] = None,
    exposure_category: Optional[str] = None,
    tributary_width: Optional[float] = None,
    direction: str = "both",
    eccentricity_ratio: Optional[float] = None,
    storage_live_cases: Optional[list[str]] = None,
    partition_cases: Optional[list[str]] = None,
    snow_cases: Optional[list[str]] = None,
    flat_roof_snow_pressure: float = 0.0,
    seismic_case_id: Optional[str] = None,
    wind_case_id: Optional[str] = None,
) -> ToolResult:
    """
    Calculate and apply ASCE 7 seismic (ELF) and/or wind (MWFRS) lateral forces to the structural model.
    Seismic ELF reads site accelerations, I_e, and directional systems from ``Project.seismic_criteria`` (set via
    ``set_seismic_criteria``) and computes exact directional story seismic weights per ASCE 7-22 §12.7.2.

    Wind loads need ``wind_speed`` and the frame's ``tributary_width`` (model length unit).
    ``seismic_base_shear`` and ``seismic_story_forces`` are always returned as directional dictionaries
    (``{"X": ...}`` in 2D or single-direction X, ``{"Y": ...}`` for single-direction Y, ``{"X": ..., "Y": ...}``
    in 3D ``direction="both"``).
    ``seismic_case_id`` and ``wind_case_id`` name the target patterns, as in ``struct_load.LoadGenerator``
    (``EQ_X``/``EQ_Y`` and ``Wind_X``/``Wind_Y`` when omitted; with ``direction="both"`` the ID gets the
    suffixes ``_X`` and ``_Y``).
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "apply_lateral_loads",
            AgentError(
                error_type="missing_input",
                message="No valid Project provided to apply_lateral_loads.",
            ),
        )

    try:
        from struct_load import LoadGenerator
    except ImportError as exc:
        return ToolResult.failure(
            "apply_lateral_loads",
            AgentError(
                error_type="dependency_error",
                message=f"struct_load is unavailable: {exc}",
            ),
        )

    applied = []
    do_wind = wind_speed is not None and wind_speed > 0
    criteria = getattr(project, "seismic_criteria", None)
    wants_seismic = (criteria is not None) or (not do_wind) or (seismic_case_id is not None)

    if wants_seismic and criteria is None:
        return ToolResult.failure(
            "apply_lateral_loads",
            AgentError(
                error_type="missing_input",
                message=(
                    "Project seismic criteria are not set; call set_seismic_criteria first "
                    "(ASCE 7-22 §11.4, §12.2.1)."
                ),
            ),
        )
    if wants_seismic and criteria.site is None:
        return ToolResult.failure(
            "apply_lateral_loads",
            AgentError(
                error_type="missing_input",
                message=(
                    "Project.seismic_criteria has no site values (site values not given: S_DS and S_D1 are "
                    "required for ELF per ASCE 7-22 §11.4.4 and §12.8.1.1); call set_seismic_criteria with sds and sd1."
                ),
            ),
        )

    results_data: dict[str, Any] = {}
    if do_wind:
        if tributary_width is None:
            return ToolResult.failure("apply_lateral_loads", AgentError(
                error_type="invalid_input", message="Wind loads need tributary_width (the loaded width of the frame)."))
        if exposure_category is None:
            exposure_category = defaults.EXPOSURE_CATEGORY.value
            applied.append(defaults.EXPOSURE_CATEGORY.record())

    from struct_core import parse_units

    model_units = parse_units(getattr(project, "units", None) or getattr(project.metadata, "units", None) or defaults.UNITS.value)
    generator = LoadGenerator(units=model_units)

    try:
        tool_messages: list[str] = []
        if wants_seismic:
            z_diaphs = _rigid_z_diaphragms(project.model)
            if eccentricity_ratio is None:
                if z_diaphs:
                    eff_ecc = float(defaults.ECCENTRICITY_RATIO.value)
                    include_torsion = True
                    applied.append(defaults.ECCENTRICITY_RATIO.record())
                else:
                    eff_ecc = 0.0
                    include_torsion = False
                    tool_messages.append(_NO_RIGID_DIAPHRAGM_TORSION_MESSAGE)
            else:
                try:
                    eff_ecc = float(eccentricity_ratio)
                except (TypeError, ValueError):
                    return ToolResult.failure(
                        "apply_lateral_loads",
                        AgentError(
                            error_type="invalid_input",
                            message=f"eccentricity_ratio must be a finite number in [0.0, 0.15] (ASCE 7-22 §12.8.4.2), got {eccentricity_ratio!r}.",
                        ),
                    )
                if not math.isfinite(eff_ecc) or eff_ecc < 0.0 or eff_ecc > 0.15:
                    return ToolResult.failure(
                        "apply_lateral_loads",
                        AgentError(
                            error_type="invalid_input",
                            message=f"eccentricity_ratio must be finite and in [0.0, 0.15] (ASCE 7-22 §12.8.4.2 / §12.8.4.3), got {eccentricity_ratio!r}.",
                        ),
                    )
                if eff_ecc > 0.0 and not z_diaphs:
                    return ToolResult.failure(
                        "apply_lateral_loads",
                        AgentError(
                            error_type="invalid_input",
                            message=(
                                f"eccentricity_ratio={eff_ecc:g} cannot be applied because the model has no "
                                "horizontal rigid diaphragm (ASCE 7-22 §12.8.4.2 requires a 3D model with rigid "
                                "axis='Z' diaphragms; define_rigid_diaphragms defines them on named stories)."
                            ),
                        ),
                    )
                include_torsion = eff_ecc > 0.0

            seismic_kwargs: dict[str, Any] = dict(
                direction=direction,
                mass_source=mass_source,
                distribution=str(distribution or "face").lower().strip(),
                storage_live_cases=storage_live_cases,
                partition_cases=partition_cases,
                snow_cases=snow_cases,
                flat_roof_snow_pressure=flat_roof_snow_pressure,
                include_accidental_torsion=include_torsion,
                **_given(seismic_case_id=seismic_case_id),
            )
            if include_torsion:
                seismic_kwargs["eccentricity_ratio"] = eff_ecc
            if do_wind:
                generator.check_lateral_targets(
                    project, direction=direction, seismic_case_id=seismic_case_id, wind_case_id=wind_case_id,
                    include_accidental_torsion=include_torsion,
                )
            eq_result, elf_res = generator.apply_lateral_seismic(project, **seismic_kwargs)
            eq_cases = eq_result if isinstance(eq_result, list) else [eq_result]
            if isinstance(eq_result, list):
                results_data["seismic_case_ids"] = [c.id for c in eq_result]
            else:
                results_data["seismic_case_id"] = eq_result.id
            if isinstance(elf_res, dict):
                elf_by_dir = {str(d).upper(): r for d, r in elf_res.items()}
            else:
                dir_key = eq_cases[0].elf_record.direction.upper() if eq_cases[0].elf_record is not None else direction.strip().upper()
                if dir_key not in ("X", "Y"):
                    dir_key = "X"
                elf_by_dir = {dir_key: elf_res}
            results_data["seismic_base_shear"] = {d: r.base_shear for d, r in elf_by_dir.items()}
            results_data["seismic_story_forces"] = {d: dict(r.story_forces) for d, r in elf_by_dir.items()}
            results_data["eccentricity_ratio"] = eff_ecc
            s1_ok = all(r.s1_bound_evaluated for r in elf_by_dir.values())
            if not s1_ok:
                results_data["note"] = (
                    "S1 was not given, so the Cs lower bound 0.5 S1/(R/Ie) of ASCE 7-22 Eq. 12.8-7 "
                    "(required where S1 >= 0.6) was not evaluated."
                )

            from .seismic_criteria import format_criteria_summary, record_seismic_analysis

            centered_cases = [c for c in eq_cases if not c.eccentricity_ratio]
            analysis_rec = record_seismic_analysis(
                project,
                procedure="elf",
                lateral_case_ids=[str(c.id) for c in centered_cases],
                directions=[c.elf_record.direction for c in centered_cases],
            )
            results_data["seismic_analysis"] = analysis_rec.model_dump()
            results_data["elf_records"] = {
                str(c.id): c.elf_record.model_dump(exclude_none=True)
                for c in centered_cases if c.elf_record is not None
            }
            used_dirs = [c.elf_record.direction for c in centered_cases]
            crit_summary = format_criteria_summary(project, directions=used_dirs)
            lim_warnings = crit_summary.pop("warnings", [])
            tool_messages.extend(lim_warnings)
            results_data["seismic_criteria_used"] = crit_summary

            # Keep non-criteria ELF inputs so a member resize regenerates story forces against current criteria
            if mass_source is None:
                inputs = {
                    "code": code, "distribution": distribution, "direction": direction,
                    "eccentricity_ratio": eccentricity_ratio,
                    "storage_live_cases": storage_live_cases, "partition_cases": partition_cases,
                    "snow_cases": snow_cases, "flat_roof_snow_pressure": flat_roof_snow_pressure,
                    "seismic_case_id": seismic_case_id,
                }
                own = {c.elf_record.direction for c in centered_cases}
                earlier = set(analysis_rec.directions) - own
                if not earlier:
                    analysis_rec.elf_inputs = inputs
                elif {k: v for k, v in analysis_rec.elf_inputs.items() if k != "direction"} == {
                    k: v for k, v in inputs.items() if k != "direction"
                }:
                    analysis_rec.elf_inputs = {
                        **inputs,
                        "direction": "both" if set(analysis_rec.directions) == {"x", "y"} else direction,
                    }
                else:
                    analysis_rec.elf_inputs = {}
            else:
                analysis_rec.elf_inputs = {}

        # Apply wind if wind_speed provided
        if do_wind:
            w_result, wind_res = generator.apply_lateral_wind(
                project,
                basic_wind_speed=wind_speed,
                exposure_category=exposure_category,
                tributary_width=tributary_width,
                direction=direction,
                **_given(wind_case_id=wind_case_id),
            )
            if isinstance(w_result, list):
                results_data["wind_case_ids"] = [c.id for c in w_result]
            else:
                results_data["wind_case_id"] = w_result.id
            results_data["wind_base_shear"] = wind_res.total_base_shear
            results_data["wind_story_forces"] = wind_res.story_forces

    except Exception as exc:
        return ToolResult.failure(
            "apply_lateral_loads",
            AgentError(
                error_type="load_generation_failure",
                message=f"Failed to apply lateral loads: {exc}",
            ),
        )

    all_messages = [*generator.messages, *tool_messages]
    if all_messages:
        results_data["messages"] = all_messages
    if applied:
        results_data["defaults_applied"] = [d.model_dump() for d in applied]
        if hasattr(project, "defaults_applied"):
            project.defaults_applied.extend(applied)
    return ToolResult.success(
        "apply_lateral_loads",
        data=results_data,
        next_suggested_stage="LOADS_APPLIED",
    )


def apply_roof_loads(
    project: Any,
    *,
    tributary_width: Optional[float] = None,
    one_way_span: Optional[Literal["x", "y"]] = None,
    two_way: Optional[bool] = None,
    ground_snow_load: Optional[float] = None,
    roof_live_load: Optional[float] = None,
    tributary_area: Optional[float] = None,
    exposure_factor_ce: float = 1.0,
    thermal_factor_ct: float = 1.0,
    risk_category: Optional[str] = None,
    snow_case_id: Optional[str] = None,
    roof_live_case_id: Optional[str] = None,
) -> ToolResult:
    """
    Calculate and apply ASCE 7-22 Snow and/or Roof Live loads to roof framing beams (every value in the model's
    units).

    ASCE 7-22 snow loads carry no importance factor; ``risk_category`` sets the minimum
    low-slope roof snow load (Table 7.3-4). For 2D frames, ``tributary_width`` is required;
    for 3D frames, specify ``one_way_span`` ('x' or 'y') or ``two_way=True``.
    Without ``roof_live_load`` the minimum Lr is reduced for ``tributary_area`` (model area unit) only when
    it is given (ASCE 7-22 Eq. 4.8-1).
    ``snow_case_id`` and ``roof_live_case_id`` name the target patterns, as in
    ``struct_load.LoadGenerator.apply_roof_loads`` ('Snow' and 'RoofLive' when omitted); an existing pattern
    with a target ID must have the same load type and is replaced only when it holds no loads or only loads of
    an earlier run.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "apply_roof_loads",
            AgentError(
                error_type="missing_input",
                message="No valid Project provided to apply_roof_loads.",
            ),
        )

    try:
        from struct_load import LoadGenerator
    except ImportError as exc:
        return ToolResult.failure(
            "apply_roof_loads",
            AgentError(
                error_type="dependency_error",
                message=f"struct_load is unavailable: {exc}",
            ),
        )

    applied = []
    if risk_category is None:
        risk_category = defaults.RISK_CATEGORY.value
        applied.append(defaults.RISK_CATEGORY.record())

    from struct_core import parse_units

    model_units = parse_units(getattr(project, "units", None) or getattr(project.metadata, "units", None) or defaults.UNITS.value)
    try:
        generator = LoadGenerator(units=model_units)
        created = generator.apply_roof_loads(
            project,
            ground_snow_load=ground_snow_load,
            roof_live_load=roof_live_load,
            tributary_width=tributary_width,
            one_way_span=one_way_span,
            two_way=two_way,
            tributary_area=tributary_area,
            exposure_factor_ce=exposure_factor_ce,
            thermal_factor_ct=thermal_factor_ct,
            risk_category=risk_category,
            **_given(snow_case_id=snow_case_id, roof_live_case_id=roof_live_case_id),
        )
    except Exception as exc:
        return ToolResult.failure(
            "apply_roof_loads",
            AgentError(
                error_type="load_generation_failure",
                message=f"Failed to apply roof loads: {exc}",
            ),
        )

    data = {
        "cases_created": list(created.keys()),
        "load_case_ids": [c.id for c in created.values()],
    }
    if applied:
        data["defaults_applied"] = [d.model_dump() for d in applied]
        if hasattr(project, "defaults_applied"):
            project.defaults_applied.extend(applied)

    return ToolResult.success(
        "apply_roof_loads",
        data=data,
        next_suggested_stage="LOADS_APPLIED",
    )


def distribute_area_loads(
    project: Any,
    *,
    target_case_id: Optional[str] = None,
    load_type_filter: Optional[str] = None,
    use_equivalent_uniform: bool = True,
    design_action: str = "moment",
) -> ToolResult:
    """
    Map surface pressures from AreaLoad schemas onto perimeter beam elements using tributary strips.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "distribute_area_loads",
            AgentError(
                error_type="missing_input",
                message="No valid Project provided to distribute_area_loads.",
            ),
        )

    try:
        from struct_load import LoadGenerator
    except ImportError as exc:
        return ToolResult.failure(
            "distribute_area_loads",
            AgentError(
                error_type="dependency_error",
                message=f"struct_load is unavailable: {exc}",
            ),
        )

    try:
        generator = LoadGenerator()
        n_loads = generator.distribute_area_loads(
            project,
            target_case_id=target_case_id,
            load_type_filter=load_type_filter,
            use_equivalent_uniform=use_equivalent_uniform,
            design_action=design_action,
        )
    except Exception as exc:
        return ToolResult.failure(
            "distribute_area_loads",
            AgentError(
                error_type="load_generation_failure",
                message=f"Failed to distribute area loads: {exc}",
            ),
        )

    return ToolResult.success(
        "distribute_area_loads",
        data={
            "distributed_loads_created": n_loads,
            "target_case_id": target_case_id,
        },
        next_suggested_stage="LOADS_APPLIED",
    )


def generate_load_combinations(
    project: Any,
    *,
    standard: str = "ACI318_LRFD",
    orthogonal_seismic: bool = True,
    include_overstrength: bool = False,
    reduce_live_in_seismic: bool = False,
) -> ToolResult:
    """
    Scan existing load cases in the project model and generate standard factored load combinations.
    Seismic combinations read S_DS, per-direction rho and Omega_0, SDC, and vertical_seismic_effect
    from ``Project.seismic_criteria`` per ASCE 7-22 Section 12.4 and Section 12.5.1.2(a) (p. 122).

    Each load pattern needs its ``load_type``, and each wind or seismic pattern its ``direction``; neither
    is guessed from the pattern ID or name (``LoadGenerator.generate_combinations``). The combinations
    created carry ``generated_by='combinations'``; a rerun replaces only those and keeps every other
    combination (the engineer's, an importer's, or one saved before the marker). A new combination ID
    equal to a kept one is refused and nothing changes. The result lists the IDs created
    (``created_combination_ids``), replaced (``replaced_combination_ids``), and kept
    (``kept_combination_ids``).
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "generate_load_combinations",
            AgentError(
                error_type="missing_input",
                message="No valid Project provided to generate_load_combinations.",
            ),
        )

    try:
        from struct_load import LoadGenerator
        from struct_core import parse_units
    except ImportError as exc:
        return ToolResult.failure(
            "generate_load_combinations",
            AgentError(
                error_type="dependency_error",
                message=f"struct_load is unavailable: {exc}",
            ),
        )

    # Strength design unless allowable-stress design is asked for: gpt-oss passed standard="ACI 318-25", which
    # used to fall through to ASD combinations (ACI 318 has no ASD)
    method = "ASD" if "ASD" in str(standard).upper() else "LRFD"
    try:
        model_units = parse_units(getattr(project, "units", None) or getattr(project.metadata, "units", None) or defaults.UNITS.value)
        generator = LoadGenerator(units=model_units)
        comb_kwargs: dict[str, Any] = dict(
            design_method=method,
            orthogonal_seismic=orthogonal_seismic,
            include_overstrength=include_overstrength,
            reduce_live_in_seismic=reduce_live_in_seismic,
        )
        if _has_eccentric_seismic_cases(project.model):
            comb_kwargs["include_eccentric_seismic"] = True
        combs = generator.generate_combinations(project, **comb_kwargs)
    except Exception as exc:
        return ToolResult.failure(
            "generate_load_combinations",
            AgentError(
                error_type="combination_generation_failure",
                message=f"Failed to generate load combinations: {exc}",
            ),
        )

    return ToolResult.success(
        "generate_load_combinations",
        data={
            "standard": standard,
            "method": method,
            "n_combinations": len(combs),
            "created_combination_ids": generator.combination_merge.created,
            "replaced_combination_ids": generator.combination_merge.replaced,
            "kept_combination_ids": generator.combination_merge.kept,
            **({"messages": list(generator.messages)} if getattr(generator, "messages", None) else {}),
        },
        next_suggested_stage="MODEL_VALIDATED",
    )


def apply_self_weight(
    project: Any,
    *,
    target_case_id: Optional[str] = None,
    direction: Optional[str] = None,
) -> ToolResult:
    """
    Materialize member self-weight distributed loads for any load case where include_self_weight=True.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "apply_self_weight",
            AgentError(
                error_type="missing_input",
                message="No valid Project provided to apply_self_weight.",
            ),
        )

    try:
        from struct_load import apply_self_weight as run_apply_self_weight
    except ImportError as exc:
        return ToolResult.failure(
            "apply_self_weight",
            AgentError(
                error_type="dependency_error",
                message=f"struct_load is unavailable: {exc}",
            ),
        )

    try:
        run_apply_self_weight(
            project,
            target_case_id=target_case_id,
            direction=direction,
        )
    except Exception as exc:
        return ToolResult.failure(
            "apply_self_weight",
            AgentError(
                error_type="load_generation_failure",
                message=f"Failed to apply self-weight: {exc}",
            ),
        )

    n_loads = sum(len(lc.element_loads) for lc in project.model.load_cases)
    return ToolResult.success(
        "apply_self_weight",
        data={
            "n_load_cases": len(project.model.load_cases),
            "total_element_loads": n_loads,
        },
        next_suggested_stage="LOADS_APPLIED",
    )


def define_mass_source(
    project: Any,
    *,
    name: str = "Default",
    factors: Optional[dict[str, float]] = None,
    include_element_mass: bool = True,
    include_added_mass: bool = True,
    lateral_only: bool = False,
    asce7_auto: bool = False,
) -> ToolResult:
    """
    Define a commercial-grade Mass Source (m = sum c_i * W_i / g) for dynamic/seismic analysis.

    Parameters
    ----------
    project : Any
        The project container holding the structural model.
    name : str
        Identifier for this mass source definition (default: "Default").
    factors : dict[str, float], optional
        Load case factors converting load to mass (e.g. {"DEAD": 1.0, "STORAGE_LIVE": 0.25, "PARTITION": 1.0}).
        Note: Per ASCE 7-22 Section 12.7.2, 25% live load factor applies strictly to storage areas;
        general floor live load (office, residential, school) is 0% in seismic weight. An ID that names no
        load pattern of the model is refused. With ``asce7_auto`` they replace the automatic factors of those
        patterns.
    include_element_mass : bool
        Whether to include structural element self-masses (rho * A * L) (default: True).
    include_added_mass : bool
        Whether to include lumped nodal/element masses (default: True).
    lateral_only : bool
        Whether dynamic mass participates only in lateral translational/torsional DOFs (UX, UY, RZ in 3D; UX in 2D).
    asce7_auto : bool, default=False
        Whether to construct the ASCE 7-22 §12.7.2 mass source from the load type of each pattern
        (``struct_load.create_asce7_mass_source``: dead and super_dead 100%, storage_live 25%, partition 100%,
        fluid 100%, general live 0%; the pattern ID or name is not read). A pattern without a load type is
        refused, and ``messages`` reports each pattern left out of W with the reason.

    Returns
    -------
    ToolResult
        Success result with directional ``seismic_weight`` (seismic_weight: the effective seismic weight W of
        ASCE 7-22 §12.7.2 per horizontal direction, computed from the active mass source above the base:
        the dead load plus only the load cases the mass source includes (storage live at 25%, partitions,
        permanent equipment, snow at 15% where p_f > 45 psf, roof-garden loads). A §12.7.2 item without a
        load case in the mass source is not included. It is not total_dead_load.), ``total_mass``, and
        ``story_masses`` (``{"X": ...}`` in 2D, ``{"X": ..., "Y": ...}`` in 3D), plus ``center_of_mass``,
        or structured AgentError.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "define_mass_source",
            AgentError(
                error_type="missing_input",
                message="No valid Project provided to define_mass_source.",
            ),
        )

    try:
        from struct_core import MassSource, MassSourceFactor
        from struct_load import calculate_mass_source, create_asce7_mass_source
    except ImportError as exc:
        return ToolResult.failure(
            "define_mass_source",
            AgentError(
                error_type="dependency_error",
                message=f"Required packages (struct_core / struct_load) unavailable: {exc}",
            ),
        )

    pattern_ids = {lc.id for lc in project.model.load_cases}
    unknown = [lc_id for lc_id in (factors or {}) if lc_id not in pattern_ids]
    if unknown:
        return ToolResult.failure(
            "define_mass_source",
            AgentError(
                error_type="invalid_input",
                message=(
                    f"factors name no load pattern of the model: {unknown} (IDs are matched exactly, letter case "
                    f"included). Load patterns: {sorted(str(i) for i in pattern_ids)}."
                ),
            ),
        )

    messages: list[str] = []
    try:
        if asce7_auto:
            ms = create_asce7_mass_source(
                project.model,
                include_element_mass=include_element_mass,
                include_added_mass=include_added_mass,
                lateral_only=lateral_only,
                source_id=name,
                name=f"ASCE 7-22 Effective Seismic Weight ({name})",
                messages=messages,
            )
            if factors:
                existing_f = {f.load_case_id: f for f in ms.factors}
                for lc_id, f_val in factors.items():
                    existing_f[lc_id] = MassSourceFactor(load_case_id=lc_id, factor=float(f_val))
                ms.factors = list(existing_f.values())
                messages.append(
                    f"The given factors {factors} replace the automatic §12.7.2 factors of those load patterns, "
                    "including any pattern reported above as left out of W."
                )
        else:
            factor_objs = []
            if factors:
                for lc_id, f in factors.items():
                    factor_objs.append(MassSourceFactor(load_case_id=lc_id, factor=float(f)))

            ms = MassSource(
                id=name,
                name=name,
                factors=factor_objs,
                include_element_mass=include_element_mass,
                include_added_mass=include_added_mass,
                lateral_only=lateral_only,
            )

        project.model.mass_source = ms
        if not hasattr(project.model, "mass_sources") or project.model.mass_sources is None:
            project.model.mass_sources = []
        existing_idx = next((i for i, s in enumerate(project.model.mass_sources) if s.id == ms.id), None)
        if existing_idx is not None:
            project.model.mass_sources[existing_idx] = ms
        else:
            project.model.mass_sources.append(ms)

        # Evaluate seismic weight & mass distribution
        eval_res = calculate_mass_source(project, mass_source=ms)

    except Exception as exc:
        return ToolResult.failure(
            "define_mass_source",
            AgentError(
                error_type="mass_source_failure",
                message=f"Failed to define/calculate mass source: {exc}",
            ),
        )

    return ToolResult.success(
        "define_mass_source",
        data={
            "mass_source_id": ms.id,
            "seismic_weight": dict(eval_res.total_seismic_weight),
            "total_mass": dict(eval_res.total_mass),
            "center_of_mass": eval_res.center_of_mass,
            "story_masses": {d: dict(sm) for d, sm in eval_res.story_masses.items()},
            "factors": {f.load_case_id: f.factor for f in ms.factors},
            **({"messages": messages} if messages else {}),
        },
        next_suggested_stage="LOADS_APPLIED",
    )
