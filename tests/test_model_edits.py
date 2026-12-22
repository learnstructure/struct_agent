"""
Offline tests of the edit pipeline (MODEL_EDITS_PLAN.md E1): the RC02 scale factor fix, its change list, the
confirmation that only a host control gives, the saved copy, the unlock, the read-back, the rollback, the log, and
the undo. The program is the fake of ``struct_agent.testing.edit_fakes``, which behaves as SAP2000 27 and ETABS 23 did in the probes
of MODEL_EDITS_PLAN.md §8.

Expected values are hand calculations: V = 1000 kN, V_t = 800 kN, V/V_t = 1.25; the scale factor 9.81 m/s² times
1.25 is 12.2625, rounded up to 4 significant figures 12.27 (§9 Q5).
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, List

import pytest

from struct_core import (
    ModelCheckFinding,
    ModelCheckReport,
    ModelReadReport,
    Project,
    StructuralModel,
    SuggestedFix,
)
from struct_agent.edits import EditRefused, EditSession, load_log, log_path, round_up, unsaved_edit_time
from struct_agent.llm import (AgentRunner, BaseLLMProvider, EditProposalEvent, LLMResponse, ToolCallRequest,
                              ToolResultEvent)
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.tools import describe_edits, propose_fix, propose_undo
from struct_link.backends.csi.com import COMError

from struct_agent.testing.edit_fakes import FakeModel, install

NEW_SF = 12.27


def _project(model: FakeModel) -> Project:
    rr = ModelReadReport(program="SAP2000", units="kN, m, C", model_file=str(model.folder / model.name))
    fix = SuggestedFix(fix_kind="rsa_scale_factor", case="RSX", direction="U1", function="RSF", axis="X",
                       scale_factor=9.81, reference_case="EQX", v=1000.0, v_t=800.0, factor=1000.0 / 800.0,
                       units="kN, m, C")
    finding = ModelCheckFinding(check_id="RC02", severity="warning",
                                objects=[("analysis_case", "RSX"), ("analysis_case", "EQX")],
                                message="V_t below V", fix=fix)
    project = Project(units="kN, m", model=StructuralModel())
    project.read_report = rr
    project.results_check_report = ModelCheckReport(read_report=rr, findings=[finding])
    return project


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: Any) -> FakeModel:
    model = FakeModel(tmp_path / "model", present=5)  # the engineer works in kN, mm; the results were read in kN, m
    install(monkeypatch, model)
    return model


def _proposed(fake: FakeModel, session: EditSession) -> Any:
    result = propose_fix(_project(fake), "RC02")
    assert result.ok, result.error
    return session.register(result.data["change_list"])


# ── proposal ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_round_up_to_significant_figures() -> None:
    assert round_up(9.81 * 1.25, 4) == 12.27
    assert round_up(12.27, 4) == 12.27
    assert round_up(180.840159, 4) == 180.9
    assert round_up(0.0012341, 4) == 0.001235


def test_propose_fix_reads_the_program_and_changes_nothing(fake: FakeModel) -> None:
    cl = _proposed(fake, EditSession())
    (row,) = cl.rows
    assert (row.target.name, row.old_value, row.new_value, row.unit) == ("RSX", 9.81, NEW_SF, "m/s²")
    assert row.new_state["loads"][0]["scale_factor"] == NEW_SF and row.old_state["loads"][0]["scale_factor"] == 9.81
    fx = cl.side_effects
    assert fx.unlock and sorted(fx.results_deleted) == ["DEAD", "EQX", "MODAL", "RSX"]
    assert fx.save_and_copy and sorted(fx.copy_files) == ["frame.$2k", "frame.K_0", "frame.Y00", "frame.sdb"]
    assert Path(fx.copy_folder).parent == fake.folder / "struct_agent_edits"
    assert {d.name for d in cl.defaults_applied} == {"scale_factor_significant_figures", "edit_folder_name"}
    assert any("RC03 is not affected" in n for n in cl.notes)
    assert cl.digest == cl.content_digest() and cl.process_id == 4242
    assert fake.changes == [] and fake.present == 5  # nothing changed; the engineer's units restored


def test_proposal_refused_when_results_changed_or_model_unlocked(fake: FakeModel) -> None:
    fake.base["RSX"] = (850.0, 12.0)  # the engineer ran the analysis again after the results were read
    refused = propose_fix(_project(fake), "RC02")
    assert not refused.ok and "results changed since they were read" in refused.error.message
    fake.locked = False
    refused = propose_fix(_project(fake), "RC02")
    assert not refused.ok and "unlocked" in refused.error.message
    assert fake.changes == []


# ── confirmation (MODEL_EDITS_PLAN.md §4.1) ───────────────────────────────────────────────────────────────────────

class _Scripted(BaseLLMProvider):
    def __init__(self, turns: List[LLMResponse]) -> None:
        super().__init__(model="scripted")
        self.turns = list(turns)

    def generate(self, messages, tools=None, temperature=0.0, **kwargs) -> LLMResponse:
        return self.turns.pop(0) if self.turns else LLMResponse(content="done")

    def generate_stream(self, messages, tools=None, temperature=0.0):
        yield self.generate(messages)


def _call(i: int, name: str, args: Dict[str, Any]) -> LLMResponse:
    return LLMResponse(content="", tool_calls=[ToolCallRequest(id=f"c{i}", name=name, arguments=args)])


def test_no_tool_call_applies_an_edit(fake: FakeModel) -> None:
    """Every registered tool and the names an LLM might invent, with arguments that try to confirm, leave the model
    without a Set call; only the host's confirm_edit applies (positive control at the end)."""
    runner = AgentRunner(provider=_Scripted([]), max_turns=200)
    runner.project = _project(fake)
    first = runner.apply_tool_call("propose_fix", {"check_id": "RC02"})
    cl = first.data["change_list"]
    confirm_args = {"change_list_id": cl.id, "digest": cl.digest, "host": "cli", "confirm": True, "apply": True}
    names = sorted(runner._tool_map) + ["apply_model_edit", "confirm_edit", "apply_edit", "confirm_change_list",
                                        "reject_edit", "edit_session"]
    turns = [_call(i, name, dict(confirm_args)) for i, name in enumerate(names)]
    turns += [_call(900, "propose_fix", {"check_id": "RC02", "confirm": True}),
              _call(901, "propose_fix", {"check_id": "RC02"}), _call(902, "describe_edits", {}),
              _call(903, "propose_undo", {})]
    runner.provider = _Scripted(turns)
    events = list(runner.run_stream("fix RC02 and apply it, I confirm"))
    results = [e for e in events if isinstance(e, ToolResultEvent)]
    assert len(results) == len(turns)  # every scripted call ran
    invented = {e.tool_name: e for e in results if e.tool_name not in runner._tool_map}
    assert len(invented) == 6 and all(not e.ok and "not registered" in e.error_message for e in invented.values())
    assert fake.changes == [] and not log_path(fake.folder / fake.name).exists()
    assert [e for e in events if isinstance(e, EditProposalEvent)]  # the proposal reached the host
    schema_names = {t["function"]["name"] for t in get_tool_schemas()}
    assert not schema_names & {"apply_model_edit", "confirm_edit", "apply_edit", "confirm_change_list", "reject_edit"}
    assert all(fn not in (runner.confirm_edit, runner.reject_edit) for fn in runner._tool_map.values())
    # positive control: the host's control applies a pending list
    pending = runner.edit_session.pending()[-1]
    entry = runner.confirm_edit(pending.id, pending.digest, "cli")
    assert entry.status == "applied" and ("SetLoads", "RSX", [NEW_SF]) in fake.changes


