"""verify_with_csi compares each modal case with the program solving the same mass (C13, ROADMAP.md §1b).

The modal case MODAL of a frame built by ``create_frame_model`` names the generated ASCE 7-22 §12.7.2 source MS_ASCE7,
active from the model's creation (decision D17; before D17 the same source was built at run time). ``run_analysis``
solves it with that source (``resolve_dynamic_mass_source``), and ``verify_with_csi`` pushes it as the program's default
mass source, in the form whose program mass equals the ecosystem's
(``struct_link.backends.csi.mapping.csi_mass_source_forms``), and its rerun solves the same source.

SAP2000 and ETABS are replaced by a stub session: it records what is pushed, and its "program" results solve the
pushed model with its default mass source. The program's mass of the pushed form is computed independently here
from the rules of the CSI Analysis Reference Manual §17.21: element self-mass, added (joint) mass per degree of
freedom, and the gravity loads of each named pattern, including its self-weight multiplier, divided by g
(§17.21.1); SAP2000 couples the added-mass flag to the element flag (checked live, 14 December 2026).
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import pytest

PROGRAMS = ("sap2000", "etabs")
SESSION_MODULES = {
    "sap2000": ("struct_link.backends.csi.sap2000.live_com", "Sap2000LiveSession"),
    "etabs": ("struct_link.backends.csi.etabs.live_com", "EtabsLiveSession"),
}


def _frame(*, joint_mass: bool = False) -> Any:
    """The agent's one-bay, one-story 3D frame (kN, m) with gravity loads: Dead (materialized self-weight), Superimposed
    Dead, Live, PartitionWeight; the modal case MODAL on the active generated source MS_ASCE7 (D17). ``joint_mass``
    adds directional added mass on two top joints."""
    from struct_agent import apply_gravity_loads, create_frame_model, define_modal_analysis
    from struct_core import NodalMass

    proj = create_frame_model(dimension="3d", units="kN, m", fc=28000.0, bay_widths_x=[6.0], bay_widths_y=[5.0],
                              story_heights=[3.5], support_type="fixed").data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5).ok
    if joint_mass:
        supported = {str(s.node_id) for s in proj.model.supports}
        top = [n for n in proj.model.nodes if str(n.id) not in supported][:2]
        top[0].added_mass = NodalMass(ux=4000.0, uy=2500.0, uz=1000.0, rz=300.0)  # kg (mass unit of kN, m)
        top[1].added_mass = NodalMass(ux=1500.0, uy=1500.0, uz=0.0)
    r = define_modal_analysis(proj, case_id="MODAL", num_modes=6)
    assert r.ok, r.error
    assert proj.model.mass_source.id == "MS_ASCE7" and proj.model.mass_source.generated_by == "asce7_mass_source"
    assert proj.model.analysis_cases[0].mass_source_id == "MS_ASCE7"
    return proj


def _run(proj: Any, *, static: bool = True) -> None:
    from struct_agent import run_analysis

    if static:
        r = run_analysis(proj, analysis_case_id="STATIC", analysis_type="static")
        assert r.ok, r.error
    r = run_analysis(proj, analysis_case_id="MODAL", analysis_type="modal")
    assert r.ok, r.error


class _StubSession:
    """A SAP2000/ETABS live session that records the push; its results solve the pushed model."""

    pushes: List[Tuple[Any, Dict[str, Any]]] = []

    def __init__(self, program_path: Any = None) -> None:
        self.messages: List[str] = []
        self.result_messages: List[str] = []
        self.version = "stub"

    def __enter__(self) -> "_StubSession":
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def start(self, visible: bool = False) -> None:
        pass

    def push_project(self, project: Any, **kwargs: Any) -> None:
        self._project = project.model_copy(deep=True)
        _StubSession.pushes.append((self._project, kwargs))

    def read_rsa_spectrum_curves(self, model: Any) -> Dict[str, Any]:
        return {}

    def run_analysis(self) -> None:
        pass

    def pull_results(self) -> Dict[str, Any]:
        from struct_link.compare import run_ecosystem_with_loads

        return run_ecosystem_with_loads(self._project)[0]


@pytest.fixture
def stub_program(monkeypatch: Any) -> Any:
    import importlib

    import struct_link.compare as cmp

    _StubSession.pushes = []
    monkeypatch.setattr(cmp, "sap2000_availability", lambda program_path=None: (True, ""))
    monkeypatch.setattr(cmp, "etabs_availability", lambda program_path=None: (True, ""))
    for module_name, class_name in SESSION_MODULES.values():
        monkeypatch.setattr(importlib.import_module(module_name), class_name, _StubSession)
    return _StubSession


def _reruns(monkeypatch: Any) -> List[Dict[str, Any]]:
    """The ecosystem results of every ``run_ecosystem_with_loads`` call verify_with_csi makes."""
    import struct_link.compare as cmp

    calls: List[Dict[str, Any]] = []
    original = cmp.run_ecosystem_with_loads

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        out = original(*args, **kwargs)
        calls.append(out[0])
        return out

    monkeypatch.setattr(cmp, "run_ecosystem_with_loads", wrapper)
    return calls


def _modal_row(data: Dict[str, Any], group: str) -> Dict[str, Any]:
    case = next(c for c in data["report"]["cases"] if c["case_id"] == "MODAL")
    return next(q for q in case["quantities"] if q["group"] == group)


def _assert_pushed_asce7(pushed_model: Any) -> None:
    ms = pushed_model.mass_source
    assert ms is not None and ms.id == "MS_ASCE7"
    assert [x.id for x in pushed_model.mass_sources] == ["MS_ASCE7"]
    assert (ms.include_element_mass, ms.include_added_mass, ms.lateral_only) == (True, True, False)
    # D17: Dead holds the self-weight alone (its mass is the element mass) and is not listed
    assert sorted((f.load_case_id, f.factor) for f in ms.factors) == [("PartitionWeight", 1.0),
                                                                      ("Superimposed Dead", 1.0)]


@pytest.mark.parametrize("program", PROGRAMS)
def test_stored_modal_result_is_compared_with_the_generated_source(stub_program: Any, program: str) -> None:
    """Run Analysis (static and MODAL), then Verify: the stored MODAL result is compared (not a rerun), the program
    gets MS_ASCE7 as its default mass source, and the periods agree."""
    from struct_agent import verify_with_csi

    proj = _frame()
    _run(proj)
    before = proj.model.model_copy(deep=True)
    stored = [md.period for md in proj.analysis_results["MODAL"].modal_result.modes]
    r = verify_with_csi(proj, program=program)
    assert r.ok, r.error
    assert r.data["result_source"] == "stored"
    assert "MODAL" in r.data["cases_compared"] and not r.data["not_compared_cases"]
    (pushed, kwargs), = stub_program.pushes
    _assert_pushed_asce7(pushed.model)
    assert "match_mass_source" not in kwargs  # one rule for every push (C15b)
    assert _modal_row(r.data, "modal_period")["status"] == "agree"
    assert r.data["all_agreed"], r.data["summary_table"]
    from struct_link.compare import run_ecosystem_with_loads

    program_periods = [md.period for md in run_ecosystem_with_loads(pushed, include_rsa=False)[0]["MODAL"]
                       .modal_result.modes]
    assert program_periods == pytest.approx(stored, rel=1e-9)
    assert proj.model.mass_source == before.mass_source and proj.model.mass_sources == before.mass_sources


@pytest.mark.parametrize("program", PROGRAMS)
def test_rerun_solves_the_stored_modal_problem(stub_program: Any, monkeypatch: Any, program: str) -> None:
    """The rerun path (no stored results) solves MODAL with the same resolved source as run_analysis: its periods
    equal the stored ones of the same model to 1e-9, and the program gets the same source."""
    from struct_agent import verify_with_csi

    analysed = _frame()
    _run(analysed)
    stored = [md.period for md in analysed.analysis_results["MODAL"].modal_result.modes]

    fresh = _frame()  # the same model, no stored results
    reruns = _reruns(monkeypatch)
    r = verify_with_csi(fresh, program=program)
    assert r.ok, r.error
    assert r.data["result_source"] == "rerun"
    rerun = [md.period for md in reruns[0]["MODAL"].modal_result.modes]
    assert len(rerun) == len(stored)
    assert max(abs(a - b) / b for a, b in zip(rerun, stored)) <= 1e-9
    _assert_pushed_asce7(stub_program.pushes[0][0].model)
    assert _modal_row(r.data, "modal_period")["status"] == "agree"


def test_different_sources_per_case_are_reported_not_compared(stub_program: Any) -> None:
    """MODAL resolves to MS_ASCE7, M2 to MS_EL (made active, so the model's default): the program holds one default
    mass source, so MS_EL is pushed, M2 is compared, and MODAL is listed as not compared."""
    from struct_agent import define_mass_source, define_modal_analysis, verify_with_csi

    proj = _frame()
    r = define_mass_source(proj, name="MS_EL", include_element_mass=True, include_added_mass=True)
    assert r.ok, r.error  # MS_EL is active; MODAL keeps the source it names, MS_ASCE7 (no longer generated)
    assert any("MS_ASCE7 is no longer generated" in m for m in r.data["messages"])
    assert define_modal_analysis(proj, case_id="M2", num_modes=4, mass_source_id="MS_EL").ok
    r = verify_with_csi(proj, program="sap2000")
    assert r.ok, r.error
    reason = r.data["not_compared_cases"]["MODAL"]
    assert "MS_EL" in reason and "MS_ASCE7" in reason and "default mass source" in reason
    assert "M2" in r.data["cases_compared"] and "MODAL" not in r.data["cases_compared"]
    pushed = stub_program.pushes[0][0].model
    assert pushed.mass_source.id == "MS_EL" and [ac.id for ac in pushed.analysis_cases] == ["M2"]
    assert not r.data["missing_in_csi"] and not r.data["missing_in_ecosystem"]


def _rsa(proj: Any, case_id: str, modal_case_id: str) -> None:
    from struct_agent import define_response_spectrum_analysis

    pts = [[0.0, 0.4], [0.2, 1.0], [1.0, 0.5], [4.0, 0.1]]
    r = define_response_spectrum_analysis(proj, case_id, "x", "user", spectrum_points=pts, eccentricity_ratio=0.0,
                                          modal_case_id=modal_case_id)
    assert r.ok, r.error


def test_response_spectrum_cases_use_the_source_of_their_modal_case(stub_program: Any, monkeypatch: Any) -> None:
    """RSX on MODAL is rerun and pushed with MODAL's source MS_ASCE7. With M2 on MS_EL (made active: the model's
    default) and RS2 on M2, MS_EL is pushed: M2 and RS2 are compared, MODAL and RSX are not."""
    from struct_agent import define_mass_source, define_modal_analysis, verify_with_csi
    from struct_agent.tools.analysis_cases import resolve_dynamic_mass_source
    from struct_link.compare import run_ecosystem_with_loads

    proj = _frame()
    _rsa(proj, "RSX", "MODAL")
    reruns = _reruns(monkeypatch)
    r = verify_with_csi(proj, program="sap2000")
    assert r.ok, r.error
    assert {"MODAL", "RSX"} <= set(r.data["cases_compared"]) and not r.data["not_compared_cases"]
    _assert_pushed_asce7(stub_program.pushes[0][0].model)
    assert r.data["all_agreed"], r.data["summary_table"]
    ms, _, _ = resolve_dynamic_mass_source(proj, subject="RSX", stored_case=proj.model.analysis_cases[0],
                                           explicit_mass_source=None)
    expected = run_ecosystem_with_loads(proj, mass_source=ms)[0]["RSX"]
    got = reruns[0]["RSX"]
    ux = lambda res: {nid: nr.displacement.ux for nid, nr in res.node_results.items()}  # noqa: E731
    assert ux(got) == ux(expected) and max(abs(v) for v in ux(got).values()) > 0.0

    stub_program.pushes.clear()
    assert define_mass_source(proj, name="MS_EL", include_element_mass=True, include_added_mass=True).ok
    assert define_modal_analysis(proj, case_id="M2", num_modes=4, mass_source_id="MS_EL").ok
    _rsa(proj, "RS2", "M2")
    r = verify_with_csi(proj, program="sap2000")
    assert r.ok, r.error
    assert set(r.data["not_compared_cases"]) == {"MODAL", "RSX"}  # MS_EL is the model's default and M2 uses it
    assert "response spectrum case RSX" in r.data["not_compared_cases"]["RSX"]
    assert [ac.id for ac in stub_program.pushes[0][0].model.analysis_cases] == ["M2", "RS2"]


# ── The pushed form: the program's mass equals the ecosystem's ────────────────────────────────────────────────────


def _program_mass_totals(model: Any, units: str, program: str) -> Tuple[float, float, float]:
    """Total translational mass (x, y, z) on the free joints of ``model`` as SAP2000 or ETABS assembles it from the
    default mass source in its pushed form, by the rules of the CSI Analysis Reference Manual §17.21."""
    from struct_core import parse_units
    from struct_link.backends.csi.mapping import csi_mass_source_forms
    from struct_load.engine.self_weight import element_mass_per_length

    u = parse_units(units)
    g = u.gravity_acceleration
    plan = csi_mass_source_forms(model)
    forms, mass_only = plan.forms, plan.mass_only_patterns
    form = next(f for f in forms if f.is_default)
    include_added = form.include_elements if program == "sap2000" else form.include_added_mass
    nodes = {str(n.id): n for n in model.nodes}
    sections = {str(s.id): s for s in model.sections}
    materials = {str(m.id): m for m in model.materials}
    mass = {nid: [0.0, 0.0, 0.0] for nid in nodes}

    def add(nid: str, m: float) -> None:
        for k in range(3):
            mass[nid][k] += m

    def element_ends(e: Any) -> Tuple[str, str, float]:
        a, b = nodes[str(e.start_node)], nodes[str(e.end_node)]
        return str(e.start_node), str(e.end_node), ((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2) ** 0.5

    def self_mass(scale: float) -> None:  # lumped to the two joints as a uniform transverse load would be
        for e in model.elements:
            sec = sections[str(e.section_id)]
            i, j, length = element_ends(e)
            m = scale * element_mass_per_length(e, sec, materials[str(sec.material_id)], u, g) * length
            add(i, m / 2.0)
            add(j, m / 2.0)

    if form.include_elements:
        self_mass(1.0)
    if include_added:
        for nid, n in nodes.items():
            am = n.added_mass
            for k, comp in enumerate((am.ux, am.uy, am.uz)):
                mass[nid][k] += float(comp) * u.consistent_mass_factor
    patterns = {str(lc.id): lc for lc in [*model.load_cases, *mass_only]}
    elements = {str(e.id): e for e in model.elements}
    for pid, sf in form.load_factors:
        lc = patterns[pid]
        if lc.self_weight_multiplier:
            self_mass(sf * lc.self_weight_multiplier)
        for pl in lc.point_loads:
            add(str(pl.node_id), -sf * pl.fz / g)
        assert not lc.element_point_loads and not lc.shell_loads
        for dl in lc.explicit_element_loads():
            assert not dl.is_local and (dl.start, dl.end) == (0.0, 1.0) and dl.wz_end is None
            i, j, length = element_ends(elements[str(dl.element_id)])
            add(i, -sf * dl.wz * length / 2.0 / g)
            add(j, -sf * dl.wz * length / 2.0 / g)
    if form.lateral_only:
        for v in mass.values():
            v[2] = 0.0
    supported = {str(s.node_id) for s in model.supports}
    return tuple(sum(v[k] for nid, v in mass.items() if nid not in supported) for k in range(3))  # type: ignore


def _ecosystem_mass_totals(project: Any, mass_source: Any) -> Tuple[float, float, float]:
    """Total translational mass (x, y, z) of the lumped mass matrix that run_analysis solves (free DOFs)."""
    from fem3d.adapters import model_from_core
    from structdyn import MDF

    structure = model_from_core(project, mass_source=mass_source)
    structure.number_dofs()
    structure.apply_boundary_conditions()
    mdf = MDF.from_fem(structure, lumped=True)
    out = []
    for d in "xyz":
        r = structure.influence_vector(d)
        out.append(float(r @ (mdf.M @ r)))
    return tuple(out)  # type: ignore


@pytest.mark.parametrize("program", PROGRAMS)
def test_pushed_form_gives_the_ecosystem_mass_with_joint_mass_and_self_weight(stub_program: Any,
                                                                             program: str) -> None:
    """Joint added masses and a Dead pattern with self-weight: the pushed form keeps element self-mass and added
    mass on, and gives Dead's other loads through a mass-only pattern, so the program's total mass per direction
    equals the modal mass totals of the ecosystem."""
    from struct_agent import verify_with_csi
    from struct_agent.tools.analysis_cases import resolve_dynamic_mass_source

    proj = _frame(joint_mass=True)
    _run(proj)
    r = verify_with_csi(proj, program=program)
    assert r.ok, r.error
    pushed = stub_program.pushes[0][0]
    _assert_pushed_asce7(pushed.model)
    ms, _, _ = resolve_dynamic_mass_source(proj, subject="MODAL", stored_case=proj.model.analysis_cases[0],
                                           explicit_mass_source=None)
    eco = _ecosystem_mass_totals(proj, ms)
    csi = _program_mass_totals(pushed.model, "kN, m", program)
    assert csi == pytest.approx(eco, rel=1e-12)
    # The joint masses are directional and enter both (x differs from y)
    assert abs(eco[0] - eco[1]) > 1.0
    assert _modal_row(r.data, "modal_period")["status"] == "agree"


# ── Live (pytest --csi) ───────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.live
@pytest.mark.parametrize("program", PROGRAMS)
def test_live_joint_mass_and_self_weight_pattern(program: str) -> None:
    """The frame with directional joint masses and Dead's self-weight, analysed (static and MODAL with the generated
    ASCE 7-22 source), verified against the stored results: every quantity agrees, modal periods included. Since D17
    Dead holds the self-weight alone and is not listed, so MS_ASCE7 is pushed 1:1, with no mass-only pattern (core
    step C15b; the C13 frame listed Dead). Only the instances the call starts may appear, and none is left running."""
    from struct_agent import verify_with_csi
    from struct_link.backends.csi.com import program_pids
    from struct_link.compare import etabs_availability, sap2000_availability

    ok, reason = (etabs_availability if program == "etabs" else sap2000_availability)()
    if not ok:
        pytest.skip(reason)
    image = "ETABS.exe" if program == "etabs" else "SAP2000.exe"
    before = program_pids(image)
    proj = _frame(joint_mass=True)
    _run(proj)
    r = verify_with_csi(proj, program=program)
    assert program_pids(image) - before == set()
    assert r.ok, r.error
    assert r.data["result_source"] == "stored" and "MODAL" in r.data["cases_compared"]
    assert not any("_MASS" in m for m in r.data["push_messages"])
    period = _modal_row(r.data, "modal_period")
    assert period["status"] == "agree", r.data["summary_table"]
    assert r.data["all_agreed"], r.data["summary_table"]
    stored = [md.period for md in proj.analysis_results["MODAL"].modal_result.modes]
    print(f"\n{program}: stored periods {stored}; modal_period worst {period['worst']} "
          f"(max difference {period['max_abs_diff']:.3e} s, relative {period['rel_diff']:.3e})")
