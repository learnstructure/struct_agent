"""
Tests for struct_agent SAP2000 and ETABS link tools.
"""

from struct_agent import apply_aci_stiffness_modifiers
from pathlib import Path
import pytest
from struct_agent import (
    import_from_sap2000,
    export_to_sap2000,
    import_from_etabs,
    export_to_etabs,
    validate_model,
)
from rsa_helpers import asce7_function
from struct_core import SeismicDesignParameters, seismic_parameters_from_criteria


@pytest.fixture
def fixtures_dir():
    # fixtures from struct_link
    return Path(__file__).parent.parent.parent / "struct_link" / "tests" / "fixtures"


def test_import_sap2000(fixtures_dir):
    s2k_path = fixtures_dir / "sample_frame.s2k"
    res = import_from_sap2000(s2k_path)
    assert res.ok, f"Import failed: {res.error}"
    assert res.data["n_nodes"] == 4
    assert res.data["n_elements"] == 3
    assert res.next_suggested_stage == "MODEL_CREATED"

    project = res.data["project"]
    assert project.model is not None

    # Validate imported model
    val = validate_model(project)
    assert val.ok, f"Validation of imported model failed: {val.error}"


def test_export_sap2000(fixtures_dir, tmp_path):
    s2k_path = fixtures_dir / "sample_frame.s2k"
    res = import_from_sap2000(s2k_path)
    assert res.ok
    project = res.data["project"]

    out_s2k = tmp_path / "exported.s2k"
    exp_res = export_to_sap2000(project, output_path=out_s2k)
    assert exp_res.ok, f"Export failed: {exp_res.error}"
    assert out_s2k.exists()


def test_import_etabs(fixtures_dir):
    e2k_path = fixtures_dir / "sample_frame.e2k"
    res = import_from_etabs(e2k_path)
    assert res.ok, f"Import failed: {res.error}"
    assert res.data["n_nodes"] == 4
    assert res.data["n_elements"] == 3
    assert res.next_suggested_stage == "MODEL_CREATED"

    project = res.data["project"]
    val = validate_model(project)
    assert val.ok


def test_export_etabs(fixtures_dir, tmp_path):
    e2k_path = fixtures_dir / "sample_frame.e2k"
    res = import_from_etabs(e2k_path)
    assert res.ok
    project = res.data["project"]

    out_e2k = tmp_path / "exported.e2k"
    exp_res = export_to_etabs(project, output_path=out_e2k)
    assert exp_res.ok
    assert out_e2k.exists()


def test_link_tool_error_handling():
    res = import_from_sap2000("non_existent_file.s2k")
    assert not res.ok
    assert res.error.error_type == "file_not_found"

    exp = export_to_sap2000(None, output_path="out.s2k")
    assert not exp.ok
    assert exp.error.error_type == "missing_input"


def test_import_sap2000_with_self_weight(fixtures_dir):
    s2k_path = fixtures_dir / "sample_frame.s2k"
    res = import_from_sap2000(s2k_path, materialize_self_weight=True)
    assert res.ok
    project = res.data["project"]
    # Element loads should have been augmented with self-weight
    dead_case = next(lc for lc in project.model.load_patterns if lc.id == "DEAD")
    assert len(dead_case.element_loads) >= 1
    assert dead_case.self_weight_multiplier == 1.0


def test_import_sap2000_allow_partial_import_flag(tmp_path):
    """H3: allow_partial_import flag allows importing models with unsupported tables."""
    s2k_text = (
        'TABLE:  "PROGRAM CONTROL"\n'
        '   ProgramName=SAP2000   Version=24.0.0   CurrUnits="KN, m, C"\n'
        'TABLE:  "JOINT COORDINATES"\n'
        '   Joint=1   CoordSys=GLOBAL   X=0   Y=0   Z=0\n'
        'TABLE:  "OPTIONS - COLORS - DISPLAY"\n'
        '   ColorType=Screen   Color=Black\n'
        'TABLE:  "JOINT SPRING ASSIGNMENTS 1 - UNCOUPLED"\n'
        '   Joint=1   CoordSys=GLOBAL   U1=1000   U2=0   U3=0\n'
        'END TABLE DATA\n'
    )
    s2k_file = tmp_path / "with_spring.s2k"
    s2k_file.write_text(s2k_text, encoding="utf-8")

    # Default raises / fails
    res_fail = import_from_sap2000(s2k_file, allow_partial_import=False)
    assert not res_fail.ok
    assert "unsupported table" in res_fail.error.message

    # allow_partial_import=True succeeds
    res_ok = import_from_sap2000(s2k_file, allow_partial_import=True)
    assert res_ok.ok
    assert "OPTIONS - COLORS - DISPLAY" in res_ok.data.get("ignored_tables", [])
    assert any("JOINT SPRING ASSIGNMENTS" in msg for msg in res_ok.data.get("import_notes", []))