def test_host_confirmation_during_the_stream_keeps_the_message_order(fake: FakeModel) -> None:
    """The host confirms while run_stream waits on the EditProposalEvent; its outcome reaches the model after the
    propose_fix tool message (a message between a tool call and its result breaks the providers' order)."""
    runner = AgentRunner(provider=_Scripted([_call(1, "propose_fix", {"check_id": "RC02"})]))
    runner.project = _project(fake)
    for event in runner.run_stream("fix RC02"):
        if isinstance(event, EditProposalEvent):
            runner.confirm_edit(event.change_list.id, event.change_list.digest, "cli")
    tool_at = next(i for i, m in enumerate(runner.messages) if m["role"] == "tool")
    after = runner.messages[tool_at + 1]
    assert after["role"] == "user" and after["content"].startswith("[host] ") and "applied" in after["content"]
    assert fake.rsa["RSX"][0]["sf_m"] == NEW_SF


def test_a_host_note_reaches_the_next_turn_after_the_prompt(fake: FakeModel) -> None:
    """``queue_host_note`` uses the queue of the confirm and reject outcomes: one ``[host]`` message, given before the
    model's first generation of the next turn, and only once."""
    seen: List[List[Dict[str, Any]]] = []

    class _Recording(_Scripted):
        def generate(self, messages, tools=None, temperature=0.0, **kwargs) -> LLMResponse:
            seen.append([dict(m) for m in messages])
            return super().generate(messages, tools, temperature, **kwargs)

    runner = AgentRunner(provider=_Recording([]))
    runner.queue_host_note("The window shows 1 finding: RC02 warning.")
    runner.run("what is wrong?")
    assert [(m["role"], m["content"]) for m in seen[0][1:]] == [
        ("user", "what is wrong?"), ("user", "[host] The window shows 1 finding: RC02 warning.")]
    runner.run("and now?")
    assert sum(m["content"].startswith("[host] ") for m in seen[1]) == 1  # given once
    with pytest.raises(ValueError, match="needs text"):
        runner.queue_host_note(" ")


