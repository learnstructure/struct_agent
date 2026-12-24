"""Studio Phase 3 step C9: ASCE 7-22 §12.9.1.4 scaling of response spectrum results, the shear deformation of the
dynamic tools, and the structured story results of a response spectrum run.

- §12.9.1.4.1: V is the §12.8 base shear of the ELF code (``struct_load.calculate_elf_story_forces``), with W from
  the response spectrum's mass source and h_n above the base; a note names an ELF pattern with another W.
- §12.9.1.4.2: where S_1 >= 0.6 and V_t < C_s W (C_s of Eq. 12.8-7), every displacement is multiplied by C_s W/V_t.
- ``include_shear_deformation=None`` uses each element's flag in ``run_response_spectrum`` and ``run_time_history``.
- ``data["story_results"]``: story forces, shears, drifts, and the drift-check values per direction.
"""

from __future__ import annotations

from struct_agent import apply_aci_stiffness_modifiers
import pytest

from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.dynamics import run_response_spectrum, run_time_history
from struct_agent.tools.frame_stability import drift_and_stability_checks as _drift_and_stability_checks
from struct_agent.tools.loads import apply_gravity_loads, apply_seismic_loads, define_mass_source
from struct_agent.tools.model import create_frame_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria
from rsa_helpers import run_design_rsa


def _frame_3d(num_stories: int = 3, story_height: float = 3.5):
    proj = create_frame_model(
        fc=27580.0, bays_x=2, bays_y=1, bay_width=6.0, num_stories=num_stories, story_height=story_height,
        dimension="3d",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5, two_way=True).ok
    return proj


def _basement_frame(base: float):
    """A six-story 3D frame whose lowest stories are basements: supports at z = 0, base (ground level) at ``base``."""
    proj = _frame_3d(num_stories=6)
    proj.model.base_elevation = base
    proj.model.stories = [s for s in proj.model.stories if s.elevation > base + 1e-9]
    return proj


