"""Offline tests of import_open_results and the computed SAP2000 story drifts (RESULTS_QUESTIONS_PLAN.md R1)."""

from __future__ import annotations

from struct_core import (
    AnalysisResult,
    BeamElement,
    Metadata,
    ModalResult,
    ModelReadReport,
    Node,
    NodeDisplacement,
    NodeResult,
    Project,
    ResultsCaseStatus,
    ResultsNotRead,
    ResultsReadReport,
    StructuralModel,
    Support,
    parse_units,
)
from struct_agent import AgentRunner, import_open_results
from struct_agent.llm.providers import BaseLLMProvider, LLMResponse
from struct_agent.llm import serialize_tool_result
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.model_check.results_drifts import computed_story_drifts

# Two column lines (x = 0 and x = 6), stories 0-3 m and 3-7 m
XS, ZS = (0.0, 6.0), (0.0, 3.0, 7.0)


def _model() -> StructuralModel:
    nodes = [Node(id=f"{i}{k}", x=x, y=0.0, z=z) for i, x in enumerate(XS) for k, z in enumerate(ZS)]
    columns = [BeamElement(id=f"C{i}{k}", start_node=f"{i}{k}", end_node=f"{i}{k + 1}", section_id="S")
               for i in range(2) for k in range(2)]
    beams = [BeamElement(id=f"B{k}", start_node=f"0{k}", end_node=f"1{k}", section_id="S") for k in (1, 2)]
    supports = [Support(node_id=f"{i}0", ux=True, uy=True, uz=True, rx=True, ry=True, rz=True) for i in range(2)]
    return StructuralModel(dimension="3D", nodes=nodes, elements=columns + beams, supports=supports)


# Displacements (ux, uy) [m] of each joint: line 0 and line 1 differ, so the largest drift is chosen per story
U = {"00": (0.0, 0.0), "01": (0.0060, -0.0010), "02": (0.0150, -0.0030),
     "10": (0.0, 0.0), "11": (0.0066, 0.0004), "12": (0.0140, 0.0010)}


def _static(case_id: str, result_type: str = "case") -> AnalysisResult:
    return AnalysisResult(analysis_case_id=case_id, result_type=result_type, node_results={
        nid: NodeResult(node_id=nid, displacement=NodeDisplacement(ux=ux, uy=uy, uz=0.0, rx=0.0, ry=0.0, rz=0.0))
        for nid, (ux, uy) in U.items()})


def test_computed_story_drifts_equal_a_hand_calculation():
    results = {"EQX": _static("EQX"), "RSX": _static("RSX", "rsa"),
               "MODAL": AnalysisResult(analysis_case_id="MODAL", result_type="modal", modal_result=ModalResult())}
    drifts, not_read = computed_story_drifts(_model(), results)
    got = {(d.name, d.bottom_elevation, d.direction): d for d in drifts}
    assert sorted(got) == [("EQX", 0.0, "X"), ("EQX", 0.0, "Y"), ("EQX", 3.0, "X"), ("EQX", 3.0, "Y")]
    # Hand calculation: story 1 X: line 0 0.0060, line 1 0.0066 -> 0.0066 (C10), ratio 0.0066 / 3
    #                   story 1 Y: -0.0010 and 0.0004 -> -0.0010 (C00), ratio 0.0010 / 3
    #                   story 2 X: 0.0090 and 0.0074 -> 0.0090 (C01), ratio 0.0090 / 4
    #                   story 2 Y: -0.0020 and 0.0006 -> -0.0020 (C01), ratio 0.0020 / 4
    hand = {(0.0, "X"): (0.0066, "C10", 3.0), (0.0, "Y"): (-0.0010, "C00", 3.0),
            (3.0, "X"): (0.0090, "C01", 4.0), (3.0, "Y"): (-0.0020, "C01", 4.0)}
    for (bottom, direction), (drift, column, height) in hand.items():
        d = got[("EQX", bottom, direction)]
        assert abs(d.drift - drift) < 1e-15 and d.column_id == column and d.source == "computed"
        assert abs(d.drift_ratio - abs(drift) / height) < 1e-15
        assert d.top_elevation == bottom + height
    assert [(e.item, e.name, e.reason_code) for e in not_read] == [("story_drifts", "RSX", "drift_of_envelope")]


