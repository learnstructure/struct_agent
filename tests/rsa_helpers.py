"""Test helpers of D27 S3a: response spectrum functions and design-level cases defined with the agent tools.

A design spectrum is a function of the model (``define_response_spectrum_function``) named by a stored case with a
design block (``define_response_spectrum_analysis``); both are filled from ``Project.seismic_criteria`` by the one
struct_core mapping. An ad hoc run of ``run_response_spectrum`` is elastic, so a test that ran the design spectrum ad
hoc now defines the case and runs it (``run_design_rsa``)."""

from typing import Any, Optional

ASCE7_ID = "ASCE7"


def asce7_function(project: Any, function_id: str = ASCE7_ID) -> str:
    """Define the ASCE 7-22 two-period design spectrum ``function_id`` filled from the project criteria (once);
    return its ID."""
    from struct_agent import define_response_spectrum_function

    if project.model.get_spectrum_function(function_id) is None:
        res = define_response_spectrum_function(project, function_id, "asce7_22_two_period")
        assert res.ok, res.error
    return function_id


def user_function(project: Any, points: Any, damping_ratio: float = 0.05, function_id: Optional[str] = None) -> str:
    """Define (or replace) a user spectrum function of ``points`` [(T, Sa/g)]; return its ID."""
    from struct_agent import define_response_spectrum_function

    if function_id is None:  # the same curve and damping reuse one function (a pair needs one function)
        pts = [tuple(float(v) for v in p) for p in points]
        same = next((f for f in project.model.response_spectrum_functions if f.kind == "user"
                     and list(f.points) == pts and f.damping_ratio == damping_ratio), None)
        if same is not None:
            return same.id
    fid = function_id or f"USER_{len(project.model.response_spectrum_functions) + 1}"
    res = define_response_spectrum_function(project, fid, "user", points=[list(p) for p in points],
                                            damping_ratio=damping_ratio)
    assert res.ok, res.error
    return fid


_RUN_OPTIONS = ("mass_source", "solver", "include_shear_deformation")


def run_design_rsa(project: Any, analysis_case_id: str, *, direction: str = "x", **options: Any) -> Any:
    """Define the design-level case(s) ``analysis_case_id`` (direction 'x' or 'y'; 'both' defines
    ``<id>_X`` and ``<id>_Y`` as a pair) with the ASCE 7-22 design spectrum filled from the criteria, then run them
    with ``run_response_spectrum``. Case options (modal_case_id, modal_combination, damping_ratio,
    eccentricity_ratio, diaphragm_ax, spectrum_scale, design) go to the definition; run options (mass_source, solver,
    include_shear_deformation) to the run. Returns the run's ToolResult; a refused definition is returned as is."""
    from struct_agent import define_response_spectrum_analysis
    from struct_agent.tools.dynamics import run_response_spectrum

    run = {k: options.pop(k) for k in list(options) if k in _RUN_OPTIONS}
    n_modes = options.pop("n_modes", None)
    fid = asce7_function(project)
    if direction == "both":
        ids = (f"{analysis_case_id}_X", f"{analysis_case_id}_Y")
        res = define_response_spectrum_analysis(project, ids[0], "x", fid, **options)
        if not res.ok:
            return res
        res = define_response_spectrum_analysis(project, ids[1], "y", fid, paired_case_id=ids[0], **options)
        if not res.ok:
            return res
        return run_response_spectrum(project, analysis_case_id=ids[0], paired_case_id=ids[1],
                                     **({"n_modes": n_modes} if n_modes is not None else {}), **run)
    res = define_response_spectrum_analysis(project, analysis_case_id, direction, fid, **options)
    if not res.ok:
        return res
    out = run_response_spectrum(project, analysis_case_id=analysis_case_id,
                                **({"n_modes": n_modes} if n_modes is not None else {}), **run)
    if out.ok:  # the defaults the definition applied, as an ad hoc run reported them
        out.data["defaults_applied"] = [*res.data.get("defaults_applied", []), *out.data.get("defaults_applied", [])]
    return out