def test_export_sap2000_allow_partial_export_flag(tmp_path):
    """H3: allow_partial_export flag allows exporting models with support springs."""
    from struct_core import ElasticMaterial, Node, Project, RectangularSection, StructuralModel, Support

    nodes = [Node(id="1", x=0, y=0, z=0), Node(id="2", x=0, y=0, z=3)]
    mat = ElasticMaterial(id="E1", E=3e7, nu=0.2)
    sec = RectangularSection(id="S1", material_id="E1", b=0.3, h=0.3)
    supports = [Support(node_id="1", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True, ky=1000.0)]
    model = StructuralModel( nodes=nodes, materials=[mat], sections=[sec], supports=supports)
    proj = Project(model=model, units="kN, m")

    out_s2k = tmp_path / "spring_out.s2k"

    # Default export fails
    res_fail = export_to_sap2000(proj, output_path=out_s2k, allow_partial_export=False)
    assert not res_fail.ok
    assert "not supported for export" in res_fail.error.message

    # allow_partial_export=True succeeds and reports dropped items
    res_ok = export_to_sap2000(proj, output_path=out_s2k, allow_partial_export=True)
    assert res_ok.ok
    assert "dropped_items" in res_ok.data or "dropped_springs" in res_ok.data


def _build_analyzed_frame_project(
    *,
    cracked: bool = False,
    second_order: bool = False,
    run_modal: bool = False,
    include_shear_deformation=None,
    with_lateral: bool = False,
):
    from struct_agent import (
        apply_gravity_loads,
        apply_seismic_loads,
        create_frame_model,
        generate_load_combinations,
        run_analysis,
    )

    proj = create_frame_model(
        num_bays=1,
        bay_width=6.0,
        num_stories=1,
        story_height=3.5,
        fc=27580.0,
        units="kN, m",
        dimension="2d",
        support_type="fixed",
    ).data["project"]
    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5, tributary_width=4.0).ok
    if with_lateral:
        from struct_agent import set_seismic_criteria

        assert set_seismic_criteria(
            proj,
            sds=0.8,
            sd1=0.4, s1=0.4,
            r_factor=8.0,
            system_type="rc_smf",
            risk_category="II",
            redundancy_factor=1.0,
        ).ok
        assert apply_seismic_loads(
            proj, mass_source_id="MS_ASCE7",
            direction="x",
            distribution="uniform",
        ).ok
        assert generate_load_combinations(proj, standard="ASCE7_LRFD").ok
    else:
        assert generate_load_combinations(proj, standard="ASCE7_LRFD").ok

    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked" if cracked else "gross").ok
    assert run_analysis(
        proj,
        analysis_type="static",
        include_shear_deformation=include_shear_deformation,
    ).ok
    if second_order:
        proj.design_preferences.second_order_method = "aci_moment_magnification"
    if run_modal:
        assert run_analysis(
            proj, mass_source="MS_ASCE7",
            analysis_case_id="MODAL",
            analysis_type="modal",
            include_shear_deformation=include_shear_deformation,
            num_modes=3,
        ).ok
    return proj


def _build_analyzed_3d_frame_project():
    from struct_agent import (
        apply_gravity_loads,
        create_frame_model,
        run_analysis,
    )

    r_create = create_frame_model(
        dimension="3d",
        units="kN, m",
        fc=28000.0,
        bay_widths_x=[6.0],
        bay_widths_y=[5.0],
        story_heights=[3.5],
        support_type="fixed",
    )
    assert r_create.ok, r_create.error
    proj = r_create.data["project"]

    r_grav = apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5)
    assert r_grav.ok, r_grav.error

    assert apply_aci_stiffness_modifiers(proj, mode="aci_cracked").ok
    r_stat = run_analysis(
        proj,
        analysis_type="static",
    )
    assert r_stat.ok, r_stat.error

    r_mod = run_analysis(
        proj, mass_source="MS_ASCE7",
        analysis_case_id="MODAL",
        analysis_type="modal",
        num_modes=6,
    )
    assert r_mod.ok, r_mod.error
    return proj


def test_verify_with_csi_refuses_missing_project_and_unsupported_program():
    from struct_agent import verify_with_csi

    res_none = verify_with_csi(None)
    assert not res_none.ok
    assert res_none.error.error_type == "missing_input"

    proj = _build_analyzed_frame_project()
    res_staad = verify_with_csi(proj, program="staad")
    assert not res_staad.ok
    assert res_staad.error.error_type == "unsupported_program"
    assert "sap2000" in res_staad.error.message.lower()
    assert "etabs" in res_staad.error.message.lower()

    # ETABS is 3D Z-up only; a 2D Y-up frame is refused by validate_etabs_export before COM
    res_etabs_2d = verify_with_csi(proj, program="etabs")
    assert not res_etabs_2d.ok
    assert res_etabs_2d.error.error_type == "unsupported_model"
    assert "3D" in res_etabs_2d.error.message or "vertical_axis" in res_etabs_2d.error.message


