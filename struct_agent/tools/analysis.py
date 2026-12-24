"""
Analysis tools.

These wrap ``fem2d`` through the existing struct_core adapter. The agent
does not assemble matrices, apply boundary conditions, or solve systems
itself; the fem2d library owns all of that.
"""

from __future__ import annotations

import math
from typing import Any, List, Optional

from .. import defaults
from ..validation.analysis import validate_analysis
from ..validation.model import check_model_for_analysis
from .base import AgentError, ToolResult, rounded_copy
from .model_state import DYNAMIC, STATIC, new_results, stamp_results


def shell_model_refusal(tool_name: str, project: Any) -> Optional[ToolResult]:
    """A failure for a model with shell elements, else None.

    fem3d analyzes shell elements (fem3d/SHELL_PLAN.md), but the agent's load, result, and design tools handle frame
    members only: shell results would be computed and then ignored, and floor loads would still be distributed to the
    frames. Until the shell tools are added (ROADMAP.md §4), the agent's analysis tools refuse such models.
    """
    shells = getattr(getattr(project, "model", None), "shell_elements", None) or []
    if not shells:
        return None
    return ToolResult.failure(
        tool_name,
        AgentError(
            error_type="unsupported_model",
            message=(f"The model has {len(shells)} shell element(s). The agent's analysis, result, and design tools "
                     f"handle frame members only until the shell tools are added (ROADMAP.md §4); fem3d itself "
                     f"analyzes shells (fem3d.adapters.model_from_core)."),
            possible_causes=["Shell elements (slabs or walls) were added to the model"],
        ),
    )


def unstable_model_failure(tool_name: str, exc: Exception) -> Optional[ToolResult]:
    """The failure of an analysis whose model can move without resistance (``structdyn.UnstableModelError`` of the
    solvers, which names the joint and the direction), else None."""
    from structdyn import UnstableModelError

    if not isinstance(exc, UnstableModelError):
        return None
    return ToolResult.failure(tool_name, AgentError(
        error_type="unstable_model",
        message=str(exc),
        possible_causes=[
            "A support is missing or leaves a direction free (a 3D model needs supports against all six rigid movements)",
            "End releases or hinges leave a member, a story, or a joint without resistance",
            "A part of the model is not connected to the rest",
        ],
    ))


def _detect_solver(project: Any, analysis_type: str = "static") -> str:
    """Detect whether a model requires fem2d or fem3d."""
    model = getattr(project, "model", None)
    if model is None:
        return "fem2d"

    dim = getattr(model, "dimension", None)
    if dim:
        if str(dim).upper() == "3D":
            return "fem3d"
        if str(dim).upper() == "2D":
            return "fem2d"

    if getattr(model, "diaphragms", None):
        return "fem3d"

    # Check node 3D coordinates (Z != 0)
    for n in getattr(model, "nodes", []):
        if abs(getattr(n, "z", 0.0)) > 1e-4:
            return "fem3d"

    # Check 3D boundary conditions (uz, rx, ry)
    for s in getattr(model, "supports", []):
        if any(bool(getattr(s, dof, False)) for dof in ("uz", "rx", "ry")):
            return "fem3d"

    v_axis = getattr(model, "vertical_axis", None)
    if v_axis == "z":
        return "fem3d"

    return "fem2d"


