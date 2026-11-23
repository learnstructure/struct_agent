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
    assert tool_outputs(rebuild(BASELINE["projects"][name], d6=False)) == BASELINE["results"][name]


def test_d6_changes_only_the_mean_total_and_the_center_of_mass_it_divides():
    project = BASELINE["projects"]["diaphragm_3d"]
    former = tool_outputs(rebuild(project, d6=False))
    new = tool_outputs(rebuild(project, d6=True))
    f, n = former["define_mass_source"]["data"], new["define_mass_source"]["data"]
    n_terms = len(project["model"]["nodes"]) + len(project["model"]["elements"])
    dm = 8.0  # t: CM1's 8000 kg of UZ mass
    # total_mass = fl(fl(tx + ty + tz) / 3), each directional total a recursive sum of n_terms positive terms
    t_f, t_n = f["total_mass"], n["total_mass"]
    assert abs((t_f - t_n) - dm / 3.0) <= gamma(n_terms + 3) * (t_f + t_n) + U * abs(t_f - t_n)
    w_f, w_n = f["total_weight"], n["total_weight"]  # one more rounding (x g)
    assert abs((w_f - w_n) - dm * G / 3.0) <= gamma(n_terms + 4) * (w_f + w_n) + U * abs(w_f - w_n)
    # center_of_mass = fl(N / total) with the same numerator N in both (max(mx, my, mz) at CM1 is 8 in both)
    for c_f, c_n in zip(f["center_of_mass"], n["center_of_mass"]):
        p_f, p_n = c_f * t_f, c_n * t_n
        assert abs(p_f - p_n) <= gamma(2) * (abs(p_f) + abs(p_n))
    for key in ("total_mass", "total_weight", "center_of_mass"):
        n[key] = f[key]
    assert new == former