@pytest.mark.parametrize("program", ["etabs", "sap2000"])
def test_verification_preflight_receives_design_criteria(program, tmp_path):
    from struct_agent import set_seismic_criteria, verify_with_csi
    from struct_core import ModalAnalysis, ResponseSpectrumAnalysis

    project = _build_analyzed_3d_frame_project()
    assert set_seismic_criteria(
        project, sds=0.8, sd1=0.4, s1=0.4, system_type="rc_smf", risk_category="II",
        r_factor=8.0, redundancy_factor=1.0,
    ).ok
    project.model.analysis_cases = [
        ModalAnalysis(id="MODAL", num_modes=3, mass_source_id="MS_ASCE7"),
        ResponseSpectrumAnalysis(
            id="RSX", direction="x", modal_case_id="MODAL", function_id=asce7_function(project),
            design=SeismicDesignParameters(**seismic_parameters_from_criteria(project.seismic_criteria, "x")),
            spectrum_scale=1.0,
        ),
    ]
    result = verify_with_csi(project, program=program, program_path=tmp_path / "missing.exe")
    assert result.error.error_type == "csi_unavailable", result.error.message


def test_verify_with_csi_etabs_unavailable_and_mocked_dispatch(tmp_path, monkeypatch):
    import struct_link.compare as cmp
    from struct_agent import verify_with_csi
    from struct_link.compare import CaseComparison, ComparisonReport, QuantityComparison

    proj_3d = _build_analyzed_3d_frame_project()

    # 1. Missing ETABS executable path -> csi_unavailable
    missing_exe = tmp_path / "NoSuchETABS.exe"
    res_unavail = verify_with_csi(proj_3d, program="etabs", program_path=missing_exe)
    assert not res_unavail.ok
    assert res_unavail.error.error_type == "csi_unavailable"
    assert "NoSuchETABS.exe" in res_unavail.error.message

    # 2. Mocked ETABS verification dispatch preserves cracked stiffness basis and modal cases
    captured = {}

    def fake_etabs_avail(program_path=None):
        return True, "ETABS 23.3.2 available"

    def fake_verify_etabs(
        project,
        *,
        ecosystem_results=None,
        ecosystem_applied_loads=None,
        not_compared_cases=None,
        modal_eigen_tol=None,
        include_modal=True,
        program_path=None,
        stiffness_basis="gross",
        result_source="computed",
        visible=False,
        mass_source=None,
    ):
        captured["stiffness_basis"] = stiffness_basis
        captured["result_source"] = result_source
        captured["include_modal"] = include_modal
        captured["case_ids"] = sorted(ecosystem_results.keys()) if ecosystem_results else []
        return ComparisonReport(
            program="ETABS",
            program_version="23.3.2",
            model_title="3D Frame",
            units="kN, m, s, kg, °C",
            stiffness_basis=stiffness_basis,
            result_source=result_source,
            cases=[
                CaseComparison(
                    case_id="DEAD",
                    case_type="static",
                    quantities=[
                        QuantityComparison(
                            case_id="DEAD",
                            group="translation",
                            status="agree",
                            max_abs_diff=1e-10,
                            scale=1e-3,
                            rel_diff=1e-7,
                            rtol=1e-6,
                            atol=1e-12,
                            count=12,
                        )
                    ],
                )
            ],
            notes=[
                "Rectangular section 'Col_350x350' (0.35x0.35): set torsion modifier JMod = 0.997954 so ETABS J matches struct_core Roark J."
            ],
        )

    monkeypatch.setattr(cmp, "etabs_availability", fake_etabs_avail)
    monkeypatch.setattr(cmp, "verify_project_with_etabs", fake_verify_etabs)

    res = verify_with_csi(proj_3d, program="etabs", include_modal=True)
    assert res.ok, res.error
    assert captured["stiffness_basis"] == "cracked"
    assert captured["result_source"] == "stored"
    assert captured["include_modal"] is True
    assert "MODAL" in captured["case_ids"]
    assert res.data["program"] == "ETABS"
    assert res.data["stiffness_basis"] == "cracked"
    assert res.data["overall_status"] == "agree"
    assert any("ETABS" in line for line in [res.data.get("result_source_reason", "")])