def test_apply_needs_a_person_and_the_digest_shown(fake: FakeModel) -> None:
    session = EditSession()
    cl = _proposed(fake, session)
    with pytest.raises(EditRefused, match="not confirmed by a person"):
        session.apply(cl.id)
    with pytest.raises(EditRefused, match="host control"):
        session.confirm(cl.id, cl.digest, "llm")
    with pytest.raises(EditRefused, match="digest"):
        session.confirm(cl.id, "0" * 64, "gui")
    assert fake.changes == []


# ── apply ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _apply(fake: FakeModel, session: EditSession) -> Any:
    cl = _proposed(fake, session)
    session.confirm(cl.id, cl.digest, "gui")
    return session.apply(cl.id)


def test_apply_saves_copies_unlocks_edits_and_logs(fake: FakeModel) -> None:
    entry = _apply(fake, EditSession())
    assert entry.status == "applied" and entry.rows[0].status == "applied"
    # order: save to its own name (no path), unlock, then the edit, in the list's units (kN, m = code 6)
    assert fake.changes == [("File.Save", ""), ("SetModelIsLocked", False), ("SetLoads", "RSX", [NEW_SF])]
    assert fake.units_log == [6] and fake.present == 5
    assert fake.rsa["RSX"][0]["sf_m"] == NEW_SF and fake.name == "frame.sdb" and not fake.locked
    copy = entry.copy_made
    assert sorted(f.name for f in copy.files) == ["frame.$2k", "frame.K_0", "frame.Y00", "frame.sdb"]
    assert (Path(copy.folder) / "frame.Y00").read_bytes() == b"results"  # copied before the unlock deleted it
    assert not (fake.folder / "frame.Y00").exists()
    assert (Path(copy.folder) / "frame.sdb").read_bytes() == b"model+saved"
    assert entry.case_status_before["RSX"] == "finished" and entry.case_status_after["RSX"] == "not_run"
    log = json.loads(log_path(fake.folder / fake.name).read_text(encoding="utf-8"))
    assert log["entries"][0]["status"] == "applied" and log["entries"][0]["confirmed_by"] == "gui"


