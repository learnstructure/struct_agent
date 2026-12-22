"""M4 offline tests: describe_model('seismic_criteria'), MC08 user-source rule, and Stage 2 RC03 unchanged."""

from __future__ import annotations

import pytest
from struct_core import (
    ModelReadReport,
    ProgramAnalysisCase,
    ProgramCaseLoad,
    ProgramCombination,
    ProgramCombinationTerm,
    ProgramDesignPreferences,
    ProgramInventory,
    ProgramLoadPattern,
    Project,
    ResponseSpectrumAnalysis,
    ResultsCaseStatus,
    ResultsReadReport,
    ResultsStoryDrift,
    SeismicCriteria,
    SeismicSite,
    SeismicSystem,
    SeismicValueSource,
)
from struct_link.backends.csi.etabs.file_reader import EtabsFileReader
from struct_link.backends.csi.sap2000.file_reader import Sap2000FileReader

from struct_agent.llm.schemas import ENGINEERING_TOOL_SCHEMAS
from struct_agent.model_check import VALID_TOPICS, check_mc08, check_rc03
from struct_agent.tools.model_check import describe_model
from struct_agent.tools.seismic_criteria import set_seismic_criteria


def _sap_text(*, pref_sds: float = 1.06, sds_pat: float = 1.06, r_x: float = 8.0, r_y: float = 5.0) -> str:
    return (
        'TABLE:  "PROGRAM CONTROL"\n'
        '   ProgramName="SAP2000"   Version="27.1.0"   CurrUnits="Kip, ft, F"\n\n'
        'TABLE:  "JOINT COORDINATES"\n'
        '   Joint=1   XorR=0   Y=0   Z=0\n'
        '   Joint=2   XorR=20   Y=0   Z=12\n\n'
        'TABLE:  "JOINT RESTRAINT ASSIGNMENTS"\n'
        '   Joint=1   U1=Yes   U2=Yes   U3=Yes   R1=Yes   R2=Yes   R3=Yes\n\n'
        'TABLE:  "MATERIAL PROPERTIES 02 - BASIC MECHANICAL PROPERTIES"\n'
        '   Material=CONC   UnitWeight=0.15   E1=518400   U12=0.2\n\n'
        'TABLE:  "FRAME SECTION PROPERTIES 01 - GENERAL"\n'
        '   SectionName=C18   Material=CONC   Shape=Rectangular   t3=1.5   t2=1.5\n\n'
        'TABLE:  "CONNECTIVITY - FRAME"\n'
        '   Frame=C1   JointI=1   JointJ=2\n\n'
        'TABLE:  "FRAME SECTION ASSIGNMENTS"\n'
        '   Frame=C1   AnalSect=C18\n\n'
        'TABLE:  "LOAD PATTERN DEFINITIONS"\n'
        '   LoadPat=DEAD   DesignType=Dead   SelfWtMult=1\n'
        '   LoadPat=EQx   DesignType=Quake   SelfWtMult=0   AutoLoad="ASCE 7-22"\n'
        '   LoadPat=EQy   DesignType=Quake   SelfWtMult=0   AutoLoad="ASCE 7-22"\n\n'
        'TABLE:  "AUTO SEISMIC - ASCE 7-22"\n'
        f'   LoadPat=EQx   Dir=X   PercentEcc=0.05   PeriodCalc="Prog Calc"   CtAndX="0.016ft, 0.9"   R={r_x}   Omega=3   Cd=5.5   I=1   Sds={sds_pat}   Sd1=0.34   S1=0.5   TL=8   SiteClass=DEFAULT\n'
        f'   LoadPat=EQy   Dir=Y   PercentEcc=0.05   PeriodCalc="Prog Calc"   CtAndX="0.016ft, 0.9"   R={r_y}   Omega=2.5   Cd=4.5   I=1   Sds={sds_pat}   Sd1=0.34   S1=0.5   TL=8   SiteClass=DEFAULT\n\n'
        'TABLE:  "LOAD CASE DEFINITIONS"\n'
        '   Case=DEAD   Type=LinStatic\n'
        '   Case=MODAL   Type=LinModal\n'
        '   Case=RSx   Type=LinRespSpec\n\n'
        'TABLE:  "CASE - MODAL 1 - GENERAL"\n'
        '   Case=MODAL   ModeType=Eigen   MaxNumModes=3\n\n'
        'TABLE:  "FUNCTION - RESPONSE SPECTRUM - ASCE 7-22"\n'
        f'   Name="SPEC1"   FuncDamp=0.05   Direction=Horizontal   SpecType=Design   SiteClass=DEFAULT   Ssd={sds_pat}   Sd1=0.34   TL=8\n\n'
        'TABLE:  "CASE - RESPONSE SPECTRUM 1 - GENERAL"\n'
        '   Case=RSx   ModalCase=MODAL   ModalCombo=CQC   DampingType=Constant   ConstDamp=0.05   EccenRatio=0.05\n\n'
        'TABLE:  "CASE - RESPONSE SPECTRUM 2 - LOAD ASSIGNMENTS"\n'
        '   Case=RSx   LoadName=U1   Function="SPEC1"   CoordSys=GLOBAL   Angle=0   TransAccSF=4.02175\n\n'
        'TABLE:  "PREFERENCES - CONCRETE DESIGN - ACI 318-25"\n'
        f'   SeisCat=D   Rho=1   Sds={pref_sds}\n'
    )