@pytest.mark.live
def test_verify_with_csi_live_etabs_cracked_static_and_modal():
    from struct_agent import verify_with_csi
    from struct_link.backends.csi.com import program_pids
    from struct_link.compare import etabs_availability

    ok, reason = etabs_availability()
    if not ok:
        pytest.skip(f"ETABS not available: {reason}")

    pre_pids = program_pids("ETABS.exe")
    proj_3d = _build_analyzed_3d_frame_project()

    res = verify_with_csi(proj_3d, program="etabs", include_modal=True)
    assert program_pids("ETABS.exe") - pre_pids == set()

    assert res.ok, res.error
    assert res.data["program"] == "ETABS"
    assert res.data["stiffness_basis"] == "cracked"
    assert res.data["overall_status"] == "agree", res.data.get("table", "")
    assert res.data["all_agreed"] is True
    assert res.data["has_unexplained_differences"] is False
    assert any("JMod =" in n and "As2Mod =" in n and "As3Mod =" in n for n in res.data.get("notes", []))


def test_verify_with_csi_refuses_when_sap2000_absent(tmp_path):
    from struct_agent import verify_with_csi

    proj = _build_analyzed_frame_project()
    missing_exe = tmp_path / "nonexistent_SAP2000.exe"
    res = verify_with_csi(proj, program_path=missing_exe)
    assert not res.ok
    assert res.error.error_type == "csi_unavailable"
    assert "not found" in res.error.message.lower()


def test_verify_with_csi_refuses_unsupported_push_objects_before_sap2000_check(tmp_path):
    from struct_core import (
        ElasticMaterial,
        LoadPattern,
        Node,
        PointLoad,
        Project,
        RectangularSection,
        StructuralModel,
        Support,
        TrussElement,
    )
    from struct_agent import verify_with_csi

    model = StructuralModel(

        nodes=[Node(id="1", x=0.0, y=0.0), Node(id="2", x=4.0, y=0.0)],
        materials=[ElasticMaterial(id="M1", E=2e8, nu=0.3)],
        sections=[RectangularSection(id="S1", material_id="M1", b=0.2, h=0.2)],
        elements=[TrussElement(id="T1", start_node="1", end_node="2", section_id="S1")],
        supports=[Support(node_id="1", ux=True, uy=True), Support(node_id="2", uy=True)],
        load_patterns=[LoadPattern(id="DEAD", load_type="dead", point_loads=[PointLoad(node_id="2", fx=10.0)])],
    )
    proj = Project(model=model, units="kN, m")

    res = verify_with_csi(proj, program_path=tmp_path / "missing_SAP2000.exe")
    assert not res.ok
    assert res.error.error_type == "unsupported_model"
    assert "truss" in res.error.message.lower()


def test_verify_with_csi_refuses_shell_models_before_sap2000_check(tmp_path):
    from struct_core import (
        ElasticMaterial,
        LoadPattern,
        Node,
        Project,
        ShellElement,
        ShellSection,
        StructuralModel,
        Support,
    )
    from struct_agent import verify_with_csi

    model = StructuralModel(

        dimension="3D",
        vertical_axis="z",
        nodes=[
            Node(id="1", x=0.0, y=0.0, z=0.0),
            Node(id="2", x=1.0, y=0.0, z=0.0),
            Node(id="3", x=1.0, y=1.0, z=0.0),
            Node(id="4", x=0.0, y=1.0, z=0.0),
        ],
        materials=[ElasticMaterial(id="M1", E=3e7, nu=0.2)],
        shell_sections=[ShellSection(id="SH1", material_id="M1", thickness=0.2)],
        shell_elements=[ShellElement(id="A1", node_ids=["1", "2", "3", "4"], section_id="SH1")],
        supports=[Support(node_id="1", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True)],
        load_patterns=[LoadPattern(load_type="dead", id="DEAD")],
    )
    proj = Project(model=model, units="kN, m")

    res = verify_with_csi(proj, program_path=tmp_path / "missing_SAP2000.exe")
    assert not res.ok
    assert res.error.error_type == "unsupported_model"
    assert "shell" in res.error.message.lower()


def test_verify_with_csi_refuses_model_without_loads(tmp_path):
    from struct_agent import create_frame_model, verify_with_csi

    proj = create_frame_model(
        num_bays=1, bay_width=5.0, num_stories=1, story_height=3.0, fc=27580.0, units="kN, m"
    ).data["project"]
    res = verify_with_csi(proj, program_path=tmp_path / "missing_SAP2000.exe")
    assert not res.ok
    assert res.error.error_type == "missing_input"