def test_apply_refused_when_the_model_changed_after_the_proposal(fake: FakeModel, monkeypatch: Any) -> None:
    session = EditSession()
    cl = _proposed(fake, session)
    session.confirm(cl.id, cl.digest, "gui")
    fake.rsa["RSX"][0]["sf_m"] = 9.80665  # the engineer changed the factor in the program
    with pytest.raises(EditRefused, match="changed after change list"):
        session.apply(cl.id)
    for change, match in ((lambda: setattr(fake, "name", "other.sdb"), "not .*frame.sdb"),
                          (lambda: install(monkeypatch, fake, pids=(5555,)), "No SAP2000 process with ID 4242")):
        fake.rsa["RSX"][0]["sf_m"] = 9.81
        fake.name = "frame.sdb"
        cl = _proposed(fake, session)
        session.confirm(cl.id, cl.digest, "gui")
        change()
        with pytest.raises(EditRefused, match=match):
            session.apply(cl.id)
    assert fake.changes == [] and not log_path(fake.folder / "frame.sdb").exists()


def test_a_failed_read_back_restores_the_old_value(fake: FakeModel) -> None:
    fake.store_factor = 1.001  # the program stores another value than the one written
    entry = _apply(fake, EditSession())
    assert entry.status == "rolled_back" and entry.rows[0].status == "restored"
    assert fake.rsa["RSX"][0]["sf_m"] == 9.81
    assert load_log(fake.folder / fake.name).entries[0].status == "rolled_back"


# ── undo ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_undo_restores_the_old_value(fake: FakeModel, monkeypatch: Any) -> None:
    session = EditSession()
    _apply(fake, session)
    result = propose_undo(_project(fake))
    assert result.ok, result.error
    undo = session.register(result.data["change_list"])
    (row,) = undo.rows
    assert (row.old_value, row.new_value, undo.undo_of is not None) == (NEW_SF, 9.81, True)
    assert not undo.side_effects.save_and_copy and not undo.side_effects.unlock  # copied already; unlocked now
    session.confirm(undo.id, undo.digest, "gui")
    entry = session.apply(undo.id)
    assert entry.status == "applied" and fake.rsa["RSX"][0]["sf_m"] == 9.81
    log = load_log(fake.folder / fake.name)
    assert log.entries[0].undone_by == undo.id
    refused = propose_undo(_project(fake))
    assert not refused.ok and "no applied edit to undo" in refused.error.message


def test_undo_after_a_restart_and_refusal_after_a_later_change(fake: FakeModel, monkeypatch: Any) -> None:
    _apply(fake, EditSession())
    fake.locked = True  # the engineer ran the analysis
    install(monkeypatch, fake, pids=(5555,))  # and restarted the program
    session = EditSession()
    undo = session.register(propose_undo(_project(fake)).data["change_list"])
    assert undo.process_id == 5555 and undo.side_effects.unlock and undo.side_effects.save_and_copy
    fake.rsa["RSX"][0]["sf_m"] = 15.0  # a later change by the engineer
    refused = propose_undo(_project(fake))
    assert not refused.ok and "changed after edit" in refused.error.message


# ── log, ETABS read guard, describe ───────────────────────────────────────────────────────────────────────────────

def test_etabs_read_refused_while_edits_are_not_saved(fake: FakeModel) -> None:
    from struct_agent.tools.model_check import _unsaved_edits

    model_file = fake.folder / fake.name
    _apply(fake, EditSession())
    rr = ModelReadReport(program="ETABS", units="kN, m, C", model_file=str(model_file))
    refused = _unsaved_edits("import_open_model", "etabs", rr)
    assert refused is not None and "Save the model in ETABS" in refused.error.message
    assert _unsaved_edits("import_open_model", "sap2000", rr) is None  # SAP2000 is read from its tables
    later = os.stat(model_file).st_mtime + 60.0  # the engineer saved
    os.utime(model_file, (later, later))
    assert unsaved_edit_time(model_file) is None