def set_second_order_method(project: Any, method: Optional[str]) -> ToolResult:
    """Set ``Project.design_preferences.second_order_method`` (``None`` for first-order, ``'aci_moment_magnification'``
    for ACI 318-25 §6.6.4).

    Changing this switch invalidates designs only (it is hashed in ``design_fingerprint``, never in
    ``model_fingerprint`` or ``case_fingerprint``); existing analysis results remain current.
    Refuses ``'aci_moment_magnification'`` on uncracked concrete frames with the same check as
    ``evaluate_combination``.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "set_second_order_method",
            AgentError(
                error_type="missing_input",
                message="No Project supplied to set_second_order_method.",
                possible_causes=["Project was never created/loaded"],
            ),
        )
    allowed = (None, "aci_moment_magnification")
    if method not in allowed:
        return ToolResult.failure(
            "set_second_order_method",
            AgentError(
                error_type="invalid_input",
                message=(
                    f"second_order_method must be None or 'aci_moment_magnification', got {method!r}."
                ),
            ),
        )
    if method == "aci_moment_magnification":
        from struct_core import cracked_flexural_status
        from .modifiers import stiffness_refusal

        status = cracked_flexural_status(project.model)
        if status.status != "cracked":
            return ToolResult.failure(
                "set_second_order_method",
                AgentError(
                    error_type="invalid_input",
                    message="ACI 318-25 §6.6.3.1.1 requires cracked stiffness. " + stiffness_refusal(status)[1],
                ),
            )
    previous = project.design_preferences.second_order_method
    project.design_preferences.second_order_method = method
    return ToolResult.success(
        "set_second_order_method",
        data={
            "second_order_method": method,
            "previous_method": previous,
        },
    )


def run_analysis(
    project: Any,
    *,
    analysis_case_id: Optional[str] = None,
    analysis_type: str = "static",
    solver: str = "auto",
    pattern_id: Optional[str] = None,
    num_modes: Optional[int] = None,
    include_self_weight: bool = True,
    include_shear_deformation: Optional[bool] = None,
    mass_source: Optional[Any] = None,
) -> ToolResult:
    """
    Run finite element analysis through the struct_core adapters (fem2d or fem3d).

    Parameters
    ----------
    project
        A ``struct_core.Project`` containing the model.
    analysis_case_id
        Required only for modal analysis. The identifier used to store the modal
        ``AnalysisResult`` (passing the ID of a stored ``ModalAnalysis`` case runs
        that case with its stored ``num_modes`` and mass source). For
        ``analysis_type="static"``, omit this argument. Each solved load pattern is stored
        under its own pattern ID (no combinations, envelope, or summary key).
    analysis_type
        ``"static"`` (linear static) or ``"modal"`` (eigenvalue modal analysis).
    solver
        ``"auto"`` (detect based on geometry & analysis type), ``"fem2d"``, or ``"fem3d"``.
    pattern_id
        Which load pattern from the model to solve; ``None`` (or ``"ALL"``) solves
        all load patterns. Combinations are refused (use ``evaluate_combination``).
    num_modes
        Number of modes to compute when ``analysis_type="modal"`` (default:
        ``defaults.MODAL_NUM_MODES``, 12; capped to the model's dynamic DOFs).
        Omit when running a stored ``ModalAnalysis`` case to use its stored count.
    include_self_weight
        Whether to automatically compute and include element self-weight for any
        load pattern where ``self_weight_multiplier > 0`` (default: True).
    include_shear_deformation
        Whether to consider Timoshenko shear deformation in frame/beam elements.
    mass_source
        Optional MassSource definition or ID to use for dynamic mass matrix assembly.

    A static analysis first recomputes the generated loads from the current model (member self-weight and ELF story
    forces, ``recompute_generated_loads``) and reports the values used in ``data["generated_loads"]``.
    """
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "run_analysis",
            AgentError(
                error_type="missing_input",
                message="No Project supplied to run_analysis.",
                possible_causes=["Project was never created/loaded"],
            ),
        )
    refusal = shell_model_refusal("run_analysis", project)
    if refusal is not None:
        return refusal
    resolved_solver = solver.lower().strip()
    if resolved_solver == "auto":
        resolved_solver = _detect_solver(project, analysis_type=analysis_type)
    if resolved_solver not in ("fem2d", "fem3d"):
        return ToolResult.failure(
            "run_analysis",
            AgentError(
                error_type="unsupported_solver",
                message=f"Solver {solver!r} is not recognized. Must be 'auto', 'fem2d', or 'fem3d'.",
                possible_causes=["Typo in solver name"],
            ),
        )
    if analysis_type not in ("static", "modal"):
        dynamic = analysis_type in ("response_spectrum", "rsa")
        return ToolResult.failure(
            "run_analysis",
            AgentError(
                error_type="unsupported_analysis_type",
                message=(f"Analysis type {analysis_type!r} is not supported. Use 'static' or 'modal'"
                         + ("; run a response spectrum analysis with run_response_spectrum." if dynamic else ".")),
                possible_causes=["Unsupported analysis type"],
            ),
        )
    if analysis_type == "static" and analysis_case_id is not None:
        return ToolResult.failure("run_analysis", AgentError(
            error_type="invalid_input", message="Omit analysis_case_id for static analysis. Use pattern_id to select a pattern."
        ))
    if analysis_type == "modal" and not (analysis_case_id and analysis_case_id.strip()):
        return ToolResult.failure("run_analysis", AgentError(
            error_type="missing_input", message="Modal analysis requires analysis_case_id."
        ))
    # D9: a static analysis solves the generated loads (self-weight, ELF story forces) of the current model; a modal
    # analysis reads no load pattern
    generated = None
    if analysis_type == "static":
        from .generated_loads import GeneratedLoadsRefused, recompute_generated_loads, refused_result, solved_patterns

        try:
            generated = recompute_generated_loads(
                project, solved_case_ids=solved_patterns(project.model, pattern_id))
        except GeneratedLoadsRefused as exc:
            return refused_result("run_analysis", exc)
    # P11 (MCP_PLAN.md §3.3): validate_model's issues in what this analysis reads refuse it; the others are warnings
    check = check_model_for_analysis(project, analysis_type, "run_analysis")
    if isinstance(check, ToolResult):
        return check
    if analysis_type == "static":
        from .loads import combination_warnings
        check.extend(combination_warnings(project.model))
    before = dict(project.analysis_results)
    result = analyse_validated_model(
        project, analysis_case_id=analysis_case_id, analysis_type=analysis_type, solver=resolved_solver,
        pattern_id=pattern_id, num_modes=num_modes, include_self_weight=include_self_weight,
        include_shear_deformation=include_shear_deformation, mass_source=mass_source,
        warnings=check,
    )
    if result.ok and analysis_type == "static":
        fresh = new_results(project, before)
        if generated is not None:
            from .generated_loads import attach_elf_summaries

            attach_elf_summaries(project, generated, fresh)
        stamp_results(project, fresh, STATIC, solver=resolved_solver,
                      pattern_id=pattern_id, include_self_weight=include_self_weight)
    if generated is not None:
        result.data["generated_loads"] = rounded_copy(generated)
    return result


def analyse_validated_model(
    project: Any,
    *,
    analysis_case_id: Optional[str],
    analysis_type: str,
    solver: str,
    warnings: List[str],
    pattern_id: Optional[str],
    num_modes: Optional[int],
    include_self_weight: bool,
    include_shear_deformation: Optional[bool],
    mass_source: Optional[Any],
) -> ToolResult:
    """The static or modal analysis of ``run_analysis`` (its parameters, every one given: the defaults are
    ``run_analysis``'s), on a model that ``check_model_for_analysis`` has passed. ``solver`` is ``'fem2d'`` or
    ``'fem3d'``; ``warnings`` are the check's warnings, reported in the result."""
    resolved_solver = solver
    from struct_core import cracked_flexural_status

    status = cracked_flexural_status(project.model)
    cracked = status.status == "cracked"

    from struct_core.analysis_result import format_stiffness_basis

    analysis_notes: list = []
    stiffness_basis = format_stiffness_basis(
        cracked=cracked,
        include_shear_deformation=include_shear_deformation,
    )
    drift_defaults: list = []  # defaults the drift checks applied (reported in the output)
    modal_defaults: list = []
    modal_mass_source_desc: Optional[str] = None
    solved_case_ids: list[str] = []
    solved_frame_checks: list = []

    # -------------------------------------------------------------
    # Static Analysis (load patterns only; combinations are evaluated on demand)
    # -------------------------------------------------------------
    if analysis_type == "static":
        def _solve_single_case(proj: Any, solver_name: str, target_lc_id: Any) -> Any:
            if solver_name == "fem2d":
                from fem2d.adapters import model_from_core, result_to_core
                struct = model_from_core(
                    proj,
                    pattern_id=target_lc_id,
                    validate=False,  # validated above (P11): issues this analysis does not read are warnings
                    include_self_weight=include_self_weight,
                    include_shear_deformation=include_shear_deformation,
                )
                struct.solve()
                res = result_to_core(struct, analysis_case_id=target_lc_id or "LCASE1")
            else:
                from fem3d.adapters import model_from_core as fem3d_model_from_core
                from fem3d.adapters import result_to_core as fem3d_result_to_core
                struct = fem3d_model_from_core(
                    proj,
                    pattern_id=target_lc_id,
                    include_self_weight=include_self_weight,
                    include_shear_deformation=include_shear_deformation,
                )
                struct.solve()
                res = fem3d_result_to_core(struct)
                res.analysis_case_id = target_lc_id or "LCASE1"
            res.stiffness_basis = stiffness_basis
            res.result_type = "case"
            res.carries_factored_actions = False
            return res

        load_patterns = list(getattr(project.model, "load_patterns", []))
        load_combinations = list(getattr(project.model, "load_combinations", []))
        comb_map = {str(c.id): c for c in load_combinations}
        lc_by_str = {str(lc.id): lc for lc in load_patterns}
        if not load_patterns:
            return ToolResult.failure(
                "run_analysis",
                AgentError(
                    error_type="missing_input",
                    message="The model has no load patterns, so a static analysis has nothing to solve. Apply loads "
                            "(apply_gravity_loads, apply_seismic_loads) and generate load combinations first; "
                            "creating a model again starts it without loads.",
                ),
            )
        if pattern_id is not None and str(pattern_id) in comb_map:
            return ToolResult.failure(
                "run_analysis",
                AgentError(
                    error_type="invalid_input",
                    message=(
                        f"run_analysis solves load patterns only; {pattern_id!r} is a load combination. "
                        "Run run_analysis(pattern_id=None) for all patterns and evaluate combinations "
                        "with evaluate_combination or inspect_analysis_results."
                    ),
                ),
            )

        if pattern_id is not None and str(pattern_id).upper() != "ALL":
            req_key = str(pattern_id)
            if req_key not in lc_by_str:
                return ToolResult.failure(
                    "run_analysis",
                    AgentError(
                        error_type="invalid_input",
                        message=(
                            f"Load pattern {pattern_id!r} not found (available: {sorted(lc_by_str)}). "
                            "Use pattern_id=None to solve all load patterns."
                        ),
                    ),
                )
            targets = [lc_by_str[req_key]]
        else:
            targets = load_patterns

        case_results = {}
        for lc in targets:
            try:
                res_lc = _solve_single_case(project, resolved_solver, lc.id)
                case_results[lc.id] = res_lc
            except Exception as exc:
                return unstable_model_failure("run_analysis", exc) or ToolResult.failure(
                    "run_analysis",
                    AgentError(
                        error_type="solver_failure",
                        message=f"{resolved_solver} solver failed on case {lc.id!r}: {exc}",
                    ),
                )

        if pattern_id is None or str(pattern_id).upper() == "ALL":
            # Attach ASCE 7-22 §§12.8.6, 12.8.7, 12.12.1 drift & stability checks directly to ELF pattern results
            try:
                _attach_elf_drift_checks(project, case_results, drift_defaults, status)
            except Exception as exc:
                return ToolResult.failure(
                    "run_analysis",
                    AgentError(
                        error_type="drift_check_failure",
                        message=f"Story drift / stability (ASCE 7-22 §12.12, §12.8.7) evaluation failed: {exc}",
                    ),
                )

        for lc in targets:
            res_lc = case_results[lc.id]
            for note in analysis_notes:
                if note not in res_lc.notes:
                    res_lc.notes.append(note)
            validation = validate_analysis(res_lc)
            if not validation.ok:
                return ToolResult.failure(
                    "run_analysis",
                    AgentError(
                        error_type="empty_result",
                        message=f"Analysis of load pattern {lc.id!r} produced no usable results.",
                        possible_causes=validation.error.possible_causes if validation.error else [],
                    ),
                    data={"analysis_case_id": str(lc.id)},
                )
            project.analysis_results[lc.id] = res_lc
            solved_case_ids.append(str(lc.id))
            solved_frame_checks.extend(res_lc.code_checks)

        analysis_result = case_results[targets[0].id]

    elif analysis_type == "modal":
        try:
            import numpy as np
            from struct_core import AnalysisResult, ModalAnalysis, ModalResult, ModeShape, NodeDisplacement
            from structdyn import MDF
        except ImportError as exc:
            return ToolResult.failure(
                "run_analysis",
                AgentError(error_type="dependency_error", message=f"struct_core/structdyn import error: {exc}"),
            )

        from .analysis_cases import cap_modal_modes, resolve_dynamic_mass_source

        stored_case = next(
            (ac for ac in (getattr(project.model, "analysis_cases", None) or [])
             if str(ac.id) == str(analysis_case_id)),
            None,
        )
        if stored_case is not None and not isinstance(stored_case, ModalAnalysis):
            return ToolResult.failure(
                "run_analysis",
                AgentError(
                    error_type="invalid_input",
                    message=(
                        f"Analysis case {analysis_case_id!r} is a {type(stored_case).__name__} "
                        f"(type={stored_case.type!r}), not a ModalAnalysis case."
                    ),
                ),
            )
        if num_modes is not None and (
            isinstance(num_modes, bool) or not isinstance(num_modes, int) or num_modes <= 0
        ):
            return ToolResult.failure(
                "run_analysis",
                AgentError(error_type="invalid_input", message=f"num_modes must be a positive integer, got {num_modes!r}."),
            )
        if stored_case is not None:
            if num_modes is not None and int(num_modes) != int(stored_case.num_modes):
                return ToolResult.failure(
                    "run_analysis",
                    AgentError(
                        error_type="invalid_input",
                        message=(
                            f"Conflicting mode counts: modal case {analysis_case_id!r} has "
                            f"num_modes={stored_case.num_modes} vs num_modes={num_modes}."
                        ),
                    ),
                )
            requested_modes = int(stored_case.num_modes)
        elif num_modes is not None:
            requested_modes = int(num_modes)
        else:
            requested_modes = int(defaults.MODAL_NUM_MODES.value)
            modal_defaults.append(defaults.MODAL_NUM_MODES.record(analysis_case_id))

        try:
            resolved_ms, modal_mass_source_desc, ms_notes = resolve_dynamic_mass_source(
                project,
                subject=f"modal case {analysis_case_id}",
                stored_case=stored_case,
                explicit_mass_source=mass_source,
            )
            analysis_notes.extend(ms_notes)
        except ValueError as exc:
            return ToolResult.failure("run_analysis", AgentError(error_type="invalid_input", message=str(exc)))
        try:
            if resolved_solver == "fem2d":
                from fem2d.adapters import model_from_core as fem2d_model_from_core
                structure = fem2d_model_from_core(
                    project,
                    validate=False,  # validated above (P11)
                    include_shear_deformation=include_shear_deformation,
                    mass_source=resolved_ms,
                )
            else:
                from fem3d.adapters import model_from_core as fem3d_model_from_core
                structure = fem3d_model_from_core(
                    project,
                    include_shear_deformation=include_shear_deformation,
                    mass_source=resolved_ms,
                )

            structure.number_dofs()
            structure.apply_boundary_conditions()
            # Lumped mass: the convention shared by all dynamic tools and commercial CAE (SAP2000/ETABS)
            mdf = MDF.from_fem(structure, lumped=True)
            if np.max(np.abs(mdf.M)) < 1e-12:
                return ToolResult.failure(
                    "run_analysis",
                    AgentError(
                        error_type="solver_failure",
                        message=f"{resolved_solver} mass matrix is zero. Assign material density (rho) or nodal lumped mass.",
                        possible_causes=["No mass or density is assigned to elements or nodes"],
                    ),
                )

            n_calc, cap_note = cap_modal_modes(mdf, requested_modes)
            if cap_note:
                analysis_notes.append(cap_note)
            omega, phi = mdf.modal.modal_analysis(n_modes=n_calc)
        except Exception as exc:
            return unstable_model_failure("run_analysis", exc) or ToolResult.failure(
                "run_analysis",
                AgentError(
                    error_type="solver_failure",
                    message=f"{resolved_solver} modal analysis failed: {exc}",
                    possible_causes=["Mass matrix is singular (no mass or density assigned to elements/nodes)"],
                ),
            )

        # Build ModeShape schemas & compute modal mass participation ratios
        freqs = omega / (2.0 * np.pi)
        periods = np.where(freqs > 1e-10, 1.0 / freqs, 0.0)

        M_mat = mdf.M
        is_2d_solver = resolved_solver == "fem2d"
        if hasattr(structure, "influence_vector"):
            rx_free = np.asarray(structure.influence_vector("x"), dtype=float)
            ry_free = np.asarray(structure.influence_vector("y"), dtype=float)
            rz_free = None if is_2d_solver else np.asarray(structure.influence_vector("z"), dtype=float)
        else:
            r_x = np.zeros(structure.neq)
            r_y = np.zeros(structure.neq)
            r_z = None if is_2d_solver else np.zeros(structure.neq)
            for nid, node in structure.nodes.items():
                dofs = getattr(node, "dofs", [])
                if len(dofs) >= 2:
                    r_x[dofs[0]] = 1.0
                    r_y[dofs[1]] = 1.0
                if r_z is not None and len(dofs) >= 3:
                    r_z[dofs[2]] = 1.0

            rx_free = r_x[structure.free_dofs]
            ry_free = r_y[structure.free_dofs]
            rz_free = None if r_z is None else r_z[structure.free_dofs]

        total_mx = float(rx_free.T @ M_mat @ rx_free) if len(rx_free) > 0 else 0.0
        total_my = float(ry_free.T @ M_mat @ ry_free) if len(ry_free) > 0 else 0.0
        total_mz = float(rz_free.T @ M_mat @ rz_free) if (rz_free is not None and len(rz_free) > 0) else 0.0

        mode_shapes = []
        for i in range(len(omega)):
            nodal_disps = {}
            part_x = 0.0
            part_y = 0.0
            part_z = 0.0
            if phi is not None and phi.shape[1] > i:
                phi_i = phi[:, i]
                Mn = float(phi_i.T @ M_mat @ phi_i)
                if Mn > 1e-12:
                    Lx = float(phi_i.T @ M_mat @ rx_free)
                    Ly = float(phi_i.T @ M_mat @ ry_free)
                    if total_mx > 1e-12:
                        part_x = min(1.0, max(0.0, (Lx**2) / (Mn * total_mx)))
                    if total_my > 1e-12:
                        part_y = min(1.0, max(0.0, (Ly**2) / (Mn * total_my)))
                    if rz_free is not None and total_mz > 1e-12:
                        Lz = float(phi_i.T @ M_mat @ rz_free)
                        part_z = min(1.0, max(0.0, (Lz**2) / (Mn * total_mz)))

                if hasattr(structure, "expand_displacements"):
                    full_mode = np.asarray(structure.expand_displacements(phi[:, i]), dtype=float).ravel()
                else:
                    full_mode = np.zeros(structure.neq)
                    full_mode[structure.free_dofs] = phi[:, i]
                max_amp = np.max(np.abs(full_mode))
                if max_amp > 1e-12:
                    full_mode /= max_amp

                for nid, node in structure.nodes.items():
                    dofs = getattr(node, "dofs", [])
                    if len(dofs) == 6:
                        nodal_disps[nid] = NodeDisplacement(
                            ux=float(full_mode[dofs[0]]),
                            uy=float(full_mode[dofs[1]]),
                            uz=float(full_mode[dofs[2]]),
                            rx=float(full_mode[dofs[3]]),
                            ry=float(full_mode[dofs[4]]),
                            rz=float(full_mode[dofs[5]]),
                        )
                    elif len(dofs) == 3:
                        nodal_disps[nid] = NodeDisplacement(
                            ux=float(full_mode[dofs[0]]),
                            uy=float(full_mode[dofs[1]]),
                            rz=float(full_mode[dofs[2]]),
                        )

            mode_shapes.append(
                ModeShape(
                    mode_number=i + 1,
                    period=max(float(periods[i]), 1e-6),
                    frequency=max(float(freqs[i]), 1e-6),
                    circular_frequency=max(float(omega[i]), 1e-6),
                    mass_participation_x=part_x,
                    mass_participation_y=part_y,
                    mass_participation_z=part_z,
                    displacements=nodal_disps,
                )
            )

        analysis_result = AnalysisResult(
            analysis_case_id=analysis_case_id,
            result_type="modal",
            modal_result=ModalResult(modes=mode_shapes),
            stiffness_basis=stiffness_basis,
        )
    else:
        raise ValueError(f"analyse_validated_model runs a static or modal analysis, got {analysis_type!r}")

    if analysis_type == "modal":
        for note in analysis_notes:
            if note not in analysis_result.notes:
                analysis_result.notes.append(note)
        project.analysis_results[analysis_case_id] = analysis_result

        validation = validate_analysis(analysis_result)
        if not validation.ok:
            return ToolResult.failure(
                "run_analysis",
                AgentError(
                    error_type="empty_result",
                    message="Analysis completed but produced no usable results.",
                    possible_causes=validation.error.possible_causes if validation.error else [],
                ),
                data={"analysis_case_id": analysis_case_id},
            )

        stamp_results(project, [analysis_result], DYNAMIC, mass_source=mass_source,
                      stored_case_id=None if stored_case is None else str(stored_case.id),
                      solver=resolved_solver, num_modes=requested_modes)
    out_data: dict[str, Any] = {
        **({"analysis_case_id": analysis_case_id} if analysis_type == "modal" else {}),
        "solver_used": resolved_solver,
        "analysis_type": analysis_type,
        "n_element_results": len(analysis_result.element_results),
        "stiffness_basis": stiffness_basis,
    }
    if analysis_type == "static":
        out_data["solved_case_ids"] = solved_case_ids
    if analysis_notes:
        out_data["notes"] = list(analysis_notes)
    if warnings:
        out_data["warnings"] = warnings
    if modal_mass_source_desc is not None:
        out_data["mass_source"] = modal_mass_source_desc
    all_defaults = [*drift_defaults, *modal_defaults]
    if all_defaults:
        out_data["defaults_applied"] = [d.model_dump() for d in all_defaults]
    frame_checks = solved_frame_checks if analysis_type == "static" else analysis_result.code_checks
    if frame_checks:
        dcr_checks = [c for c in frame_checks if c.dcr is not None]
        worst = max(dcr_checks, key=lambda c: float(c.dcr)) if dcr_checks else None
        out_data["frame_checks"] = {
            "n_checks": len(frame_checks),
            "all_passed": all(c.passed for c in frame_checks),
            "governing": (
                {"clause": worst.clause, "description": worst.description, "dcr": round(float(worst.dcr), 4)}
                if worst is not None else None
            ),
        }
    if analysis_result.modal_result and analysis_result.modal_result.modes:
        out_data["n_modes"] = len(analysis_result.modal_result.modes)
        out_data["fundamental_period"] = round(analysis_result.modal_result.modes[0].period, 4)
        out_data["periods"] = [round(m.period, 4) for m in analysis_result.modal_result.modes]
        out_data.update(modal_participation(project, analysis_result.modal_result.modes))

    if analysis_type == "modal" or len(solved_case_ids) == 1:
        if getattr(analysis_result, "node_reactions", None):
            out_data["reactions"] = _reaction_summary(project, analysis_result, details=False)

    return ToolResult.success(
        "run_analysis",
        data=out_data,
        next_suggested_stage="ANALYSIS_COMPLETE",
    )


# ASCE 7-22 §12.9.1.1 (p. 127) Exception threshold: at least 90% of actual mass in each horizontal direction
ASCE7_12_9_1_1_EXCEPTION_RATIO = 0.90
_ASCE7_12_9_1_1_BASIC_RULE_NOTE = (
    "Basic 100% modal mass participation rule (ASCE 7-22 §12.9.1.1, p. 127) is not checked "
    "(no residual rigid mode for T < 0.05 s is computed); evaluated against the 90% Exception."
)


def _asce7_12_9_1_1_direction(modes: list, ratios: list[float]) -> dict[str, Any]:
    """Evaluate ASCE 7-22 §12.9.1.1 Exception (90% cumulative mass participation) for one horizontal direction."""
    first_90: Optional[int] = None
    cum = 0.0
    for i, mode in enumerate(modes):
        cum = math.fsum(ratios[: i + 1])
        if first_90 is None and cum >= ASCE7_12_9_1_1_EXCEPTION_RATIO - 1e-12:
            first_90 = int(mode.mode_number)
    return {
        "cumulative": cum,
        "n_modes": len(modes),
        "last_mode": int(modes[-1].mode_number) if modes else None,
        "first_mode_reaching_90pct": first_90,
        "exception_90pct_met": first_90 is not None,
    }


def modal_participation(project: Any, modes: list) -> dict[str, Any]:
    """Modal mass participation ratios per mode and cumulative, in X (and in Y for a Z-vertical 3D model;
    in a Y-vertical 2D model, Y is vertical and is left out), plus the ASCE 7-22 §12.9.1.1 90% Exception check."""
    from struct_core import vertical_axis

    axes = ("x", "y") if vertical_axis(project.model) == "z" else ("x",)
    out: dict[str, Any] = {}
    directions: dict[str, dict[str, Any]] = {}
    for axis in axes:
        ratios = [float(getattr(m, f"mass_participation_{axis}")) for m in modes]
        out[f"mass_participation_{axis}"] = [round(r, 4) for r in ratios]
        out[f"cumulative_mass_participation_{axis}"] = [round(math.fsum(ratios[: i + 1]), 4) for i in range(len(ratios))]
        directions[axis] = _asce7_12_9_1_1_direction(modes, ratios)
    out["asce7_12_9_1_1"] = {
        "clause": "ASCE 7-22 §12.9.1.1",
        "threshold": ASCE7_12_9_1_1_EXCEPTION_RATIO,
        "basic_100pct_checked": False,
        "basic_rule_note": _ASCE7_12_9_1_1_BASIC_RULE_NOTE,
        "all_directions_met": bool(directions) and all(d["exception_90pct_met"] for d in directions.values()),
        "directions": directions,
    }
    return out


def shear_deformation_use(model: Any, include_shear_deformation: Optional[bool]) -> dict[str, Any]:
    """Which frame elements a run gives shear deformation (Timoshenko beam theory).

    ``include_shear_deformation=None`` uses each element's own ``include_shear_deformation`` flag (the solvers'
    adapters read it); True or False overrides every element. Returns ``elements`` (``"all"``, ``"none"``, or
    ``"mixed"``), the counts ``with_shear`` and ``frame_elements``, and ``source`` (``"element flags"`` or
    ``"run override"``). ``AnalysisResult.stiffness_basis`` records only an override, so this states the rest.
    """
    from struct_core import BeamElement

    frames = [e for e in model.elements if isinstance(e, BeamElement)]
    if include_shear_deformation is None:
        with_shear = sum(1 for e in frames if e.include_shear_deformation)
        source = "element flags"
    else:
        with_shear = len(frames) if include_shear_deformation else 0
        source = "run override"
    if with_shear == 0:
        elements = "none"
    elif with_shear == len(frames):
        elements = "all"
    else:
        elements = "mixed"
    return {"elements": elements, "with_shear": with_shear, "frame_elements": len(frames), "source": source}


def _fluid_ids(model: Any) -> list:
    from struct_load import combination_term
    return [lc.id for lc in model.load_patterns if combination_term(lc) == "F"]


def _dead_and_live_ids(model: Any) -> tuple:
    """Dead-type case IDs and live case IDs using canonical load classification."""
    from struct_load import combination_term

    dead = []
    live = []
    for lc in model.load_patterns:
        term = combination_term(lc)
        if term == "D":
            dead.append(lc.id)
        elif term == "L":
            live.append(lc.id)
    return dead, live


def _attach_elf_drift_checks(project: Any, case_results: dict, defaults_applied: list, flexure: Any) -> None:
    """Attach ASCE 7-22 §§12.8.6, 12.8.7 and 12.12.1 drift/stability checks to each solved ELF lateral pattern, with
    the C_d and I_e of the pattern's own definition (``ElfInputs.parameters``, D27 decision 2). An imported ELF
    pattern uses the C_d and I_e its program states (``ElfRecord.program_values``, D27 S3b); without both its drift
    is not checked (``no_case_parameters``)."""
    from struct_core import frame_stories
    from struct_interpret.asce7_22.drift_stability import unchecked_report

    from .frame_stability import drift_and_stability_checks, gravity_story_load, story_drifts, story_shear
    from .modifiers import unchecked_stiffness

    elf_pairs = [(cid, direction) for cid, direction in project.model.elf_patterns().items()
                 if cid in case_results]
    if not elf_pairs:
        return
    if flexure.status != "cracked":
        rep = unchecked_stiffness("elf", flexure)
        for cid, _ in elf_pairs:
            case_results[cid].drift_stability = rep
        return
    if project.seismic_criteria is None:
        rep = unchecked_report("elf", "no_criteria")
        for cid, _ in elf_pairs:
            case_results[cid].drift_stability = rep
        return
    model = project.model
    stories = frame_stories(model)
    if not stories:
        rep = unchecked_report("elf", "no_frame_stories")
        for cid, _ in elf_pairs:
            case_results[cid].drift_stability = rep
        return
    dead_ids, live_ids = _dead_and_live_ids(model)
    px = gravity_story_load(project, case_results, dead_ids, live_ids)
    cases = {lc.id: lc for lc in model.load_patterns}
    seen_defaults = {(d.name, d.applies_to) for d in defaults_applied}
    for cid, direction in elf_pairs:
        record = cases[cid].elf_record
        if record.inputs is not None:
            case_d = record.inputs.parameters
        elif (record.program_values is not None and record.program_values.cd is not None
              and record.program_values.importance_factor is not None):
            case_d = record.program_values
        else:
            case_results[cid].drift_stability = unchecked_report("elf", "no_case_parameters")
            continue
        drifts, shears = {}, {}
        for story in stories:
            d = story_drifts(model, case_results[cid], story, direction)
            d_max = max(d, key=abs)
            d_mean = sum(d) / len(d)
            key = (story.index, direction)
            drifts[key] = (d_max, d_mean)
            shears[key] = story_shear(model, cases[cid], story, direction)
        local_defaults: list = []
        report, checks = drift_and_stability_checks(project, drifts, shears, px, local_defaults, procedure="elf",
                                                    case_parameters={direction: case_d})
        case_results[cid].drift_stability = report
        case_results[cid].code_checks = checks
        for d_item in local_defaults:
            dk = (d_item.name, d_item.applies_to)
            if dk not in seen_defaults:
                seen_defaults.add(dk)
                defaults_applied.append(d_item)


def _reaction_summary(project: Any, result: Any, details: bool) -> dict:
    """Support reactions of a result in the model force unit: equilibrium totals of a load pattern or combination,
    and (``details``) the largest vertical reaction at a single support.

    An envelope keeps each support's reaction from its governing combination, so the sum over the supports is no
    equilibrium total (nemotron reported the envelope sum as a maximum support reaction and as a base shear).
    """
    from struct_core import parse_units

    reacs = result.node_reactions
    fz_sum = sum(r.fz for r in reacs)
    vertical = "fz" if abs(fz_sum) > 1e-4 or any(abs(r.fz) > 1e-4 for r in reacs) else "fy"
    out: dict = {"force_unit": str(parse_units(project.units).force)}
    n_combos = max((len(er.combination_forces or {}) for er in result.element_results.values()), default=0)
    if n_combos > 1:
        out["note"] = (f"Envelope of {n_combos} load combinations: each support's reaction comes from its governing "
                       "combination, so sums over the supports are not totals. For total reactions and base shear, "
                       "inspect a load pattern or combination by its id.")
    else:
        out["total_vertical_reaction"] = round(abs(sum(getattr(r, vertical) for r in reacs)), 3)
        out["base_shear_x"] = round(abs(sum(r.fx for r in reacs)), 3)
        if vertical == "fz":
            out["base_shear_y"] = round(abs(sum(r.fy for r in reacs)), 3)
    if details and reacs:
        top = max(reacs, key=lambda r: abs(getattr(r, vertical)))
        out["max_support_vertical_reaction"] = {"node_id": top.node_id, "value": round(abs(getattr(top, vertical)), 3)}
    return out


def inspect_analysis_results(
    project: Any,
    analysis_case_id: str,
    element_ids: Optional[List[str]] = None,
    stories: Optional[List[str]] = None,
    member_types: Optional[List[str]] = None,
    max_items: Optional[int] = None,
    sort_by: Optional[str] = None,
) -> ToolResult:
    """Return a structured summary of an analysis case for the agent: the extreme member forces of at most
    ``max_items`` members (default ``defaults.INSPECTOR_MAX_ITEMS``), largest ``sort_by`` force first (``'moment'``,
    ``'shear'``, or ``'axial'``; default ``defaults.ANALYSIS_SORT_BY``), selected by ``element_ids``, ``stories``,
    and ``member_types`` (``result_filters``); the support reactions; and the modes or the time history. The ``filter``
    record counts the members left out."""
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "inspect_analysis_results",
            AgentError(
                error_type="missing_result",
                message="No analysis results attached to the project.",
                possible_causes=["run_analysis was never called"],
            ),
        )

    evaluated_combo = None
    result = (getattr(project, "analysis_results", None) or {}).get(analysis_case_id)
    if result is None:
        comb = next(
            (c for c in (getattr(project.model, "load_combinations", None) or [])
             if str(c.id) == str(analysis_case_id)),
            None,
        )
        if comb is not None:
            from .combination_evaluation import evaluate_combination

            try:
                eval_res, required = evaluate_combination(project, comb)
            except ValueError as exc:
                return ToolResult.failure(
                    "inspect_analysis_results",
                    AgentError(error_type="invalid_input", message=str(exc)),
                )
            if required:
                return ToolResult.failure(
                    "inspect_analysis_results",
                    AgentError(
                        error_type="missing_result",
                        message=(
                            f"Cannot evaluate combination {analysis_case_id!r}. Required analyses: "
                            + "; ".join(dict.fromkeys(r.instruction() for r in required))
                        ),
                    ),
                )
            result = eval_res
            evaluated_combo = comb
        else:
            available_cases = list((getattr(project, "analysis_results", None) or {}).keys())
            available_combos = [str(c.id) for c in (getattr(project.model, "load_combinations", None) or [])]
            return ToolResult.failure(
                "inspect_analysis_results",
                AgentError(
                    error_type="unknown_case",
                    message=f"Analysis case or combination {analysis_case_id!r} not found.",
                    possible_causes=[f"Available results: {available_cases}; combinations: {available_combos}"],
                ),
            )

    from .result_filters import ANALYSIS_SORT_FIELDS, filter_refusal, member_index, select_members

    quantity = defaults.ANALYSIS_SORT_BY if sort_by is None else sort_by
    if quantity not in ANALYSIS_SORT_FIELDS:
        return ToolResult.failure("inspect_analysis_results", AgentError(
            error_type="invalid_input",
            message=f"sort_by must be one of {sorted(ANALYSIS_SORT_FIELDS)}; got {sort_by!r}."))
    rows: dict[str, dict] = {}
    for elem_id, elem_res in result.element_results.items():
        forces = getattr(elem_res, "forces", None) or getattr(elem_res, "section_forces", []) or []
        rows[str(elem_id)] = {
            "n_stations": len(forces),
            "max_axial": float(getattr(elem_res, "max_axial", 0.0) or 0.0),
            "max_moment": float(getattr(elem_res, "max_moment", 0.0) or 0.0),
            "max_shear": float(getattr(elem_res, "max_shear", 0.0) or 0.0),
        }
    index = member_index(project, list(rows))
    refusal = filter_refusal("inspect_analysis_results", index, element_ids, stories, max_items)
    if refusal is not None:
        return ToolResult.failure("inspect_analysis_results", refusal)
    field = ANALYSIS_SORT_FIELDS[quantity]
    order = sorted(rows, key=lambda eid: -abs(rows[eid][field]))
    kept, record = select_members(index, order, element_ids, stories, member_types, max_items,
                                  order_rule=f"largest |{field}| first")
    summary: dict[str, Any] = {
        "analysis_case_id": analysis_case_id,
        "elements": {eid: {"member_type": index[eid][0], "story": index[eid][1], **rows[eid]} for eid in kept},
        "filter": record,
    }
    if evaluated_combo is not None:
        summary["evaluated"] = True
        summary["combination_type"] = evaluated_combo.combination_type

    if getattr(result, "modal_result", None) and getattr(result.modal_result, "modes", None):
        summary["modal"] = {
            "n_modes": len(result.modal_result.modes),
            "periods": [round(m.period, 4) for m in result.modal_result.modes],
            "frequencies": [round(m.frequency, 4) for m in result.modal_result.modes],
            **modal_participation(project, result.modal_result.modes),
        }

    if getattr(result, "node_reactions", None):
        summary["reactions_summary"] = _reaction_summary(project, result, details=True)

    if getattr(result, "time_history_result", None):
        th = result.time_history_result
        summary["time_history"] = {
            "dt": float(th.dt),
            "n_steps": len(th.time_steps),
            "duration": float(th.time_steps[-1].time) if th.time_steps else 0.0,
        }

    return ToolResult.success("inspect_analysis_results", data=summary)