def test_computed_story_drifts_without_columns_are_listed_as_not_computed():
    model = StructuralModel(dimension="3D", nodes=[Node(id="1", x=0.0, y=0.0, z=0.0), Node(id="2", x=5.0, y=0.0, z=0.0)],
                            elements=[BeamElement(id="B", start_node="1", end_node="2", section_id="S")])
    drifts, not_read = computed_story_drifts(model, {"EQX": _static("EQX")})
    assert drifts == [] and [e.reason_code for e in not_read] == ["no_story_columns"]


class _Provider(BaseLLMProvider):
    def __init__(self):
        super().__init__(model="dummy")

    def generate(self, messages, tools=None, temperature=0.0):
        return LLMResponse(content="")

    def generate_stream(self, messages, tools=None, temperature=0.0):
        yield self.generate(messages)


def _fake_session(calls, locked: bool):
    project = Project(units=parse_units("kN, m"), metadata=Metadata(title="open", ), model=_model())
    read_report = ModelReadReport(program="SAP2000", units="kN, m")
    report = ResultsReadReport(
        program="SAP2000", units="kN, m", read_time="2026-11-29T12:00:00+00:00", model_locked=locked,
        case_status=[ResultsCaseStatus(name="EQX", case_type="LinearStatic", status="finished"),
                     ResultsCaseStatus(name="LIVE", case_type="LinearStatic", status="not_run")],
        not_read=[ResultsNotRead(item="analysis_case", name="LIVE", reason_code="case_not_finished", status="not_run")],
    )
    results = {"EQX": _static("EQX")} if locked else {}

    class _Session:
        PROGRAM_STORY_DRIFTS = False

        def __init__(self):
            self.connected, self.read_report = False, None

        def attach(self, pid=None):
            calls.append(("attach", pid))
            self.connected = True

        def is_connected(self):
            return self.connected

        def read_model(self, allow_partial_import=False):
            calls.append(("read_model", allow_partial_import))
            self.read_report = read_report
            return project

        def read_results(self):
            calls.append(("read_results", None))
            return report, results

        def close(self):
            calls.append(("close", None))
            self.connected = False

    return _Session(), project, read_report, report


def test_import_open_results_stores_the_report_and_summarizes_it(monkeypatch):
    calls = []
    session, project, read_report, report = _fake_session(calls, locked=True)
    monkeypatch.setattr("struct_link.registry.get_live_session", lambda prog: session)
    runner = AgentRunner(provider=_Provider())
    res = runner.apply_tool_call("import_open_results", {"program": "sap2000", "process_id": 77})
    assert res.ok, res.error
    assert calls == [("attach", 77), ("read_model", True), ("read_results", None), ("close", None)]
    assert runner.project is project and runner.read_report is read_report
    assert project.results_read_report is report and project.read_report is read_report
    assert {d.source for d in report.story_drifts} == {"computed"} and len(report.story_drifts) == 4
    summary = res.data["results"]
    assert summary["model_locked"] is True and summary["n_story_drifts"] == 4
    assert summary["not_read"] == ["case 'LIVE' has not been run in the program; it has no results."]
    assert summary["case_status"][1] == {"name": "LIVE", "case_type": "LinearStatic", "status": "not_run"}
    assert "results_read_report" not in serialize_tool_result(res.data)  # the values stay on the project


def test_import_open_results_on_an_unlocked_model_computes_nothing(monkeypatch):
    calls = []
    session, project, _, report = _fake_session(calls, locked=False)
    monkeypatch.setattr("struct_link.registry.get_live_session", lambda prog: session)
    res = import_open_results("sap2000")
    assert res.ok and res.data["results"]["model_locked"] is False
    assert report.story_drifts == [] and project.results_read_report is report


def test_import_open_results_validates_its_arguments_and_has_a_schema():
    assert import_open_results("ansys").error.error_type == "invalid_input"
    assert import_open_results("etabs", process_id=0).error.error_type == "invalid_input"
    schema = next(t["function"] for t in get_tool_schemas() if t["function"]["name"] == "import_open_results")
    assert schema["parameters"]["required"] == ["program"]
    assert set(schema["parameters"]["properties"]) == {"program", "process_id"}
    assert "not changed" in schema["description"] and "locked" in schema["description"]