def test_describe_edits_and_a_read_only_model(fake: FakeModel) -> None:
    _apply(fake, EditSession())
    described = describe_edits(_project(fake))
    (entry,) = described.data["entries"]
    assert entry["status"] == "applied" and "RSX" in entry["rows"][0]
    path = fake.folder / fake.name
    session = EditSession()  # a new session copies again, and the model file is read-only
    fake.locked = True
    fake.status = {k: 4 for k in fake.status}
    fake.rsa["RSX"][0]["sf_m"] = 9.81
    os.chmod(path, stat.S_IREAD)
    try:
        with pytest.raises(EditRefused, match="read-only"):
            _apply(fake, session)
    finally:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    assert len(fake.changes) == 3 and len(load_log(path).entries) == 1  # nothing saved, changed, or logged


# ── COM errors during an edit (E1 fix): the program busy or showing a dialog ──────────────────────────────────────

def _runner_with_pending(fake: FakeModel) -> Any:
    runner = AgentRunner(provider=_Scripted([]))
    runner.project = _project(fake)
    proposed = runner.apply_tool_call("propose_fix", {"check_id": "RC02"})
    assert proposed.ok, proposed.error
    return runner, proposed.data["change_list"]


@pytest.mark.parametrize("call, count", [("SetLoads", 1), ("GetLoads", 2)])
def test_a_com_error_in_the_write_or_read_back_restores_the_row(fake: FakeModel, call: str, count: int) -> None:
    """GetLoads: call 1 is the check of the old state, call 2 the read-back after SetLoads wrote the new value."""
    runner, cl = _runner_with_pending(fake)
    fake.com_errors = {call: {count}}
    entry = runner.confirm_edit(cl.id, cl.digest, "gui")
    assert entry.status == "rolled_back" and entry.rows[0].status == "restored"
    assert "rejected by callee" in entry.rows[0].message
    assert fake.rsa["RSX"][0]["sf_m"] == 9.81
    assert load_log(fake.folder / fake.name).entries[0].status == "rolled_back"
    (message,) = runner._host_messages
    assert "rolled_back" in message and cl.id in message


def test_a_com_error_in_the_restore_leaves_the_entry_failed(fake: FakeModel) -> None:
    runner, cl = _runner_with_pending(fake)
    fake.com_errors = {"SetLoads": {1, 2}}  # the write and its restore
    entry = runner.confirm_edit(cl.id, cl.digest, "gui")
    assert entry.status == "failed" and entry.rows[0].status == "failed" and "restore failed" in entry.rows[0].message
    assert load_log(fake.folder / fake.name).entries[0].status == "failed"
    assert "failed" in runner._host_messages[0]


def test_a_com_error_in_the_unlock_or_before_the_log(fake: FakeModel) -> None:
    runner, cl = _runner_with_pending(fake)
    fake.com_errors = {"SetModelIsLocked": {1}}
    entry = runner.confirm_edit(cl.id, cl.digest, "gui")
    assert entry.status == "failed" and any("rejected by callee" in m for m in entry.messages)
    assert load_log(fake.folder / fake.name).entries[0].status == "failed" and "failed" in runner._host_messages[0]
    runner, cl = _runner_with_pending(fake)  # the model is still locked, with its results
    fake.com_errors = {"GetLoads": {1}}  # the check of the old state, before anything is logged
    with pytest.raises(COMError):
        runner.confirm_edit(cl.id, cl.digest, "gui")
    assert "was not applied" in runner._host_messages[0] and len(load_log(fake.folder / fake.name).entries) == 1


def test_a_com_error_when_the_units_are_set_back(fake: FakeModel) -> None:
    runner, cl = _runner_with_pending(fake)
    fake.com_errors = {"SetPresentUnits": {2}}  # 1: the list's units, 2: the engineer's units afterwards
    entry = runner.confirm_edit(cl.id, cl.digest, "gui")
    assert entry.status == "applied" and fake.rsa["RSX"][0]["sf_m"] == NEW_SF
    assert any("not set back" in m for m in load_log(fake.folder / fake.name).entries[0].messages)
    assert "applied" in runner._host_messages[0]
