"""Tests for struct_agent model_check tools (import_open_model offline contracts + live CSI attach)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from struct_core import (
    BeamElement,
    ConcreteMaterial,
    DroppedItem,
    LoadPattern,
    Metadata,
    ModelReadReport,
    Node,
    ProgramInventory,
    ProgramLoadPattern,
    ProgramObjectLabel,
    Project,
    RectangularSection,
    StructuralModel,
    Support,
    parse_units,
)
from struct_agent import (
    AgentRunner,
    check_model,
    describe_model,
    export_model_check_report,
    import_open_model,
)
from struct_agent.llm.providers import BaseLLMProvider, LLMResponse
from struct_agent.llm import serialize_tool_result
from struct_agent.llm.schemas import get_tool_schemas


def _sample_project(title: str = "open_demo") -> Project:
    mat = ConcreteMaterial(id="C4", E=518400.0, nu=0.2, fc=576.0, rho=0.004658)
    sec = RectangularSection(id="COL1", material_id="C4", b=1.5, h=1.5)
    model = StructuralModel(
        dimension="3D",
        nodes=[Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=0.0, y=0.0, z=12.0)],
        elements=[BeamElement(id="F1", start_node=1, end_node=2, section_id="COL1")],
        materials=[mat],
        sections=[sec],
        supports=[Support(node_id=1, ux=True, uy=True, uz=True, rx=True, ry=True, rz=True)],
        load_patterns=[LoadPattern(id="DEAD", name="DEAD", load_type="dead", self_weight_multiplier=1.0)],
    )
    return Project(units=parse_units("kip, ft"),
        metadata=Metadata(title=title, ),
        model=model,
    )


def test_import_open_model_validation_failures():
    r1 = import_open_model("")
    assert not r1.ok and r1.error.error_type == "invalid_input"

    r2 = import_open_model("ansys")
    assert not r2.ok and r2.error.error_type == "invalid_input"

    r3 = import_open_model("sap2000", process_id=-5)
    assert not r3.ok and r3.error.error_type == "invalid_input"

    r4 = import_open_model("etabs", process_id=True)
    assert not r4.ok and r4.error.error_type == "invalid_input"


def test_import_open_model_mocked_attach_read_detach_and_runner(monkeypatch):
    calls = []
    sample_proj = _sample_project("etabs_open")
    sample_report = ModelReadReport(
        program="ETABS",
        version="23.3.2",
        units="kip, ft",
        dropped_items=[
            DroppedItem(
                kind="load",
                label="Auto seismic pattern EQ16",
                object_ids=["EQ16"],
                reason="Auto seismic pattern 'EQ16' (ASCE 7-16) was not imported.",
            )
        ],
        messages=["Auto seismic pattern 'EQ16' (ASCE 7-16) was not imported."],
        object_labels={"frame": {"F1": ProgramObjectLabel(label="C1", story="Story1", unique_name="F1")}},
        inventory=ProgramInventory(
            load_patterns=[ProgramLoadPattern(name="DEAD", program_type="Dead", self_weight_multiplier=1.0)]
        ),
    )

    class _FakeSession:
        def __init__(self):
            self.connected = False
            self.dropped_items = list(sample_report.dropped_items)
            self.messages = list(sample_report.messages)
            self.ignored_tables = []
            self.read_report = sample_report

        def attach(self, pid=None):
            calls.append(("attach", pid))
            self.connected = True

        def is_connected(self):
            return self.connected

        def read_model(self, allow_partial_import=False):
            calls.append(("read_model", allow_partial_import))
            return sample_proj

        def close(self):
            calls.append(("close", None))
            self.connected = False

    fake_sess = _FakeSession()
    monkeypatch.setattr("struct_link.registry.get_live_session", lambda prog: fake_sess)

    class _DummyProvider(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="dummy")

        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="")

        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield self.generate(messages)

    runner = AgentRunner(provider=_DummyProvider())
    res = runner.apply_tool_call("import_open_model", {"program": "ETABS", "process_id": 4321})
    assert res.ok
    assert calls == [("attach", 4321), ("read_model", True), ("close", None)]
    assert runner.project is sample_proj
    assert runner.read_report is sample_report
    assert sample_proj.read_report is sample_report
    assert sample_proj.model_check_report is None
    assert res.data["n_dropped_items"] == 1
    serialized = serialize_tool_result(res.data)
    assert serialized["read_report"]["object_label_counts"] == {"frame": 1}
    assert serialized["read_report"]["inventory_counts"]["load_patterns"] == 1
    assert serialized["read_report"]["dropped_counts_by_kind"] == {"load": 1}

    # Chain check_model -> describe_model -> export_model_check_report via AgentRunner
    chk_res = runner.apply_tool_call("check_model", {})
    assert chk_res.ok, chk_res.error
    assert "project" not in chk_res.data
    assert sample_proj.model_check_report is not None
    assert chk_res.data["counts"]["total_findings"] == len(sample_proj.model_check_report.findings)

    desc_res = runner.apply_tool_call("describe_model", {"topic": "sections"})
    assert desc_res.ok, desc_res.error
    assert "project" not in desc_res.data
    assert desc_res.data["sections"][0]["objects_by_story"]

    # export_model_check_report works in both formats without mutating the project
    import tempfile

    with tempfile.TemporaryDirectory() as tmpd:
        md_file = Path(tmpd) / "report.md"
        html_file = Path(tmpd) / "report.html"
        ex_md = runner.apply_tool_call("export_model_check_report", {"path": str(md_file), "format": "markdown"})
        ex_html = runner.apply_tool_call("export_model_check_report", {"path": str(html_file), "format": "html"})
        assert ex_md.ok and md_file.is_file()
        assert ex_html.ok and html_file.is_file()
        assert "project" not in ex_md.data
        assert "C1 at Story1 (unique name F1)" in md_file.read_text(encoding="utf-8") or "ETABS" in md_file.read_text(encoding="utf-8")
        assert "<script" not in html_file.read_text(encoding="utf-8").lower()


def test_model_check_tools_validation_and_schemas(tmp_path: Path):
    proj = _sample_project("missing_rr")
    assert check_model(proj).error.error_type == "missing_input"
    assert describe_model(proj, "sections").error.error_type == "missing_input"
    assert export_model_check_report(proj, tmp_path / "r.md", "markdown").error.error_type == "missing_input"

    proj.read_report = ModelReadReport(program="SAP2000", units="kip, ft")
    assert export_model_check_report(proj, tmp_path / "r.md", "markdown").error.error_type == "missing_input"
    assert check_model(proj, checks="MC01").error.error_type == "invalid_input"
    assert check_model(proj, checks=["MC99"]).error.error_type == "invalid_input"
    assert describe_model(proj, "bad_topic").error.error_type == "invalid_input"

    chk = check_model(proj, checks=["MC01", "MC05"])
    assert chk.ok
    assert export_model_check_report(proj, tmp_path / "r.pdf", "pdf").error.error_type == "invalid_input"

    by_name = {s["function"]["name"]: s["function"] for s in get_tool_schemas()}
    for name in ("import_open_model", "check_model", "describe_model", "export_model_check_report"):
        assert name in by_name
        assert "not changed" in by_name[name]["description"].lower()
    export_params = by_name["export_model_check_report"]["parameters"]
    assert set(export_params["required"]) == {"path", "format"}
    assert "default" not in export_params["properties"]["format"]
    assert export_params["properties"]["format"]["enum"] == ["markdown", "html"]


def test_check_model_lists_each_dropped_item_by_kind_with_program_names():
    """The rows of a host's "not imported" list: one per dropped item, kinds in natural order, objects by program
    name (ETABS label, story, and unique name from the read report), and the reason as the reader recorded it."""
    proj = _sample_project("dropped")
    proj.read_report = ModelReadReport(
        program="ETABS", units="kip, ft",
        object_labels={"frame": {"77": ProgramObjectLabel(label="B7", story="Story1", unique_name="77")}},
        dropped_items=[
            DroppedItem(kind="unclassified", label="table X", reason="Table X is not in the reader's map."),
            DroppedItem(kind="frame", label="frame 77", object_ids=["77"], reason="Nonprismatic section."),
            DroppedItem(kind="load_pattern", label="WIND", object_ids=["WIND"], reason="Auto wind load."),
        ],
    )
    chk = check_model(proj, checks=["MC01"])
    assert chk.ok
    assert chk.data["dropped_items"] == [
        {"kind": "frame", "item": "frame 77", "objects": ["B7 at Story1 (unique name 77)"],
         "reason": "Nonprismatic section."},
        {"kind": "load_pattern", "item": "WIND", "objects": ["WIND"], "reason": "Auto wind load."},
        {"kind": "unclassified", "item": "table X", "objects": [], "reason": "Table X is not in the reader's map."},
    ]
    assert chk.data["counts"]["dropped_items"] == 3


@pytest.mark.live
def test_import_open_model_live_sap2000_leaves_program_running(tmp_path: Path):
    from struct_link.backends.csi.live_session import program_pids
    from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

    owner = Sap2000LiveSession(model_dir=tmp_path / "sap_agent_live")
    owner.start()
    try:
        owner.push_project(_sample_project("sap_agent_open"))
        pid = owner._pid
        pts_before = owner._model.PointObj.Count()
        frms_before = owner._model.FrameObj.Count()

        res = import_open_model("sap2000", process_id=pid)
        assert res.ok, res.error
        assert pid in program_pids(owner.IMAGE_NAME)
        assert owner._model.PointObj.Count() == pts_before
        assert owner._model.FrameObj.Count() == frms_before
        assert isinstance(res.data["read_report"], ModelReadReport)
        assert res.data["read_report"].program == "SAP2000"
    finally:
        owner.close()


@pytest.mark.live
def test_import_open_model_live_etabs_leaves_program_running(tmp_path: Path):
    from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
    from struct_link.backends.csi.live_session import program_pids

    etabs_dir = tmp_path / "etabs_agent_live"
    etabs_dir.mkdir(parents=True, exist_ok=True)
    owner = EtabsLiveSession(model_dir=etabs_dir)
    owner.start()
    try:
        proj = _sample_project("etabs_agent_open")
        proj.model.elements[0] = BeamElement(id="1", start_node=1, end_node=2, section_id="COL1")
        owner.push_project(proj)
        assert owner._model.File.Save(str(etabs_dir / "open.edb")) == 0
        pid = owner._pid
        pts_before = owner._model.PointObj.Count()
        frms_before = owner._model.FrameObj.Count()

        res = import_open_model("etabs", process_id=pid)
        assert res.ok, res.error
        assert pid in program_pids(owner.IMAGE_NAME)
        assert owner._model.PointObj.Count() == pts_before
        assert owner._model.FrameObj.Count() == frms_before
        report = res.data["read_report"]
        assert isinstance(report, ModelReadReport)
        assert report.program == "ETABS"
        assert report.object_labels["frame"]
    finally:
        owner.close()
