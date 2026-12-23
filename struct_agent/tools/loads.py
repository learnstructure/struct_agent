"""
Loads tools for struct_agent.

Wraps ``struct_load`` into validated, deterministic ToolResult calls.
The agent decides *what* to load (occupancy, criteria); the tools deterministically calculate *how*.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Literal, Optional, Union
from .. import defaults
from .base import AgentError, ToolResult, rounded_copy
from .mass_sources import keeps_generated_mass_source


def _has_eccentric_seismic_cases(model: Any) -> bool:
    """Return True if ``model.load_patterns`` contains any eccentric seismic load pattern."""
    for lc in getattr(model, "load_patterns", None) or []:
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


def _given(**target_ids: Optional[str]) -> dict[str, str]:
    """The target pattern IDs the caller gave; omitted ones are left to the generator's own IDs."""
    return {name: cid for name, cid in target_ids.items() if cid is not None}


_NO_RIGID_DIAPHRAGM_TORSION_MESSAGE = (
    "Accidental torsion (ASCE 7-22 §12.8.4.2) was not applied because the model has no horizontal rigid diaphragm "
    "(define_rigid_diaphragms defines them on named stories)."
)


@keeps_generated_mass_source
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
    super_dead_case_id: Optional[str] = None,
    existing_loads: Optional[str] = None,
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
        have the same load type (dead loads may go into a 'super_dead' pattern, which keeps its type).
        Other loads require existing_loads="add" or "replace".
    super_dead_case_id : str, optional
        Target pattern of the superimposed dead load (load type 'super_dead'; an existing 'dead' pattern also takes
        it). Omitted: ``defaults.SUPER_DEAD_CASE_ID`` ('Superimposed Dead', decision D17), created when absent and
        reported in ``defaults_applied``. The dead pattern then holds the member self-weight alone, so the seismic
        mass source exchanges 1:1 with SAP2000 and ETABS. The ID of the dead pattern puts the superimposed dead load
        with the self-weight in that pattern (the mass source rebuild then names it).

    The project's generated mass source (``MS_ASCE7``) is rebuilt from the new patterns and the change is reported
    (``mass_sources.keeps_generated_mass_source``).

    Every value is in the model's units (one unit rule: no tool takes a unit argument).
    Pressures above 50 kPa (about 1,040 psf) are rejected: no floor load is that large, so such a value
    is a unit mistake (e.g. 105 psf entered in a ksf model).

    Returns
    -------
    ToolResult
        Success result with load patterns information, or structured AgentError.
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

    model_units = parse_units(project.units)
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
    applied = []
    if super_dead_case_id is None:
        sdl_target: Optional[str] = str(defaults.SUPER_DEAD_CASE_ID.value)
        applied.append(defaults.SUPER_DEAD_CASE_ID.record())
    else:
        sdl_target = str(super_dead_case_id).strip()
        if not sdl_target:
            return ToolResult.failure("apply_gravity_loads", AgentError(
                error_type="invalid_input", message="super_dead_case_id must be a non-empty pattern ID."))
    sdl_with_self_weight = sdl_target.lower() == str(targets.get("dead_case_id", "Dead")).lower()
    if not sdl_with_self_weight:
        targets["super_dead_case_id"] = sdl_target
    try:
        generator = LoadGenerator(units=model_units)
        dead_case, live_case = generator.apply_gravity_loads(
            project,
            existing_loads=existing_loads,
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
    gravity_ll = generator.gravity_live_load
    gravity_pw = generator.gravity_partition_weight
    if gravity_ll is None or gravity_pw is None:
        return ToolResult.failure(
            "apply_gravity_loads",
            AgentError(
                error_type="load_generation_failure",
                message="LoadGenerator.apply_gravity_loads did not record resolved live load and partition weight.",
            ),
        )
    pressure_unit = unit_label(model_units, "pressure")
    super_dead_case = generator.super_dead_case
    # total_dead_load: the dead-load resultant, member self-weight plus superimposed dead load, wherever they are
    sdl_total = None if super_dead_case is None else _case_total(project, super_dead_case.id)
    totals = {
        "total_dead_load": _case_total(project, dead_case.id) + (sdl_total or 0.0),
        "total_live_load": _case_total(project, live_case.id),
    }
    if sdl_total is not None:
        totals["total_super_dead_load"] = sdl_total
    if partition_case_id is not None:
        totals["total_partition_weight"] = _case_total(project, partition_case_id)
    messages = list(generator.messages)
    if sdl_with_self_weight:
        messages.append(f"The superimposed dead load is in pattern {dead_case.id!r} with the member self-weight "
                        "(super_dead_case_id names the dead pattern).")
    if dead_case.load_type == "super_dead":
        messages.append(f"Load pattern {dead_case.id!r} keeps its load type super_dead and now carries the dead "
                        "loads: the superimposed dead load.")
    from .model import merge_defaults_applied

    merge_defaults_applied(project, applied, set() if applied else {(defaults.SUPER_DEAD_CASE_ID.name, None)})
    return ToolResult.success(
        "apply_gravity_loads",
        data={
            **({"deleted_loads": generator.deleted_loads} if generator.deleted_loads else {}),
            "occupancy": occupancy,
            "tributary_width": tributary_width,
            "dead_case_id": dead_case.id,
            "super_dead_case_id": dead_case.id if super_dead_case is None else super_dead_case.id,
            "live_case_id": live_case.id,
            "self_weight_case_id": dead_case.id if include_self_weight else None,
            "self_weight_multiplier": dead_case.self_weight_multiplier,
            "n_dead_loads": len(dead_case.element_loads),
            **({} if super_dead_case is None else {"n_super_dead_loads": len(super_dead_case.element_loads)}),
            "n_live_loads": len(live_case.element_loads),
            "live_load": {
                "value": gravity_ll.value,
                "unit": pressure_unit,
                "source": gravity_ll.source,
            },
            "partition_weight": {
                "value": gravity_pw.value,
                "unit": pressure_unit,
                "reason": gravity_pw.reason,
            },
            "partition_weight_case_id": partition_case_id,
            "loaded_floor_area": getattr(generator, "loaded_floor_area", {}),
            "unloaded_beams": getattr(generator, "unloaded_beams", []),
            # Resultant of each case (dead load includes the member self-weight entries), model force unit
            **totals,
            "force_unit": str(parse_units(project.units).force),
            **({"defaults_applied": [d.model_dump() for d in applied]} if applied else {}),
            **({"messages": messages} if messages else {}),
        },
        next_suggested_stage="LOADS_APPLIED",
    )


_MAX_FLOOR_PRESSURE_KPA = 50.0


def _case_total(project: Any, case_id: str) -> float:
    """Total vertical load of one load pattern (sum of its loads, in the model force unit)."""
    from struct_core import vertical_axis
    from struct_link.compare import model_applied_resultant

    # Report the stored gravity takeoff. Between resizing and the next analysis
    # the generated loads still describe the previous sections (D9).
    model = project.model
    case = next((lc for lc in model.load_patterns if lc.id == case_id), None)
    if case is not None and any(load.self_weight_origin for load in (*case.element_loads, *case.shell_loads)):
        stored = case.model_copy(update={"self_weight_multiplier": 0.0})
        model = model.model_copy(update={"load_patterns": [stored]})
    resultant = model_applied_resultant(model, case_id)
    if resultant is None:
        raise ValueError(f"Unknown gravity pattern {case_id!r}.")
    return round(-resultant[1 if vertical_axis(project.model) == "y" else 2], 3)


@keeps_generated_mass_source
def apply_seismic_loads(
    project: Any,
    *,
    direction: str = "both",
    distribution: str = "face",
    eccentricity_ratio: Optional[float] = None,
    mass_source_id: Optional[str] = None,
    storage_live_cases: Optional[list[str]] = None,
    partition_cases: Optional[list[str]] = None,
    snow_cases: Optional[list[str]] = None,
    flat_roof_snow_pressure: Optional[float] = None,
    custom_period: Optional[float] = None,
    period_modal_case_id: Optional[str] = None,
    seismic_case_id: Optional[str] = None,
    existing_loads: Optional[str] = None,
    parameters: Optional[Dict[str, Any]] = None,
) -> ToolResult:
    """
    Define ASCE 7-22 Equivalent Lateral Force (ELF) load patterns and generate their story forces (§12.8).

    The ELF pattern is the one object the user defines (D27 decision 2): its direction, eccentricity, mass source,
    period options, and seismic parameters (S_DS, S_D1, S_1, T_L, I_e, the system, R, C_d). ``parameters`` gives
    any of them explicitly (applied to every direction generated); the others are filled from
    ``Project.seismic_criteria`` for each direction (``struct_core.seismic_parameters_from_criteria``) and reported
    as "filled from Project.seismic_criteria". The definition is stored on each centered pattern
    (``ElfRecord.inputs``): every later analysis run recomputes the story forces from it and the current model
    (``recompute_generated_loads``), as SAP2000 and ETABS do, never from the project criteria.

    mass_source_id names the mass source that gives W. storage_live_cases,
    ``partition_cases``, ``snow_cases``, and ``flat_roof_snow_pressure`` instead state the pattern's own ASCE 7-22
    §12.7.2 selection (the other items by load type; when p_f is not stated and snow patterns are part of W, it is
    read from their recorded ``snow_record``, largest when several, and a snow pattern without a record is refused).
    The
    period T is T_a (§12.8.2.1) unless ``custom_period`` (s) or ``period_modal_case_id`` (a ModalAnalysis case, run
    first: the period of the mode with the largest mass participation in the direction) is given; either is limited
    to C_u T_a (§12.8.2), and the result says so. ``seismic_base_shear`` and ``seismic_story_forces`` are directional
    dictionaries (``{"x": ...}`` in 2D or one direction, ``{"x": ..., "y": ...}`` in 3D ``direction="both"``).
    ``seismic_case_id`` names the target pattern (``EQ_X``/``EQ_Y`` when omitted; with ``direction="both"`` the ID
    gets the suffixes ``_X`` and ``_Y``).
    """
    from pydantic import ValidationError
    from struct_core import ElfInputs, SeismicDesignParameters

    from .spectrum_functions import parameters_message, resolve_seismic_parameters

    from .generated_loads import (
        GeneratedLoadsRefused,
        check_mass_source_id,
        elf_mass_source,
        generate_elf_direction,
        modal_periods,
        period_message,
        rigid_z_diaphragms,
        work_copy,
    )

    def refuse(message: str, error_type: str = "invalid_input", suggested_tool: Optional[str] = None) -> ToolResult:
        return ToolResult.failure("apply_seismic_loads", AgentError(error_type=error_type, message=message,
                                                                    suggested_tool=suggested_tool))

    if project is None or getattr(project, "model", None) is None:
        return refuse("No valid Project provided to apply_seismic_loads.", "missing_input")
    from struct_load import detect_model_dimensionality

    is_3d = detect_model_dimensionality(project.model) == "3d"
    dir_choice = direction
    if dir_choice not in ("both", "x", "y"):
        return refuse(f"direction must be 'x', 'y', or 'both', got {direction!r}.")
    if dir_choice == "y" and not is_3d:
        return refuse("Y-direction lateral seismic load is not applicable to 2D models where Y is the vertical "
                      "gravity axis.")
    active_dirs = ["x", "y"] if (dir_choice == "both" and is_3d) else (["x"] if dir_choice == "both" else [dir_choice])

    applied = []
    tool_messages: list[str] = []
    z_diaphs = rigid_z_diaphragms(project.model)
    if eccentricity_ratio is None:
        if z_diaphs:
            eff_ecc = float(defaults.ECCENTRICITY_RATIO.value)
            applied.append(defaults.ECCENTRICITY_RATIO.record())
        else:
            eff_ecc = 0.0
            tool_messages.append(_NO_RIGID_DIAPHRAGM_TORSION_MESSAGE)
    else:
        try:
            eff_ecc = float(eccentricity_ratio)
        except (TypeError, ValueError):
            return refuse(f"eccentricity_ratio must be a finite number in [0.0, 0.15] (ASCE 7-22 §12.8.4.2), got "
                          f"{eccentricity_ratio!r}.")
        if not math.isfinite(eff_ecc) or eff_ecc < 0.0 or eff_ecc > 0.15:
            return refuse(f"eccentricity_ratio must be finite and in [0.0, 0.15] (ASCE 7-22 §12.8.4.2 / §12.8.4.3), "
                          f"got {eccentricity_ratio!r}.")
        if eff_ecc > 0.0 and not z_diaphs:
            return refuse(f"eccentricity_ratio={eff_ecc:g} cannot be applied because the model has no horizontal rigid "
                          "diaphragm (ASCE 7-22 §12.8.4.2 requires a 3D model with rigid axis='z' diaphragms; "
                          "define_rigid_diaphragms defines them on named stories).")
    include_torsion = eff_ecc > 0.0

    params_by_dir: dict[str, Any] = {}
    param_reports: dict[str, Any] = {}
    try:
        for d in active_dirs:
            values, param_reports[d] = resolve_seismic_parameters(project, d, parameters)
            params_by_dir[d] = SeismicDesignParameters(**values)
    except ValidationError as exc:
        return refuse("; ".join(str(e["msg"]) for e in exc.errors()))
    except ValueError as exc:
        return refuse(str(exc), "missing_input" if "is not set" in str(exc) else "invalid_input")

    if mass_source_id is None and flat_roof_snow_pressure is None \
            and storage_live_cases is None and partition_cases is None and snow_cases is None:
        return refuse("The seismic weight W is not defined. Choose a mass source, or state which storage live, partition "
                      "and snow loads count in W (ASCE 7-22 §12.7.2).", suggested_tool="define_mass_source")
    try:
        common = dict(
            distribution=str(distribution or "").lower().strip(),
            mass_source_id=mass_source_id,
            storage_live_cases=storage_live_cases,
            partition_cases=partition_cases,
            snow_cases=snow_cases,
            flat_roof_snow_pressure=flat_roof_snow_pressure,
            eccentricity_ratio=None if eccentricity_ratio is None else eff_ecc,
            custom_period=custom_period,
            period_modal_case_id=period_modal_case_id,
        )
        inputs_by_dir = {d: ElfInputs(parameters=params_by_dir[d], **common) for d in active_dirs}
        inputs = inputs_by_dir[active_dirs[0]]
        check_mass_source_id(project.model, mass_source_id)
    except ValidationError as exc:
        return refuse("; ".join(str(e["msg"]) for e in exc.errors()))
    except ValueError as exc:
        return refuse(str(exc))

    from struct_load.engine.target_patterns import check_target_patterns, directional_case_ids, seismic_targets

    target_by_dir = directional_case_ids(seismic_case_id, "EQ", list(active_dirs))
    work = work_copy(project)
    gen_messages: list[str] = []
    elf_by_dir: dict[str, Any] = {}
    periods: dict[str, Any] = {}
    try:
        plan = check_target_patterns(work.model, seismic_targets(dict(target_by_dir),
                                                          include_torsion), ignore_case=False, existing_loads=existing_loads)
        modal = modal_periods(work, period_modal_case_id) if period_modal_case_id is not None else None
        for d in active_dirs:
            elf_by_dir[d], periods[d] = generate_elf_direction(
                work, inputs_by_dir[d], d, target_by_dir[d], include_torsion=include_torsion,
                eccentricity_ratio=eff_ecc if include_torsion else None, modal=modal, messages=gen_messages,
                existing_loads=existing_loads,
            )
    except GeneratedLoadsRefused as exc:
        return refuse(str(exc))
    except Exception as exc:
        return refuse(f"Failed to apply seismic loads: {exc}", "load_generation_failure")

    # Write the generated patterns to the project: centered ones first, then the eccentric ones, as one change
    centered_ids = [target_by_dir[d] for d in active_dirs]
    work_by_id = {str(lc.id): lc for lc in work.model.load_patterns}
    eccentric_ids = [str(lc.id) for cid in centered_ids for lc in work.model.load_patterns
                     if lc.elf_record is not None and lc.elf_record.base_case_id == cid]
    for cid in centered_ids + eccentric_ids:
        new = work_by_id[cid]
        index = next((i for i, lc in enumerate(project.model.load_patterns) if str(lc.id) == cid), None)
        if index is None:
            project.model.load_patterns.append(new)
        else:
            project.model.load_patterns[index] = new

    results_data: dict[str, Any] = {}
    created = centered_ids + eccentric_ids
    if len(created) > 1:
        results_data["seismic_case_ids"] = created
    else:
        results_data["seismic_case_id"] = created[0]
    results_data["seismic_base_shear"] = rounded_copy({d: r.base_shear for d, r in elf_by_dir.items()})
    results_data["seismic_story_forces"] = rounded_copy({d: r.story_forces for d, r in elf_by_dir.items()})
    results_data["seismic_weight"] = rounded_copy({d: r.total_weight for d, r in elf_by_dir.items()})
    results_data["period"] = rounded_copy(periods)
    results_data["mass_source"] = elf_mass_source(project, inputs)[1]
    results_data["eccentricity_ratio"] = eff_ecc
    if not all(r.s1_bound_evaluated for r in elf_by_dir.values()):
        results_data["note"] = (
            "S1 was not given, so the Cs lower bound 0.5 S1/(R/Ie) of ASCE 7-22 Eq. 12.8-7 "
            "(required where S1 >= 0.6) was not evaluated."
        )
    for d, cid in zip(active_dirs, centered_ids):
        note = period_message(cid, periods[d])
        if note:
            tool_messages.append(note)
        tool_messages.append(parameters_message(f"ELF pattern {cid!r} ({d})", param_reports[d]))
    results_data["seismic_parameters"] = {
        cid: {"direction": d, **params_by_dir[d].model_dump(), **param_reports[d]}
        for d, cid in zip(active_dirs, centered_ids)
    }

    from .seismic_criteria import format_criteria_summary

    results_data["elf_patterns"] = project.model.elf_patterns()
    # What the generation computed (T and its source, C_s, W, V): reported here and stored by each analysis run on
    # the pattern's result (AnalysisResult.elf_summary), not on the pattern (D27 decision 10)
    from .generated_loads import elf_run_summary

    results_data["elf_summaries"] = rounded_copy({
        cid: elf_run_summary(cid, {
            "direction": d, "method": int(elf_by_dir[d].method_used), "cs": float(elf_by_dir[d].cs),
            "seismic_weight": float(elf_by_dir[d].total_weight), "base_shear": float(elf_by_dir[d].base_shear),
            "period": periods[d], "mass_source": results_data["mass_source"],
        }).model_dump()
        for d, cid in zip(active_dirs, centered_ids)
    })
    crit_summary = format_criteria_summary(project, directions=active_dirs)
    tool_messages.extend(crit_summary.pop("warnings", []))
    results_data["seismic_criteria_used"] = crit_summary

    all_messages = [*gen_messages, *tool_messages]
    if all_messages:
        results_data["messages"] = all_messages
    if applied:
        from .model import merge_defaults_applied

        results_data["defaults_applied"] = [d.model_dump() for d in applied]
        merge_defaults_applied(project, applied, set())
    if plan.deleted:
        results_data["deleted_loads"] = plan.deleted
    return ToolResult.success("apply_seismic_loads", data=results_data, next_suggested_stage="LOADS_APPLIED")


@keeps_generated_mass_source
def apply_wind_loads(
    project: Any,
    *,
    wind_speed: float,
    tributary_width: float,
    building_width: Optional[float] = None,
    wind_speed_unit: Optional[str] = None,
    exposure_category: Optional[str] = None,
    topographic_factor_kzt: Optional[float] = None,
    ground_elevation_factor_ke: Optional[float] = None,
    direction: str = "both",
    wind_case_id: Optional[str] = None,
    existing_loads: Optional[str] = None,
) -> ToolResult:
    """
    Generate ASCE 7-22 MWFRS wind story forces (Chapter 27, Directional Procedure) in wind load patterns.

    Needs the basic wind speed ``wind_speed`` and the frame's ``tributary_width`` (model length unit). V is read in
    mi/h in a model with inch or foot lengths and in m/s in a model with SI lengths (the velocity pressure of ASCE 7-22
    Eq. 26.10-1 or Eq. 26.10-1.SI, ``struct_load.wind_speed_unit``); ``wind_speed_unit`` ('mph' or 'm/s') states
    another unit, and V is converted. V is refused outside 20 to 150 m/s (a unit slip). ``exposure_category``
    (§26.7.3), ``topographic_factor_kzt`` (K_zt, §26.8.2), and ``ground_elevation_factor_ke`` (K_e, §26.9) take the
    reported conventional values of ``defaults`` when omitted. K_d = 0.85 (Table 26.6-1) and G = 0.85 (rigid building,
    §26.11.4, not checked) are reported with their clauses. L/B of the leeward wall C_p (Fig. 27.3-1) is computed per
    direction (L parallel to wind, B normal to it): from the model's plan extents on 3D models, or using
    ``building_width`` (model length unit, normal to the frame's plane) on planar models; ``building_width`` is
    refused for models with plan extent in both horizontal directions. ``wind_case_id`` names the target pattern
    (``Wind_X``/``Wind_Y`` when omitted; with ``direction="both"`` the ID gets the suffixes ``_X`` and ``_Y``). Seismic
    patterns are not touched. ``wind_base_shear`` and ``wind_story_forces`` are directional dictionaries (``{"x": ...}``
    or ``{"x": ..., "y": ...}``), as those of ``apply_seismic_loads``.
    """
    from struct_load.codes.asce7_wind import GUST_FACTOR_RIGID, GUST_FACTOR_SOURCE, KD_MWFRS_BUILDINGS, KD_SOURCE

    from .units_input import check_wind_speed

    def refuse(message: str, error_type: str = "invalid_input") -> ToolResult:
        return ToolResult.failure("apply_wind_loads", AgentError(error_type=error_type, message=message))

    if project is None or getattr(project, "model", None) is None:
        return refuse("No valid Project provided to apply_wind_loads.", "missing_input")
    if tributary_width is None:
        return refuse("Wind loads need tributary_width (the loaded width of the frame).")
    try:
        from struct_load import LoadGenerator, convert_wind_speed, detect_model_dimensionality
        from struct_load import wind_speed_unit as read_unit_of
    except ImportError as exc:
        return refuse(f"struct_load is unavailable: {exc}", "dependency_error")

    from struct_core import parse_units

    from .model import merge_defaults_applied
    from ..unit_text import unit_label

    model_units = parse_units(project.units)
    read_unit = read_unit_of(model_units)
    given_unit = read_unit if wind_speed_unit is None else str(wind_speed_unit).strip()
    if given_unit not in ("mph", "m/s"):
        return refuse(f"wind_speed_unit must be 'mph' or 'm/s', got {wind_speed_unit!r}.")
    try:
        speed = float(wind_speed)
    except (TypeError, ValueError):
        return refuse(f"Wind loads need a positive basic wind speed wind_speed, got {wind_speed!r}.")
    if not (math.isfinite(speed) and speed > 0.0):
        return refuse(f"Wind loads need a positive basic wind speed wind_speed, got {wind_speed!r}.")
    try:
        check_wind_speed(speed, given_unit)
    except ValueError as exc:
        return refuse(str(exc))
    speed_used = convert_wind_speed(speed, given_unit, read_unit)

    dir_choice = direction
    if dir_choice not in ("both", "x", "y"):
        return refuse(f"direction must be 'x', 'y', or 'both', got {direction!r}.")
    if dir_choice == "y" and detect_model_dimensionality(project.model) != "3d":
        return refuse("Y-direction wind load is not applicable to 2D models where Y is the vertical gravity axis.")

    applied = []
    factor_sources: dict[str, str] = {}

    def conventional(value: Any, default: Any) -> Any:
        if value is not None:
            factor_sources[default.name] = "given"
            return value
        applied.append(default.record())
        factor_sources[default.name] = default.source
        return default.value

    exposure = str(conventional(exposure_category, defaults.EXPOSURE_CATEGORY)).strip().upper()
    if exposure not in ("B", "C", "D"):
        return refuse(f"exposure_category must be 'B', 'C', or 'D' (ASCE 7-22 §26.7.3), got {exposure_category!r}.")
    try:
        kzt = float(conventional(topographic_factor_kzt, defaults.TOPOGRAPHIC_FACTOR_KZT))
        ke = float(conventional(ground_elevation_factor_ke, defaults.GROUND_ELEVATION_FACTOR_KE))
    except (TypeError, ValueError):
        return refuse(f"topographic_factor_kzt and ground_elevation_factor_ke must be numbers, got "
                      f"{topographic_factor_kzt!r} and {ground_elevation_factor_ke!r}.")

    if building_width is not None:
        try:
            bw = float(building_width)
        except (TypeError, ValueError):
            return refuse(f"building_width must be a positive finite number, got {building_width!r}.")
        if not (math.isfinite(bw) and bw > 0.0):
            return refuse(f"building_width must be a positive finite number, got {building_width!r}.")

    generator = LoadGenerator(units=model_units)
    try:
        w_result, wind_res = generator.apply_lateral_wind(
            project,
            existing_loads=existing_loads,
            basic_wind_speed=speed_used,
            exposure_category=exposure,
            tributary_width=tributary_width,
            building_width=building_width,
            topographic_factor_kzt=kzt,
            ground_elevation_factor_ke=ke,
            direction=dir_choice,
            **_given(wind_case_id=wind_case_id),
        )
    except Exception as exc:
        return refuse(f"Failed to apply wind loads: {exc}", "load_generation_failure")
    cases = w_result if isinstance(w_result, list) else [w_result]
    by_dir = wind_res if isinstance(wind_res, dict) else {cases[0].direction: wind_res}

    results_data: dict[str, Any] = {}
    if len(cases) > 1:
        results_data["wind_case_ids"] = [c.id for c in cases]
    else:
        results_data["wind_case_id"] = cases[0].id
    results_data["wind_base_shear"] = rounded_copy({d: r.total_base_shear for d, r in by_dir.items()})
    results_data["wind_story_forces"] = rounded_copy({d: r.story_forces for d, r in by_dir.items()})
    results_data["wind_speed_used"] = {"value": round(speed_used, 6), "unit": read_unit}
    if given_unit != read_unit:
        results_data["wind_speed_given"] = {"value": speed, "unit": given_unit}
    results_data["wind_factors"] = {
        "exposure_category": {"value": exposure, "source": factor_sources["exposure_category"]},
        "K_d": {"value": KD_MWFRS_BUILDINGS, "source": KD_SOURCE},
        "G": {"value": GUST_FACTOR_RIGID, "source": GUST_FACTOR_SOURCE},
        "K_zt": {"value": kzt, "source": factor_sources["topographic_factor_kzt"]},
        "K_e": {"value": ke, "source": factor_sources["ground_elevation_factor_ke"]},
    }
    first = next(iter(by_dir.values()))
    results_data["velocity_pressure"] = {
        "unit": unit_label(model_units, "pressure"),
        "K_z": dict(first.kz),
        "q_z": {level: round(q, 6) for level, q in first.qz.items()},
        "q_h": round(first.qh, 6),
    }
    results_data["wind_plan"] = {
        d: {"L": r.plan_length, "B": r.plan_width, "L_over_B": round(r.l_over_b, 6),
            "leeward_Cp": round(r.leeward_cp, 6), "windward_Cp": 0.8}
        for d, r in by_dir.items()
    }
    messages = list(generator.messages)
    if given_unit != read_unit:
        messages.append(f"V = {speed:g} {given_unit} was converted to {speed_used:.4g} {read_unit}, the unit of ASCE 7-22 "
                        f"Eq. {'26.10-1.SI' if read_unit == 'm/s' else '26.10-1'} in this model.")
    messages.append("G = 0.85 assumes a rigid building (fundamental frequency of at least 1 Hz, ASCE 7-22 §26.2 and "
                    "§26.11.4); this is not checked. A flexible building needs G_f of §26.11.5.")
    results_data["messages"] = messages
    if applied:
        results_data["defaults_applied"] = [d.model_dump() for d in applied]
    # a factor given now replaces the record of its default from an earlier call
    merge_defaults_applied(project, applied, {(name, None) for name, src in factor_sources.items() if src == "given"})
    if generator.deleted_loads:
        results_data["deleted_loads"] = generator.deleted_loads
    return ToolResult.success("apply_wind_loads", data=results_data, next_suggested_stage="LOADS_APPLIED")


def _resolve_roof_snow_inputs(
    project: Any,
    *,
    has_snow: bool,
    risk_category: Optional[str],
    exposure_factor_ce: Optional[float],
) -> tuple[Optional[float], Optional[str], list[Any], set[tuple[str, Optional[str]]], dict[str, str]]:
    """Resolve ``risk_category`` and ``exposure_factor_ce`` defaults for ``apply_roof_loads``."""
    from struct_core import normalize_risk_category

    criteria = getattr(project, "seismic_criteria", None)
    stored_rc = getattr(criteria, "risk_category", None) if criteria is not None else None
    stated_rc = None
    if risk_category is not None:
        stated_rc = normalize_risk_category(risk_category)
        if stored_rc is not None and stated_rc != stored_rc:
            raise ValueError(
                f"risk_category={stated_rc!r} differs from Project.seismic_criteria.risk_category={stored_rc!r} "
                "(ASCE 7-22 Table 1.5-1). Omit risk_category to use the stored value, or update seismic_criteria."
            )

    if not has_snow:
        return None, None, [], set(), {}

    applied: list[Any] = []
    overridden: set[tuple[str, Optional[str]]] = set()
    sources: dict[str, str] = {}

    if stated_rc is not None:
        rc = stated_rc
        sources["risk_category"] = "given"
        if stored_rc is None:
            overridden.add(("risk_category", None))
    elif stored_rc is not None:
        rc = stored_rc
        sources["risk_category"] = "Project.seismic_criteria"
    else:
        rc = str(defaults.RISK_CATEGORY.value)
        applied.append(defaults.RISK_CATEGORY.record())
        sources["risk_category"] = defaults.RISK_CATEGORY.source

    if exposure_factor_ce is not None:
        ce = float(exposure_factor_ce)
        if not (math.isfinite(ce) and ce > 0.0):
            raise ValueError(f"exposure_factor_ce must be positive and finite, got {exposure_factor_ce!r}.")
        overridden.add(("exposure_factor_ce", None))
        sources["exposure_factor_ce"] = "given"
    else:
        applied.append(defaults.EXPOSURE_FACTOR_CE.record())
        sources["exposure_factor_ce"] = defaults.EXPOSURE_FACTOR_CE.source
        ce = float(defaults.EXPOSURE_FACTOR_CE.value)

    return ce, rc, applied, overridden, sources


@keeps_generated_mass_source
def apply_roof_loads(
    project: Any,
    *,
    tributary_width: Optional[float] = None,
    one_way_span: Optional[Literal["x", "y"]] = None,
    two_way: Optional[bool] = None,
    ground_snow_load: Optional[float] = None,
    roof_live_load: Optional[float] = None,
    tributary_area: Optional[float] = None,
    exposure_factor_ce: Optional[float] = None,
    thermal_condition: Optional[Literal["heated_unventilated", "unheated", "freezer", "greenhouse"]] = None,
    roof_r_value: Optional[float] = None,
    thermal_factor_ct: Optional[float] = None,
    risk_category: Optional[str] = None,
    snow_case_id: Optional[str] = None,
    roof_live_case_id: Optional[str] = None,
    existing_loads: Optional[str] = None,
) -> ToolResult:
    """
    Calculate and apply ASCE 7-22 Snow and/or Roof Live loads to roof framing beams (every value in the model's
    units).

    ASCE 7-22 snow loads carry no importance factor; ``risk_category`` (from ``Project.seismic_criteria`` when
    stored, else reported default ``defaults.RISK_CATEGORY``; a stated value that differs from the stored one is
    refused) sets the minimum low-slope roof snow load (Table 7.3-4). ``exposure_factor_ce`` takes the reported
    conventional value ``defaults.EXPOSURE_FACTOR_CE`` (1.0, Table 7.3-1) when omitted.

    Thermal factor ``C_t`` has no default: when positive ``ground_snow_load`` is given, either pass
    ``thermal_condition`` (``'heated_unventilated'`` with ``roof_r_value`` per Table 7.3-3, ``'unheated'`` = 1.2,
    ``'freezer'`` = 1.3, or ``'greenhouse'`` = 0.85 per Table 7.3-2) or override directly with ``thermal_factor_ct``.
    ``roof_r_value`` is read in ``h·ft²·°F/Btu`` in models with inch or foot lengths and in ``m²·K/W`` in SI models.
    Stating both ``thermal_condition`` and ``thermal_factor_ct``, or neither when snow is loaded, is refused.

    When positive snow is applied, the computed ``p_f`` and inputs are stored on the snow pattern's ``SnowRecord``.
    For 2D frames, ``tributary_width`` is required; for 3D frames, specify ``one_way_span`` ('x' or 'y') or
    ``two_way=True``. Without ``roof_live_load`` the minimum Lr is reduced for ``tributary_area`` (model area unit)
    only when it is given (ASCE 7-22 Eq. 4.8-1). ``snow_case_id`` and ``roof_live_case_id`` name the target patterns,
    as in ``struct_load.LoadGenerator.apply_roof_loads`` ('Snow' and 'RoofLive' when omitted).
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
        from struct_load import LoadGenerator, roof_r_value_unit
    except ImportError as exc:
        return ToolResult.failure(
            "apply_roof_loads",
            AgentError(
                error_type="dependency_error",
                message=f"struct_load is unavailable: {exc}",
            ),
        )

    if ground_snow_load is not None:
        try:
            pg = float(ground_snow_load)
        except (TypeError, ValueError):
            return ToolResult.failure(
                "apply_roof_loads",
                AgentError(error_type="invalid_input",
                           message=f"ground_snow_load must be a non-negative finite number, got {ground_snow_load!r}."),
            )
        if not (math.isfinite(pg) and pg >= 0.0):
            return ToolResult.failure(
                "apply_roof_loads",
                AgentError(error_type="invalid_input",
                           message=f"ground_snow_load must be non-negative and finite, got {ground_snow_load!r}."),
            )

    has_snow = ground_snow_load is not None and float(ground_snow_load) > 0.0
    try:
        ce, rc, applied, overridden, factor_sources = _resolve_roof_snow_inputs(
            project,
            has_snow=has_snow,
            risk_category=risk_category,
            exposure_factor_ce=exposure_factor_ce,
        )
    except ValueError as exc:
        return ToolResult.failure(
            "apply_roof_loads",
            AgentError(error_type="invalid_input", message=str(exc)),
        )

    from struct_core import parse_units
    from .model import merge_defaults_applied
    from ..unit_text import unit_label

    model_units = parse_units(project.units)
    try:
        generator = LoadGenerator(units=model_units)
        created = generator.apply_roof_loads(
            project,
            existing_loads=existing_loads,
            ground_snow_load=ground_snow_load,
            roof_live_load=roof_live_load,
            tributary_width=tributary_width,
            one_way_span=one_way_span,
            two_way=two_way,
            tributary_area=tributary_area,
            exposure_factor_ce=ce,
            thermal_condition=thermal_condition,
            roof_r_value=roof_r_value,
            thermal_factor_ct=thermal_factor_ct,
            risk_category=rc,
            **_given(snow_case_id=snow_case_id, roof_live_case_id=roof_live_case_id),
        )
    except ValueError as exc:
        return ToolResult.failure(
            "apply_roof_loads",
            AgentError(error_type="invalid_input", message=str(exc)),
        )
    except Exception as exc:
        return ToolResult.failure(
            "apply_roof_loads",
            AgentError(
                error_type="load_generation_failure",
                message=f"Failed to apply roof loads: {exc}",
            ),
        )

    data: dict[str, Any] = {
        "cases_created": list(created.keys()),
        "pattern_ids": [c.id for c in created.values()],
    }
    if "snow" in created and created["snow"].snow_record is not None:
        snow_rec = created["snow"].snow_record
        t_res = generator.snow_thermal_result
        ct_info: dict[str, Any] = (
            {
                "value": snow_rec.thermal_factor_ct,
                "source": t_res.source,
                "table": t_res.table,
                "row": t_res.row,
                "column": t_res.column,
            }
            if t_res is not None
            else {"value": snow_rec.thermal_factor_ct, "source": "given"}
        )
        snow_data: dict[str, Any] = {
            "case_id": created["snow"].id,
            "flat_roof_snow_load": snow_rec.flat_roof_snow_load,
            "ground_snow_load": snow_rec.ground_snow_load,
            "unit": unit_label(model_units, "pressure"),
            "exposure_factor_ce": {"value": snow_rec.exposure_factor_ce, "source": factor_sources["exposure_factor_ce"]},
            "thermal_condition": snow_rec.thermal_condition,
            "thermal_factor_ct": ct_info,
            "risk_category": {"value": snow_rec.risk_category, "source": factor_sources["risk_category"]},
        }
        if generator.snow_minimum_result is not None:
            pm_res = generator.snow_minimum_result
            snow_data["p_m"] = {
                "value": pm_res.value,
                "unit": unit_label(model_units, "pressure"),
                "pf_basic": pm_res.pf_basic,
                "governs": pm_res.governs,
                "table": pm_res.table,
            }
        if snow_rec.roof_r_value is not None:
            snow_data["roof_r_value"] = {"value": snow_rec.roof_r_value, "unit": roof_r_value_unit(model_units)}
        data["snow"] = snow_data
    if "roof_live" in created and generator.roof_live_result is not None:
        lr_res = generator.roof_live_result
        lr_data: dict[str, Any] = {
            "case_id": created["roof_live"].id,
            "value": lr_res.value,
            "unit": unit_label(model_units, "pressure"),
            "source": lr_res.source,
        }
        if lr_res.tributary_area is not None:
            lr_data["tributary_area"] = {
                "value": lr_res.tributary_area,
                "unit": f"{parse_units(model_units).length}²",
            }
        data["roof_live_load"] = lr_data
    if applied:
        data["defaults_applied"] = [d.model_dump() for d in applied]
    if has_snow:
        merge_defaults_applied(project, applied, overridden)

    if generator.deleted_loads:
        data["deleted_loads"] = generator.deleted_loads
    return ToolResult.success(
        "apply_roof_loads",
        data=data,
        next_suggested_stage="LOADS_APPLIED",
    )


@keeps_generated_mass_source
def distribute_area_loads(
    project: Any,
    *,
    target_case_id: Optional[str] = None,
    load_type_filter: Optional[str] = None,
    design_action: str = "moment",
    existing_loads: Optional[str] = None,
) -> ToolResult:
    """Distribute AreaLoad surface pressures onto perimeter beam elements.

    One-way panels emit uniform tributary strip line loads (``q * L / 2``) on beams
    perpendicular to ``span_direction_axis``. Two-way panels emit equivalent uniform line
    loads from 45-degree yield-line trapezoidal/triangular tributary regions (matching
    ``design_action`` ``'moment'`` or ``'shear'``).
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
            existing_loads=existing_loads,
            target_case_id=target_case_id,
            load_type_filter=load_type_filter,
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

    dist = generator.area_load_distribution
    return ToolResult.success(
        "distribute_area_loads",
        data={
            **({"deleted_loads": generator.deleted_loads} if generator.deleted_loads else {}),
            "distributed_loads_created": n_loads,
            "target_case_id": target_case_id,
            "pattern_ids": list(dist.pattern_ids) if dist is not None else [],
            "created_pattern_ids": list(dist.created) if dist is not None else [],
            "replaced_pattern_ids": list(dist.replaced) if dist is not None else [],
        },
        next_suggested_stage="LOADS_APPLIED",
    )


def combination_warnings(model: Any) -> list[str]:
    """Warn only when the model has combinations and a loaded pattern outside all of them."""
    from struct_load import patterns_outside_combinations

    missing = patterns_outside_combinations(model).missing
    if not missing:
        return []
    return [f"Loaded patterns outside all combinations: {', '.join(missing)}. "
            "Please generate the combinations again: generated combinations are built by load type."]


def generate_load_combinations(
    project: Any,
    *,
    standard: str = "ACI318_LRFD",
    orthogonal_seismic: bool = True,
    include_overstrength: bool = False,
    reduce_live_in_seismic: bool = False,
) -> ToolResult:
    """
    Scan existing load patterns in the project model and generate standard factored load combinations.
    Seismic combinations read S_DS, per-direction rho and Omega_0, SDC, and vertical_seismic_effect
    from ``Project.seismic_criteria`` per ASCE 7-22 Section 12.4 and Section 12.5.1.2(a) (p. 122).

    Each load pattern needs its ``load_type``, and each wind or seismic pattern its ``direction``; neither
    is guessed from the pattern ID or name (``LoadGenerator.generate_combinations``). The combinations
    created carry ``generated_by='combinations'``; a rerun replaces only those and keeps every other
    combination (the engineer's or an importer's). A new combination ID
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
        model_units = parse_units(project.units)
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

    warnings = combination_warnings(project.model)
    return ToolResult.success(
        "generate_load_combinations",
        data={
            **({"warnings": warnings} if warnings else {}),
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


@keeps_generated_mass_source
def apply_self_weight(
    project: Any,
    *,
    target_case_id: Optional[str] = None,
    direction: Optional[str] = None,
    self_weight_multiplier: Optional[float] = None,
) -> ToolResult:
    """
    Materialize member self-weight distributed loads for any load pattern where self_weight_multiplier > 0.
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
        run_apply_self_weight(project, target_case_id=target_case_id, direction=direction,
                              self_weight_multiplier=self_weight_multiplier)
    except Exception as exc:
        return ToolResult.failure(
            "apply_self_weight",
            AgentError(
                error_type="load_generation_failure",
                message=f"Failed to apply self-weight: {exc}",
            ),
        )

    n_loads = sum(len(lc.element_loads) for lc in project.model.load_patterns)
    return ToolResult.success(
        "apply_self_weight",
        data={
            "n_load_patterns": len(project.model.load_patterns),
            "total_element_loads": n_loads,
            "patterns": [{"id": lc.id, "self_weight_multiplier": lc.self_weight_multiplier}
                         for lc in project.model.load_patterns],
        },
        next_suggested_stage="LOADS_APPLIED",
    )


def validate_selected_combinations(project: Any, combination_ids: Any) -> list[Any]:
    """Validate an explicit design-combination selection against ``project.model.load_combinations``.

    Requires a non-empty sequence of unique IDs naming existing ``kind == 'strength'`` and
    ``method == 'LRFD'`` combinations (ACI 318-25 §5.3, p. 69; ASCE 7-22 §2.3, p. 7).
    Returns the matching ``LoadCombination`` objects in selection order, or raises ``ValueError``.
    """
    if not isinstance(combination_ids, (list, tuple)) or len(combination_ids) == 0:
        raise ValueError(
            "combination_ids must be a non-empty list of LRFD strength combination IDs, "
            "or None to use all eligible strength combinations in run_design."
        )
    ids: list[str] = []
    seen: set[str] = set()
    duplicates: list[str] = []
    for item in combination_ids:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"combination_ids entries must be non-empty strings, got {item!r}.")
        if item in seen:
            duplicates.append(item)
        else:
            seen.add(item)
            ids.append(item)
    if duplicates:
        raise ValueError(f"combination_ids contains duplicate combination ID(s): {duplicates}.")

    comb_map = {str(c.id): c for c in (getattr(project.model, "load_combinations", None) or [])}
    unknown = [cid for cid in ids if cid not in comb_map]
    if unknown:
        available = sorted(comb_map.keys())
        raise ValueError(
            f"Unknown combination ID(s) {unknown}; available load combinations: {available}."
        )
    ineligible = [
        f"{cid} (kind={comb_map[cid].kind!r}, method={comb_map[cid].method!r}, "
        f"combination_type={comb_map[cid].combination_type!r})"
        for cid in ids
        if comb_map[cid].kind != "strength"
        or comb_map[cid].method != "LRFD"
        or comb_map[cid].combination_type != "linear_add"
    ]
    if ineligible:
        raise ValueError(
            "Selected design combinations must be linear-add strength-level LRFD combinations "
            f"(ACI 318-25 §5.3, p. 69; ASCE 7-22 §2.3, p. 7); envelopes are never designed directly. "
            f"Refused: {', '.join(ineligible)}."
        )
    return [comb_map[cid] for cid in ids]


