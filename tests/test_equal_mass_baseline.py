"""Equal nodal masses give the agent tool outputs recorded before the directional-mass change
(struct_core/DIRECTIONAL_MASS_PLAN.md, M0 baseline, tests/fixtures/equal_mass_baseline.json).

The fixture holds the projects in the former schema (one translational mass m and one rotational inertia i per node).

1. The former models, rebuilt with ux = uy = uz = m and rx = ry = rz = i (2D: ux = uy = m and rz = i, since a 2D model
   has no UZ, RX, RY, D3), give the fixture's tool outputs bitwise.
2. With the new schema rule for the unconnected joint CM1 of ``diaphragm_3d`` (no out-of-plane mass, D6), only
   ``total_mass``, ``total_weight`` (the mean of the three directional totals, which counted CM1's 8000 kg of UZ mass)
   and the center of mass that divides by it change, within the round-off bound of the sums involved. M3 replaces
   that mean (D4, R1).
"""

import copy
import json
from pathlib import Path

import pytest
from struct_core import Project

from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.loads import define_mass_source

FIXTURE = Path(__file__).parent / "fixtures" / "equal_mass_baseline.json"
BASELINE = json.loads(FIXTURE.read_text(encoding="utf-8"))
_OUT_OF_PLANE = {"Z": ("uz", "rx", "ry"), "X": ("ux", "ry", "rz"), "Y": ("uy", "rx", "rz")}
G = 9.80665
U = 2.0 ** -53  # unit round-off of IEEE double precision


def gamma(n: int) -> float:
    """Higham's bound gamma_n = n u / (1 - n u) for n roundings (Accuracy and Stability of Numerical Algorithms, §3.1)."""
    return n * U / (1.0 - n * U)


def rebuild(project_json: dict, *, d6: bool) -> Project:
    data = copy.deepcopy(project_json)
    model = data["model"]
    is_2d = model.get("dimension") == "2D" or model.get("vertical_axis") == "Y"
    connected = {e["start_node"] for e in model.get("elements", [])} | {e["end_node"] for e in model.get("elements", [])}
    zeroed = {nid: _OUT_OF_PLANE[d.get("axis", "Z")] for d in model.get("diaphragms", [])
              for nid in d["node_ids"] if nid not in connected} if d6 else {}
    for n in model["nodes"]:
        m, i = float(n.pop("mass")), float(n.pop("inertia"))
        am = {"ux": m, "uy": m, "uz": m, "rx": i, "ry": i, "rz": i}
        for c in (("uz", "rx", "ry") if is_2d else zeroed.get(n["id"], ())):
            am[c] = 0.0
        n["added_mass"] = am
    return Project.model_validate(data)


def tool_outputs(p: Project) -> dict:
    out = {}
    q = copy.deepcopy(p)
    r = define_mass_source(q, name="MS_BASE",
                           factors={"DEAD": 1.0} if any(lc.id == "DEAD" for lc in q.model.load_cases) else None)
    out["define_mass_source"] = {"status": r.status, "data": r.data}
    q = copy.deepcopy(p)
    r = run_analysis(q, analysis_case_id="MODAL_BASE", analysis_type="modal", num_modes=6)
    out["run_analysis_modal"] = {"status": r.status, "data": r.data}
    return json.loads(json.dumps(out, default=str))


@pytest.mark.parametrize("name", sorted(BASELINE["projects"]))
def test_former_models_reproduce_the_m0_tool_outputs_exactly(name):
    model_dict = BASELINE["projects"][name]["model"]
    base_elev = float(model_dict.get("base_elevation") or 0.0)
    n_terms = len(model_dict["nodes"]) + len(model_dict.get("elements", []))
    expected = copy.deepcopy(BASELINE["results"][name])
    actual = tool_outputs(rebuild(BASELINE["projects"][name], d6=False))

    # define_mass_source now reports effective seismic weight above the base (ASCE 7-22 §12.7.2);
    # the restrained base mass bucket equals the difference from the M0 whole-model total_weight.
    exp_dm = expected["define_mass_source"]["data"]
    act_dm = actual["define_mass_source"]["data"]
    m_base = act_dm["story_masses"][repr(base_elev)]
    assert m_base > 0.0
    assert abs((exp_dm["total_weight"] - m_base * G) - act_dm["total_weight"]) <= gamma(n_terms + 4) * exp_dm["total_weight"]
    for elev_k, exp_m in exp_dm["story_masses"].items():
        assert abs(act_dm["story_masses"][elev_k] - exp_m) <= gamma(n_terms + 2) * (act_dm["story_masses"][elev_k] + exp_m)
    act_dm["total_weight"] = exp_dm["total_weight"]
    act_dm["story_masses"] = exp_dm["story_masses"]
    assert actual == expected


def test_d6_changes_only_the_mean_total_and_the_center_of_mass_it_divides():
    """Since M3 (D4 Rule R1), UZ does not enter ``total_mass['X']``, ``total_seismic_weight``,
    ``story_masses``, or horizontal ``center_of_mass``, so D6 no longer alters ``define_mass_source``
    or ``run_analysis(modal)`` at all."""
    project = BASELINE["projects"]["diaphragm_3d"]
    former = tool_outputs(rebuild(project, d6=False))
    new = tool_outputs(rebuild(project, d6=True))
    assert new == former