def _etabs_716_text() -> str:
    return "\n".join([
        '$ PROGRAM INFORMATION',
        '  PROGRAM  "ETABS"  VERSION "22.0.0"',
        '$ CONTROLS',
        '  UNITS  "KIP"  "FT"',
        '$ STORIES - IN SEQUENCE FROM TOP',
        '  STORY "Story1"  HEIGHT 12',
        '  STORY "Base"  ELEV 0',
        '$ MATERIAL PROPERTIES',
        '  MATERIAL  "CONC"  TYPE "Concrete"  WEIGHTPERVOLUME 0.15  FC 576',
        '  MATERIAL  "CONC"  E 518400  U 0.2',
        '$ FRAME SECTIONS',
        '  FRAMESECTION  "C18"  MATERIAL "CONC"  SHAPE "Concrete Rectangular"  D 1.5  B 1.5',
        '$ POINT COORDINATES',
        '  POINT "1"  0 0',
        '$ LINE CONNECTIVITIES',
        '  LINE  "C1"  COLUMN  "1"  "1"  1',
        '$ POINT ASSIGNS',
        '  POINTASSIGN  "1"  "Base"  RESTRAINT "UX UY UZ RX RY RZ"',
        '$ LINE ASSIGNS',
        '  LINEASSIGN  "C1"  "Story1"  SECTION "C18"',
        '$ LOAD PATTERNS',
        '  LOADPATTERN "DEAD"  TYPE  "Dead"  SELFWEIGHT  1',
        '  LOADPATTERN "EQx"  TYPE  "Seismic"  SELFWEIGHT  0',
        '  SEISMIC "EQx"  "ASCE 7-16"  DIR "X"  ECCRATIO 0.05  PERIODTYPE "PROG"  CTTYPE 0  R 8  OMEGA 3  CD 5.5  I 1  SDS 1.0  SD1 0.6  S1 0.5  TL 8  SITECLASS "D"',
        '$ FUNCTIONS',
        '  FUNCTION "ASCE-7-16"  FUNCTYPE "SPECTRUM"  SPECTYPE "ASCE716"  DAMPRATIO 0.05  SPECTRUMTYPE "DESIGN"  DIRECTION "HORIZONTAL"  SDS 1.0  SD1 0.6  TL 8',
    ])