def select_design_combinations(
    project: Any,
    *,
    combination_ids: Optional[List[str]],
) -> ToolResult:
    """Set or reset ``Project.design_preferences.combination_ids`` (the subset of LRFD strength combinations designed
    by ``run_design``).

    ``combination_ids`` is required (no default): pass ``None`` to reset so ``run_design`` uses all
    eligible strength combinations (mode ``'all_eligible'``), or a non-empty
    list of unique existing ``kind='strength'``, ``method='LRFD'`` combination IDs. Changing this selection
    updates ``design_fingerprint`` only so designs become stale while analysis results remain current.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "select_design_combinations",
            AgentError(
                error_type="missing_input",
                message="No valid Project provided to select_design_combinations.",
            ),
        )
    if combination_ids is None:
        project.design_preferences.combination_ids = None
        return ToolResult.success(
            "select_design_combinations",
            data={
                "combination_ids": None,
                "mode": "all_eligible",
                "n_selected": None,
            },
        )
    try:
        selected = validate_selected_combinations(project, combination_ids)
    except ValueError as exc:
        return ToolResult.failure(
            "select_design_combinations",
            AgentError(error_type="invalid_input", message=str(exc)),
        )
    selected_ids = [str(c.id) for c in selected]
    project.design_preferences.combination_ids = selected_ids
    return ToolResult.success(
        "select_design_combinations",
        data={
            "combination_ids": list(selected_ids),
            "mode": "selected",
            "n_selected": len(selected_ids),
        },
    )


def define_mass_source(
    project: Any,
    *,
    name: Optional[str] = None,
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
    name : str, optional
        Identifier for this mass source definition. Omitted: 'MS_ASCE7' with ``asce7_auto``, else 'Default'.
    factors : dict[str, float], optional
        Load pattern factors converting load to mass (e.g. {"DEAD": 1.0, "STORAGE_LIVE": 0.25, "PARTITION": 1.0}).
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
        fluid 100%, general live 0%; the pattern ID or name is not read; with element mass, a dead pattern that
        carries only member self-weight is left out, since its mass is the element mass). A pattern without a load
        type is refused, and ``messages`` reports each pattern left out of W with the reason.

    ``MS_ASCE7`` defined with ``asce7_auto`` and no ``factors`` is the
    generated source of decision D17 (``MassSource.generated_by``): it is rebuilt from the load types whenever the
    load patterns change (``mass_sources.refresh_generated_mass_source``). Any other definition of ``MS_ASCE7``
    ends automatic updates for that ID.

    Returns
    -------
    ToolResult
        Success result with directional ``seismic_weight`` (seismic_weight: the effective seismic weight W of
        ASCE 7-22 §12.7.2 per horizontal direction, computed from the selected mass source above the base:
        the dead load plus only the load patterns the mass source includes (storage live at 25%, partitions,
        permanent equipment, snow at 15% where p_f > 45 psf, roof-garden loads). A §12.7.2 item without a
        load pattern in the mass source is not included. It is not total_dead_load.), ``total_mass``, and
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

    pattern_ids = {lc.id for lc in project.model.load_patterns}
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

    from .mass_sources import (
        GENERATED_MASS_SOURCE_ID,
        build_generated_mass_source,
        generated_mass_source,
        release_generated_mass_source,
    )

    if name is None:
        name = GENERATED_MASS_SOURCE_ID if asce7_auto else "Default"
    messages: list[str] = []
    try:
        if asce7_auto and name == GENERATED_MASS_SOURCE_ID and not factors:
            flags = MassSource(id=name, include_element_mass=include_element_mass,
                               include_added_mass=include_added_mass, lateral_only=lateral_only)
            ms = build_generated_mass_source(project, like=flags, messages=messages)
            messages.append(f"Mass source {name} is generated (decision D17): it is rebuilt from the load types "
                            "whenever the load patterns change, until it is edited.")
        elif asce7_auto:
            ms = create_asce7_mass_source(
                project.model,
                include_element_mass=include_element_mass,
                include_added_mass=include_added_mass,
                lateral_only=lateral_only,
                units=project.units,
                source_id=name,
                name=f"ASCE 7-22 Effective Seismic Weight ({name})",
                messages=messages,
            )
            if factors:
                existing_f = {f.pattern_id: f for f in ms.factors}
                for lc_id, f_val in factors.items():
                    existing_f[lc_id] = MassSourceFactor(pattern_id=lc_id, factor=float(f_val))
                ms.factors = list(existing_f.values())
                messages.append(
                    f"The given factors {factors} replace the automatic §12.7.2 factors of those load patterns, "
                    "including any pattern reported above as left out of W."
                )
        else:
            factor_objs = []
            if factors:
                for lc_id, f in factors.items():
                    factor_objs.append(MassSourceFactor(pattern_id=lc_id, factor=float(f)))

            ms = MassSource(
                id=name,
                name=name,
                factors=factor_objs,
                include_element_mass=include_element_mass,
                include_added_mass=include_added_mass,
                lateral_only=lateral_only,
            )

        previous = generated_mass_source(project.model)
        if previous is not None and ms.generated_by is None and previous.id == ms.id:
            messages.extend(release_generated_mass_source(project.model, "it was defined again by define_mass_source"))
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
            "factors": {f.pattern_id: f.factor for f in ms.factors},
            "generated": ms.generated_by is not None,
            **({"messages": messages} if messages else {}),
        },
        next_suggested_stage="LOADS_APPLIED",
    )