def test_verify_with_csi_uses_stored_cracked_results_and_modal_without_mutating_project(monkeypatch):
    import struct_link.compare as cmp_mod
    from struct_agent import verify_with_csi

    proj = _build_analyzed_frame_project(cracked=True, run_modal=True)
    orig_mods = {el.id: dict(el.stiffness_modifiers or {}) for el in proj.model.elements}
    orig_analysis_cases = list(proj.model.analysis_cases)

    captured = {}

    def fake_verify(
        proj_arg,
        *,
        ecosystem_results=None,
        ecosystem_applied_loads=None,
        not_compared_cases=None,
        modal_eigen_tol=1e-11,
        include_modal=True,
        strict_shells=False,
        program_path=None,
        stiffness_basis="gross",
        result_source="computed",
        visible=False,
        mass_source=None,
    ):
        captured["proj"] = proj_arg
        captured["mass_source"] = mass_source
        captured["ecosystem_results"] = ecosystem_results
        captured["stiffness_basis"] = stiffness_basis
        captured["result_source"] = result_source
        captured["modal_eigen_tol"] = modal_eigen_tol
        has_modal = include_modal and any(
            getattr(ac, "type", "") == "modal" for ac in (proj_arg.model.analysis_cases or [])
        )
        return cmp_mod.compare_results(
            ecosystem_results,
            ecosystem_results,
            model=proj_arg.model,
            program="SAP2000",
            program_version="27.0.0-mock",
            stiffness_basis=stiffness_basis,
            result_source=result_source,
            not_compared_cases=not_compared_cases,
            modal_eigen_tol=modal_eigen_tol if has_modal else None,
        )

    monkeypatch.setattr(cmp_mod, "sap2000_availability", lambda program_path=None: (True, ""))
    monkeypatch.setattr(cmp_mod, "verify_project_with_sap2000", fake_verify)

    res = verify_with_csi(proj)
    assert res.ok, f"Unexpected failure: {res.error}"
    assert res.data["result_source"] == "stored"
    assert res.data["stiffness_basis"] == "cracked"
    assert res.data["overall_status"] == "agree"
    assert res.data["all_agreed"] is True
    assert res.data["modal_eigen_tol"] == pytest.approx(1e-11)
    assert any("1.0e-11" in note for note in res.data["notes"])
    assert "1.0e-11" in res.data["summary_table"]
    assert "MODAL" in res.data["cases_compared"]
    assert "Dead" in res.data["cases_compared"]
    assert "summary_table" in res.data and "SAP2000" in res.data["summary_table"]

    # Deep copy pushed to SAP2000 must carry ACI cracked I2/I3 modifiers and ModalAnalysis('MODAL')
    csi_model = captured["proj"].model
    assert any(ac.id == "MODAL" and ac.type == "modal" and ac.num_modes == 3 for ac in csi_model.analysis_cases)
    # The stored MODAL result used MS_ASCE7. The
    # program gets the same one as its only, default mass source (C13)
    assert captured["mass_source"].id == "MS_ASCE7"
    assert csi_model.mass_sources == [captured["mass_source"]]
    from struct_core import classify_frame_members

    roles = classify_frame_members(csi_model)
    for el in csi_model.elements:
        expected = 0.70 if roles[el.id] == "column" else 0.35
        assert el.stiffness_modifiers["I2"] == pytest.approx(expected)
        assert el.stiffness_modifiers["I3"] == pytest.approx(expected)

    # Caller's project must never be mutated
    for el in proj.model.elements:
        assert dict(el.stiffness_modifiers or {}) == orig_mods[el.id]
    assert list(proj.model.analysis_cases) == orig_analysis_cases


def test_verify_with_csi_reruns_when_no_stored_results_or_model_changed(monkeypatch):
    import struct_link.compare as cmp_mod
    from struct_agent import apply_gravity_loads, create_frame_model, modify_project, verify_with_csi

    monkeypatch.setattr(cmp_mod, "sap2000_availability", lambda program_path=None: (True, ""))
    monkeypatch.setattr(
        cmp_mod,
        "verify_project_with_sap2000",
        lambda proj_arg, *, ecosystem_results=None, ecosystem_applied_loads=None, stiffness_basis="gross",
        result_source="computed", **kw: cmp_mod.compare_results(
            ecosystem_results,
            ecosystem_results,
            model=proj_arg.model,
            program="SAP2000",
            program_version="27.0.0-mock",
            stiffness_basis=stiffness_basis,
            result_source=result_source,
            ecosystem_applied_loads=ecosystem_applied_loads,
        ),
    )

    # 1. No stored analysis results -> rerun with gross stiffness
    proj_fresh = create_frame_model(
        num_bays=1, bay_width=5.0, num_stories=1, story_height=3.0, fc=27580.0, units="kN, m"
    ).data["project"]
    assert apply_gravity_loads(proj_fresh, occupancy="office", superimposed_dead=1.0, tributary_width=4.0).ok
    res_fresh = verify_with_csi(proj_fresh)
    assert res_fresh.ok, res_fresh.error
    assert res_fresh.data["result_source"] == "rerun"
    assert res_fresh.data["stiffness_basis"] == "gross"
    assert "no stored" in res_fresh.data["result_source_reason"].lower()

    # 2. Model modified after cracked analysis -> rerun preserving cracked stiffness basis
    proj_stale = _build_analyzed_frame_project(cracked=True)
    beam_sec = next(s for s in proj_stale.model.sections if "beam" in str(s.id).lower() or s.id == "B1")
    mod_res = modify_project(proj_stale, sections=[{"id": beam_sec.id, "b": beam_sec.b, "h": beam_sec.h + 0.05}])
    assert mod_res.ok, mod_res.error
    res_stale = verify_with_csi(proj_stale)
    assert res_stale.ok, res_stale.error
    assert res_stale.data["result_source"] == "rerun"
    assert res_stale.data["stiffness_basis"] == "cracked"
    assert "changed" in res_stale.data["result_source_reason"].lower()