def test_describe_model_seismic_criteria_and_tool_schema(tmp_path):
    assert "seismic_criteria" in VALID_TOPICS
    schema = next(s["function"] for s in ENGINEERING_TOOL_SCHEMAS if s["function"]["name"] == "describe_model")
    assert schema["parameters"]["properties"]["topic"]["enum"] == list(VALID_TOPICS)
    assert "The model in the program is not changed." in schema["description"]

    # 1. Agreeing per-direction R=8 / R=5 model
    agree_path = tmp_path / "agree.s2k"
    agree_path.write_text(_sap_text(pref_sds=1.06, sds_pat=1.06, r_x=8.0, r_y=5.0), encoding="utf-8")
    r1 = Sap2000FileReader()
    p1 = r1.read_project(agree_path, allow_partial_import=True)
    p1.read_report = r1.read_report
    d1 = describe_model(p1, "seismic_criteria")
    assert d1.ok, d1.error
    assert d1.data["criteria_set"] is True
    assert d1.data["criteria"]["systems"]["x"]["r_factor"] == pytest.approx(8.0)
    assert d1.data["criteria"]["systems"]["y"]["r_factor"] == pytest.approx(5.0)
    assert d1.data["criteria"]["sources"]["site.sds"]["kind"] == "program"
    assert d1.data["import_report"]["disagreements"] == []

    # 2. Disagreeing S_DS (1.06 vs 0.5)
    dis_path = tmp_path / "disagree.s2k"
    dis_path.write_text(_sap_text(pref_sds=0.5, sds_pat=1.06), encoding="utf-8")
    r2 = Sap2000FileReader()
    p2 = r2.read_project(dis_path, allow_partial_import=True)
    p2.read_report = r2.read_report
    d2 = describe_model(p2, "seismic_criteria")
    assert d2.ok, d2.error
    assert d2.data["criteria_set"] is False
    assert d2.data["criteria"] is None
    dis_list = d2.data["import_report"]["disagreements"]
    assert len(dis_list) == 1 and dis_list[0]["field_path"] == "site.sds"
    assert "1.06" in dis_list[0]["message"] and "0.5" in dis_list[0]["message"]
    rsa2 = next(ac for ac in p2.model.analysis_cases if isinstance(ac, ResponseSpectrumAnalysis))
    assert p2.model.get_spectrum_function(rsa2.function_id).kind == "user" and rsa2.design is None

    # 3. ASCE 7-16 ETABS model -> not_checked
    e2k_path = tmp_path / "etabs716.e2k"
    e2k_path.write_text(_etabs_716_text(), encoding="utf-8")
    r3 = EtabsFileReader()
    p3 = r3.read_project(e2k_path, allow_partial_import=True)
    p3.read_report = r3.read_report
    d3 = describe_model(p3, "seismic_criteria")
    assert d3.ok, d3.error
    assert d3.data["criteria_set"] is False
    nc_srcs = {nc["source"] for nc in d3.data["import_report"]["not_checked"]}
    assert "ETABS auto seismic pattern 'EQx'" in nc_srcs
    assert "ETABS response spectrum function 'ASCE-7-16'" in nc_srcs


