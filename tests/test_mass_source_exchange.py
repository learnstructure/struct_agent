"""Core step C15b, decision D17 of struct_gui/IMPLEMENTATION_PLAN.md: the mass source the engineer sees is the one
SAP2000 and ETABS get, and the one an import gives back.

A studio-like model (``create_frame_model``, ``apply_gravity_loads``, the generated ``MS_ASCE7``, a modal case) is
written to ``.s2k`` and ``.e2k`` with the export tools and read back with the import tools: the same patterns
(``Superimposed Dead`` with its space), the same mass source flags and factors, the same total mass per direction,
and the same modal periods. ``MS_ASCE7`` is written 1:1 (element mass, added mass, the listed patterns, no extra
pattern), and the export report states the form written. When ``Dead`` carries the self-weight and another load, the
writer adds the mass-only pattern ``Dead_MASS`` (no load case, self-weight multiplier 0) and reports it; the mass read
back equals the original (CSI Analysis Reference Manual §17.21.1: a listed pattern adds its self-weight as mass).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest
from struct_core import DistributedLoad, NodalMass
from struct_load.engine.mass_source import calculate_mass_source

from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.analysis_cases import define_modal_analysis
from struct_agent.tools.link import export_to_etabs, export_to_sap2000, import_from_etabs, import_from_sap2000
from struct_agent.tools.loads import apply_gravity_loads
from struct_agent.tools.mass_sources import refresh_generated_mass_source
from struct_agent.tools.model import create_frame_model

SDL = "Superimposed Dead"
FORMATS = {
    "s2k": (export_to_sap2000, import_from_sap2000),
    "e2k": (export_to_etabs, import_from_etabs),
}


def _studio(dimension: str) -> Any:
    """The studio's model: the frame wizard, Floor Gravity (superimposed dead load in its own pattern), and the
    default modal case using the generated MS_ASCE7."""
    args: Dict[str, Any] = dict(fc=28000.0, num_stories=2, story_height=3.5, units="kN, m")
    if dimension == "3d":
        args.update(dimension="3d", bays_x=1, bay_width_x=6.0, bays_y=1, bay_width_y=5.0)
    else:
        args.update(dimension="2d", num_bays=2, bay_width=6.0)
    res = create_frame_model(**args)
    assert res.ok, res.error
    project = res.data["project"]
    gravity = dict(occupancy="office", superimposed_dead=1.5)
    if dimension == "2d":
        gravity["tributary_width"] = 5.0
    res = apply_gravity_loads(project, **gravity)
    assert res.ok, res.error
    assert define_modal_analysis(project, mass_source_id="MS_ASCE7", case_id="MODAL", num_modes=6).ok
    ms = project.model.mass_sources[0]
    assert (ms.id, ms.generated_by) == ("MS_ASCE7", "asce7_mass_source")
    assert {f.pattern_id: f.factor for f in ms.factors} == {SDL: 1.0, "PartitionWeight": 1.0}
    return project


def _round_trip(project: Any, fmt: str, tmp_path: Path) -> Tuple[Any, Dict[str, Any], str]:
    export, import_ = FORMATS[fmt]
    path = tmp_path / f"model.{fmt}"
    written = export(project.model_copy(deep=True), output_path=path)
    assert written.ok, written.error
    back = import_(path)
    assert back.ok, back.error
    return back.data["project"], written.data, path.read_text(encoding="utf-8")


def _mass(project: Any) -> Dict[str, float]:
    return calculate_mass_source(project, project.model.mass_sources[0]).total_mass


def _periods(project: Any) -> List[float]:
    res = run_analysis(project, mass_source="MS_ASCE7", analysis_case_id="MODAL", analysis_type="modal")
    assert res.ok, res.error
    return [md.period for md in project.analysis_results["MODAL"].modal_result.modes]


def _assert_same_mass_and_periods(original: Any, back: Any) -> None:
    m0, m1 = _mass(original), _mass(back)
    assert set(m0) == set(m1)
    for axis in m0:
        assert m1[axis] == pytest.approx(m0[axis], rel=1e-9, abs=1e-12), axis
    assert _periods(back) == pytest.approx(_periods(original), rel=1e-9)


@pytest.mark.parametrize("fmt, dimension", [("s2k", "2d"), ("s2k", "3d"), ("e2k", "3d")])
def test_a_d17_model_round_trips_1_to_1(fmt: str, dimension: str, tmp_path: Path) -> None:
    project = _studio(dimension)
    back, report, text = _round_trip(project, fmt, tmp_path)
    # Written 1:1, and the export report says so: element mass, added mass, the listed patterns, no extra pattern
    assert report["mass_sources_written"] == [{
        "mass_source": "MS_ASCE7", "default": True, "element_mass": True, "added_mass": True,
        "patterns": [[SDL, 1.0], ["PartitionWeight", 1.0]], "lateral_only": False}]
    assert "mass_only_patterns" not in report and "_MASS" not in text
    # Read back: the same patterns (the name with a space intact), the same source, the engineer's (not generated)
    assert [lc.id for lc in back.model.load_patterns] == [lc.id for lc in project.model.load_patterns]
    assert SDL in [lc.id for lc in back.model.load_patterns]
    ms0, ms1 = project.model.mass_sources[0], back.model.mass_sources[0]
    assert (ms1.id, ms1.include_element_mass, ms1.include_added_mass, ms1.lateral_only) == (
        ms0.id, ms0.include_element_mass, ms0.include_added_mass, ms0.lateral_only)
    assert [(f.pattern_id, f.factor) for f in ms1.factors] == [(f.pattern_id, f.factor) for f in ms0.factors]
    assert ms1.generated_by is None
    assert [ms.id for ms in back.model.mass_sources] == ["MS_ASCE7"]
    _assert_same_mass_and_periods(project, back)


def test_the_modal_source_is_read_by_reference_when_etabs_lists_its_template_first(tmp_path: Path) -> None:
    """ETABS 23 keeps its template ``MsSrc1`` (lateral only, story lumping, not the default) when it opens a written
    .e2k, and its ``File.ExportFile`` lists it before ``MS_ASCE7``. The modal case names no source, so the import takes
    the one the program flags ``ISDEFAULT``: the source read back is MS_ASCE7, selected by reference, not position."""
    project = _studio("3d")
    path = tmp_path / "model.e2k"
    assert export_to_etabs(project.model_copy(deep=True), output_path=path).ok
    text = path.read_text(encoding="utf-8")
    written = '  MASSSOURCE  "MS_ASCE7"'
    assert text.count(written) == 1
    template = ('  MASSSOURCE  "MsSrc1"    INCLUDEELEMENTS "Yes"    INCLUDEADDEDMASS "Yes"    INCLUDELOADS "No"    '
                'INCLUDEMOVE "No"    INCLUDELATERALMASS "Yes"    INCLUDEVERTICALMASS "No"    LUMPATSTORIES "Yes"  \n')
    path.write_text(text.replace(written, template + written), encoding="utf-8")
    back = import_from_etabs(path)
    assert back.ok, back.error
    model = back.data["project"].model
    assert [ms.id for ms in model.mass_sources] == ["MsSrc1", "MS_ASCE7"]
    _assert_source_as_written(back.data["project"])


@pytest.mark.parametrize("fmt", ["s2k", "e2k"])
def test_dead_with_an_extra_load_gets_a_reported_mass_only_pattern(fmt: str, tmp_path: Path) -> None:
    project = _studio("3d")
    model = project.model
    z = {n.id: n.z for n in model.nodes}
    k = next(i for i, e in enumerate(model.elements) if z[e.start_node] == z[e.end_node] > 0.0)
    # The beam is pinned at its j end, and a joint carries added mass: the earlier rule (element self-mass off, Dead
    # supplying it) lumped the beam's self-weight by its end reactions, and SAP2000 dropped the joint mass with it
    beam = model.elements[k] = model.elements[k].model_copy(
        update={"release_j": [False, False, False, False, True, True]})
    n = next(i for i, nd in enumerate(model.nodes) if nd.id == beam.end_node)
    model.nodes[n] = model.nodes[n].model_copy(update={"added_mass": NodalMass(ux=1.5, uy=1.5, uz=0.5)})
    dead = next(lc for lc in model.load_patterns if lc.id == "Dead")
    dead.element_loads.append(DistributedLoad(element_id=beam.id, wz=-4.0))  # an extra line load in Dead
    refresh_generated_mass_source(project)
    assert {f.pattern_id: f.factor for f in project.model.mass_sources[0].factors} == {
        "Dead": 1.0, SDL: 1.0, "PartitionWeight": 1.0}
    back, report, text = _round_trip(project, fmt, tmp_path)
    (entry,) = report["mass_only_patterns"]
    assert (entry["pattern"], entry["copy_of"], entry["mass_sources"]) == ("Dead_MASS", "Dead", ["MS_ASCE7"])
    assert "§17.21.1" in entry["reason"] and "super-dead pattern" in entry["reason"]
    assert any("Dead_MASS" in m for m in report["messages"])
    assert report["mass_sources_written"][0]["element_mass"] is True
    assert report["mass_sources_written"][0]["patterns"] == [["Dead_MASS", 1.0], [SDL, 1.0], ["PartitionWeight", 1.0]]
    # The mass-only pattern has no load case, and holds only the extra load (not the self-weight)
    if fmt == "s2k":
        assert "Case=Dead_MASS" not in text and "LoadPat=Dead_MASS   DesignType=Dead   SelfWtMult=0" in text
    else:
        assert 'LOADCASE "Dead_MASS"' not in text and 'LOADPATTERN "Dead_MASS"  TYPE  "Dead"  SELFWEIGHT  0' in text
    copy = next(lc for lc in back.model.load_patterns if lc.id == "Dead_MASS")
    assert [(dl.element_id, dl.wz) for dl in copy.element_loads] == [(beam.id, -4.0)]
    # Read back, the total mass per direction and the periods equal the original's
    _assert_same_mass_and_periods(project, back)


# ── Live: SAP2000 27 and ETABS 23 (pytest --csi) ──────────────────────────────────────────────────────────────────

def _assert_source_as_written(project: Any) -> None:
    """The mass source the program's modal case uses, read back, is MS_ASCE7 as written, and the pattern names are
    intact. The source is selected by the case's ``mass_source_id``, not by list position: ETABS keeps its template
    ``MsSrc1`` (not the default) when it opens an .e2k and lists it first."""
    assert SDL in [lc.id for lc in project.model.load_patterns]
    modal = next(c for c in project.model.analysis_cases if c.id == "MODAL")
    ms = next(s for s in project.model.mass_sources if s.id == modal.mass_source_id)
    assert (ms.id, ms.include_element_mass, ms.include_added_mass, ms.lateral_only, ms.generated_by) == (
        "MS_ASCE7", True, True, False, None)
    assert [(f.pattern_id, f.factor) for f in ms.factors] == [(SDL, 1.0), ("PartitionWeight", 1.0)]


def _program_periods(session: Any) -> List[float]:
    session.run_analysis()
    return [md.period for md in session.pull_results()["MODAL"].modal_result.modes]


@pytest.mark.live
@pytest.mark.parametrize("program", ["sap2000", "etabs"])
def test_the_studio_model_round_trips_through_the_programs(program: str, tmp_path: Path) -> None:
    """The 3D studio model pushed through the API and written as a file: the program's periods equal the ecosystem's,
    and the mass source and the pattern ``Superimposed Dead`` read back as written. Only the instances this test
    starts are closed; any instance running before is left alone."""
    from struct_link.backends.csi.com import program_pids
    from struct_link.compare import RTOL_TIMOSHENKO_MODAL, etabs_availability, sap2000_availability

    if program == "sap2000":
        from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession as Session
        image, fmt, available = "SAP2000.exe", "s2k", sap2000_availability()
    else:
        from struct_link.backends.csi.etabs.live_com import EtabsLiveSession as Session
        image, fmt, available = "ETABS.exe", "e2k", etabs_availability()
    if not available[0]:
        pytest.skip(available[1])
    project = _studio("3d")
    ecosystem = _periods(project.model_copy(deep=True))
    path = tmp_path / f"studio.{fmt}"
    assert FORMATS[fmt][0](project.model_copy(deep=True), output_path=path).ok
    before = program_pids(image)
    with Session() as session:
        session.start()
        assert session._pid not in before
        print(f"{program}: running before {sorted(before)}, started PID {session._pid}")
        # 1. Pushed as a verification pushes it (J, As2, As3 matched by modifiers), so the periods compare the mass
        session.push_project(project, modal_eigen_tol=1e-11, match_section_properties=True)
        assert _program_periods(session) == pytest.approx(ecosystem, rel=RTOL_TIMOSHENKO_MODAL)
        _assert_source_as_written(session.read_model())
        # 2. The model transfer (no modifiers: the program's own J, As2, As3) gives the same mass source
        session.push_project(project, modal_eigen_tol=1e-11)
        transfer = _program_periods(session)
        _assert_source_as_written(session.read_model())
        # 3. The written file, opened from a copy in the session's model folder: names with spaces and the mass source
        #    as written, and the periods of the transfer (the same mass and section properties)
        session.open_model(path)
        _assert_source_as_written(session.read_model())
        opened = _program_periods(session)
        assert opened == pytest.approx(transfer, rel=RTOL_TIMOSHENKO_MODAL)
        print(f"{program}: ecosystem T = {ecosystem[:3]}, transfer T = {transfer[:3]}, file T = {opened[:3]}")
    assert program_pids(image) - before == set()