def test_verify_with_csi_second_order_magnified_combinations_and_runner_dispatch(monkeypatch):
    import struct_link.compare as cmp_mod
    from struct_agent import run_analysis
    from struct_agent.llm import AgentRunner, BaseLLMProvider, LLMResponse

    class _Idle(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="test")

        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="")

        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield self.generate(messages)

    proj = _build_analyzed_frame_project(cracked=True, second_order=True, with_lateral=True)

    def fake_verify(
        proj_arg,
        *,
        ecosystem_results=None,
        not_compared_cases=None,
        stiffness_basis="gross",
        result_source="computed",
        **kw,
    ):
        csi_sim = dict(ecosystem_results)
        # Simulate SAP2000 returning all combinations (both first-order and those magnified in ecosystem)
        for cid in not_compared_cases or {}:
            csi_sim[cid] = proj.analysis_results["Dead"]
        return cmp_mod.compare_results(
            ecosystem_results,
            csi_sim,
            model=proj_arg.model,
            program="SAP2000",
            program_version="27.0.0-mock",
            stiffness_basis=stiffness_basis,
            result_source=result_source,
            not_compared_cases=not_compared_cases,
        )

    monkeypatch.setattr(cmp_mod, "sap2000_availability", lambda program_path=None: (True, ""))
    monkeypatch.setattr(cmp_mod, "verify_project_with_sap2000", fake_verify)

    runner = AgentRunner(provider=_Idle())
    runner.project = proj

    # LLM cannot choose stiffness_basis on verify_with_csi
    bad = runner.apply_tool_call("verify_with_csi", {"stiffness_basis": False})
    assert not bad.ok
    assert bad.error.error_type == "invalid_arguments"

    good = runner.apply_tool_call("verify_with_csi", {})
    assert good.ok, good.error
    assert good.data["stiffness_basis"] == "cracked"
    assert good.data["result_source"] == "stored"
    assert good.data["overall_status"] == "agree"
    assert good.data["all_agreed"] is True
    assert good.data["missing_in_ecosystem"] == []
    assert "Dead" in good.data["cases_compared"]
    assert "EQ_X" in good.data["cases_compared"]
    assert good.data["not_compared_cases"]
    assert "COMB_1.4D" in good.data["not_compared_cases"]
    for cid, msg in good.data["not_compared_cases"].items():
        assert cid not in good.data["cases_compared"]
        assert msg == "not compared: moment magnification (ACI 318-25 §6.6.4)"
        assert f"| {cid} | - | - | - | - | - | {msg} | - |" in good.data["summary_table"]


def test_verify_with_csi_honors_run_level_shear_override_from_stiffness_basis(monkeypatch):
    import struct_link.compare as cmp_mod
    from struct_agent import modify_project, verify_with_csi

    # 1. Explicit include_shear_deformation=True stored on gross and cracked runs
    proj = _build_analyzed_frame_project(cracked=True, include_shear_deformation=True)
    assert proj.analysis_results["Dead"].stiffness_basis == "cracked, shear"
    # Model elements themselves stay Euler-Bernoulli (include_shear_deformation=False)
    assert all(el.include_shear_deformation is False for el in proj.model.elements)

    captured = {}

    def fake_verify(
        proj_arg,
        *,
        ecosystem_results=None,
        ecosystem_applied_loads=None,
        not_compared_cases=None,
        modal_eigen_tol=1e-11,
        include_modal=True,
        strict_shells=False,
        program_path=None,
        stiffness_basis="gross",
        result_source="computed",
        visible=False,
        mass_source=None,
    ):
        captured["proj"] = proj_arg
        captured["stiffness_basis"] = stiffness_basis
        return cmp_mod.compare_results(
            ecosystem_results,
            ecosystem_results,
            model=proj_arg.model,
            program="SAP2000",
            program_version="27.0.0-mock",
            stiffness_basis=stiffness_basis,
            result_source=result_source,
            not_compared_cases=not_compared_cases,
            ecosystem_applied_loads=ecosystem_applied_loads,
        )

    monkeypatch.setattr(cmp_mod, "sap2000_availability", lambda program_path=None: (True, ""))
    monkeypatch.setattr(cmp_mod, "verify_project_with_sap2000", fake_verify)

    res = verify_with_csi(proj)
    assert res.ok, res.error
    assert res.data["stiffness_basis"] == "cracked, shear"
    assert res.data["result_source"] == "stored"
    # Deep copy pushed to SAP2000 must have include_shear_deformation=True; caller remains untouched
    assert all(el.include_shear_deformation is True for el in captured["proj"].model.elements)
    assert all(el.include_shear_deformation is False for el in proj.model.elements)

    # 2. Stale rerun preserves run-level include_shear_deformation=False override
    proj_noshear = _build_analyzed_frame_project(cracked=False, include_shear_deformation=False)
    for el in proj_noshear.model.elements:
        el.include_shear_deformation = True
    # Modify section so stored result is stale after explicit no_shear run
    beam_sec = next(s for s in proj_noshear.model.sections if "beam" in str(s.id).lower() or s.id == "B1")
    assert modify_project(proj_noshear, sections=[{"id": beam_sec.id, "b": beam_sec.b, "h": beam_sec.h + 0.05}]).ok

    res_rerun = verify_with_csi(proj_noshear)
    assert res_rerun.ok, res_rerun.error
    assert res_rerun.data["result_source"] == "rerun"
    assert res_rerun.data["stiffness_basis"] == "gross, no_shear"
    assert all(el.include_shear_deformation is False for el in captured["proj"].model.elements)
    assert all(el.include_shear_deformation is True for el in proj_noshear.model.elements)


