# Edits by prompt on the open SAP2000 or ETABS model

Plan for `ROADMAP.md` §1c **Stage 3**. Written 1 December 2026. Status: decisions of §9 approved (1 December 2026); E1 done (1 December 2026); E2 done (2 December 2026); E3 done (2 December 2026; Part 0 pattern-usage fix 2 December 2026); E4 done (report and docs 2 December 2026; acceptance 5 December 2026 on copies of the user's models: SAP2000 27 RC02 fix of 'RSx' (scale factor 3.281 to 4.524 ft/s2) and the Z2 columns' section with its undo; ETABS 23 the Story1 beams' section with its undo. Copies, logs, read-backs, program values, and the report part agree). Stage 3 complete.
It builds on Stage 1 (`MODEL_CHECK_PLAN.md`) and Stage 2 (`RESULTS_QUESTIONS_PLAN.md`). Their rules apply here,
except Rule 3 of Stage 1 and Rule 1 of Stage 2 (the model is never changed or unlocked). Stage 3 changes the model,
but only through the pipeline of §4.

API pages are cited by their path under `references/CSI_OAPI_html/SAP2000_API_Fuctions/` (SAP2000) and by their
title (ETABS; the file names in `references/CSI_OAPI_html_ETABS/html/` are listed in §10). The probes of §8 were run
on SAP2000 27.1.0 and ETABS 23.3.2.

## 1. Goal

The engineer has a model open in SAP2000 27 or ETABS 23. From a prompt, or from a finding of Stages 1 and 2, the
assistant proposes an edit. The edit is shown as a **change list**: each row names the object (with its program
label), the field, the old value, and the new value, and the list states its side effects (save and copy, unlock and
results deleted). Nothing changes until the engineer confirms. Then the pipeline saves a copy of the model, applies
the rows through the API, reads every changed value back, and logs the edit so that it can be undone.

First edits: sections of a group or story, frame property modifiers, end releases, loads, load cases, and
combinations, and the number-type fixes that findings give. The first fix is the response spectrum scale factor of
RC02.

## 2. Rules

1. **The language model never confirms.** Only a person confirms, through the host (the `struct_gui` button or a
   command-line prompt). No tool that the language model can call applies an edit or confirms one (§4.1).
2. **What is confirmed is what is applied.** The change list lists every object (a group or story is expanded to
   its objects when the list is made), every old value, and every side effect. At apply time the pipeline reads the
   old values again. If any differs from the list, or the model file or program process differs, nothing is applied
   and the edit must be proposed again.
3. **The engineer's file name and folder do not change.** The pipeline never calls `File.Save(path)` with a path:
   it makes the copy the open model (§8, P1). It never exports a text file (`saved_text.py`).
4. **Never unlock without confirmation.** Unlocking deletes the results of every case. It is a row of the change
   list, and it is applied only as part of a confirmed edit (§4.3).
5. **Every applied value is read back** through the API in the same units and compared exactly. A return code of 0
   is not proof: SAP2000 and ETABS accept a load case change on a locked model and delete its results without an
   error (§8, P3a).
6. **The assistant never runs an analysis or a design** (Stage 2 Rule 1). After an edit, the engineer runs them.
7. **Values in the model's units.** The change list shows values in the present units of the model, as read. Values
   the engineer gives in other units use `*_unit` arguments. Unrealistic values are refused as unit slips.
8. **Exact or not at all.** An edit whose old state cannot be read completely, or whose undo is not exact, is not in
   Stage 3 (§4.5). Deleting objects and renaming are not in Stage 3.
9. **No watchdog on the engineer's program.** `call_with_process_timeout` kills the process tree when a call hangs.
   It is used only on test instances. On the engineer's instance, each blocking call (a save) runs only after the
   preconditions that keep it from opening a dialog are checked (§4.2).

## 3. Where the code goes

| Part | Package | Contents |
|---|---|---|
| Schemas | `struct_core` (new module `model_edit.py`, exported) | `EditTarget` (object kind, program name, label and story for display), `ChangeRow` (target, field, old value, new value, unit), `ChangeList` (id, digest, created time, program, version, process ID, model file, units, rows, side effects: save and copy, unlock, the cases whose results are deleted), `EditLogEntry`, `EditLog`. The GUI and the agent read them. |
| Structured fixes | `struct_core/model_edit.py`, field in `struct_core/model_check.py` | `ModelCheckFinding.fix`: an optional structured fix (`SuggestedFix`: fix kind, target, the numbers it needs). RC02 sets it (case, load direction, function, axis, scale factor as read, the reference case, V, V_t, V/V_t, units). The edit tool reads this field and never the message text (`update_rule.md` rule 13). |
| Program calls | `struct_link` (new package `backends/csi/edits/`) | functions of the program's `SapModel`, one module per group of edit kinds (E1: `cases.py`; later `frames.py`, `loads.py`, `combinations.py`), each kind as a read and a write of its complete state; `backup.py` (save to its own name and copy the files, §4.2); `model_state.py` (model identity, lock, case status, present units). The calls are the same in both programs unless §5 says otherwise. |
| Pipeline | `struct_agent` (new package `edits/`) | `proposals.py` (change lists from tool arguments and from `ModelCheckFinding.fix`), `session.py` (`EditSession`: pending lists and the confirmation state machine), `apply.py` (check, copy, unlock, apply, read back, roll back, log), `log.py` (the edit log file, §4.5), `kinds.py` (the closed map of edit kinds to program calls), `attach.py`, `summary.py` (text for the host and the model) |
| Agent tools | `struct_agent/tools/model_edit.py`, schemas in `llm/schemas.py` | `propose_fix`, `propose_frame_edit`, `propose_load_edit`, `propose_combination_edit`, `propose_undo`, `describe_edits` (§6). No tool applies. |
| Host | `struct_agent/llm/runner.py`, `llm/events.py`; `struct_gui` Phase A | `AgentRunner.confirm_edit`, `AgentRunner.reject_edit`, `EditProposalEvent` (§4.1). The change-list dialog of `struct_gui` is Stage 4 (`struct_gui/IMPLEMENTATION_PLAN.md` Phase A, item 7). |

## 4. The edit pipeline

### 4.1 Confirmation

1. A `propose_*` tool attaches to the program (`BaseLiveSession.attach`, by process ID), reads the current values
   of every target, and builds a `ChangeList`. Its `id` is new, and its `digest` is the SHA-256 of the canonical
   JSON of the rows, side effects, model file, and process ID. The list is stored in the runner's `EditSession` as
   *pending*. A newer list for the same model replaces it, so the confirmation of the older list is refused. The tool returns the list and the words "waiting for the engineer's confirmation in the program
   window; this tool cannot apply it".
2. After the tool result, `AgentRunner.run_stream` yields an `EditProposalEvent` with the list. The GUI shows it
   with *Apply* and *Reject* buttons. The command-line host prints it and asks `Apply change list <id>? [y/N]`
   through its own `input()`.
3. On *Apply*, the host calls `AgentRunner.confirm_edit(change_list_id, digest)`. The digest is the one the host
   showed, so a list replaced in the meantime is refused. The runner calls `EditSession.apply`, which runs §4.2 to
   §4.5, and appends one message to the conversation with the outcome, for the language model to report. *Reject*
   calls `reject_edit`.

Where it is enforced:

- `EditSession.apply` runs only for a list whose state is *confirmed*. Only `EditSession.confirm(id, digest)` sets
  that state. `AgentRunner.confirm_edit` calls it, and no tool function does.
- No `apply` or `confirm` tool exists in `get_tool_schemas()` or in `AgentRunner._tool_map`. Tool arguments are
  JSON, so no tool call can pass a confirmation object. The `propose_*` tools have no argument that confirms.
- Text in the chat ("yes, apply it") is not a confirmation (Q1). The model sees the outcome only after the host
  confirmed.
- Tests (E1): a scripted provider that calls every registered tool, including names such as `apply_model_edit` and
  `confirm_edit`, with arguments that try to confirm, leaves the fake model without any `Set` call. A test lists the
  tool schemas and fails if one reaches `EditSession.apply` or `EditSession.confirm`.

### 4.2 The saved copy

`File.Save(path)` is a Save As in both programs. After it, `GetModelFilename` names the copy, and the next
`File.Save()` (and the engineer's Ctrl+S) writes the copy, not the engineer's file. In SAP2000 it also unlocked a
locked model (§8, P1). The SAP2000 manual advises the same Save As before unlocking (`SapStart.pdf`, p. 4-26), which
is what Stage 3 must avoid. The pipeline therefore copies files on disk:

1. **Preconditions.** `GetModelFilename(False)` and `GetModelFilepath` name an existing file (`.sdb` or `.EDB`). A
   model that was never saved is refused: "save the model in the program first". A read-only model file is refused
   before the save, because the save would fail or open a dialog. For ETABS, the file that
   `GetModelFilename(True)` names (the `.$et` after a save) also exists, because a missing one makes the next save
   open a Save As dialog (`ROADMAP.md` §1c, 1 December 2026).
2. **Save to its own name** (Q2): `File.Save()` without a path (`File/Save.htm`; ETABS `cFile.Save`: "If no file
   name is specified, the file is saved using its current name"). The probes show that the name, the lock, and the
   results stay as they were (§8, P2a). This is a row of the change list: "save model X to its own file".
3. **Copy** every file of the model's stem (`<stem>.<extension>` in the model folder: the model file, the text file
   `.$2k` or `.$et`, and the analysis files) to the edit folder of Q3. The programs do not lock these files: all 20
   files of the test models copied with equal SHA-256 while the model stayed open (§8, P2b). Each copy is checked by
   size and hash, and the list of copied files goes into the log.
4. **Check.** `GetModelFilename(True)`, `GetModelFilename(False)`, `GetModelFilepath`, and `GetModelIsLocked` are
   read before and after and must be equal. The copy opens with its results and its lock (§8, P2c, done on the test
   instance only).

One copy is made per edit session, before its first applied change list. Restoring the copy is the engineer's
action (opening it in the program). The tool never opens a file in the engineer's program, because that replaces
the open model.

### 4.3 Locked models

Probed in both programs (§8, P3): a frame assignment on a locked model is refused (return code 1, nothing
changed). A change to a response spectrum case on a locked model is accepted (return code 0). The model stays
locked, and the case's results are deleted (status 4 to 1), while the other cases keep theirs. SAP2000 documents
this ("Load cases can be defined without unlocking the model", `SapStart.pdf`, p. 4-26). `SetModelIsLocked(False)`
deletes every result (all cases to status 1, and the analysis files `.K_*`, `.Y*`, `.msh` removed from disk).
`General_Functions/SetModelIsLocked.htm` says only "with some exceptions" about what a locked model accepts.

Rule (Q4): the pipeline decides the lock itself and never relies on the program's refusal. For a locked model, the
change list has the row "unlock the model: the program deletes the results of all N cases that have results", and
`SetModelIsLocked(False)` runs after the copy and before the first edit row. The case status
(`Analyze/GetCaseStatus.htm`; ETABS `cAnalyze.GetCaseStatus`) is read before and after and logged. Since the copy
keeps the analysis files, the results before the edit stay available in the copy.

### 4.4 Apply and check

For each confirmed change list:

1. Attach to the process ID of the list. Check the model file, folder, and lock state against the list.
2. Set the present units to those of the list (`SetPresentUnits`), and restore the engineer's units in `finally`.
   The read does the same today. The probes show that values follow the present units: the response spectrum scale
   factor of 9.81 m/s² reads 9810 in kN, mm (§8, P4a).
3. Read every old value again and compare it with the list (Rule 2).
4. Copy (§4.2), then unlock if needed (§4.3).
5. Apply the rows in order. After each row, read the value back with the matching `Get` call and compare it with
   the new value exactly (strings and Booleans equal, numbers equal as stored: the probes read back 12.262500000000001
   for 9.81 × 1.25 and 9.81 for the undo, equal to the value written). A row also checks the fields it must not
   change (for a response spectrum case, the other loads, functions, coordinate systems, and angles).
6. If a row fails (return code or read-back), restore the rows already applied from their logged old values and
   read them back (Q8). The model is then as before the list, except for the copy and, if it happened, the unlock.
7. Read the case status and the file name again, and log the outcome.

After an edit, the model in the program differs from its last save until the engineer saves. SAP2000 is read from
its database tables, which hold the edit. The ETABS read uses the `.$et` of the last save (`saved_text.py`), which
does not: a read after an edit would return the old model without notice. `import_open_model` and
`import_open_results` therefore refuse an ETABS model whose edit log has an entry newer than the `.EDB`: "edits
applied at T are not saved yet; save the model in ETABS, then read it again". The check is in `struct_agent`, which
owns the log, rather than in `saved_model_text`, because `struct_link` does not know the log. The pipeline never saves after an edit. Saving stays
the engineer's action.

### 4.5 The undo log

- **Where.** One log per model file: `<model folder>\struct_agent_edits\<stem>_edit_log.json` (Q3), beside the
  copies, written after each step (the whole file replaced atomically). The log is bound to the model file, not to
  the program process. The process ID binds only a pending change list to its confirmation.
- **One entry** (one change list): the id and digest, the confirmation (host, time), program, version, process ID,
  model file, units, the copy (folder, files, hashes), the lock and case status before and after, and per row: the
  edit kind, the target (program name, and for ETABS the label, story, and unique name), the complete old state as
  the `Get` call returns it (all the arguments its `Set` call needs, for example all loads of a response spectrum
  case, all 8 modifiers, the section and its auto-select list), the new state, the read-back, and the status
  (applied, failed, restored, undone).
- **Undo** is a change list too, proposed by `propose_undo` or the GUI's *Undo*, and confirmed like any other. It
  undoes the latest applied entry that is not undone (a stack). Before restoring a row, it reads the value and
  compares it with the logged read-back. If they differ, the object was changed after the edit (by the engineer or
  a plugin), and the undo stops without changing it, naming the object and both values. Then it restores the old
  state, reads it back, compares it with the logged old state, and logs an undo entry. An undo of a locked model
  (the engineer ran the analysis after the edit) needs the unlock row of §4.3. An undo on another model file is
  refused. An undo after the program was restarted (another process) is allowed: the compare before restore
  protects it.
- **Not exactly undoable, left out of Stage 3:** deleting an object (its name, label, and assignments cannot be
  recreated as they were), renaming, and any edit whose `Get` call does not return the complete state.
- **Undone with a stated limit (marked in the change list):** an added load pattern, case, or combination is undone
  by deleting it, and only while nothing else names it (combinations, case loads, auto-load definitions, every available
  database display table with a load-pattern field from `SAP2000_PATTERN_FIELDS` / `ETABS_PATTERN_FIELDS`, mass
  sources, and design combinations; updated 2 December 2026 in Part 0 to scan all load-pattern display tables and
  refuse whenever any place cannot be read). A case of a type whose loads are not read (outside linear and nonlinear
  static, modal, response spectrum) counts as a user.
  A replaced set of frame distributed loads is undone by setting the logged loads of that pattern on the frame
  again (the first with Replace): the values are exact, but SAP2000's internal load GUIDs change. Modifiers whose old state
  is all ones are undone with `DeleteModifiers`, because `GetModifiers` returns ones both for "no assignment" and
  for an assignment of ones (§8, P6).

## 5. Edit kinds

The calls have the same names and arguments in both programs (ETABS reaches combinations through `RespCombo`, of
type `cCombo`). Targets are program names: SAP2000 names, and ETABS unique names (shown with label and story,
`MODEL_CHECK_PLAN.md` §3.2).

| Kind (milestone) | Read old / apply / undo | Locked model | What can go wrong |
|---|---|---|---|
| Response spectrum scale factor (E1) | `LoadCases.ResponseSpectrum.GetLoads` / `SetLoads` (`Definitions/Load_Case/Response_Spectrum/GetLoads_{Response_Spectrum}.htm`, `SetLoads_...`; ETABS `cCaseResponseSpectrum.GetLoads`, `SetLoads`) / `SetLoads` with the logged loads | accepted; the case's results are deleted and the model stays locked (P3a) | `SetLoads` replaces all loads of the case, so it is called with every load as read and only the one scale factor changed. The factor is in [L/s²] of the present units (SAP2000 page; the ETABS page has no parameter text; the probe shows the same in ETABS). RC02 runs only for a case with one load along one axis. The new value comes from `ModelCheckFinding.fix`, and the results must still be those the finding used: at proposal and at apply, V_t and V are read again through the API (`Results.BaseReact`) and must equal the finding's numbers. The program's displayed drifts of the case include the new scale, but RC03 is not affected, because it divides out the case's scale factor (`results_drift_check.py`, k = g I_e / (R SF)) and applies §12.9.1.4.2 itself (Q6). The new value is rounded up to 4 significant figures, so that round-off cannot leave V_t just below V (Q5). |
| Frame section of objects, a group, or a story (E2) | `FrameObj.GetSection` / `SetSection` (`Object_Model/Frame_Object/GetSection_{Frame_Object}.htm`, `SetSection.htm`; ETABS `cFrameObj.GetSection`, `SetSection`) / `SetSection` per object | not probed; handled by §4.3 | A group or story is expanded to its frames when the list is made (`GroupDef.GetAssignments`, object type 2: `Definitions/Groups/GetAssignments.htm`; ETABS `cGroup.GetAssignments`; ETABS `cFrameObj.GetNameListOnStory`) and applied per object (`ItemType` 0), so the list is what is applied. ETABS `GetNameListOnStory("Story1")` returns the columns below the level and the beams at it (P6), so columns and beams are told apart (ETABS `cFrameObj.GetDesignOrientation`; SAP2000 has no such call and uses the frame's direction). SAP2000 has no stories (Q7). The section must exist (`PropFrame.GetNameList`). `GetSection` also returns the auto-select list, which is logged and restored. |
| Frame property modifiers (E2) | `FrameObj.GetModifiers` / `SetModifiers` / `DeleteModifiers` (`Object_Model/Frame_Object/...{Frame_Object}.htm`; ETABS `cFrameObj` same names) | refused, return code 1 (P3a) | SAP2000 27 `GetModifiers` returns code 1 when called with an empty array and works with an array of 8 (P6, run 3). "No assignment" reads as all ones (P6). The 8 values are unitless (area, shear areas, torsion, I22, I33, mass, weight). |
| End releases (E2) | `FrameObj.GetReleases` / `SetReleases` (`GetReleases_{Frame_Object}.htm`, `SetReleases_{Frame_Object}.htm`; ETABS `cFrameObj.GetReleases`, `SetReleases`) | not probed; §4.3 | The program refuses unstable releases (for example U1 at both ends; ETABS page). Partial fixity values are in the present units and apply only to released DOFs. |
| Load pattern added (E3) | `LoadPatterns.GetNameList` / `Add` / `Delete` (`Definitions/Load_Pattern/Add_{Load_Pattern}.htm`, `Delete_{Load_Pattern}.htm`; ETABS `cLoadPatterns.Add`, `Delete`) | handled by §4.3 (Q4(a)) | `Add` with `AddLoadCase=True` also creates a linear static case with the load (Load, pattern, 1) (P7), which the undo deletes too (`LoadCases.Delete`). A pattern type outside the closed map (`mapping.CSI_LOAD_PATTERN_TYPES`) is refused. A name equal to an existing pattern, or with the case to an existing case or combination, is refused without regard to letter case (SAP2000 treats such names as equal, P7). |
| Frame distributed loads (E3) | `FrameObj.GetLoadDistributed` / `SetLoadDistributed` / `DeleteLoadDistributed` (`..._{Frame_Object}.htm`; ETABS `cFrameObj` same names) | handled by §4.3 | `Replace=True` replaces every distributed load of the pattern on the frame, so the old list is logged in full. Values in [F/L] of the present units, relative distances (they read back exactly; the actual distances follow from them), and the coordinate system as read: SAP2000 reads Global back as 'GLOBAL', ETABS as 'Global'. ETABS stores a Z load as gravity with the opposite sign, so new loads take no Z or projected Z direction (P7). New loads are force loads only; their magnitude must lie within 0.001 to 100 kip/ft (approved 2 December 2026). |
| Static case loads (E3) | `LoadCases.StaticLinear.GetLoads` / `SetLoads` (`Definitions/Load_Case/Static_Linear/GetLoads_{Static_Linear}.htm`, `SetLoads_...`; ETABS `cCaseStaticLinear.GetLoads`, `SetLoads`) | handled by §4.3 (Q4(a): no probe) | `SetLoads` replaces the list, as for the response spectrum case, so it is always called with the complete list. A case without loads is not edited. |
| Combinations (E3) | `RespCombo.GetCaseList` / `Add`, `SetCaseList`, `DeleteCase` / `Delete` (`Definitions/Combinations/...`; ETABS `cCombo` same names) | handled by §4.3 | A term names a case or another combination (`CName` type). `SetCaseList` changes a term in place and adds a new one at the end (P7). ETABS has no `SetTypeOAPI`, so the type of an existing combination is not changed. A combination named by another one, or used by design, is not deleted by an undo. |

Number-type fixes from findings (the `fix` field): RC02 (E1). MC09 (cracked-section modifiers) names 0.35 I_g for
beams and 0.70 I_g for columns only in its message text, with no structured fix. A fix would need those values
checked in ACI 318-25 Table 6.6.3.1.1(a) and the member type of each frame. It is proposed in E4 only if the user
approves it then. RC01 gives no number, because the number of modes that reaches 90% is not known
before the analysis.

## 6. Agent tools and the host

| Tool | What it does |
|---|---|
| `propose_fix(check_id, objects)` | a change list from the `fix` of a finding of the last `check_results` or `check_model` (E1: RC02) |
| `propose_frame_edit(selection, section=None, modifiers=None, releases=None)` | `selection`: frame names, a group, or a story (E2) |
| `propose_load_edit(...)`, `propose_combination_edit(...)` | E3 |
| `propose_undo()` | a change list that undoes the latest applied entry of the log |
| `describe_edits()` | the edit log of the open model: entries, status, the copy |

Each tool needs a read of the same model first (`import_open_model`, and `import_open_results` for RC02), checked by
file and process ID. The tool schemas state that the tool only proposes, and that the engineer applies. One line is
added to the system prompt. The host side (`confirm_edit`, `reject_edit`, `EditProposalEvent`) is §4.1. A
command-line example (`struct_agent/examples/`) shows the prompt and the confirmation.

## 7. Milestones

Each milestone ends with a report for review: files, the self-check greps of `.agents/rules/update_rule.md`, test
counts per tier, and questions. Never commit. Live tests build their models by raw API calls in the test (reusing
`build_and_run` of `tests/test_results_read_live.py` and the seeded models of `tests/test_results_checks_live.py`),
in `tmp_path`, on instances the test starts. They never attach to or open the user's models. They back up and
restore `ETABS.ini` and `SAP2000v27.ini`, whose recent-file lists every test instance overwrites (§8), and kill only
their own process trees.

| M | Scope | Tests |
|---|---|---|
| **E1** (done 1 December 2026) | **The pipeline with one edit, the RC02 scale factor, end to end, in both programs.** `struct_core` schemas (§3) and `ModelCheckFinding.fix`, set by RC02. `struct_link` `edits/` with the response spectrum kind, `backup.py`, `lock.py`. `struct_agent` `EditSession` (confirmation, copy, unlock, apply, read-back, rollback, log, undo), `propose_fix`, `propose_undo`, `describe_edits`, the runner's `confirm_edit`, `reject_edit`, and `EditProposalEvent`. The ETABS read guard of §4.4. | Offline, with a fake `SapModel` that behaves as §8 records (lock, case status, units, file names): the change list rows and side effects; no Set call without the host's confirmation, also when the scripted model tries every tool (§4.1); a stale old value, another file, or another process refuses the apply; a read-back mismatch rolls back; units are set and restored; the log entry; undo restores, and refuses when the value changed after the edit; a never-saved model is refused. Live (`--csi`, SAP2000 27 and ETABS 23): a seeded unscaled spectrum gives RC02 with its `fix`. Then propose, confirm as the host, and check: the copy files and hashes, file name and folder unchanged, the unlock, the new scale factor read back, and the log. Then undo restores the old factor. Finally, after an apply, the test (as the engineer) runs the analysis, and RC02 gives no finding. |
| **E2** (done 2 December 2026) | **Frame edits:** sections by objects, group, and story; modifiers; releases. Selection by group (both programs), story (ETABS, with the column and beam filter), and Q7 for SAP2000. | Offline per kind with the fake model. Live: a group and a story changed, read back, and undone in both programs, and a locked model with the unlock row. |
| **E3** (done 2 December 2026) | **Loads, cases, and combinations:** add a load pattern, frame distributed loads, static case loads, add a combination or change or add a term. By Q4(a) a locked model is always unlocked as a confirmed row, so no probe on a locked model was needed; the probes of the calls are P7. With E3, two fixes of E2: the rows of a modifier or section edit show the section's modifiers and the effective product (CSI Analysis Reference Manual §7.8, p. 7-18), and an unknown group or story is an edit refusal. | Offline per kind, including the undo refusal when an added item is named elsewhere. Live: each kind applied, read back, and undone in both programs. |
| **E4** (done 5 December 2026) | **Report, documentation, acceptance.** An "edits" part in the model check report (the log), README and CHANGELOG entries, and `ROADMAP.md` §1c Stage 3 marked done. Other number-type fixes only if approved then. | Acceptance on copies of the user's models in `references/csi_models/`: the user opens the copies, and the assistant proposes and the user confirms an RC02 fix and a section change, then an undo. Findings reviewed by the user, not asserted. |

## 8. Probe observations (1 December 2026)

Script: a scratch script (not in a package) that starts its own SAP2000 27.1.0 (process IDs 38496, 51024, 82600)
or ETABS 23.3.2 (process ID 20880), never attaches, and builds the two-story frame of
`tests/test_results_read_live.py` (kN, m; response spectrum case RSX with one U1 load, scale factor 9.81). It saves
it as `probe.sdb` or `probe.EDB` and runs the analysis. Every save, lock, and edit call ran under a watchdog bound
to the test instance. The user's running ETABS (process 62708) and SAP2000 (process 23032) were not touched. Times
are local (UTC−8).

| Step | SAP2000 27.1.0 (run 2, 18:34; run 3 the same) | ETABS 23.3.2 (18:35–18:37) |
|---|---|---|
| S0, after Run Analysis | `probe.sdb`; locked; DEAD, MODAL, EQX, RSX status 4 (finished), LIVE 1 | `probe.EDB`; `GetModelFilename(True)` = `probe.$et`; locked; status 4 (and `~LLRF`), Live 1. The `.$et` was written at 18:35:48.895, before the analysis, and the `.EDB` at 18:36:20.564, after it |
| P2a `File.Save()`, no path, locked model | called 18:34:18.766, return 0. Wrote `probe.sdb` and `.ico` (18.779), `probe.$2k` (18.845), and `.Y`, `.Y$$`, `.Y_`, `.Y_1` (18.769 to 18.773). Name, folder, lock, and case status unchanged | called 18:36:22.394, return 0. Wrote `probe.EDB` (22.981), `probe.$et` (22.992), `.ico`, `.msh`, and `.Y*` (22.446 to 22.455). Name, folder, lock, and case status unchanged |
| P2b copy `probe.*` on disk while open | 20 files copied, all SHA-256 equal; name unchanged | 20 files copied, all SHA-256 equal; name unchanged |
| P3a-1 `FrameObj.SetModifiers` on the locked model | return 1; nothing changed; results kept | return 1; nothing changed; results kept |
| P3a-2 `ResponseSpectrum.SetLoads` (9.81 × 1.25) on the locked model | return 0; scale factor read back 12.262500000000001; still locked; RSX 4 to 1, the other cases 4; `.Y*` files rewritten | return 0; read back 12.262500000000001; still locked; RSX 4 to 1, the others 4; no file written |
| P3b `SetModelIsLocked(False)` | return 0; all cases 1; 15 analysis files deleted (`.K_*`, `.msh`, `.Y*`); `probe.sdb` not written | return 0; all cases 1 (`~LLRF` gone); the same 15 files deleted |
| P4a `SetLoads` on the unlocked model | return 0; old 9.81, new 12.262500000000001; in kN, mm present units 12262.500000000002; no file written | return 0; the same values; 12262.5 in kN, mm; no file written |
| P6 `SetSection` on group G1 (2 frames, `ItemType` 1), `SetModifiers` on one frame, undo per object | return 0; both frames RC50; modifiers read back; undo (`SetSection` per object, `DeleteModifiers`) return 0 and restores RC40 and all ones. `GetModifiers(name, [])` returns 1 even after `SetModifiers`; `GetModifiers(name, [0.0]*8)` returns 0 and all ones for a frame with no assignment (run 3) | return 0; the same; `GetModifiers` works with an empty array. Labels: unique names C1_1 and C1_2 are labels C1 and C2 at Story1. `GetNameListOnStory("Story1")` returns 8 frames: the 4 columns below the level and the 4 beams at it |
| P4b undo `SetLoads` (old value) | return 0; reads 9.81, equal to the logged old value | the same |
| P1a `File.Save(<folder>\saveas_copy)` | return 0; `GetModelFilename(False)` = `saveas_copy.sdb`. Wrote `saveas_copy.sdb`, `.ico`, `.$2k`, and no analysis files. In run 1, a locked model was unlocked by this save | return 0 (called 18:36:25.322); name `saveas_copy.EDB`; wrote `saveas_copy.EDB` (25.830), `.$et` (25.840), `.ico` |
| P1b `File.Save()` after P1a | wrote `saveas_copy.sdb`, not `probe.sdb` | wrote `saveas_copy.EDB` and `.$et`, not `probe.EDB` |
| P2c open the copy of P2b (test instance) | return 0; name `backup\probe.sdb`; locked; status 4 as at P2a; scale factor 9.81. SAP2000 wrote `probe.sbk` | return 0 (26 s); locked; status 4; 9.81. ETABS wrote `probe.ebk` |
| Close | own instance ended; only 23032 left | own instance ended; only 62708 left |

The SAP2000 manual describes P3a and P3b (`SapStart.pdf`, p. 4-26) and the `.$2k` written at every save (p. 5-13).
The ETABS User's Guide (p. 11-4) states only that locking prevents changes that would invalidate the results. Each
test instance replaced the recent-file list in `%LOCALAPPDATA%\Computers and Structures\ETABS 23\ETABS.ini` and
`SAP2000 27\SAP2000v27.ini`. Both were backed up before the probes and restored afterwards.

### P7. Calls of E3 (2 December 2026)

Scratch scripts on test instances only (SAP2000 27.1.0, ETABS 23.3.2), each started, built from blank (kN, m; the
frame of `tests/test_results_read_live.py`), and ended by the script. The user's running ETABS (process 62708) and
SAP2000 (process 23032) were not touched. `ETABS.ini` and `SAP2000v27.ini` were preserved
(`settings_files.preserved_settings_files`).

| Call | SAP2000 27.1.0 | ETABS 23.3.2 |
|---|---|---|
| `LoadPatterns.Add("SDL", 2, 0, True)` | 0; case SDL added, linear static, loads (Load, SDL, 1) | the same |
| `Add` of an existing name; of type 99 | 1; 1 | 1; 1 |
| Pattern names | "Dead" given for the pattern DEAD is accepted (names are not case-sensitive) | the pattern is "Dead" |
| `GetLoadDistributed` of a frame without loads | 0 items, return 0 | the same |
| `SetLoadDistributed` Global, gravity (10) | reads back 'GLOBAL', 10 | reads back 'Global', 10 |
| `SetLoadDistributed` Global, Z (6), -1 to -2 | reads back 6, -1 to -2 | reads back 10 (gravity), 1 to 2 |
| Relative distances after delete and set again from RD | equal to the read values (0.22000000000000003) | equal (0.22) |
| `DeleteLoadDistributed` with no load of the pattern | 0 | 0 |
| `StaticLinear.SetLoads` (Load and Accel) | 0; read back as set | the same |
| `SetCaseList` of an existing term; of a new term; of a missing name | in place; added at the end; 1 | the same |
| `DeleteCase` | 0; the other terms keep their order | the same |
| `RespCombo.Delete` of a combination named by another | 0, deleted | 0, deleted |
| `LoadCases.Delete` of a case named by a combination | 0, deleted | 0, deleted |
| Mass sources | `SourceMass.GetMassSource` | no `SourceMass` object; table 'Mass Source Definition' (field LoadPattern only when a source takes loads) |
| Design combinations | `DesignConcrete.GetComboStrength`, `DesignSteel.GetComboStrength`, `GetComboDeflection` | `GetComboStrength` for steel and composite only; tables '... Design Load Combination Data' (field ComboName), available once a list has a combination |
| `AreaObj.GetLoadUniform("ALL", Group)` | 1 when the model has no area object; 0 with areas | the same |

The programs do not protect a case or combination that a combination names, so the undo of an added item first reads
every place that can name it (`struct_link/.../edits/usage.py`) and is refused while one does.

## 9. Decisions (approved by the user on 1 December 2026)

Q1, Q2 (a), Q3, Q4 (a), Q5 (a), Q6 (a), Q7 (b), and Q8 are approved as recommended below, with these corrections:
Q3 keeps one log per model, `<model folder>\struct_agent_edits\<stem>_edit_log.json` (§4.5). Q6: RC03 is not
changed by the new scale factor (below). The 4 significant figures of Q5 and the folder name `struct_agent_edits` of
Q3 are approved defaults, defined once in `struct_agent/defaults.py` (`SCALE_FACTOR_SIGNIFICANT_FIGURES`,
`EDIT_FOLDER_NAME`) and reported in every change list.

- **Q1. Who can confirm.** Recommended: only the host's controls (the GUI's *Apply* button, the command line's
  `[y/N]` prompt). A chat reply such as "yes" is never a confirmation.
- **Q2. The copy before the first edit.** (a) The pipeline saves the model to its own name (`File.Save()`, as Ctrl+S
  does; a row of the change list), then copies the files. (b) The engineer saves, and the pipeline copies the last
  save. Then the copy misses unsaved changes, which the API cannot detect. Recommended: (a). The probes show that
  the name, lock, and results are unchanged, and the copy then matches the model that the undo log starts from.
- **Q3. What is copied and where.** Recommended: every file of the model's stem, including the analysis files (the
  copy then reopens with its results), into `<model folder>\struct_agent_edits\<stem>_<YYYYMMDD-HHMMSS>\`, with
  the log `<model folder>\struct_agent_edits\<stem>_edit_log.json` (one per model). The change list states the
  size. This folder name is a new convention.
- **Q4. Locked models.** (a) Always unlock before an edit, as a confirmed row: every result is deleted. (b) For load
  case changes, which the programs accept on a locked model, keep the lock and list the cases whose results the
  program deletes (the case and the cases that depend on it). Recommended: (a) in Stage 3, because it is one rule
  and the API pages do not say which changes a locked model accepts. (b) can follow later.
- **Q5. The RC02 scale factor value.** The exact SF × V/V_t can leave V_t a round-off below V, so RC02 would still
  report it after the analysis. (a) Round the new factor up to 4 significant figures (the change list shows the
  exact and the rounded value). (b) Keep the exact value and let RC02 accept V_t ≥ V within a relative tolerance.
  Recommended: (a). Either way, the number of digits or the tolerance is a new default.
- **Q6. Drifts of the scaled case.** ASCE 7-22 §12.9.1.4.1 scales the forces by V/V_t. §12.9.1.4.2 scales
  displacements only where V_t < C_s W with C_s from Eq. 12.8-7 (p. 128). Raising the case's scale factor scales
  the drifts that the program displays for the case. (a) Scale the case. The change list says that the program's
  displayed drifts of the case include the new scale, and that RC03 is not affected: RC03 divides out the case's
  scale factor (`results_drift_check.py`, k = g I_e / (R SF)) and applies §12.9.1.4.2 itself. (b) Add a scaled
  copy of the case for forces and keep the original for drifts (an added case, E3). Approved: (a) in E1, and (b) on
  request after E3.
- **Q7. Stories in SAP2000.** SAP2000 has no stories. (a) Only groups and object names. (b) Also the story levels
  that the reader derives from the Z grid lines (`frame_stories`): columns between two levels and beams at a level,
  with the elevations shown in the change list. Recommended: (b) where the read report has the levels, (a)
  otherwise.
- **Q8. A row that fails.** Recommended: restore the rows of the same change list already applied, so that a list
  is applied completely or not at all (the copy and an unlock remain, and the log says so).

## 10. ETABS API pages

Titles of `references/CSI_OAPI_html_ETABS/html/` used above, with their files: `cFile.Save` (10383962-20e0-1a25-c990-ca06b18ebbff), `cFile.OpenFile` (0b0d5c1d-dda5-8596-6797-957b9ba2c4ab), `cFile.ExportFile` (2f01a16e-56ac-47aa-c53c-e10a4a21199d), `cSapModel.GetModelFilename` (27a2df6d-448c-34f8-0212-17ea8adb5dfb), `cSapModel.GetModelFilepath` (a10687ab-6664-4d55-5292-22c9e5edea60), `cSapModel.GetModelIsLocked` (db145aa4-4a3e-c63d-f436-5b6dfbeefc2e), `cSapModel.SetModelIsLocked` (733bb925-cbbd-6dc7-2986-db119a5f16f6), `cSapModel.GetPresentUnits` (6fbe9d0d-1ede-7dcd-a575-78cff93f615e), `cSapModel.SetPresentUnits` (0fc9432b-eec5-bcd0-a45c-d19cf92d347d), `cAnalyze.GetCaseStatus` (94fc4a33-5784-228c-62ad-edcc74eaf034), `cCaseResponseSpectrum.GetLoads` (06e7c71e-e419-bc28-6164-4cba88ce1d18), `cCaseResponseSpectrum.SetLoads` (1df947e1-e04d-483f-6dc8-f4986513e0a3), `cCaseStaticLinear.GetLoads` (19a889e9-08f7-22a6-6216-8092541bc6fe), `cCaseStaticLinear.SetLoads` (4b79ff00-70ba-a026-338d-77a3f144c678), `cFrameObj.GetSection` (7cf48cbc-b0c5-6b16-e870-72e7c1ca1696), `cFrameObj.SetSection` (d042b38a-f190-44b7-bac6-9551891bc1d6), `cFrameObj.GetModifiers` (4bc14410-4440-14ef-9180-fab53a4d5fab), `cFrameObj.SetModifiers` (c55999c5-c9b8-6099-7c78-f2e0979dc42c), `cFrameObj.DeleteModifiers` (076f29d9-85dc-df31-3c54-3a103e6cb307), `cFrameObj.GetReleases` (01393a81-9115-f26b-1b84-3d0ed5d4fc58), `cFrameObj.SetReleases` (5009f251-6397-3103-92b4-e3e1fd9340ef), `cFrameObj.GetLoadDistributed` (ae1dfb21-316b-e0d1-1275-0a3f3dc3ffc0), `cFrameObj.SetLoadDistributed` (e6e28d05-29f3-1226-1b0e-491b0bf906ae), `cFrameObj.DeleteLoadDistributed` (3e6e861b-cb74-5fdf-9956-60c7102291e6), `cFrameObj.GetNameListOnStory` (1a1b6f93-9c48-3d24-6027-fbe536737f38), `cFrameObj.GetDesignOrientation` (a7f25b8c-377b-3815-e01a-c4995c2ed970), `cFrameObj.GetLabelFromName` (608bd49c-1cfb-6938-fb69-c19066bdfbd9), `cFrameObj.GetNameFromLabel` (fc739a78-2f22-815e-8943-a536fe93da9f), `cGroup.GetAssignments` (46332b67-6847-c2b4-08b9-f85c842dd457), `cPropFrame.GetNameList` (58456579-ca9c-1e58-0c1d-164adba9192a), `cLoadPatterns.Add` (77af4274-5e74-fe67-0c4f-28968e4f65ca), `cLoadPatterns.Delete` (a48c37d6-208f-053d-2ed7-03f20e277d0b), `cCombo.Add` (a709a568-c718-34d2-34dd-3733e8d1c557), `cCombo.SetCaseList` (1e0b79da-c352-43f5-11aa-570a850ea0c0), `cCombo.GetCaseList` (b730838d-9040-2b9e-dc16-ea8acac60325), `cCombo.DeleteCase` (f32f05ff-f188-83ad-73fd-4d215c5c3b52), `cCombo.Delete` (72196c83-36bb-5a07-431e-a018f4e0de9a).
