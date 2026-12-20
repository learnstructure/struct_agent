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
from .base import AgentError, ToolResult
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
    if v_axis and str(v_axis).upper() == "Z":
        return "fem3d"

    return "fem2d"


def run_analysis(
    project: Any,
    *,
    analysis_case_id: str,
    analysis_type: str = "static",
    solver: str = "auto",
    load_case_id: Optional[str] = None,
    num_modes: Optional[int] = None,
    include_self_weight: bool = True,
    include_shear_deformation: Optional[bool] = None,
    mass_source: Optional[Any] = None,
    second_order: bool = False,
) -> ToolResult:
    """
    Run finite element analysis through the struct_core adapters (fem2d or fem3d).

    Parameters
    ----------
    project
        A ``struct_core.Project`` containing the model.
    analysis_case_id
        A unique identifier used to store the resulting ``AnalysisResult``
        on the project. For ``analysis_type="modal"``, passing the ID of a stored
        ``ModalAnalysis`` case runs that case with its stored ``num_modes`` and
        mass source.
    analysis_type
        ``"static"`` (linear static) or ``"modal"`` (eigenvalue modal analysis).
    solver
        ``"auto"`` (detect based on geometry & analysis type), ``"fem2d"``, or ``"fem3d"``.
    load_case_id
        Which load case or combination from the model to apply.
        Defaults to ``"envelope"`` if combinations exist, else the first load case.
    num_modes
        Number of modes to compute when ``analysis_type="modal"`` (default:
        ``defaults.MODAL_NUM_MODES``, 12; capped to the model's dynamic DOFs).
        Omit when running a stored ``ModalAnalysis`` case to use its stored count.
    include_self_weight
        Whether to automatically compute and include element self-weight for any
        load case where ``self_weight_multiplier > 0`` (default: True).
    include_shear_deformation
        Whether to consider Timoshenko shear deformation in frame/beam elements.
    mass_source
        Optional MassSource definition or ID to use for dynamic mass matrix assembly.
    second_order
        Include slenderness effects by moment magnification (ACI 318-25 §6.6.4): sway moments of the
        lateral cases are magnified by the story delta_s and column moments by the member delta.
        Requires effective cracked flexural modifiers on all concrete frames. The limit checks are stored on the envelope.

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
    # D9: a static analysis solves the generated loads (self-weight, ELF story forces) of the current model; a modal
    # analysis reads no load pattern
    generated = None
    if analysis_type == "static":
        from .generated_loads import GeneratedLoadsRefused, recompute_generated_loads, refused_result, solved_patterns

        try:
            generated = recompute_generated_loads(
                project, solved_case_ids=solved_patterns(project.model, load_case_id))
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
        load_case_id=load_case_id, num_modes=num_modes, include_self_weight=include_self_weight,
        include_shear_deformation=include_shear_deformation, mass_source=mass_source,
        second_order=second_order, warnings=check,
    )
    if result.ok and analysis_type == "static":
        stamp_results(project, new_results(project, before), STATIC, criteria_read=None, solver=resolved_solver,
                      load_case_id=load_case_id, include_self_weight=include_self_weight, second_order=second_order)
    if generated is not None:
        result.data["generated_loads"] = generated
    return result


def analyse_validated_model(
    project: Any,
    *,
    analysis_case_id: str,
    analysis_type: str,
    solver: str,
    warnings: List[str],
    load_case_id: Optional[str],
    num_modes: Optional[int],
    include_self_weight: bool,
    include_shear_deformation: Optional[bool],
    mass_source: Optional[Any],
    second_order: bool,
) -> ToolResult:
    """The static or modal analysis of ``run_analysis`` (its parameters, every one given: the defaults are
    ``run_analysis``'s), on a model that ``check_model_for_analysis`` has passed. ``solver`` is ``'fem2d'`` or
    ``'fem3d'``; ``warnings`` are the check's warnings, reported in the result. The response spectrum design envelope
    runs its gravity cases with it, under its own check."""
    resolved_solver = solver
    from struct_core import cracked_flexural_status
    from .modifiers import stiffness_refusal

    status = cracked_flexural_status(project.model)
    cracked = status.status == "cracked"
    if second_order and not cracked:
        return ToolResult.failure(
            "run_analysis",
            AgentError(
                error_type="invalid_input",
                message="second_order=True requires cracked concrete frames (ACI 318-25 §6.6.4). " + stiffness_refusal(status)[1],
            ),
        )

    from struct_core.analysis_result import format_stiffness_basis

    analysis_notes: list = []
    stiffness_basis = format_stiffness_basis(
        cracked=cracked,
        include_shear_deformation=include_shear_deformation,
    )
    second_order_report = None
    stability_checks: list = []
    drift_defaults: list = []  # defaults the drift checks applied (reported in the output)
    modal_defaults: list = []
    modal_mass_source_desc: Optional[str] = None

    # -------------------------------------------------------------
    # Static Analysis with Linear Superposition & Enveloping
    # -------------------------------------------------------------
    if analysis_type == "static":
        from struct_core.analysis_result import envelope_results, superpose_results

        def _solve_single_case(proj: Any, solver_name: str, target_lc_id: Optional[str]) -> Any:
            if solver_name == "fem2d":
                from fem2d.adapters import model_from_core, result_to_core
                struct = model_from_core(
                    proj,
                    load_case_id=target_lc_id,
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
                    load_case_id=target_lc_id,
                    include_self_weight=include_self_weight,
                    include_shear_deformation=include_shear_deformation,
                )
                struct.solve()
                res = fem3d_result_to_core(struct)
                res.analysis_case_id = target_lc_id or "LCASE1"
            res.stiffness_basis = stiffness_basis
            return res

        load_cases = list(getattr(project.model, "load_cases", []))
        load_combinations = list(getattr(project.model, "load_combinations", []))
        rsa_case_ids = {
            str(ac.id)
            for ac in (getattr(project.model, "analysis_cases", None) or [])
            if getattr(ac, "type", None) == "response_spectrum"
        }
        static_combinations = [
            c for c in load_combinations
            if not any(str(f.load_case_id) in rsa_case_ids for f in getattr(c, "factors", []))
        ]
        skipped_rsa_combinations = [
            c for c in load_combinations
            if any(str(f.load_case_id) in rsa_case_ids for f in getattr(c, "factors", []))
        ]
        comb_map = {c.id: c for c in load_combinations}
        skipped_rsa_map = {c.id: c for c in skipped_rsa_combinations}
        if not load_cases:
            return ToolResult.failure(
                "run_analysis",
                AgentError(
                    error_type="missing_input",
                    message="The model has no load cases, so a static analysis has nothing to solve. Apply loads "
                            "(apply_gravity_loads, apply_seismic_loads) and generate load combinations first; "
                            "creating a model again starts it without loads.",
                ),
            )
        if load_case_id in skipped_rsa_map:
            rsa_refs = sorted({
                str(f.load_case_id)
                for f in getattr(skipped_rsa_map[load_case_id], "factors", [])
                if str(f.load_case_id) in rsa_case_ids
            })
            return ToolResult.failure(
                "run_analysis",
                AgentError(
                    error_type="invalid_input",
                    message=(
                        f"Combination {load_case_id!r} references response spectrum analysis case(s) {rsa_refs} "
                        "and cannot be solved by static run_analysis; evaluate it with run_response_spectrum."
                    ),
                ),
            )
        is_single_comb = load_case_id in comb_map

        if is_single_comb:
            comb = comb_map[load_case_id]
            factors = {f.load_case_id: float(f.factor) for f in getattr(comb, "factors", [])}
            case_results = {}
            for lc_id in factors:
                try:
                    res_lc = _solve_single_case(project, resolved_solver, lc_id)
                    case_results[lc_id] = res_lc
                    project.analysis_results[lc_id] = res_lc
                except Exception as exc:
                    return ToolResult.failure(
                        "run_analysis",
                        AgentError(
                            error_type="solver_failure",
                            message=f"{resolved_solver} solver failed on case {lc_id!r}: {exc}",
                            possible_causes=["Zero-stiffness mechanism or unstable support"],
                        ),
                    )
            comb_res = superpose_results(case_results, factors, output_case_id=comb.id)
            comb_res.stiffness_basis = stiffness_basis
            comb_res.result_type = "combination"
            is_strength = getattr(comb, "kind", "strength") == "strength" and getattr(comb, "method", "LRFD") == "LRFD"
            comb_res.carries_factored_actions = is_strength
            project.analysis_results[comb.id] = comb_res
            project.analysis_results[analysis_case_id] = comb_res
            analysis_result = comb_res

        elif (
            load_case_id
            and str(load_case_id).upper() not in ("ALL", "TOTAL", "ENVELOPE")
        ):
            try:
                analysis_result = _solve_single_case(project, resolved_solver, load_case_id)
                analysis_result.result_type = "case"
                analysis_result.carries_factored_actions = False
                project.analysis_results[load_case_id] = analysis_result
                project.analysis_results[analysis_case_id] = analysis_result
            except Exception as exc:
                return ToolResult.failure(
                    "run_analysis",
                    AgentError(
                        error_type="solver_failure",
                        message=f"{resolved_solver} solver failed on case {load_case_id!r}: {exc}",
                        possible_causes=["Zero-stiffness mechanism or invalid loading"],
                    ),
                )
        else:
            # 1. Solve each primary load case independently
            case_results = {}
            if load_cases:
                for lc in load_cases:
                    try:
                        res_lc = _solve_single_case(project, resolved_solver, lc.id)
                        case_results[lc.id] = res_lc
                        project.analysis_results[lc.id] = res_lc
                    except Exception as exc:
                        return ToolResult.failure(
                            "run_analysis",
                            AgentError(
                                error_type="solver_failure",
                                message=f"{resolved_solver} solver failed on case {lc.id!r}: {exc}",
                                possible_causes=["Zero-stiffness mechanism or unstable support"],
                            ),
                        )
            else:
                try:
                    res_def = _solve_single_case(project, resolved_solver, "LCASE1")
                    case_results["LCASE1"] = res_def
                    project.analysis_results["LCASE1"] = res_def
                except Exception as exc:
                    return ToolResult.failure(
                        "run_analysis",
                        AgentError(
                            error_type="solver_failure",
                            message=f"{resolved_solver} solver failed on default load case: {exc}",
                            possible_causes=["Zero-stiffness mechanism or unstable support"],
                        ),
                    )

            if static_combinations or len(case_results) > 1:
                try:
                    drift_report, stability_checks = _elf_drift_checks(
                        project, case_results, drift_defaults, status
                    )
                except Exception as exc:
                    return ToolResult.failure(
                        "run_analysis",
                        AgentError(
                            error_type="drift_check_failure",
                            message=f"Story drift / stability (ASCE 7-22 §12.12, §12.8.7) evaluation failed: {exc}",
                        ),
                    )

            if skipped_rsa_combinations:
                analysis_notes.append(
                    f"Skipped {len(skipped_rsa_combinations)} combination(s) referencing response spectrum "
                    "analysis case(s); evaluate them with run_response_spectrum."
                )

            # 2. Linear Superposition for Static Combinations
            if static_combinations:
                def _superpose_all(results: dict) -> list:
                    out = []
                    for comb in static_combinations:
                        factors = {f.load_case_id: float(f.factor) for f in getattr(comb, "factors", [])}
                        comb_res = superpose_results(results, factors, output_case_id=comb.id)
                        comb_res.stiffness_basis = stiffness_basis
                        comb_res.result_type = "combination"
                        is_strength = getattr(comb, "kind", "strength") == "strength" and getattr(comb, "method", "LRFD") == "LRFD"
                        comb_res.carries_factored_actions = is_strength
                        out.append(comb_res)
                    return out

                comb_results = _superpose_all(case_results)
                story_flex_dict = None
                if second_order:
                    try:
                        comb_results, second_order_report, story_flex_dict = _apply_second_order(
                            project, case_results, static_combinations, comb_results, _superpose_all
                        )
                    except Exception as exc:
                        return ToolResult.failure(
                            "run_analysis",
                            AgentError(
                                error_type="second_order_failure",
                                message=f"Slenderness (ACI 318-25 §6.6.4) evaluation failed: {exc}",
                            ),
                        )
                for comb_res in comb_results:
                    if story_flex_dict is not None:
                        comb_res.story_flexibility = story_flex_dict
                    project.analysis_results[comb_res.analysis_case_id] = comb_res
                # 3. Compile Governing Envelope across combinations
                envelope_res = envelope_results(comb_results, output_case_id=analysis_case_id)
                envelope_res.result_type = "envelope"
                envelope_res.carries_factored_actions = True
                envelope_res.stiffness_basis = stiffness_basis
                envelope_res.story_flexibility = story_flex_dict
                envelope_res.drift_stability = drift_report
                envelope_res.code_checks = (second_order_report.checks if second_order_report else []) + stability_checks
                project.analysis_results[analysis_case_id] = envelope_res
                project.analysis_results["envelope"] = envelope_res  # the latest static envelope
                analysis_result = envelope_res
            else:
                # No combinations defined: compute governing envelope across the solved cases
                if len(case_results) == 1:
                    raw_res = list(case_results.values())[0].model_copy(deep=True)
                    raw_res.analysis_case_id = analysis_case_id
                    raw_res.result_type = "case"
                else:
                    raw_res = envelope_results(list(case_results.values()), output_case_id=analysis_case_id)
                    raw_res.result_type = "envelope"
                    raw_res.drift_stability = drift_report
                    raw_res.code_checks = stability_checks
                raw_res.stiffness_basis = stiffness_basis
                raw_res.carries_factored_actions = False
                project.analysis_results[analysis_case_id] = raw_res
                analysis_result = raw_res

        project.active_analysis_case = analysis_case_id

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
                        possible_causes=[
                            "Mass matrix is singular (no mass or density assigned to elements/nodes)",
                            "Unconstrained rigid-body mechanism",
                        ],
                    ),
                )

            n_calc, cap_note = cap_modal_modes(mdf, requested_modes)
            if cap_note:
                analysis_notes.append(cap_note)
            omega, phi = mdf.modal.modal_analysis(n_modes=n_calc)
        except Exception as exc:
            return ToolResult.failure(
                "run_analysis",
                AgentError(
                    error_type="solver_failure",
                    message=f"{resolved_solver} modal analysis failed: {exc}",
                    possible_causes=[
                        "Mass matrix is singular (no mass or density assigned to elements/nodes)",
                        "Unconstrained rigid-body mechanism",
                    ],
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

    if analysis_type == "modal":
        stamp_results(project, [analysis_result], DYNAMIC, mass_source=mass_source, criteria_read=None,
                      stored_case_id=None if stored_case is None else str(stored_case.id),
                      solver=resolved_solver, num_modes=requested_modes)
    out_data: dict[str, Any] = {
        "analysis_case_id": analysis_case_id,
        "solver_used": resolved_solver,
        "analysis_type": analysis_type,
        "n_element_results": len(analysis_result.element_results),
        "stiffness_basis": stiffness_basis,
    }
    if analysis_notes:
        out_data["notes"] = list(analysis_notes)
    if analysis_type == "static" and load_case_id not in comb_map and skipped_rsa_combinations:
        out_data["skipped_rsa_combinations"] = [str(c.id) for c in skipped_rsa_combinations]
    if warnings:
        out_data["warnings"] = warnings
    if second_order_report is not None:
        out_data["second_order"] = second_order_report.as_dict()["stories"]
    if modal_mass_source_desc is not None:
        out_data["mass_source"] = modal_mass_source_desc
    all_defaults = [*drift_defaults, *modal_defaults]
    if all_defaults:
        out_data["defaults_applied"] = [d.model_dump() for d in all_defaults]
    if analysis_result.code_checks:
        dcr_checks = [c for c in analysis_result.code_checks if c.dcr is not None]
        worst = max(dcr_checks, key=lambda c: float(c.dcr)) if dcr_checks else None
        out_data["frame_checks"] = {
            "n_checks": len(analysis_result.code_checks),
            "all_passed": all(c.passed for c in analysis_result.code_checks),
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
        directions[axis.upper()] = _asce7_12_9_1_1_direction(modes, ratios)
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
    return [lc.id for lc in model.load_cases if combination_term(lc) == "F"]


def _dead_and_live_ids(model: Any) -> tuple:
    """Dead-type case IDs and live case IDs using canonical load classification."""
    from struct_load import check_combination_patterns, combination_term

    check_combination_patterns(model, need_directions=False)
    dead = []
    live = []
    for lc in model.load_cases:
        term = combination_term(lc)
        if term == "D":
            dead.append(lc.id)
        elif term == "L":
            live.append(lc.id)
    return dead, live


def _apply_second_order(project: Any, case_results: dict, combinations: list, first_order: list, superpose_all) -> tuple:
    """ACI 318-25 §6.6.4 moment magnification of the combination results (static analysis)."""
    from .frame_stability import (
        SecondOrderReport,
        classify_lateral_cases,
        magnify_member_curvature,
        magnify_sway_cases,
        static_flexibility,
    )

    report = SecondOrderReport()
    lateral = classify_lateral_cases(project.model, case_results)
    magnified_cases = case_results
    flex_dict: dict = {}
    if lateral:
        flexibility = static_flexibility(project, case_results, lateral)
        for (s_idx, d), val in flexibility.items():
            flex_dict.setdefault(d, {})[int(s_idx)] = float(val)
        magnified_cases = magnify_sway_cases(project, case_results, combinations, lateral, flexibility, report)
    second = superpose_all(magnified_cases) if lateral else first_order
    dead_ids, _ = _dead_and_live_ids(project.model)
    first_by_id = {r.analysis_case_id: r for r in first_order}
    combos = magnify_member_curvature(project, second, first_by_id, case_results, combinations, dead_ids, report)
    return combos, report, flex_dict


def _elf_drift_checks(project: Any, case_results: dict, defaults_applied: list, flexure: Any) -> tuple:
    """ASCE 7-22 §§12.8.6, 12.8.7 and 12.12.1 checks from the retained ELF lateral cases."""
    from struct_core import frame_stories
    from struct_interpret.asce7_22.drift_stability import unchecked_report

    from .frame_stability import drift_and_stability_checks, gravity_story_load, story_drifts, story_shear

    analysis = project.elf_analysis
    if flexure.status != "cracked":
        from .modifiers import unchecked_stiffness
        return unchecked_stiffness("elf", flexure), []
    if project.seismic_criteria is None:
        return unchecked_report("elf", "no_criteria"), []
    stories = frame_stories(project.model)
    if not stories:
        return unchecked_report("elf", "no_frame_stories"), []
    if analysis is None or not analysis.lateral_case_ids:
        return unchecked_report("elf", "no_elf_basis"), []
    model = project.model
    cases = {lc.id: lc for lc in model.load_cases}
    drifts, shears = {}, {}
    for cid, direction in zip(analysis.lateral_case_ids, analysis.directions):
        if cid not in case_results:
            raise ValueError(f"Seismic lateral case {cid!r} was not analysed.")
        for story in stories:
            d = story_drifts(model, case_results[cid], story, direction)
            d_max = max(d, key=abs)
            d_mean = sum(d) / len(d)
            key = (story.index, direction)
            if key not in drifts or abs(d_max) > abs(drifts[key][0]):
                drifts[key] = (d_max, d_mean)
                shears[key] = story_shear(model, cases[cid], story, direction)
    dead_ids, live_ids = _dead_and_live_ids(model)
    px = gravity_story_load(project, case_results, dead_ids, live_ids)
    return drift_and_stability_checks(project, drifts, shears, px, defaults_applied, procedure="elf")


def _reaction_summary(project: Any, result: Any, details: bool) -> dict:
    """Support reactions of a result in the model force unit: equilibrium totals of a load case or combination,
    and (``details``) the largest vertical reaction at a single support.

    An envelope keeps each support's reaction from its governing combination, so the sum over the supports is no
    equilibrium total (nemotron reported the envelope sum as a maximum support reaction and as a base shear).
    """
    from struct_core import parse_units

    reacs = result.node_reactions
    fz_sum = sum(r.fz for r in reacs)
    vertical = "fz" if abs(fz_sum) > 1e-4 or any(abs(r.fz) > 1e-4 for r in reacs) else "fy"
    out: dict = {"force_unit": str(parse_units(getattr(project.metadata, "units", None) or "kN, m").force)}
    n_combos = max((len(er.combination_forces or {}) for er in result.element_results.values()), default=0)
    if n_combos > 1:
        out["note"] = (f"Envelope of {n_combos} load combinations: each support's reaction comes from its governing "
                       "combination, so sums over the supports are not totals. For total reactions and base shear, "
                       "inspect a load case or combination by its id.")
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
    if project is None or not getattr(project, "analysis_results", None):
        return ToolResult.failure(
            "inspect_analysis_results",
            AgentError(
                error_type="missing_result",
                message="No analysis results attached to the project.",
                possible_causes=["run_analysis was never called"],
            ),
        )

    result = project.analysis_results.get(analysis_case_id)
    if result is None:
        available = list(project.analysis_results.keys())
        return ToolResult.failure(
            "inspect_analysis_results",
            AgentError(
                error_type="unknown_case",
                message=f"Analysis case {analysis_case_id!r} not found.",
                possible_causes=[f"Available cases: {available}"],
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