@pytest.mark.live
def test_verify_with_csi_live_sap2000_cracked_static_and_modal():
    from struct_link.compare import sap2000_availability
    from struct_agent import verify_with_csi

    ok, reason = sap2000_availability()
    if not ok:
        pytest.skip(reason)

    proj = _build_analyzed_frame_project(cracked=True, run_modal=True)
    orig_mods = {el.id: dict(el.stiffness_modifiers or {}) for el in proj.model.elements}

    res = verify_with_csi(proj)
    assert res.ok, f"Live verify_with_csi failed: {res.error}"
    assert res.data["result_source"] == "stored"
    assert res.data["stiffness_basis"] == "cracked"
    assert res.data["overall_status"] == "agree", res.data["summary_table"]
    assert res.data["all_agreed"] is True
    assert res.data["modal_eigen_tol"] == pytest.approx(1e-11)
    assert "1.0e-11" in res.data["summary_table"]
    assert "MODAL" in res.data["cases_compared"]
    assert "Dead" in res.data["cases_compared"]
    # Caller's project remains untouched
    for el in proj.model.elements:
        assert dict(el.stiffness_modifiers or {}) == orig_mods[el.id]


@pytest.mark.live
def test_verify_with_csi_live_second_order_and_shear_override():
    from struct_link.compare import sap2000_availability
    from struct_agent import run_analysis, verify_with_csi

    ok, reason = sap2000_availability()
    if not ok:
        pytest.skip(reason)

    proj = _build_analyzed_frame_project(
        cracked=True,
        second_order=True,
        with_lateral=True,
        include_shear_deformation=True,
    )

    orig_mods = {el.id: dict(el.stiffness_modifiers or {}) for el in proj.model.elements}
    orig_shear = {el.id: el.include_shear_deformation for el in proj.model.elements}

    res = verify_with_csi(proj)
    assert res.ok, f"Live verify_with_csi failed: {res.error}"
    assert res.data["result_source"] == "stored"
    assert res.data["stiffness_basis"] == "cracked, shear"
    assert res.data["overall_status"] == "agree", res.data["summary_table"]
    assert res.data["all_agreed"] is True
    assert res.data["missing_in_ecosystem"] == []
    assert "Dead" in res.data["cases_compared"]
    assert "EQ_X" in res.data["cases_compared"]
    assert res.data["not_compared_cases"]
    assert "COMB_1.4D" in res.data["not_compared_cases"]
    for cid, reason_str in res.data["not_compared_cases"].items():
        assert cid not in res.data["cases_compared"]
        assert reason_str == "not compared: moment magnification (ACI 318-25 §6.6.4)"

    # Caller's project remains untouched
    for el in proj.model.elements:
        assert dict(el.stiffness_modifiers or {}) == orig_mods[el.id]
        assert el.include_shear_deformation == orig_shear[el.id]