# ---------------------------------------------------------------------------------------------------------------------
# §12.9.1.4.1: one W and one h_n
# ---------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("base, sd1, hn, period_limited", [
    (7.0, 0.4, 14.0, True), # T_modal > C_u T_a of h_n = 14.0 m (not of the 21.0 m from the lowest node)
    (3.5, 0.2, 17.5, False), # T_modal < C_u T_a; V_t < V
])
def test_rsa_scaling_v_equals_the_elf_v_with_h_n_above_the_base(base, sd1, hn, period_limited):
    """On a frame with basements (base above the lowest node), the §12.9.1.4 V of the response spectrum equals the
    ELF V of apply_seismic_loads for the same mass source and period: h_n is measured from the base, not as the
    highest node minus the lowest (21.0 m), so C_u T_a, the period used, and V are those of the ELF. The force
    factor is V/V_t >= 1 where V_t < V, else 1."""
    proj = _basement_frame(base)
    assert set_seismic_criteria(proj, sds=1.0, sd1=sd1, s1=0.4, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    assert define_mass_source(proj, name="MS1", asce7_auto=True).ok
    res = run_design_rsa(proj, analysis_case_id="RSA", direction="x",
                                mass_source="MS1")
    assert res.ok, res.error
    scaling = res.data["elf_scaling"]
    info = scaling["directions"]["x"]
    assert scaling["base_elevation"] == pytest.approx(base)
    assert scaling["hn"] == pytest.approx(hn)
    assert (info["modal_period"] > info["period_used"]) is period_limited

    elf = apply_seismic_loads(proj, direction="x", mass_source_id="MS1", custom_period=info["modal_period"])
    assert elf.ok, elf.error
    (record,) = elf.data["elf_summaries"].values()  # what the ELF generation computed (D27 S3b)
    assert info["seismic_weight"] == record["seismic_weight"]
    assert info["period_used"] == pytest.approx(record["period_used"], rel=1e-12)
    assert info["elf_base_shear"] == record["base_shear"]

    stored = proj.analysis_results["RSA"].rsa_summary.direction("x").scaling  # full precision
    vt, v = stored.modal_base_shear, stored.elf_base_shear
    assert stored.force_scale_factor == pytest.approx(max(1.0, v / vt), rel=1e-12)
    assert info["scale_factor"] == pytest.approx(stored.force_scale_factor, rel=5e-6)  # the tool data shows six digits
    assert res.data["base_shear_by_direction"]["x"] == pytest.approx(max(vt, v), rel=1e-12)
    if not period_limited:
        assert vt < v and stored.force_scale_factor > 1.0


def test_rsa_notes_an_elf_pattern_with_another_mass_source():
    """An ELF pattern whose W came from another mass source than the response spectrum's gets a note naming both
    sources and both W values; with the same source there is no note."""
    proj = _frame_3d(num_stories=2)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.4, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    dead = [lc.id for lc in proj.model.load_patterns if lc.load_type in ("dead", "super_dead")]
    assert define_mass_source(proj, name="MS_DEAD", factors={cid: 1.0 for cid in dead}).ok
    assert define_mass_source(proj, name="MS_HEAVY", factors={cid: 1.2 for cid in dead}).ok
    assert apply_seismic_loads(proj, direction="x", mass_source_id="MS_HEAVY").ok

    res = run_design_rsa(proj, analysis_case_id="RSA", direction="x",
                                mass_source="MS_DEAD")
    assert res.ok, res.error
    scaling = res.data["elf_scaling"]
    w_rsa = scaling["seismic_weight"]["x"]
    (pattern,) = scaling["elf_patterns"]
    assert pattern["mass_source"] == "MS_HEAVY" and pattern["same_seismic_weight"] is False
    assert pattern["seismic_weight"] > w_rsa
    note = next(m for m in res.data["messages"] if m.startswith(f"ELF pattern {pattern['case_id']!r}"))
    assert "'MS_HEAVY'" in note and "'MS_DEAD'" in note
    assert f"{pattern['seismic_weight']:.6g}" in note and f"{w_rsa:.6g}" in note

    same = run_design_rsa(proj, analysis_case_id="RSA2", direction="x",
                                 mass_source="MS_HEAVY")
    assert same.ok, same.error
    (pattern2,) = same.data["elf_scaling"]["elf_patterns"]
    assert pattern2["same_seismic_weight"] is True
    assert not any(m.startswith("ELF pattern") for m in same.data.get("messages", []))


# ---------------------------------------------------------------------------------------------------------------------
# §12.9.1.4.2: every displacement, once
# ---------------------------------------------------------------------------------------------------------------------
def _drift_run(s1: float, monkeypatch):
    """A cracked design-level RSA in X; returns the result, the project, and the drifts given to the drift check."""
    from struct_agent.tools import frame_stability

    captured = {}

    def capture(project, drifts, shears, px, defaults_applied, *, procedure, case_parameters):
        captured["drifts"] = dict(drifts)
        captured["shears"] = dict(shears)
        return _drift_and_stability_checks(project, drifts, shears, px, defaults_applied, procedure=procedure,
                                           case_parameters=case_parameters)

    monkeypatch.setattr(frame_stability, "drift_and_stability_checks", capture)
    proj = _frame_3d(num_stories=3)
    assert set_seismic_criteria(proj, sds=0.5, sd1=0.15, s1=s1, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    from rsa_fixture import visible_rsa
    from struct_agent import run_analysis
    visible_rsa(proj, "RSA")
    assert run_analysis(proj).ok
    res = run_response_spectrum(proj, mass_source="MS_ASCE7", analysis_case_id="RSA")
    assert res.ok, res.error
    return res, proj, captured


def test_rsa_scales_every_displacement_where_eq_12_8_7_applies(monkeypatch):
    """With S1 >= 0.6 and V_t < C_s W (Eq. 12.8-7), drift_max, drift_mean, and the node displacements of the
    directional, summary, and <id>_design results are all multiplied by C_s W / V_t, once; with S1 < 0.6, none is.
    The stability coefficient (story stiffness V_x/Δ_xe, Eq. 12.8-18) does not change."""
    scaled, proj_s, cap_s = _drift_run(0.6, monkeypatch)
    plain, proj_p, cap_p = _drift_run(0.59, monkeypatch)

    info = proj_s.analysis_results["RSA"].rsa_summary.direction("x").scaling
    assert info.cs_eq_12_8_7 == pytest.approx(0.5 * 0.6 / 8.0)
    assert info.modal_base_shear < info.cs_w_eq_12_8_7
    factor = info.cs_w_eq_12_8_7 / info.modal_base_shear
    assert factor > 1.0
    assert info.drift_scale_factor == pytest.approx(factor, rel=1e-12)
    assert scaled.data["elf_scaling"]["drift_factors"]["x"] == pytest.approx(factor, rel=5e-6)  # shown to six digits
    p_info = proj_p.analysis_results["RSA"].rsa_summary.direction("x").scaling
    assert p_info.cs_eq_12_8_7 is None and p_info.drift_scale_factor == 1.0
    # The spectrum does not depend on S1: the unscaled responses are equal
    assert info.modal_base_shear == pytest.approx(p_info.modal_base_shear, rel=1e-9)
    assert any("§12.9.1.4.2" in m for m in scaled.data["messages"])

    for key in cap_s["drifts"]:
        (dmax_s, dmean_s), (dmax_p, dmean_p) = cap_s["drifts"][key], cap_p["drifts"][key]
        assert dmax_s == pytest.approx(factor * dmax_p, rel=1e-9)
        assert dmean_s == pytest.approx(factor * dmean_p, rel=1e-9)
        assert cap_s["shears"][key] == pytest.approx(factor * cap_p["shears"][key], rel=1e-9)
    theta_s = [r["stability_coefficient"] for r in scaled.data["story_results"]["x"]["stories"]]
    theta_p = [r["stability_coefficient"] for r in plain.data["story_results"]["x"]["stories"]]
    assert theta_s == pytest.approx(theta_p, rel=1e-9)

    def ux(proj, case_id):
        return {nid: nr.displacement.ux for nid, nr in proj.analysis_results[case_id].node_results.items()
                if nr.displacement is not None}

    from struct_agent import evaluate_combination
    u_s, u_p = ux(proj_s, "RSA"), ux(proj_p, "RSA")
    moving = [nid for nid in u_p if abs(u_p[nid]) > 1e-9]
    assert moving
    for nid in moving:
        assert u_s[nid] == pytest.approx(factor * u_p[nid], rel=1e-9)
    assert scaled.data["peak_lateral_displacement"] == pytest.approx(
        factor * plain.data["peak_lateral_displacement"], rel=1e-9)

    env_s, _ = evaluate_combination(proj_s, next(c for c in proj_s.model.load_combinations if c.id == "ENV_STRENGTH"))
    env_p, _ = evaluate_combination(proj_p, next(c for c in proj_p.model.load_combinations if c.id == "ENV_STRENGTH"))
    d_s = {nid: nr.displacement.ux for nid, nr in env_s.node_results.items() if nr.displacement is not None}
    d_p = {nid: nr.displacement.ux for nid, nr in env_p.node_results.items() if nr.displacement is not None}
    for nid in u_p:
        if abs(u_p[nid]) > 1e-9:
            assert abs(d_s[nid]) - abs(d_p[nid]) == pytest.approx((factor - 1.0) * abs(u_p[nid]), rel=1e-6)
    assert "C_d/I_e" in scaled.data["displacement_basis"]


# ---------------------------------------------------------------------------------------------------------------------
# Shear deformation
# ---------------------------------------------------------------------------------------------------------------------
def _mixed_shear_frame():
    proj = _frame_3d(num_stories=2, story_height=3.0)
    columns = [e for e in proj.model.elements if "C" in str(e.id).upper()]
    assert columns
    for e in proj.model.elements:
        e.include_shear_deformation = e in columns
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.4, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    return proj


def test_rsa_and_time_history_follow_the_element_shear_flags():
    """include_shear_deformation=None (the default) uses each element's own flag, as run_analysis does: the periods
    equal those of a modal run_analysis, and differ from the runs that override every element. stiffness_basis
    records an override only; data["shear_deformation"] says 'mixed' on a mixed model."""
    proj = _mixed_shear_frame()
    assert run_analysis(proj, mass_source="MS_ASCE7", analysis_case_id="MODAL", analysis_type="modal").ok
    t_flags = proj.analysis_results["MODAL"].modal_result.modes[0].period

    periods = {}
    for flag in (None, True, False):
        res = run_design_rsa(proj, mass_source="MS_ASCE7", analysis_case_id=f"RSA_{flag}", direction="x",
                                    include_shear_deformation=flag)
        assert res.ok, res.error
        periods[flag] = res.data["fundamental_period"]
        use = res.data["shear_deformation"]
        if flag is None:
            assert use["elements"] == "mixed" and use["source"] == "element flags"
            assert 0 < use["with_shear"] < use["frame_elements"]
            assert res.data["stiffness_basis"] == "gross"
        else:
            assert use["elements"] == ("all" if flag else "none") and use["source"] == "run override"
            assert res.data["stiffness_basis"] == ("gross, shear" if flag else "gross, no_shear")
        assert proj.analysis_results[f"RSA_{flag}"].stiffness_basis == res.data["stiffness_basis"]
    assert periods[None] == pytest.approx(t_flags, rel=1e-9)
    assert periods[True] > periods[None] > periods[False]

    th = run_time_history(proj, mass_source="MS_ASCE7", analysis_case_id="TH", ground_motion="elcentro", direction="x",
                          envelope_member_forces=False)
    assert th.ok, th.error
    assert th.data["fundamental_period"] == pytest.approx(t_flags, rel=1e-9)
    assert th.data["shear_deformation"]["elements"] == "mixed"
    assert proj.analysis_results["TH"].stiffness_basis == "gross" == th.data["stiffness_basis"]
    th_off = run_time_history(proj, mass_source="MS_ASCE7", analysis_case_id="TH0", ground_motion="elcentro", direction="x",
                              include_shear_deformation=False, envelope_member_forces=False)
    assert th_off.ok, th_off.error
    assert proj.analysis_results["TH0"].stiffness_basis == "gross, no_shear"
    assert th_off.data["fundamental_period"] < th.data["fundamental_period"]


# ---------------------------------------------------------------------------------------------------------------------
# Story results
# ---------------------------------------------------------------------------------------------------------------------
def test_rsa_story_results_table():
    """data["story_results"]: the story forces sum to the (scaled) base shear, the shears are cumulative from the
    top, the drift ratios and limits are those of the §12.12.1 drift checks, and the cumulative modal mass
    participation of each direction is reported."""
    proj = _frame_3d(num_stories=3)
    assert set_seismic_criteria(proj, sds=1.0, sd1=0.6, s1=0.4, r_factor=8.0, system_type="rc_smf",
                                redundancy_factor=1.0).ok
    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    from struct_agent import run_analysis
    assert run_analysis(proj).ok
    res = run_design_rsa(proj, mass_source="MS_ASCE7", analysis_case_id="RSA", direction="both")
    assert res.ok, res.error
    checks = [*proj.analysis_results["RSA_X"].code_checks, *proj.analysis_results["RSA_Y"].code_checks]  # a stored pair
    for d in ("x", "y"):
        table = res.data["story_results"][d]
        rows = table["stories"]
        assert [r["story"] for r in rows] == [1, 2, 3]
        assert [r["elevation"] for r in rows] == pytest.approx([3.5, 7.0, 10.5])
        assert table["force_scale_factor"] == pytest.approx(res.data["elf_scaling"]["factors"][d], rel=5e-6)
        assert sum(r["story_force"] for r in rows) == pytest.approx(res.data["base_shear_by_direction"][d], rel=1e-6)
        shears = [r["story_shear"] for r in rows]
        assert shears == pytest.approx([sum(r["story_force"] for r in rows[i:]) for i in range(len(rows))], rel=1e-9)
        assert shears == sorted(shears, reverse=True)
        assert table["drift_checks"] is True
        drift_checks = [c for c in checks if c.clause == "ASCE 7-22 §12.12.1" and f"({d})" in c.description]
        theta_checks = [c for c in checks if c.clause == "ASCE 7-22 §12.8.7" and f"({d})" in c.description]
        assert len(drift_checks) == len(rows) == len(theta_checks)
        for r, c, t in zip(rows, drift_checks, theta_checks):
            assert c.description.startswith(f"Story {r['story']} ")
            assert r["design_drift"] == pytest.approx(c.demand, rel=1e-12)
            assert r["drift_ratio"] == pytest.approx(c.demand / r["height"], rel=1e-12)
            assert r["allowable_drift"] == pytest.approx(c.capacity, rel=1e-12)
            assert r["drift_passed"] is c.passed
            assert r["stability_coefficient"] == pytest.approx(t.demand, rel=1e-12)
            assert r["stability_passed"] is t.passed
        part = table["modal_participation"]
        assert part["cumulative_mass_participation"][-1] >= 0.9
        assert part["asce7_12_9_1_1"]["exception_90pct_met"] is True