def test_mc08_and_rc03_ignore_program_criteria_and_use_user_criteria():
    inv = ProgramInventory(
        load_patterns=[
            ProgramLoadPattern(name="DEAD", program_type="Dead", self_weight_multiplier=1.0),
            ProgramLoadPattern(name="LIVE", program_type="Live", self_weight_multiplier=0.0),
            ProgramLoadPattern(
                name="EQX",
                program_type="Seismic",
                self_weight_multiplier=0.0,
                auto_load="ASCE 7-22",
                seismic_directions=["X"],
                cd=5.5,
                importance_factor=1.0,
            ),
        ],
        analysis_cases=[
            ProgramAnalysisCase(
                name="EQX",
                case_type="Linear Static",
                loads=[ProgramCaseLoad(load_type="load_pattern", name="EQX", scale_factor=1.0)],
            ),
        ],
        combinations=[
            ProgramCombination(name="C1.4D", combo_type="Linear Add", terms=[ProgramCombinationTerm(case_name="DEAD", scale_factor=1.4)]),
            ProgramCombination(name="C1.2D1.6L", combo_type="Linear Add", terms=[
                ProgramCombinationTerm(case_name="DEAD", scale_factor=1.2),
                ProgramCombinationTerm(case_name="LIVE", scale_factor=1.6),
            ]),
            ProgramCombination(name="C1.2DL_EQ", combo_type="Linear Add", terms=[
                ProgramCombinationTerm(case_name="DEAD", scale_factor=1.4),
                ProgramCombinationTerm(case_name="LIVE", scale_factor=1.0),
                ProgramCombinationTerm(case_name="EQX", scale_factor=1.3),
            ]),
            ProgramCombination(name="C1.2DL_EQN", combo_type="Linear Add", terms=[
                ProgramCombinationTerm(case_name="DEAD", scale_factor=1.4),
                ProgramCombinationTerm(case_name="LIVE", scale_factor=1.0),
                ProgramCombinationTerm(case_name="EQX", scale_factor=-1.3),
            ]),
            ProgramCombination(name="C0.9D_EQ", combo_type="Linear Add", terms=[
                ProgramCombinationTerm(case_name="DEAD", scale_factor=0.7),
                ProgramCombinationTerm(case_name="EQX", scale_factor=1.3),
            ]),
            ProgramCombination(name="C0.9D_EQN", combo_type="Linear Add", terms=[
                ProgramCombinationTerm(case_name="DEAD", scale_factor=0.7),
                ProgramCombinationTerm(case_name="EQX", scale_factor=-1.3),
            ]),
        ],
        design_preferences=ProgramDesignPreferences(concrete_code="ACI 318-25", concrete_seismic_design_category="D"),
    )
    rr_read = ModelReadReport(program="ETABS", units="kN, m", read_time="2026-12-06T00:00:00+00:00", inventory=inv)
    rr_res = ResultsReadReport(
        program="ETABS",
        units="kN, m, C",
        read_time="2026-12-06T00:00:00+00:00",
        model_locked=True,
        case_status=[ResultsCaseStatus(name="EQX", case_type="LinearStatic", status="finished")],
        story_drifts=[
            ResultsStoryDrift(name="EQX", story="Story1", direction="X", drift_ratio=0.0030, source="program", step_type="Max"),
        ],
    )
    _sys = SeismicSystem(system_type=None, r_factor=8.0, omega_0=3.0, cd=5.5, redundancy_factor=1.3)
    prog_crit = SeismicCriteria(
        site=SeismicSite(sds=1.0, sd1=0.6, s1=0.5),
        risk_category=None,
        importance_factor=1.0,
        systems={"x": _sys, "y": _sys.model_copy()},
        sources={
            p: SeismicValueSource(kind="program", reference="ETABS auto seismic pattern 'EQX'")
            for p in (
                "site.sds", "site.sd1", "site.s1", "importance_factor",
                "systems.x.r_factor", "systems.x.omega_0", "systems.x.cd", "systems.x.redundancy_factor",
                "systems.y.r_factor", "systems.y.omega_0", "systems.y.cd", "systems.y.redundancy_factor",
            )
        },
    )

    proj_none = Project(units="kN, m", read_report=rr_read, results_read_report=rr_res, seismic_criteria=None)
    proj_prog = Project(units="kN, m", read_report=rr_read, results_read_report=rr_res, seismic_criteria=prog_crit)

    # MC08: program criteria does NOT substitute for unstated pattern S_DS / rho -> identical to None
    f_mc_none, nc_mc_none = check_mc08(proj_none, rr_read)
    f_mc_prog, nc_mc_prog = check_mc08(proj_prog, rr_read)
    assert [(f.severity, f.message) for f in f_mc_none] == [(f.severity, f.message) for f in f_mc_prog]
    assert [n.item for n in nc_mc_none] == [n.item for n in nc_mc_prog]

    # RC03: program criteria does NOT fill rho / system_type / sdc -> identical to None
    f_rc_none, nc_rc_none = check_rc03(proj_none, drift_limit_structure_type="all_other", defaults_applied=None)
    f_rc_prog, nc_rc_prog = check_rc03(proj_prog, drift_limit_structure_type="all_other", defaults_applied=None)
    assert [(f.severity, f.message) for f in f_rc_none] == [(f.severity, f.message) for f in f_rc_prog]
    assert [n.reason for n in nc_rc_none] == [n.reason for n in nc_rc_prog]

    # Contrast: user criteria IS used by both MC08 and RC03
    proj_user = Project(units="kN, m", read_report=rr_read, results_read_report=rr_res)
    assert set_seismic_criteria(proj_user, sds=1.0, sd1=0.6, s1=0.5, system_type="rc_smf", redundancy_factor=1.3).ok
    f_mc_user, nc_mc_user = check_mc08(proj_user, rr_read)
    assert f_mc_user == [] and nc_mc_user == []
    f_rc_user, nc_rc_user = check_rc03(proj_user, drift_limit_structure_type="all_other", defaults_applied=None)
    assert not nc_rc_user and len(f_rc_user) == 1 and "12.12.1.1" in f_rc_user[0].message