def _build_unequal_3d_frame_project(*, lateral_only: bool = False):
    from struct_core import MassSource, ModalAnalysis, NodalMass
    from struct_agent import apply_gravity_loads, create_frame_model, run_analysis

    proj = create_frame_model(
        dimension="3d",
        units="kN, m",
        fc=28000.0,
        bay_widths_x=[6.0],
        bay_widths_y=[5.0],
        story_heights=[3.5],
        support_type="fixed",
    ).data["project"]
    unequal_masses = [
        NodalMass(ux=8000.0, uy=3000.0, uz=1500.0, rx=900.0, ry=1400.0, rz=2600.0),
        NodalMass(ux=6500.0, uy=2500.0, uz=1200.0, rx=700.0, ry=1100.0, rz=2100.0),
        NodalMass(ux=7200.0, uy=4100.0, uz=1800.0, rx=800.0, ry=1300.0, rz=2400.0),
        NodalMass(ux=5900.0, uy=3600.0, uz=1000.0, rx=650.0, ry=950.0, rz=1900.0),
    ]
    roof_nodes = [n for n in proj.model.nodes if n.z > 0.1]
    for node, am in zip(roof_nodes, unequal_masses):
        node.added_mass = am

    ms = MassSource(id="MS_DIR", include_element_mass=True, include_added_mass=True, lateral_only=lateral_only)
    proj.model.mass_sources = [ms]
    proj.model.analysis_cases = [ModalAnalysis(mass_source_id=ms.id, id="MODAL", num_modes=6)]

    assert apply_gravity_loads(proj, occupancy="office", superimposed_dead=1.5, two_way=True).ok
    assert run_analysis(proj, analysis_type="static").ok
    assert run_analysis(proj, analysis_case_id="MODAL", analysis_type="modal", num_modes=6).ok
    return proj


def test_verify_with_csi_forwards_six_components_and_lateral_only(monkeypatch):
    """M5 unit check: verify_with_csi preserves all six Node.added_mass components and MassSource.lateral_only."""
    import struct_link.compare as cmp
    from struct_agent import verify_with_csi
    from struct_link.compare import CaseComparison, ComparisonReport, QuantityComparison

    proj_lat = _build_unequal_3d_frame_project(lateral_only=True)
    # SAP2000 refuses lateral_only=True before starting COM
    res_sap_refused = verify_with_csi(proj_lat, program="sap2000", include_modal=True)
    assert not res_sap_refused.ok
    assert res_sap_refused.error.error_type == "unsupported_model"
    assert "lateral_only" in res_sap_refused.error.message

    captured = {}

    def fake_etabs_verify(project, **kwargs):
        captured["masses"] = {str(n.id): n.added_mass.components() for n in project.model.nodes}
        captured["lateral_only"] = project.model.mass_sources[0].lateral_only
        return ComparisonReport(
            program="ETABS",
            program_version="23.3.2",
            cases=[
                CaseComparison(
                    case_id="MODAL",
                    case_type="modal",
                    quantities=[
                        QuantityComparison(
                            case_id="MODAL",
                            group="modal_period",
                            status="agree",
                            max_abs_diff=0.0,
                            scale=1.0,
                            rel_diff=0.0,
                            rtol=1e-7,
                            atol=1e-12,
                            count=6,
                        )
                    ],
                )
            ],
        )

    monkeypatch.setattr(cmp, "etabs_availability", lambda program_path=None: (True, "ok"))
    monkeypatch.setattr(cmp, "verify_project_with_etabs", fake_etabs_verify)

    res_etabs = verify_with_csi(proj_lat, program="etabs", include_modal=True)
    assert res_etabs.ok, res_etabs.error
    assert captured["lateral_only"] is True
    assert captured["masses"] == {str(n.id): n.added_mass.components() for n in proj_lat.model.nodes}


@pytest.mark.live
def test_verify_with_csi_live_sap2000_unequal_six_component_mass():
    from struct_agent import verify_with_csi
    from struct_link.backends.csi.com import program_pids
    from struct_link.compare import sap2000_availability

    ok, reason = sap2000_availability()
    if not ok:
        pytest.skip(reason)

    pre_pids = program_pids("SAP2000.exe")
    proj = _build_unequal_3d_frame_project(lateral_only=False)
    res = verify_with_csi(proj, program="sap2000", include_modal=True)
    assert program_pids("SAP2000.exe") - pre_pids == set()

    assert res.ok, f"Live SAP2000 verify_with_csi failed: {res.error}"
    assert res.data["overall_status"] == "agree", res.data["summary_table"]
    assert res.data["all_agreed"] is True
    assert "MODAL" in res.data["cases_compared"]


@pytest.mark.live
@pytest.mark.parametrize("lateral_only", [False, True])
def test_verify_with_csi_live_etabs_unequal_six_component_mass(lateral_only):
    from struct_agent import verify_with_csi
    from struct_link.backends.csi.com import program_pids
    from struct_link.compare import etabs_availability

    ok, reason = etabs_availability()
    if not ok:
        pytest.skip(reason)

    pre_pids = program_pids("ETABS.exe")
    proj = _build_unequal_3d_frame_project(lateral_only=lateral_only)
    res = verify_with_csi(proj, program="etabs", include_modal=True)
    assert program_pids("ETABS.exe") - pre_pids == set()

    assert res.ok, f"Live ETABS verify_with_csi (lateral_only={lateral_only}) failed: {res.error}"
    assert res.data["overall_status"] == "agree", res.data["summary_table"]
    assert res.data["all_agreed"] is True
    assert "MODAL" in res.data["cases_compared"]
