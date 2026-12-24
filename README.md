# struct_agent

**Project schema 3.0.0**

`define_modal_analysis` requires `mass_source_id`. ELF uses a source ID or a stated §12.7.2 selection. The analysis tools report cases from the model definitions. CSI verification passes the selected modal source and project seismic criteria to the comparison. Earlier project files are refused without conversion.

`struct_agent` is the **AI orchestration layer** for the
[Structural Engineering Ecosystem](../README.md).

Its job is to make the engineering libraries
(`struct_core`, `struct_load`, `struct_interpret`, `struct_link`, `fem2d`, `fem3d`, `structdyn`, `aci318`, `struct_draw`) usable as a
small, validated, deterministic toolset that any LLM framework
can call.

> **The AI decides *what* to do; the engineering libraries decide *how* the engineering is done.**

This package contains no engineering calculations of its own.

Design tools (`run_design`, `inspect_design_results`) report each check's stable `governing_limit_state` and
deterministic `remedy` / `governing_remedy` directly from `struct_core` / `aci318`. The resizing prompt delegates
remedy selection to those reported fields.

---

## Evaluate a load combination

After a static run, evaluate a definition without storing anything or calling a solver.

```python
from struct_agent import evaluate_combination

combination = project.model.load_combinations[0]
result, required = evaluate_combination(project, combination)
for run in required:
    print(run.case_id, run.instruction())
```

The return is an `AnalysisResult` and an empty list on success, or `None` and a list of
`RequiredAnalysis` records for missing or stale cases. Invalid definitions and incompatible
bases raise `ValueError`. An envelope can also be supplied directly with references to model
combinations. Supply current static pattern results for gravity and current directional
results from stored spectrum cases for RSA. The evaluator preserves the constructive
spectral moment and shear rule, signed axial branches and separate ± torsion alternatives.
`ElementResult.reversed_spectral_forces` holds the opposite spectral branch of each combination, which beam design
needs for the bottom steel at the joints and the top steel in the span. `NodeResult.reversed_spectral_reactions`
holds that of the reactions for the footings.

Set `project.design_preferences.second_order_method = "aci_moment_magnification"` (via `set_second_order_method(project, method)`) to apply ACI 318-25 §6.6.4
on cracked frames. Use `None` for first order. Story sway uses the model's LRFD strength
combinations regardless of design selection. Member curvature uses each combination.
Every response spectrum run stores the auxiliary pattern flexibility needed for sway, so
switching `project.design_preferences.second_order_method` never requires rerunning analyses.

## Beam deflection settings

`set_deflection_preferences(project, *, deflection_category, sustained_live_fraction, attachment_months)` sets the inputs
of the beam deflection check of `run_design` (ACI 318-25 §24.2). All three are required and `None` means not stated.

- `deflection_category`: `"not_attached"` (ℓ/180 for roof live load or snow and ℓ/360 for live load, both on every
  beam), `"attached_likely_damaged"` (ℓ/480, the reported default) or `"attached_not_likely_damaged"` (ℓ/240).
- `sustained_live_fraction`: the sustained part of the live and storage live load, 0 to 1 (reported default 1.0). It
  includes the permanent partitions in the live load. A partition pattern is seismic mass only and not a load of the check.
- `attachment_months`: 3, 6 or 12 months from loading to the attachment of the nonstructural elements. `None` deducts
  nothing.

A change makes designs stale, never analysis results.

## Beam moments at the supports

`set_beam_support_moment(project, beam_support_moment)` states where the flexural design of the beams takes the support
moments (ACI 318-25 §9.4.2.1): `"joint_center"` (the reported default) or `"support_face"`. `None` means not stated. Shear,
torsion, joint shear, columns and service moments do not depend on it. A change makes designs stale, never analysis
results.

## Coating of the bars

`set_bar_coating(project, bar_coating)` states the coating of all bars: `"uncoated"` (the reported default), `"zinc"`,
`"epoxy"` or `"zinc_and_epoxy"`. `None` means not stated. The coating changes the development lengths, hooks and lap splices
(ACI 318-25 Tables 25.4.2.5 and 25.4.3.2), and with them possibly the bar sizes. A change makes designs stale, never
analysis results.

## Selectable design combinations and explicit RSA combinations

`select_design_combinations(project, *, combination_ids)` sets `Project.design_preferences.combination_ids` to an
explicit non-empty unique subset of existing `kind="strength"`, `method="LRFD"`, `combination_type="linear_add"` combinations, or
resets it with `None` (`mode="all_eligible"`) to use every eligible linear-add static and response spectrum strength combination.
`combination_ids` is required for this selection tool. The selection is tracked in
`design_fingerprint` only, so changing it invalidates designs and detailing without staling analysis
results.

Analyses store only their own case results (C32, D25). `run_analysis` solves load patterns only
(no combinations, `envelope`, `Total`, or summary key) and records `story_flexibility` on cracked frames.
`run_response_spectrum` stores one `AnalysisResult` per stored case ID (with embedded centered and signed
torsion parts, `rsa_summary`, drift/stability checks, and `rsa_pattern_flexibility`), with no gravity re-solves,
no stored combinations, no `<id>_design`, no pair summary, and no `dynamic_envelope`. `run_time_history` stores
only its own result. Every consumer reads combinations through `evaluate_combination`.
`run_design` accepts optional `combination_ids` (overriding `Project.design_preferences.combination_ids` for that call),
evaluates the selected combinations and complete paired C20 footing service combinations via
`tools/design_selection.py` and `tools/combination_evaluation.py` with zero extra FEM solves (refusing via
`RequiredAnalysis` when a case is missing or stale), applies `project.design_preferences.second_order_method` during evaluation,
preserves concurrent column P–M pairs and branch factors, and records visible `design_combination_ids` and
`source_analysis_stamps` (the case results used).

`describe_design_combinations(project)` and `check_selected_design(project)` (exported from
`struct_agent.tools.design_selection` and `struct_agent`) expose structured combination eligibility,
categories (`static`, `rsa`, `mixed`, `empty`), unresolved saved IDs, and zero-solve source validation
for desktop callers. `check_selected_design(project, combination_ids=None).analyses_to_run` is a tuple of frozen
`RequiredAnalysis` records. Each gives the kind, case and partner IDs, missing or stale status and second-order flag.
Static analysis covers the whole group and needs no stored case ID.

## Frame stiffness modifiers

Before reinforced concrete design or drift analysis, call `apply_aci_stiffness_modifiers(project, mode="aci_cracked")`
or specify reductions directly on sections and frames. The tool clears concrete section I2 and I3 and sets
both on concrete members to 0.70 for columns and 0.35 for beams (ACI 318-25 Table 6.6.3.1.1(a), p. 86).
It reports braces taken as columns, skipped non-concrete items and the before and after assignments.
Repeated calls overwrite the same values. `mode="gross"` clears both levels. Both modes preserve all other factors.

`run_analysis` and `run_response_spectrum` recognize cracking only when every concrete frame has effective
I3 below unity in 2D or both I2 and I3 below unity in 3D. This enables automatic drift and stability checks
(ASCE 7-22 §§12.8.6, 12.8.7, 12.12.1) and allows `set_second_order_method(project, "aci_moment_magnification")`.
Partial models list the members needing reductions. Changes to assignments require new analysis results.

## The Bigger Picture: Full Ecosystem

`struct_agent` sits at the top of the structural engineering ecosystem. All packages
are in the parent `structural_engineering/` workspace and installed in
the `structeng` conda environment.

```
                    User / LLM / Script
                           |
                           v
                      struct_agent          <- YOU ARE HERE (v0.1.0)
              (Orchestration + Tool Layer)
                           |
     +---------------------+------+--------------------+
     |                     |                           |
     v                     v                           v
struct_load           struct_link                 struct_core
(Building code      (SAP2000 & ETABS            (Common Engineering
 load engine)        .s2k / .e2k link)                Schemas)
     |                     |                           |
     +---------------------+---------------------------+
                           |
           +---------------+---------------+
           |               |               |
           v               v               v
         fem2d           fem3d         structdyn
    (2D FEM solver) (3D FEM solver)  (Dynamics)
           |               |               |
           +-------+-------+---------------+
                   |
                 aci318
            (RC design & detailing)
                   |
              struct_draw
         (DXF drawing generation)
```

### Package Inventory

| Package | Location | Version | Responsibility |
|---|---|---|---|
| `struct_core` | `../struct_core/` | 0.1.0 | Common schemas: `Project`, `StructuralModel`, `AnalysisResult`, `DesignResult`, `DetailingResult`, serialization |
| `struct_interpret` | `../struct_interpret/` | 0.1.0 | ASCE 7-22 drift and stability |
| `struct_load` | `../struct_load/` | 0.1.0 | ASCE 7 / IBC code load calculations (gravity, wind, seismic ELF, combinations) |
| `struct_link` | `../struct_link/` | 0.1.0 | Commercial CAE link: SAP2000 & ETABS .s2k / .e2k file import/export and live COM |
| `fem2d` | `../fem2d/` | 0.4.0 | 2D linear static FEM & combination envelopes — matrix assembly, direct stiffness solver |
| `fem3d` | `../fem3d/` | 0.1.0 | 3D frame, truss, spring, and 4-node flat shell FEM — 6 DOF per node, sparse assembly, static, modal, and RSA |
| `structdyn` | `../structdyn/` | 0.1.0 | Structural dynamics — modal, time-history, SDF/MDF analysis, ground motions, FEM bridges (`fem2d`/`fem3d`) |
| `aci318` | `../aci318/` | 0.1.0 | ACI 318-19 RC member design + reinforcement detailing |
| `struct_draw` | `../struct_draw/` | 0.1.0 | DXF drawing generation — beams, columns, footings, staircases |
| `struct_agent` | `./` | 0.1.0 | Tool layer + workflow state machine for LLM integration (static, modal, and dynamic time-history) |

---

## Package Layout

```
struct_agent/
+-- struct_agent/
|   +-- __init__.py           # Public API
|   +-- agent.py              # StructAgent orchestrator (deterministic, no LLM)
|   +-- tools/
|   |   +-- base.py           # ToolResult, AgentError
|   |   +-- model.py          # create_project, create_frame_model, create_model_from_plan_draft, inspect_project, modify_project, set_project_units, save_project, load_project
|   |   +-- diaphragms.py     # define_rigid_diaphragms (named stories, §12.3.1.2 report) & builder diaphragms
|   |   +-- loads.py          # apply_gravity_loads, apply_roof_loads, apply_self_weight, apply_seismic_loads, apply_wind_loads, generate_load_combinations
|   |   +-- load_patterns.py  # set_load_pattern_types (set load_type and direction on existing patterns)
|   |   +-- generated_loads.py # recompute_generated_loads: self-weight and ELF loads follow the model at each analysis
|   |   +-- seismic_criteria.py # Project criteria and RSA summaries
|   |   +-- link.py           # import_from_sap2000, export_to_sap2000, import_from_etabs, export_to_etabs, verify_with_csi
|   |   +-- model_check.py    # import_open_model, import_open_results, check_model, describe_model, check_results,
|   |   |                     # describe_results, export_model_check_report
|   |   +-- model_edit.py     # propose_fix, propose_frame_edit, propose_load_edit, propose_combination_edit,
|   |   |                     # propose_undo, describe_edits (they only propose)
|   |   +-- selection.py      # select_objects (changes only the program's selection)
|   |   +-- sizing.py         # preliminary_sizing
|   |   +-- analysis.py       # run_analysis, inspect_analysis_results
|   |   +-- analysis_cases.py # define_modal_analysis, delete_analysis_case, analysis_case_statuses, cap_modal_modes, resolve_dynamic_mass_source
|   |   +-- model_state.py    # result stamps (model_fingerprint, case_fingerprint), is_current, stale_reasons
|   |   +-- dynamics.py       # run_time_history, inspect_dynamic_results
|   |   +-- section_split.py  # split_section, and plan_section_split for a preview
|   |   +-- design.py         # run_design, inspect_design_results, inspect_detailing_results
|   |   +-- design_beams.py   # set_beam_support_moment and its default
|   |   +-- design_bars.py    # set_bar_coating and its default
|   |   +-- design_deflection.py # set_deflection_preferences and the deflection inputs and summary of run_design
|   |   +-- drawing.py        # generate_drawings (unified: GA framing & RC detailing)
|   +-- testing/              # Shipped test doubles: the fake SAP2000/ETABS program (edit_fakes, CallRecorder)
|   +-- mcp_server/           # MCP server (MCP_PLAN.md; M0 to M5a done): toolsets.py (toolsets, safety classes),
|   |                         # server.py (stdio server, struct-agent-mcp), worker.py (the COM thread of every
|   |                         # call), long_calls.py (progress, cancellation, host notes), started.py (the
|   |                         # instances the server starts: record file, shutdown kill), output.py (JSON of a
|   |                         # result, size limit), work_folder.py (path policy), binding.py (one instance),
|   |                         # host_tools.py (save_project, open_project, list_programs), launch_config.py
|   |                         # (--print-config), __main__.py (python -m)
|   +-- edits/                # Edits of the open CSI model (MODEL_EDITS_PLAN.md): change lists, the confirmation
|   |                         # state machine (EditSession), apply with copy, unlock, read-back, rollback, log, undo
|   +-- model_check/          # Deterministic CSI model checks (MC01–MC11), read-only queries, Markdown/HTML reports
|   |   +-- common.py         # Shared constants, Rule 8 dropped-item helpers, geometry/material predicates
|   |   +-- edits_report.py   # Edits part of the model check report (EditLog entries, copy, undo state)
|   |   +-- joints.py         # MC01–MC04 (integrity, coincident joints, orphan joints, restraints)
|   |   +-- loads.py          # MC05, MC07 (self-weight patterns, recognized program load types)
|   |   +-- mass.py           # MC06 (mass source and effective seismic weight W)
|   |   +-- combinations.py   # MC08 (ASCE 7-22 §2.3.1, §2.3.6, §12.4.2 combinations)
|   |   +-- stiffness.py      # MC09, MC10 (cracked-section modifiers, rigid diaphragm eligibility)
|   |   +-- seismic_definitions.py  # MC11 (seismic definitions whose parameters differ from the criteria)
|   |   +-- registry.py       # CHECK_REGISTRY and run_checks
|   |   +-- codes.py          # code labels of the programs -> code keys; the code gate of the checks
|   |   +-- results.py        # results checks RC01, RC02, registry and run_results_checks
|   |   +-- results_drift_check.py  # RC03 design story drift
|   |   +-- results_common.py # shared lookups of the results checks (the case of a pattern)
|   |   +-- results_torsion_check.py    # RC04 torsional irregularity
|   |   +-- results_stability_check.py  # RC05 stability coefficient
|   |   +-- results_stability_inputs.py # P_x, drift ratios, and story shears of RC05
|   |   +-- results_design_check.py     # RC06 concrete frame design results of the program
|   |   +-- results_story_computed.py   # SAP2000 story forces and edge drifts from the program's results
|   |   +-- queries.py        # Read-only topic queries (sections, load_patterns, cases, combinations, mass_source, materials, stories)
|   |   +-- _query_helpers.py # Story assignment and load integration helpers
|   |   +-- report.py         # render_markdown, render_html (self-contained), write_report
|   +-- vision/               # Multimodal Drawing Ingestion & Deterministic Grid Compiler
|   |   +-- schemas.py        # Pydantic schemas (FloorPlanDraft, GridLineDraft, StoryDraft, ColumnDraft, BeamDraft)
|   |   +-- compiler.py       # Pure-Python deterministic grid compiler (draft -> struct_core.Project)
|   |   +-- encoding.py       # Drawing rasterization & multimodal message builder (pypdfium2 PDF, PNG, JPG)
|   +-- validation/
|   |   +-- model.py          # validate_model
|   |   +-- analysis.py       # validate_analysis
|   |   +-- design.py         # validate_design
|   +-- state/
|   |   +-- project_state.py  # WorkflowStage enum + ProjectState dataclass
|   +-- llm/                  # Autonomous LLM Orchestration & Streaming Engine
|   |   +-- events.py         # Streaming events (Thought, ToolCall, ToolResult, StateUpdate, etc.)
|   |   +-- schemas.py        # OpenAI/Ollama function calling schema definitions for 18+ tools
|   |   +-- prompts.py        # Structural engineering system prompts and safety grounding rules
|   |   +-- runner.py         # Multi-turn autonomous agent runner with multimodal attachments (run, run_stream);
|   |   |                     # serialize_tool_result: a tool result as the model receives it (all hosts)
|   |   +-- providers/        # LLM Provider adapters
|   |       +-- base.py       # BaseLLMProvider interface
|   |       +-- http_client.py# Zero-dependency NativeHTTPProvider (urllib, OpenAI/Ollama/Gemini)
|   |       +-- litellm_client.py # LiteLLM multi-provider adapter (Claude, Gemini, etc.)
+-- tests/
|   +-- test_pipeline_smoke.py    # End-to-end pipeline smoke test
|   +-- test_tool_contracts.py    # Tool input validation tests
|   +-- test_workflow_state.py    # State machine transition tests
|   +-- test_fem3d_wiring.py      # 3D solver auto-detection, static & modal analysis tests
|   +-- test_diaphragms.py        # ASCE 7-22 §12.3.1.2 eligibility, rigid diaphragm tools, prompt rule & live CSI tests
|   +-- test_define_rigid_diaphragms.py # define_rigid_diaphragms: stories kept, refusals, §12.3.1.2 report
|   +-- test_dynamics.py          # Dynamic time-history, modal response & peak force envelope tests
|   +-- test_link_tools.py        # SAP2000 & ETABS import/export tool tests
|   +-- test_verify_csi_mass_source.py # verify_with_csi: the mass source of each modal case, pushed and rerun (C13)
|   +-- test_mass_source_exchange.py # the mass source through .s2k/.e2k and the programs (C15b)
|   +-- test_loads_integration.py # Preliminary sizing & load generation tests
|   +-- test_vision_compiler.py   # Deterministic grid snapping, column generation & load combination tests
|   +-- test_vision_agent.py      # Multimodal attachment encoding, pypdfium2 PDF rendering & VLM loop tests
|   +-- test_llm_runner.py        # Autonomous agent loop, streaming events & mock tests
+-- examples/
|   +-- demo_pipeline.py                   # Full pipeline via StructAgent (start here)
|   +-- time_history_pipeline.py         # End-to-end seismic time-history analysis pipeline
|   +-- end_to_end_ecosystem_pipeline.py   # Low-level adapter integration test
|   +-- general_frame.py                   # struct_draw standalone: framing plan + truss DXFs
|   +-- llm_quickstart.py                  # Autonomous LLM runner quickstart (OpenAI/simulated)
|   +-- llm_streaming_gui_simulation.py    # GUI/dashboard event streaming consumer simulation
|   +-- llm_local_ollama.py                # 100% offline local model execution (Ollama / Llama 3.1)
```

---

## Workflow State Machine

`ProjectState` / `WorkflowStage` enforces stage ordering. Invalid
transitions raise `StageTransitionError` before any engineering library
is called.

```
UNKNOWN
   |
   +--> create_project() / preliminary_sizing()  [scratch model]
   |    OR
   +--> import_from_sap2000()                    [SAP2000 .s2k file]
   |    OR
   +--> import_from_etabs()                      [ETABS .e2k file]
   |
   v
MODEL_CREATED
   |
   v
LOADS_APPLIED       <- apply_gravity_loads(), set_seismic_criteria(), apply_seismic_loads(), apply_wind_loads(), generate_load_combinations()
   |
   v
MODEL_VALIDATED     <- validate_model()
   |
   v
ANALYSIS_COMPLETE   <- run_analysis()          [fem2d or fem3d static / modal]
                    OR
                    <- run_time_history()      [structdyn time history with optional peak member forces for inspection]
   |
   v
DESIGN_COMPLETE     <- run_design()            [aci318]
   |
   v
DETAILING_COMPLETE  <- (auto-advanced inside run_design)
   |
   v
DRAWINGS_GENERATED  <- generate_drawings()     [struct_draw]
```

`ProjectState` also carries:

- `tool_log` — ordered record of every tool call and its status
- `pending_questions` — clarifications the agent should ask the user
- `last_errors` — last structured error per stage (for LLM retry logic)
- `history` — ordered list of visited stages

---

## Public API

```python
from struct_agent import (
    StructAgent,              # High-level orchestrator
    WorkflowStage,            # Enum of canonical workflow stages
    ProjectState,             # Workflow state dataclass
    StageTransitionError,     # Raised on invalid stage jump
    ToolResult,               # Return type for every tool
    AgentError,               # Structured error inside ToolResult
    create_project,           # Wrap a StructuralModel in a Project
    create_frame_model,       # Quick parametric frame generator
    create_model_from_plan_draft, # Build 3D Project from VLM FloorPlanDraft
    inspect_project,          # Summary of project contents
    modify_project,           # Apply a mutator to the model
    split_section,            # Split a section by story, beam line, or members, to resize them apart
    define_rigid_diaphragms,  # Rigid Z-diaphragms on named stories, ASCE 7-22 §12.3.1.2 report per story
    define_mass_source,       # Define a named source
    define_modal_analysis,    # Create/replace a ModalAnalysis case (default 12 modes, MODAL_NUM_MODES)
    define_response_spectrum_function,  # Create/replace a spectrum function (ASCE 7-22 two-period or user)
    delete_response_spectrum_function,  # Delete a spectrum function that no case names
    fill_seismic_definition_from_criteria,  # Fill one ELF pattern, function, or case from the project criteria
    define_response_spectrum_analysis,  # Create/replace a single-direction ResponseSpectrumAnalysis case
    delete_analysis_case,     # Delete an analysis case if unreferenced by RSA cases or ELF periods
    analysis_case_statuses,   # Read-only: each case not run, current, stale (with the reason), or unknown
    preliminary_sizing,       # Heuristic RC member sizing from spans
    apply_gravity_loads,      # ASCE 7 occupancy live load & self-weight
    set_seismic_criteria,     # Project.seismic_criteria (site, Risk Category/Ie, directional systems)
    apply_seismic_loads,      # ASCE 7 seismic ELF (parameters on the pattern); recomputed at every analysis
    apply_wind_loads,         # ASCE 7 MWFRS wind lateral loads
    apply_self_weight,        # Compute and materialize element self-weight into member line loads
    set_load_pattern_types,   # Set load_type and direction on existing (e.g. imported) load patterns
    generate_load_combinations,# ACI 318 / ASCE 7 factored load combinations
    import_from_sap2000,      # Ingest SAP2000 .s2k file into Project
    export_to_sap2000,        # Export Project model to SAP2000 .s2k
    import_from_etabs,         # Ingest ETABS .e2k file into Project
    export_to_etabs,          # Export Project model to ETABS .e2k
    import_open_model,        # Attach to running SAP2000/ETABS and read open model without modifying it
    import_open_results,      # Also read the analysis results the program has (locked model only)
    check_model,              # Run deterministic model checks (MC01–MC11) on imported open model
    describe_model,           # Read-only topic queries with program labels and story load totals
    check_results,            # Run the results checks (RC01–RC06) on the results read by import_open_results
    describe_results,         # Read-only questions on those results (case status, reactions, modal, drifts, ...)
    export_model_check_report,# Write ModelCheckReport as Markdown or self-contained HTML
    propose_fix,              # Propose a finding's number fix (RC02 scale factor) as a change list; never applies
    propose_frame_edit,       # Propose sections, modifiers, or end releases of frames (names, group, story)
    propose_load_edit,        # Propose an added load pattern, frame distributed loads, or static case loads
    propose_combination_edit, # Propose a new load combination, or changed or added terms
    propose_undo,             # Propose the undo of the latest applied edit, from the model's edit log
    describe_edits,           # The edit log of the open model
    select_objects,           # Select a finding's joints, frames, and areas in the program (selection only)
    validate_model,           # struct_core schema validation
    run_analysis,             # 2D/3D FEM analysis via fem2d or fem3d (static / modal)
    inspect_analysis_results, # Structured force/displacement/modal summary
    run_time_history,         # Dynamic ground motion time-history via structdyn + force envelope
    inspect_dynamic_results,  # Peak dynamic response summary (displacements, base shear, envelope)
    run_design,               # ACI 318-19 RC design via aci318
    inspect_design_results,   # Structured DCR / pass-fail summary
    inspect_detailing_results,# Structured rebar schedule & BBS summary
    generate_drawings,        # DXF export via struct_draw
    AgentRunner,              # Autonomous multi-turn LLM reasoning loop
    get_provider,             # Provider factory ('native', 'litellm', 'auto')
    LLMEvent,                 # Streaming event base class
    ThoughtEvent, ToolCallEvent, ToolResultEvent, StateUpdateEvent, # Granular events
)

# Multimodal Drawing Ingestion & Deterministic Compiler Subsystem
from struct_agent.vision import (
    FloorPlanDraft,           # Pydantic schema for floor plans extracted by VLMs
    GridLineDraft,            # Grid axes with coordinate/dimension spacing
    StoryDraft,               # Story definition (height, level, floor loads)
    ColumnDraft, BeamDraft,   # Individual column/beam overrides & section assignments
    build_project_from_draft, # Pure-Python deterministic 3D grid compiler
    encode_attachments,       # Multi-format drawing encoder (pypdfium2 PDF, PNG, JPG)
)
```

### Tool Architecture & Return Convention

Every tool in `struct_agent` returns a deterministic [`ToolResult`](file:///c:/Users/lenovo/OneDrive%20-%20University%20of%20Nevada,%20Reno/extra%20research/structural_engineering/struct_agent/struct_agent/tools/base.py) object:

- `result.ok` (`bool`): `True` only when `result.status == "success"`.
- `result.data` (`dict`): Structured outputs (e.g. modified `project`, summary statistics, file paths).
- `result.summary` (`str`): Concise human- and LLM-readable summary string of what was performed.
- `result.next_suggested_stage` (`str`): Recommended workflow stage advancement.
- `result.error` (`AgentError` or `None`): Populated on failure with structured `error_type`, `message`, and recovery `possible_causes`. The `message` is written for the engineer. `suggested_tool` names the tool that removes the cause, for the agent.

---

## Tool Reference & Documentation

ELF and response spectrum cases save `AnalysisResult.drift_stability` alongside the existing
code checks. Each stored RSA direction carries its own report. For cracked ELF and design RSA,
`struct_interpret` evaluates the story inputs using the reported `DRIFT_LIMIT_STRUCTURE_TYPE` from
`defaults.py`. Gross stiffness, elastic spectra and missing prerequisites yield a structured reason.
ACI 318 §6.6.4 moment magnification stays in `tools/frame_stability.py`.

### 1. Model & Project Lifecycle Tools

#### `create_project`
Initializes a new `struct_core.Project` container. Accepts an existing `StructuralModel`, creates an empty container, or constructs arbitrary/irregular structural geometry (trusses, braced frames, angled members, bridges) directly from structured JSON lists.
- **Signature:**
  ```python
  create_project(structural_model=None, *, title=None, author=None, units="kN, m", dimension=None, model=None, nodes=None, elements=None, materials=None, sections=None, supports=None, diaphragms=None) -> ToolResult
  ```
- **Parameters:**
  - `structural_model`: Optional existing `StructuralModel` instance or dictionary.
  - `title`: Project title metadata string.
  - `author`: Engineer / author name metadata string.
  - `units`: Canonical unit pair string (e.g. `'kN, m'` or `'kip, in'`).
  - `dimension`: Model dimensionality (`'2D'` or `'3D'`).
  - `nodes`, `elements`, `materials`, `sections`, `supports`, `diaphragms`: Optional lists (or dictionary passed via `model`) to build model geometry and rigid floor diaphragms inline.
- **Nothing is invented:** An element naming an undefined section or node, a section without its material, or a material without its properties (concrete f'c, elastic E) is refused with every problem listed, and the model is not created. Concrete materials and concrete sections take the documented defaults for what is not given (E from f'c, 150 pcf, Grade 60 bars `REBAR`, 1.5 in cover), listed in `defaults_applied`.
- **Returns (`data`):** `{"project": Project, "title": str, "author": str, "n_nodes": int, "n_elements": int, "n_supports": int, "materials": list, "defaults_applied": list}`
- **Example (Empty Container):**
  ```python
  res = create_project(title="Office Tower Study", author="Structural Team", units="kN, m")
  project = res.data["project"]
  ```
- **Example (Custom Truss Geometry):**
  ```python
  res = create_project(
      title="Roof Truss",
      units="kN, m",
      nodes=[{"id": 1, "x": 0, "y": 0}, {"id": 2, "x": 6, "y": 0}, {"id": 3, "x": 3, "y": 2.5}],
      materials=[{"id": "STEEL", "E": 200e6}],
      sections=[{"id": "ROD", "type": "general", "A": 0.002, "material_id": "STEEL"}],
      elements=[{"id": "T1", "type": "truss", "start_node": 1, "end_node": 2, "section_id": "ROD"}],
      supports=[{"node_id": 1, "fixity": "pinned"}, {"node_id": 2, "fixity": "pinned"}],
  )
  project = res.data["project"]
  ```

#### `create_frame_model`
High-level parametric generator for regular orthogonal 2D plane frames or 3D space frames of reinforced concrete. Provisions grid nodes, column/beam connectivity, the concrete and reinforcing-steel materials, rectangular sections that own them (with their clear cover), and base supports.
- **Signature:**
  ```python
  create_frame_model(num_bays=None, bay_width=None, num_stories=None, story_height=None, *, fc, fy=None, fyt=None, unit_weight=None, cover=None, bays_x=None, bays_y=None, bay_width_x=None, bay_width_y=None, bay_widths_x=None, bay_widths_y=None, title=None, author=None, units=None, dimension="2d", story_heights=None, support_type="fixed", col_b=None, col_h=None, beam_b=None, beam_h=None, rigid_diaphragm=None, slab_type=None, diaphragm_opening_ratio=None) -> ToolResult
  ```
- **Parameters:**
  - `num_bays`: Number of horizontal bays (or list `bay_widths_x`, and `bay_widths_y` in 3D, for non-uniform spacing).
  - `bay_width`: Uniform bay width in meters.
  - `num_stories`: Number of vertical stories (or list `story_heights` for non-uniform floor heights).
  - `story_height`: Uniform story height in meters.
  - `dimension`: `"2d"` for plane frame, `"3d"` for space frame.
  - `support_type`: Base boundary conditions (`"fixed"` or `"pinned"`).
  - `col_b`, `col_h`, `beam_b`, `beam_h`: Column and beam cross-section dimensions in model length units (omitted: trial sizes of 0.40 m columns and 0.30 × 0.50 m beams, converted to the model unit and reported).
  - `fc` (required): concrete compressive strength f'c in the model stress unit (kPa for `kN, m`, ksi for `kip, in`).
  - `fy`, `fyt`: longitudinal and transverse reinforcement yield strengths (same unit as `fc`; default ASTM A615 Grade 60, and `fyt = fy`).
  - `unit_weight`: concrete unit weight in the model weight-density unit (kN/m³ for `kN, m`: 2400 kg/m³ is 23.54 kN/m³; default 150 pcf).
  - `cover`: clear cover to the ties and stirrups, model length unit (default 1.5 in, ACI 318-25 Table 20.5.1.3.1).
  - `slab_type`, `diaphragm_opening_ratio`, `rigid_diaphragm`: On 3D frames, `rigid_diaphragm=None` / `"auto"` applies rigid Z-diaphragms per story only when the deterministic ASCE 7-22 §12.3.1.2 / Table 12.3-1 checker confirms concrete or concrete-filled metal deck construction (`slab_type`), floor span-to-depth `<= 3.0`, and no Type 2–5 horizontal irregularity (`diaphragm_opening_ratio` supplies unframed slab opening fraction). Pass `rigid_diaphragm=False` to opt out, or `rigid_diaphragm=True` to force rigid diaphragms with a warning.
  - Geometry is required: `num_bays` and `bay_width` or `bay_widths_x`; `num_stories` and `story_height` or `story_heights`.
- **Materials:** `CONCRETE` (`ConcreteMaterial`: f'c; E from f'c per ACI 318-25 §19.2.2.1 unless given), `REBAR` (`RebarMaterial`) and, when `fyt` differs from `fy`, `REBAR_TRANSVERSE`. Each section names its concrete (`material_id`), its bars (`rebar_material_id`, `transverse_rebar_material_id`) and its `cover`.
- **Returns (`data`):** `{"project": Project, "n_nodes": int, "n_elements": int, "n_columns": int, "n_beams": int, "section_ids": {"columns": "COL", "beams": "BEAM"}, "stories": int, "bays": int, "materials": list, "cover": float, "defaults_applied": list, "diaphragm_assumption": dict, ...}`. Section IDs are stable: resizing keeps them, so they carry no dimensions. `defaults_applied` lists every value that was not given (name, value, unit, source), and `diaphragm_assumption` records whether rigid diaphragms were applied plus any failed/undetermined ASCE 7-22 §12.3.1.2 conditions.
- **Example:**
  ```python
  res = create_frame_model(num_bays=3, bay_width=6.0, num_stories=4, story_height=3.5, dimension="3d",
                           fc=30000.0, fy=420000.0, cover=0.04, slab_type="concrete_slab")  # kPa in a kN, m model
  project = res.data["project"]
  ```

#### `create_model_from_plan_draft`
Compiles a complete 3D structural model from an architectural or structural floor plan draft (`FloorPlanDraft`) extracted from drawings (PDF, PNG, JPG) by Vision-Language Models.
- **Signature:**
  ```python
  create_model_from_plan_draft(draft=None, project=None, *, rigid_diaphragm=None, slab_type=None, diaphragm_opening_ratio=None, **kwargs) -> ToolResult
  ```
- **Parameters:**
  - `draft`: `FloorPlanDraft` instance or dictionary with `x_grids`, `y_grids`, `stories`, `columns`, `beams` (plus optional `slab_type`, `diaphragm_opening_ratio`).
  - `default_col_b`, `default_col_h`, `default_beam_b`, `default_beam_h`: sections of members without their own size, including the automatically placed ones (model length units; default 0.45 m columns and 0.30 × 0.50 m beams).
  - `fc` (required): f'c in the draft's stress unit; `fy`, `fyt`, `unit_weight` and `cover` as in `create_frame_model`, in the draft's units. A draft from before f'c followed the draft units (`concrete_fc`) is read as MPa.
  - `rigid_diaphragm`, `slab_type`, `diaphragm_opening_ratio`: Evaluates ASCE 7-22 §12.3.1.2 and Table 12.3-1 (including Type 2 reentrant corners, Type 3 cutouts/area changes, Type 4 column offsets, and Type 5 nonparallel framing) and reports `diaphragm_assumption`.
  - The model is created without loads; apply them with `apply_gravity_loads`.
  - `project`: Optional existing `Project` container.
- **Returns (`data`):** `{"project": Project, "title": str, "n_nodes": int, "n_elements": int, "n_columns": int, "n_beams": int, "diaphragm_assumption": dict, ...}`

#### `inspect_project`
A compact summary of the project. It does not list element connectivity, which is too large for a real model.
- **Signature:** `inspect_project(project) -> ToolResult`
- **Returns (`data`):** `title`, `author`, `units` (the units label); the counts `n_nodes`, `n_elements`, `n_materials`, `n_sections`, `n_supports`, `n_load_patterns`, `n_load_combinations`, `n_analysis_cases`, `n_analysis_results`, `n_design_results`, `n_detailing_results`; `sections` (`id`, `type`, `material_id`, and the dimensions of the type: `b`, `h`; `d`; or `A`, `I3`, `I2`, `J`), `materials` (`id`, `type`, `E`, and `fc`, `fy`, `fu`, `unit_weight` where defined), `load_patterns` (`id`, `load_type`, `n_loads`, `self_weight_multiplier`), `load_combination_ids`, `analysis_case_ids`, and `diaphragms` (`id`, `axis`, `rigidity`, `n_nodes`) when the model has them. All values are in the model units. A model with shell elements or shell sections also gets `n_shell_elements`, `n_shell_sections`, and `shell_analysis_supported: False`.

#### `modify_project`
Applies declarative model modifications (updating rectangular, circular, or general section dimensions, member reassignments, material properties) or an optional programmatic callback mutator function safely to a `Project`.
- **Signature:** `modify_project(project, mutator=None, *, sections=None, member_assignments=None, materials=None) -> ToolResult`
- **Materials** (model units): `{"id", "type": "concrete", "fc", "E", "nu", "unit_weight"}`, `{"id", "type": "rebar", "fy", "fu", "E", "unit_weight"}`, or `{"id", "E", ...}`. An existing material keeps what is not given; a stated modulus (e.g. an imported material that is now given f'c) is kept, while the default E of a concrete follows a new f'c. Concrete sections without bars or cover then take Grade 60 bars and the 1.5 in cover (reported in `defaults_applied`).
- **Sections** own their material: a new section needs `material_id`; an existing one keeps every property that is not given, and a change of shape keeps its materials and cover. Members take a material only through their section (`member_assignments` with a `material_id` is refused).
- A refused modification leaves the model unchanged.
- The generated loads are not changed here. The next analysis (static `run_analysis`, `run_response_spectrum`, `verify_with_csi`, or an export) recomputes the stored member self-weight loads and the ELF story forces from the changed model (`recompute_generated_loads`) and reports them in its `data["generated_loads"]`; `data["generated_loads"]` of `modify_project` says so.
- Resize a section by its existing ID; each entry of `data["sections_updated"]` reports the `n_elements` that carry it. A new section or material ID must be assigned to members through `member_assignments` in the same call, and unknown element IDs are rejected. Otherwise the call fails with the IDs in use, because it would change nothing.
- **Examples:**
  - Rectangular section: `modify_project(project, sections=[{"id": "COL", "b": 0.45, "h": 0.45}])`
  - Circular section: `modify_project(project, sections=[{"id": "Pier_D500", "d": 0.60}])`
  - General section: `modify_project(project, sections=[{"id": "W14x90", "type": "general", "A": 0.0171, "I3": 0.000416}])`
  - New section for some members: `modify_project(project, sections=[{"id": "COL_CORNER", "b": 0.5, "h": 0.5, "material_id": "CONCRETE"}], member_assignments=[{"element_ids": ["C_1_1", "C_4_1"], "section_id": "COL_CORNER"}])`
  - Concrete strength of an imported model in `kip, in`: `modify_project(project, materials=[{"id": "CONC", "type": "concrete", "fc": 4.0}])`

#### `split_section`
Splits a section into several with the same properties, so that a later `modify_project` resizes only some of its members. The section is the group of members, as in SAP2000 and ETABS.
- **Signature:** `split_section(project, *, section_id, by, stories=None, element_ids=None, new_section_id=None) -> ToolResult`
  - `by="story"`: one section per story (`COL_Story1`), or per list of `stories`, for example `[["Story1", "Story2"], ["Story3"]]` (`COL_Story1-Story2`). Members of stories that are not listed keep the old section. A column belongs to the story at its top.
  - `by="beam_line"`: one section per continuous beam line (`BEAM_L1`), so that no line gets a step in depth. Only for a section of beams.
  - `by="members"`: `element_ids` get the section `new_section_id`, and the others keep the old one.
- The copies keep every property and the records of the applied defaults. No member changes. A section without members is removed. The analysis results become stale.
- **Refused, with nothing changed:** an unknown section, story or member, a member of another section, a story in two lists, a member without a story, an existing name, and a split that gives only one group.
- **Returns (`data`):** `project`, `section_id`, `new_sections` (`section_id`, `element_ids`), `old_section` (`removed`, `element_ids`), `beam_lines_with_several_sections` (a later resize gives them a step), and `note`.

#### `set_project_units`
Explicitly defines or converts project units across all entities via `struct_core.units`.
- **Signature:**
  ```python
  set_project_units(project, units: str, convert_existing: bool = True) -> ToolResult
  ```
- **Example:**
  ```python
  set_project_units(project, units="kip, in", convert_existing=True)
  # or:
  set_project_units(project, units="kN, m")
  ```

#### `define_rigid_diaphragms`
Defines a rigid Z-diaphragm on each named story (`model.stories`) of a 3D model and reports the ASCE 7-22 §12.3.1.2
conditions (p. 117) of each story.
- **Signature:**
  ```python
  define_rigid_diaphragms(project, story_ids, *, slab_type=None, diaphragm_opening_ratio=None) -> ToolResult
  ```
- **Example:**
  ```python
  define_rigid_diaphragms(project, ["Story1", "Story2"], slab_type="concrete_slab")
  define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
  ```
- **Arguments:**
  - `story_ids` (required): a list of story names, or `"all"` for every named story above the base (the base level
    is not part of `"all"`). An unknown or repeated name is refused. A model without named stories is refused; the
    message names how to create them.
  - `slab_type`: floor construction for the §12.3.1.2 construction condition (`concrete_slab`,
    `concrete_filled_metal_deck`, `untopped_metal_deck`, `wood`). When omitted, that condition is not checked.
  - `diaphragm_opening_ratio`: largest slab opening over the gross enclosed area (0 to 1), for Table 12.3-1 Type 3.
- **Behaviour:** each diaphragm `D{i}` (i is the story's position among all stories of the model, from the bottom; name
  `Diaphragm <story>`) joins every joint at the story elevation (`struct_load.elevated_floors`); when a kept diaphragm
  has `D{i}`, the story takes the smallest free `D{k}` (`diaphragm_ids` lists the IDs given). Only the diaphragms of the
  stories named are replaced; the others are kept. A story cannot take a diaphragm when it has fewer than two joints
  above the base at its elevation (as a story at the base level), or a joint with a fixed in-plane restraint
  (`struct_core.in_plane_support_dofs("Z")`: ux, uy, rz). `"all"` skips such stories and reports each with its reason
  (`skipped_stories`, `messages`), and is refused only when no story can take one. A listed story that cannot take one
  is refused, and so is a diaphragm that fails the model validation (a joint in another diaphragm, an ID taken);
  nothing changes then. A 2D model is refused.
- **Report:** `stories` lists, per story, the six conditions with `clause`, `requirement`, `scope`, `evaluated_by`,
  and `status` (`met`, `not_met`, or `not_checked` with its `reason`). The construction and the span-to-depth ratio
  (3 or less) belong to each diaphragm. Table 12.3-1 Types 2 to 5 (p. 118) belong to the structure (the clause names
  structures without them) and are evaluated once for the whole model. The diaphragms are defined as asked in every
  case; `messages` states each condition not met and not checked, and that §12.3.1 then requires the analysis to
  consider the diaphragm stiffness. Also returned: `story_ids`, `diaphragm_ids`, `replaced_diaphragm_ids`,
  `kept_diaphragm_ids`, `skipped_stories` (`story`, `reason`), `n_diaphragms`, `conditions_met`.
- `create_frame_model` and `create_model_from_plan_draft` define their diaphragms through the same core
  (`builder_rigid_diaphragms`, on all stories).

#### `save_project` & `load_project`
Full JSON serialization and deserialization round-trip for `struct_core.Project` containers.
- **Signatures:**
  ```python
  save_project(project, path) -> ToolResult
  load_project(path) -> ToolResult
  ```

---

### 2. Commercial CAE Interoperability Tools (`struct_link`)

#### `import_from_sap2000`
Ingests SAP2000 `.s2k` or `.$2k` text files into a validated `Project`. Automatically extracts nodes, frame elements, sections, materials, supports, load patterns/patterns, and unit system metadata.
- **Signature:**
  ```python
  import_from_sap2000(s2k_path, *, project_title=None, materialize_self_weight=False, fy=None, fyt=None, cover=None, allow_partial_import=False) -> ToolResult
  ```
- **Parameters:**
  - `s2k_path`: File path to the SAP2000 `.s2k` file.
  - `project_title`: Optional title override.
  - `materialize_self_weight`: When `True`, automatically computes and adds member self-weight line loads into the dead load pattern.
  - `fy`, `fyt`, `cover`: the reinforcement of the concrete frame sections the file gives no bars for (yield strengths in the model stress unit, `fyt` default `fy`; cover in the model length unit, default 1.5 in, reported). Sections with reinforcement in the file keep it.
- **Returns (`data`):** `{"project": Project, "n_nodes": int, "n_elements": int, "n_load_patterns": int, "materials": list, "import_notes": list, "before_design": list}`. Materials are read as the file defines them (concrete f'c, rebar fy / fu); nothing is invented. `before_design` lists what reinforced-concrete design still needs, e.g. a material without f'c, to be given with `modify_project`.
- **Example:**
  ```python
  res = import_from_sap2000("frame.s2k", materialize_self_weight=True)
  project = res.data["project"]
  ```

#### `export_to_sap2000`
Exports a `Project` model to a native SAP2000 `.s2k` text file with full coordinate systems, joint restraints, frame section assignments, and material properties.
- **Signature:** `export_to_sap2000(project, *, output_path, allow_partial_export=False) -> ToolResult`
- **Returns (`data`):** `output_path`, `generated_loads` (the loads recomputed for the file, decision D9), `n_nodes`, `n_elements`, and when not empty `dropped_items`, `dropped_springs`, `messages` (the writer's notes), `mass_sources_written`, and `mass_only_patterns`.
- **Mass sources (decision D17, core step C15b):** written in the form whose SAP2000 or ETABS mass equals the ecosystem's (`struct_link.backends.csi.mapping.csi_mass_source_forms`). `mass_sources_written` gives each source as the program gets it (`mass_source`, `default`, `element_mass`, `added_mass`, `patterns` as `[pattern, multiplier]`, `lateral_only`): the generated `MS_ASCE7` of a studio model is written 1:1 (element mass, added mass, `Superimposed Dead` and the other §12.7.2 patterns, no extra pattern). With element mass off the source keeps every listed pattern and its factor. With element mass on a listed pattern that carries the self-weight and other loads (a load added to `Dead` by hand) is written through a mass-only pattern `<pattern>_MASS` (no linear static case, self-weight multiplier 0), listed in `mass_only_patterns` (`pattern`, `copy_of`, `mass_sources`, `reason`), because the program would add the pattern's self-weight to the mass (CSI Analysis Reference Manual §17.21.1). `export_to_etabs` reports the same keys.

#### `import_from_etabs` & `export_to_etabs`
Ingests from and exports to ETABS `.e2k` / `.$et` text files with full floor-story, grid, and framing connectivity preservation.
- **Signatures:**
  ```python
  import_from_etabs(e2k_path, *, project_title=None, fy=None, fyt=None, cover=None, allow_partial_import=False) -> ToolResult
  export_to_etabs(project, *, output_path, allow_partial_export=False) -> ToolResult
  ```

#### `verify_with_csi`
Builds the current frame model in SAP2000 or ETABS (live API), runs it, and compares displacements, reactions, equilibrium, frame forces, and modal periods and participating mass ratios with the ecosystem results (`struct_link.compare`).
- **Signature:** `verify_with_csi(project, *, program="sap2000", include_modal=True) -> ToolResult` (`program` is `"sap2000"` or `"etabs"`; `program_path` is a programmatic override, not offered to the LLM).
- **Behavior:**
  - Forwards all six directional nodal added-mass components (`NodalMass`).
  - Compares dynamic cases using their modal source. Cases requiring a different CSI default are reported.
  - Compares against the project's stored results when they are current. It reruns the ecosystem analysis only when there are none or the model changed after the analysis. `result_source` and `result_source_reason` state which. Before a rerun, and before SAP2000 or ETABS starts, it runs the model check of the analysis tools (P11, section 5) for a static analysis, and for a modal one with `include_modal`: an invalid model is refused (`invalid_model`), and the issues the analysis does not read are reported in `warnings`.
  - Uses current frame and section factors with the stored shear override. The tool has no stiffness parameter.
  - Sets the CSI eigensolver tolerance of the modal cases it creates to `EigenTol = 1e-11` and states it in `modal_eigen_tol` and the notes. In verification pushes (`SAP2000` and `ETABS`), checks that program-computed `A`, `I2`, and `I3` match `struct_core` to round-off (reporting any larger difference as a disagreement without modifying it) and scales `JMod`, `As2Mod`, and `As3Mod` so `J`, `As2`, and `As3` match `struct_core`, recording each modifier and its size in `notes`.
  - Compares primary load patterns and first-order combinations. Combinations with ACI 318-25 §6.6.4 moment magnification are listed in `not_compared_cases` as `not compared: moment magnification (ACI 318-25 §6.6.4)`.
  - Refuses shell models, 2D models when `program="etabs"`, objects the selected CSI push refuses, programs other than `"sap2000"` and `"etabs"`, and a missing CSI installation, each with a clear error.
- **Returns (`data`):** `overall_status`, `all_agreed`, `stiffness_basis`, `result_source`, `cases_compared`, `not_compared_cases`, `largest_differences`, `summary_table`, `notes`, `report`, and `modal_eigen_tol` / `condition_number` / `warnings` when present.

#### Open CSI Model Checker (`import_open_model`, `check_model`, `describe_model`, `import_open_results`, `check_results`, `describe_results`, `export_model_check_report`)
Reads and checks a model already open in SAP2000 27 or ETABS 23 without modifying the model or closing the program.

- **Never-refuse rule:** Real engineering models often include elements, auto-loads, or settings that `struct_core` does not represent. `import_open_model(program, process_id=None)` reads with `allow_partial_import=True`. It keeps every valid object, records unsupported items in `ModelReadReport.dropped_items` by structured kind, and never refuses a readable model. Checks run only on complete inputs for each rule and list skipped checks or items in `not_checked` with their reasons.
- **ETABS: the model as last saved.** An open ETABS model is read from the `.$et` text file ETABS writes at every save, so the program's model is not changed (an export would make the engineer's next save ask for a file name). `import_open_model` and `import_open_results` return `saved_state` ("Read from the model as last saved at <time>; changes made after that save are not included."), and the report header shows it as "Saved State". An unsaved model, or an unlocked model saved without its `.$et`, gives the error "Save the model in ETABS, then read it again." SAP2000 is read live from its database tables, so `saved_state` is None.
- **`check_model(project, checks=None)`:** Runs checks `MC01`–`MC11` (model integrity, coincident unconnected joints within `coincident_tolerance = 0.001 m`, orphan joints, global translational restraints, self-weight patterns, ASCE 7-22 §12.7.2 mass source, recognized load types, ASCE 7-22 §2.3.1 / §2.3.6 / §12.4.2 load combinations within `combination_factor_tolerance = 0.01` (a missing combination is not checked when the read could not see every combination, as in an ETABS `.e2k` read without the program, which omits the combinations the design generates), ACI 318-25 §6.6.3.1.1 cracked-section stiffness, §12.3.1.2 rigid diaphragms, and the seismic definitions whose parameters differ from `Project.seismic_criteria`, which `run_design` would refuse) using `project.read_report`. Stores `ModelCheckReport` on `project.model_check_report` and returns severity counts, findings with program object labels (each with `has_fix`, true when the finding states a fix as data that `propose_fix` can propose), `not_checked`, `dropped_items` (one row per item the read could not import: kind, label, objects by program name, reason; `model_check.dropped_item_rows`), and `defaults_applied`.
- **`describe_model(project, topic)`:** Read-only queries for `sections` (counts by story), `load_patterns` (program type, import status, integrated joint/frame/shell/self-weight totals by story and global direction), `cases`, `combinations` (each with `generated_by_design`: ETABS combinations that the design generates, read through the API because the `.$et` omits them) (both program-stated and mapped `struct_core`), `materials`, `stories`, and `seismic_criteria` (imported `Project.seismic_criteria`, sources, disagreements, invalid values, `not_checked` non-ASCE 7-22 sources, and program inventory). Every response uses program labels and lists what could not be included and why.
- **`import_open_results(program, process_id=None)`:** Reads the model (as `import_open_model`) and the analysis results the program already has, and stores a `ResultsReadReport` on `project.results_read_report`: the status of every case and combination, base reactions (`Results.BaseReact`), joint displacements at the story points, modal periods and participating mass ratios, story drifts (ETABS `Results.StoryDrifts`; SAP2000 computed from the joint displacements by `model_check.results_drifts.computed_story_drifts`), assembled joint masses (`Results.AssembledJointMass_1`), and story forces and maximum over average edge drifts (ETABS: its tables 'Story Forces', 'Story Max Over Avg Drifts', and 'Diaphragm Center Of Mass Displacements'; SAP2000: computed from the column end forces of `Results.FrameJointForce` and the story point displacements by `model_check.results_story_computed`), and the concrete frame design summary where the design was run and is current (design code; per beam, column, and joint the section, design combinations, required steel areas, ratios, and the program's error and warning text), in the model's units. It never runs a design. It never runs an analysis or unlocks the model, and reads results only from a locked model; everything not read is listed with its reason. The tool result is a summary; the values stay on the project.
- **`model_check.run_results_checks(project, checks=None, *, drift_limit_structure_type=None, beta_stability=None)`:** Runs the results checks on a project read by `import_open_results` (agent tool `check_results`, below): `RC01` modal mass participation below 90% for the modal case of each response spectrum case (ASCE 7-22 §12.9.1.1); `RC02` response spectrum base shear $V_t$ below the ELF base shear $V$ in the same direction, with $V/V_t$, the scale factor that brings $V_t$ to $V$, and the period basis of $V$ (§12.9.1.4.1, $C_u T_a$ of a user period); `RC03` design story drift $C_d \delta / I_e$ against Table 12.12-1, for auto seismic patterns and for response spectrum cases with the ASCE 7-22 design spectrum (brought to the scale of §12.9.1.2, and of §12.9.1.4.2 where $S_1 \ge 0.6$), with the lower limit $\Delta_a/\rho$ of §12.12.1.1 as a warning because the model does not state the system. The Risk Category comes from $I_e$ (Table 1.5-2). The Table 12.12-1 row is `defaults.DRIFT_LIMIT_STRUCTURE_TYPE` (`all_other`) unless given, and is reported when a case was compared with it. `RC04` torsional irregularity: TIR = $\Delta_{max}/\Delta_{avg}$ (Eq. 12.3-2) of the edge drifts under each auto seismic pattern with accidental torsion, warning above 1.2 (Type 1 of Table 12.3-1) and above 1.4 (Table 12.3-1a); not checked without eccentricity or without a stated rigid or semirigid diaphragm (§12.8.4.2.1). `RC05` stability coefficient $\theta = P_x \Delta_{xe} / (V_x h_{sx})$ (Eq. 12.8-18) against $\theta_{max}$ (Eq. 12.8-19, error) and 0.10 (info), with $P_x = 1.0D + 0.5L$, $L$ = 0.8 or 0.4 $L_0$ by the stated uniform area loads (§12.8.6.1), $\beta$ = `defaults.BETA_STABILITY` (1.0, reported when a case was compared with $\theta_{max}$) unless given, the drift at the center of mass where the program reports it, and the P-delta of the case stated. `RC06` the program's concrete frame design: an error for a member with error text or a PMM or joint shear ratio above 1.0, a warning for warning text without an error, grouped by section and the program's verbatim text; gated by the design code the program states (ACI 318-19 or 318-25). W of §12.9.1.4.2 in RC03 uses the mass source of the modal case (CSI Analysis Reference Manual §17.21.3). RC02-RC05 find the results of an auto seismic pattern through the linear static case whose loads are the pattern alone at scale factor 1.0. Every check runs only on values of ASCE 7-22 or of no stated code (`model_check.codes`). A response spectrum case whose function states another code is not checked for that reason, before any other condition of RC01-RC03. Every value comes from the program's results or the model's statements; anything missing is listed in `not_checked`.
- **`check_results(project, checks=None, drift_limit_structure_type=None, beta_stability=None)`:** The agent tool of `run_results_checks`. It stores the report on `project.results_check_report` and returns severity counts, findings with program labels and the program's numbers, `not_checked`, and `defaults_applied`. `drift_limit_structure_type` is one of the four rows of ASCE 7-22 Table 12.12-1 (`four_stories_or_less`, `masonry_cantilever_shear_wall`, `other_masonry_shear_wall`, `all_other`); `beta_stability` must be a positive number, and RC05 also tests that it is not less than 1.25/Ω0. Either one, when omitted, is the reported default of `defaults.py`. Nothing is run in the program and the model is not changed.
- **`describe_results(project, topic)`:** Read-only answers from the `ResultsReadReport` (`model_check.results_queries`): `case_status` (run status of every case, combinations, and whether their results were read), `base_reactions` (per case, combination, and step), `modal` (periods, frequencies, participating mass ratios and running sums, and the response spectrum cases that use each modal case), `story_drifts` (drift ratios by case, direction, and step, with the largest; and the maximum over average edge drifts), `story_forces` (P, VX, VY by story), and `design_summary` (per design type the members with errors, a ratio above 1.0, or warnings, grouped as in RC06, and the member with the largest value of each quantity). Values are the program's, in the model's units, with program labels, whatever code the model states; `design_summary` says whether RC06 checks the design code. What was not read is listed with its reason.
- **`export_model_check_report(project, path, format)`:** Writes `project.model_check_report` (from `check_model`), when `check_results` was run its results part (`model_check.results_report`), and when an edit log exists beside the model its edits part (`model_check.edits_report`), to `path` in `format` (`"markdown"` or `"html"`, required with no default). The HTML output is one self-contained file with embedded styles and no external links or scripts. Both formats present the same content in the same order: model metadata, findings by severity (then check ID, then the natural order of the first object's name), `not_checked` items (entries with the same item and reason in one row), dropped items by kind, and applied defaults. The results part follows: the results read, the case status, the combinations read and not read, the entries not read with their reasons, the RC01–RC06 findings by severity, the not-checked entries, and the applied defaults (`drift_limit_structure_type`, `beta_stability`). The edits part follows when the model has an edit log: log path, summary counts, and each confirmed change list with its rows, status, copy folder, undo state, messages, and applied defaults. Either of the check parts may be missing (the report says that the model checks were not run), but not both. Objects carry their program labels (ETABS "B1 at Story1 (unique name 25)", with the ETABS unique name only in a live read because an `.e2k` file states none; SAP2000 names as they are). Dropped items of one kind with the same reason are one row. An object list shows its count and at most `OBJECT_LIST_LIMIT` (10) names, and the full lists go in an appendix at the end of the report.

#### Edits on the Open CSI Model (`propose_fix`, `propose_frame_edit`, `propose_load_edit`, `propose_combination_edit`, `propose_undo`, `describe_edits`; `MODEL_EDITS_PLAN.md`)

- **Only a person applies an edit.** The tools only propose: each returns a change list (object, old value, new value, and the side effects), which `AgentRunner` holds as pending and announces with an `EditProposalEvent`. The host applies it when a person presses *Apply* (the GUI) or answers `y` (the command line): `runner.confirm_edit(change_list.id, change_list.digest, "gui" | "cli")`, or rejects it with `runner.reject_edit(change_list.id)`. A host tells the model what its own window shows (for example the findings of its check buttons, which run outside the conversation) with `runner.queue_host_note(text)`, given with those outcomes at the start of the model's next turn. No tool applies or confirms an edit, and a reply in the chat is not a confirmation. A newer proposal for the same model replaces the pending one.
- **`propose_fix(project, check_id, objects=None, process_id=None)`:** today `RC02`. The response spectrum case's scale factor (read through the API) times V/V_t of the finding's `fix`, rounded up to `defaults.SCALE_FACTOR_SIGNIFICANT_FIGURES` (4). The model must be locked, and V_t and V read again through the API must equal the finding's numbers. Otherwise the results changed since they were read, and nothing is proposed. The change list states that the program's displayed drifts of the case include the new scale, and that RC03 is not affected (it divides out the scale factor).
- **`propose_frame_edit(project, selection, section=None, modifiers=None, releases=None, process_id=None)`:** the section, the property modifiers, or the end releases of frame objects. `selection` is exactly one of `{"frames": [names]}` (SAP2000 names, ETABS unique names), `{"group": name}` (`GroupDef.GetAssignments`, frame objects only), or `{"story": name, "members": ["column", "beam", "brace"]}`. An ETABS story is the program's (`GetNameListOnStory`: the columns below the level and the beams at it), with the members told apart by `GetDesignOrientation`. SAP2000 has no stories: a story is a level of the read model (its Z grid lines, `describe_model` topic `stories`), and a frame belongs to the level of its upper end. Without levels it is refused ("SAP2000 has no stories; use a group or names"). The selection is expanded when the list is made: one row per frame object and kind whose value changes, with the ETABS label and story. The section must exist. A frame with an auto select list is refused, because assigning the list again would not restore its analysis section exactly. `modifiers` names some of `area`, `shear_area_2`, `shear_area_3`, `torsion`, `i22`, `i33`, `mass`, `weight` (unitless, zero or more); the others keep each frame's value. An old state of all ones is restored with `DeleteModifiers`. `releases` gives `i_end` and `j_end` (the released degrees of freedom, `[]` for none), optional `i_fixity` and `j_fixity` springs of released degrees of freedom in model units, and optional `force_unit` and `length_unit`. Unstable sets (the rule of the `SetReleases` API pages) are refused before the list is made.
- **Applying** (`edits.apply`): the model file and lock, and every old value, must be as in the list. The first applied list of an edit session first saves the model to its own name (`File.Save()` without a path, never a Save As) and copies the model's files, results included, to `<model folder>/struct_agent_edits/<stem>_<YYYYMMDD-HHMMSS>/`. A model never saved, or a read-only model file, is refused. A locked model is unlocked, and the change list says that the program deletes every result. Each row is applied and read back exactly in the list's units. When a row fails, the rows already applied are restored. A COM error of the program (busy, or showing a dialog) is handled as a failed call: the rows already applied are restored, and the entry is logged as rolled back or failed. Every step is logged in `<model folder>/struct_agent_edits/<stem>_edit_log.json`. The model is not saved after the edit: the engineer saves it and runs the analysis.
- **Section modifiers in frame edits:** SAP2000 and ETABS multiply the property modifiers of a frame object by those of its section (CSI Analysis Reference Manual §7.8, p. 7-18). The rows of a modifier or section edit show the object's values, the section's (`PropFrame.GetModifiers`), and their product before and after; when a section modifier is not 1, a note says so with an example. An unknown group or story is refused (`edit_refused`).
- **`propose_load_edit(project, add_pattern=None, frame_loads=None, case_loads=None, process_id=None)`:** exactly one load edit. `add_pattern` needs `name`, `pattern_type` (Dead, Super Dead, Live, Reduce Live, Quake, Wind, Snow, Other, Temperature, Roof Live), `self_weight_multiplier` (0 or more), and `add_load_case` (the program then adds the linear static case of the same name with the pattern times 1); a name taken by a pattern, or with the case by a case or combination, is refused without regard to letter case. `frame_loads` gives `selection` (as in `propose_frame_edit`), an existing `pattern`, a `direction` (local 1 to 3, X, Y, projected X or Y, gravity, projected gravity; not Z, which ETABS stores as gravity of the opposite sign), and `value` (force per length, uniform over the whole length) or `values` with `relative_distances` (one linear segment), with optional `force_unit` and `length_unit`. Its magnitude must lie within 0.001 to 100 kip/ft (`units_input.REALISTIC_RANGES['line_load']`). The load replaces every distributed load of the pattern on each frame; the old loads are logged in full. `case_loads` sets or adds pattern loads (`{pattern, scale_factor}`) of a linear static case that has loads; its other loads are kept, and `SetLoads` is called with the complete list.
- **`propose_combination_edit(project, combination, terms, combo_type=None, process_id=None)`:** a new name adds the combination and needs `combo_type` (Linear Additive, Envelope, Absolute Additive, SRSS, Range Additive); an existing name sets or adds the `terms` (`{kind: case or combination, name, scale_factor}`) and keeps the others, and its type is not changed (ETABS has no `SetTypeOAPI`). Every term names an existing case or another combination.
- **`propose_undo(project, process_id=None)`:** the latest applied edit that is not undone. Every object must still hold the value read back after that edit; otherwise nothing is proposed. An undo after the program was restarted is allowed. An added pattern (and its case) or combination is undone by deleting it, and only while nothing names it: case loads, auto-load definitions, every available database display table with a load-pattern field, mass sources, combinations, and design combinations are read first (`struct_link` `edits/usage.py`), because the programs delete such items without an error. Otherwise (or if any place cannot be read) the undo is refused and names the users or unread place.
- **`describe_edits(project)`:** the entries of the edit log, their status, and the copy.
- An ETABS model with edits applied after its last save is not read (`import_open_model`, `import_open_results`): the `.$et` of the last save does not hold them, so the engineer saves first.

#### Selection in the Program (`select_objects`)

- **`select_objects(project, objects, process_id=None)`:** clears the selection of the program that holds the read model and selects the joints, frames, and areas given as `{kind, id}` (the IDs of the read model, as a finding's `raw_objects` give them), through `struct_link.backends.csi.selection.select_objects`, which redraws the program's windows (SAP2000 `View.RefreshWindow`, ETABS `View.RefreshView`); the selection is read back. SAP2000 objects are named by their name, ETABS objects by their unique name (from the read report). It changes only the selection, never the model, its lock, or its results. Objects of other kinds are returned as `not_selectable`. Nothing to select, an unknown ID, or another open model is refused before any selection call.
- **Test doubles:** `struct_agent.testing.edit_fakes` ships the fake SAP2000/ETABS program of the offline edit tests (`FakeModel`, `FakeSession`, `install`, `CallRecorder`), so that hosts such as `struct_gui` test against it.


---

### 3. Building Code Loading & Sizing Tools (`struct_load`)

#### `preliminary_sizing`
Gives the frame's rectangular column and beam sections rule-of-thumb starting sizes, keeping their IDs and materials (it creates no section or material; define them first): beams $h = L_{\max}/14$ (at least 0.30 m / 12 in) and $b = 0.55h$; square columns $= H_{\max}/10$; rounded up to 0.05 m (2 in for US units). The step and the least dimensions are `struct_agent.defaults` values in a metric and a US customary set: `SIZING_STEP_*` (0.05 m, 2 in), `MIN_BEAM_WIDTH_*` (0.25 m, 10 in: the special moment frame limit of ACI 318-25 §18.6.2.1(b)), `MIN_BEAM_DEPTH_*` (0.30 m, 12 in) and `MIN_COLUMN_SIZE_*` (0.35 m, 14 in), the last two conventional sizing values. `defaults_applied` lists, in the model units, the step and the least beam depth, and the least beam width and column size when `min_beam_width` or `min_col_dim` is not given. Members are classified as beams or columns by orientation (`struct_core.classify_frame_members`, any vertical axis). The sizes are applied through `modify_project`, so self-weight and ELF story forces are regenerated.
- **Signature:**
  ```python
  preliminary_sizing(project, *, min_beam_width=None, min_col_dim=None) -> ToolResult
  ```
- **Returns (`data`):** the `modify_project` data (`project`, `sections_updated`, `generated_loads`) plus `sections_sized` (`id`, `role`, `governing_length`, `b`, `h`). The member self-weight and the ELF story forces follow the new sizes at the next analysis.

**Generator targets (C17).** Gravity, roof, ELF, wind and area distribution refuse other loads by default.
Pass `existing_loads="replace"` to delete them or `existing_loads="add"` to keep them. Check for double
counting before adding. The choice applies to every affected pattern in the call. Rerunning Add replaces
the generator's own loads. Replace reports removed counts by pattern and kind in `data["deleted_loads"]`.
Area panels remain in their patterns. Adding a second self-weight is refused.

#### `apply_gravity_loads`
Applies ASCE 7 / IBC occupancy-based live loads (e.g. `"office"`, `"residential"`, `"classroom"`, `"storage"`) and superimposed dead loads distributed across member tributary widths.
- **Signature:**
  ```python
  apply_gravity_loads(project, *, occupancy, superimposed_dead, tributary_width=None, one_way_span=None, include_self_weight=True, custom_live_load=None, two_way=None, partition_weight=None, allow_partial_floor=False, dead_case_id=None, live_case_id=None, partition_case_id=None, super_dead_case_id=None, existing_loads=None) -> ToolResult
  ```
- **Parameters:**
  - `occupancy` (required): ASCE 7 occupancy category name.
  - `tributary_width`: Tributary floor width in the model length unit; required for one-way distribution (every 2D frame). In 3D, omitted means two-way floor panels.
  - `superimposed_dead` (required; 0 for none): Additional dead load in the model pressure unit (kPa for `kN, m`, ksf for `kip, ft`). Pressures above 50 kPa are rejected as unit mistakes.
  - `include_self_weight`: When `True`, automatically triggers self-weight calculations.
  - `partition_weight`: Partition weight for the seismic mass (ASCE 7-22 §12.7.2 item 2), as a pressure in model units. Item 2 applies where provision for partitions is made (a given value > 0) or required by §4.3.2 (an occupancy with a partition allowance, such as `office`, whose specified live load (Table 4.3-1, without the partition allowance, or `custom_live_load`) is below 3.83 kPa / 80 psf). There the code minimum of 0.48 kPa (10 psf) is used when the value is omitted, and a smaller value is raised to it; `data["messages"]` reports both. Elsewhere no partition weight is included. It is stored as the partition case (`PartitionWeight` unless `partition_case_id` is given), which the combinations ignore.
  - `dead_case_id`, `live_case_id`, `partition_case_id`: target load patterns (`Dead`, `Live`, and `PartitionWeight` when omitted, the `struct_load.LoadGenerator` IDs). A new ID creates a pattern of the right load type. An existing pattern with the ID must have the same load type. Dead loads without self-weight may also go into a `super_dead` pattern, which keeps its type; `data["messages"]` then says so. A type mismatch, two targets with the same ID, and self-weight when another pattern already carries it are refused, and nothing is applied.
  - `super_dead_case_id`: the pattern of the superimposed dead load (load type `super_dead`; an existing `dead` pattern also takes it). Omitted: `Superimposed Dead` (`defaults.SUPER_DEAD_CASE_ID`, decision D17), created when absent and reported in `defaults_applied`. The dead pattern then holds the member self-weight alone, so the seismic mass source exchanges 1:1 with SAP2000 and ETABS. The ID of the dead pattern puts both in it (reported). The generated mass source `MS_ASCE7` follows the new patterns, and the rebuild is reported in `messages` and `mass_source_updates` (see "Mass source of the dynamic tools").
- **Returns (`data`):** `dead_case_id`, `super_dead_case_id`, `live_case_id`, `self_weight_case_id` (`dead_case_id` or `None`), `self_weight_multiplier`, `live_load` (`{"value", "unit", "source"}`), `partition_weight` (`{"value", "unit", "reason"}`), `partition_weight_case_id` (or `None`), `total_dead_load` (unfactored member self-weight plus superimposed dead load over the whole model including the base — not `seismic_weight`), `total_super_dead_load` and `n_super_dead_loads` (the superimposed dead pattern), `total_live_load`, `total_partition_weight`, `force_unit`, and `messages` when there is something to report (the partition minimum, a `super_dead` target). The totals are the resultants of each case in the model force unit.

#### `apply_self_weight`
`apply_self_weight(project, *, target_case_id=None, direction=None, self_weight_multiplier=None)` stores the scaled member loads on the pattern. Supply a target ID to set a finite nonnegative multiplier (0 = none, 1 = full self-weight). Omitting the multiplier uses the pattern's positive scale or requests full weight when no pattern carries it. The target in that case is `DEAD` unless specified. The optional direction is `-y` for plane frames or `-z` for space frames. The tool returns `n_load_patterns`, `total_element_loads` and `patterns` with each ID and multiplier.

#### `set_seismic_criteria`
Sets or updates `Project.seismic_criteria` (ASCE 7-22 Chapter 11 and §12.2) before seismic ELF loads are applied.
- **Signature:**
  ```python
  set_seismic_criteria(project, *, sds=None, sd1=None, s1=None, ss=None, tl=None, site_class=None, risk_category=None, importance_factor=None, system_type=None, system_type_x=None, system_type_y=None, r_factor=None, r_factor_x=None, r_factor_y=None, omega_0=None, omega_0_x=None, omega_0_y=None, cd=None, cd_x=None, cd_y=None, redundancy_factor=None, redundancy_factor_x=None, redundancy_factor_y=None, vertical_seismic_effect=None) -> ToolResult
  ```
- **Parameters & rules:**
  - `sds`, `sd1`, `s1`: the design spectral accelerations S_DS and S_D1 and the mapped 1-second acceleration S_1, in g; all three are required when site values are given (`s1` for the SDC of §11.6 and Eq. 12.8-7), `ss`, `tl` (1 to 20 s), `site_class` (A..F). All site arguments may be omitted only for recorded-motion RSA or explicit seismic patterns (`site` stays `None` with `sources["site"] = "site values not given"`, and the tool reports `unavailable_without_site` for ELF, design spectrum, SDC, and `E_v`).
  - `vertical_seismic_effect`: `'asce7'` or `'omit'` (allowed only when site values are omitted, recording the engineer's explicit statement outside ASCE 7-22 §12.4.2.2 leaving out `E_v`).
  - `risk_category`: defaults to `'II'` (`defaults.RISK_CATEGORY`, reported); `importance_factor` comes from Table 1.5-2 unless explicitly given.
  - `system_type` (or `system_type_x` / `system_type_y` in 3D): required when site values are given (no default); may be omitted alongside all site values (reporting `missing_systems`). `r_factor`, `omega_0`, and `cd` come from Table 12.2-1 for each direction unless overridden (warnings emitted on override).
  - `redundancy_factor`: `1.0` in SDC B/C (§12.3.4.1 item 1) and SDC A, required (`1.0` or `1.3`, §12.3.4.2) in SDC D–F or when the site values are omitted.
  - Computes SDC and checks Table 12.2-1 `system_limitations` (height limits and not-permitted warnings) without refusing (D6); subsequent calls update only supplied values and report `changed`. No analysis reads the criteria, so no result becomes stale. `data["differences"]` (with a warning) lists each seismic definition whose parameters differ from the new criteria: an ELF pattern, an ASCE 7-22 spectrum function, or a response spectrum design block (`struct_core.seismic_definition_differences`: the definition, its field, the criteria field, both values). `run_design` refuses a design whose combinations include such a case (`seismic_definition_differs`); redefine the case to take the new values.

#### `apply_seismic_loads`
Defines ELF load patterns and computes their ASCE 7-22 Equivalent Lateral Force story forces (§12.8), applied as nodal story forces. The ELF pattern is the one object the engineer defines (D27 decision 2): its direction, eccentricity, mass source, period options, and seismic parameters. Its linear static case has the same ID.
- **Signature:**
  ```python
  apply_seismic_loads(project, *, direction="both", distribution="face", eccentricity_ratio=None, mass_source_id=None, storage_live_cases=None, partition_cases=None, snow_cases=None, flat_roof_snow_pressure=None, custom_period=None, period_modal_case_id=None, seismic_case_id=None, existing_loads=None, parameters=None) -> ToolResult
  ```
- **Parameters:**
  - `parameters`: the seismic parameters of the pattern (`struct_core.SeismicDesignParameters`: `sds`, `sd1`, `s1`, `tl`, `importance_factor`, `system_type`, `r_factor`, `cd`), any of them given explicitly for every direction generated. The others are filled from `Project.seismic_criteria` for each direction by the one `struct_core` mapping (`seismic_parameters_from_criteria`; S_DS, S_D1, S_1, T_L from the site, I_e, and the direction's system, R, and C_d) and reported as "filled from Project.seismic_criteria". A required value missing from both is an error naming it. The parameters are stored on the centered pattern (`ElfRecord.inputs.parameters`); the ELF procedure never reads the project criteria. The tool reports the centered ELF patterns and directions from the model.
  - `eccentricity_ratio`: Accidental eccentricity ratio per ASCE 7-22 §12.8.4.2 as a fraction of the plan dimension perpendicular to the force (defaults to `0.05`, reported once in `defaults_applied`, on 3D models with rigid `axis='z'` diaphragms). When a model has no horizontal rigid diaphragm and `eccentricity_ratio` is omitted, accidental torsion is not applied and the result reports why; passing `eccentricity_ratio > 0` without a horizontal rigid diaphragm is refused.
  - Supply `mass_source_id` unless stating a §12.7.2 selection through pattern lists or flat roof snow pressure.
  - `custom_period` (s) or `period_modal_case_id` (a `ModalAnalysis` case of the model): the fundamental period T, limited to C_u T_a (ASCE 7-22 §12.8.2, Table 12.8-1). The modal case is run first on the current model, and T_mode is the period of the mode with the largest mass participation in the direction (as ETABS "Program Calculated"). Without either, T = T_a (§12.8.2.1). `data["period"]` reports per direction the source, the input, T_a, C_u, C_u T_a, the T used, and whether the limit applied.
  - `seismic_case_id`: target load pattern (`EQ_X`/`EQ_Y` when omitted). With `direction="both"` the ID gets the suffixes `_X` and `_Y`; eccentric patterns add `_ECC_POSY` and so on. An existing pattern with a target ID must be a seismic pattern of the same direction.
- **At every analysis** the static `run_analysis`, `run_response_spectrum`, `verify_with_csi`, and the exports recompute the story forces from the pattern's stored definition (its seismic parameters included) and the current model (`recompute_generated_loads`, decision D9), so a member resize needs no new call. A change of `Project.seismic_criteria` does not change the pattern: `set_seismic_criteria` lists the difference, and a new `apply_seismic_loads` call takes the new values. The values used (W, V, Cs, T per pattern) are in their `data["generated_loads"]`, and a static `run_analysis` stores them on the results of the pattern and of its eccentric patterns (`AnalysisResult.elf_summary`).
- **Returns (`data`):** `{"seismic_base_shear": {"X": ...} | {"X": ..., "Y": ...}, "seismic_weight": {...}, "seismic_story_forces": {...}, "period": {...}, "mass_source": str, "eccentricity_ratio": float, "elf_patterns": {...}, "elf_summaries": {...}, "seismic_parameters": {...}, "seismic_criteria_used": {...}, ...}` (`seismic_parameters`: per centered pattern its direction, the parameter values, `filled_from_criteria`, and `explicit`; `elf_summaries`: per centered pattern the `ElfRunSummary` of the generation, T and its source, C_s, W, V; no number is stored on the pattern, and every static `run_analysis` stores its own on the pattern's results, `AnalysisResult.elf_summary`) (using directional above-base `seismic_weight` per ASCE 7-22 §12.7.2, distinct from `total_dead_load`).

#### `apply_wind_loads`
Computes ASCE 7-22 Main Wind Force Resisting System (MWFRS) story forces (Chapter 27, Directional Procedure) and applies them in wind load patterns. Seismic patterns are not touched.
- **Signature:**
  ```python
  apply_wind_loads(project, *, wind_speed, tributary_width, building_width=None, wind_speed_unit=None, exposure_category=None, topographic_factor_kzt=None, ground_elevation_factor_ke=None, direction="both", wind_case_id=None, existing_loads=None) -> ToolResult
  ```
- `wind_speed`: the basic wind speed V (§26.5). It is read in mi/h in a model with inch or foot lengths and in m/s in a model with SI lengths, the unit of the velocity pressure equation of the model (Eq. 26.10-1, $q_z = 0.00256 K_z K_{zt} K_e V^2$ psf; Eq. 26.10-1.SI, $q_z = 0.613 K_z K_{zt} K_e V^2$ N/m²; `struct_load.wind_speed_unit`). `wind_speed_unit` (`'mph'` or `'m/s'`) states another unit, and V is converted (1 mi/h = 0.44704 m/s). V outside 20 to 150 m/s (44.7 to 335.5 mph) is refused as a unit slip (`units_input.REALISTIC_RANGES['wind_speed']`, checked after the conversion).
- `tributary_width`: the frame's loaded width (model length unit). `building_width` (model length unit, no default): building plan dimension `B` normal to the frame's plane; required for a planar model (2D frame or planar frame in 3D coordinates, where `L` is the frame's extent along the wind) and refused for a 3D model with plan extent in both horizontal directions. `exposure_category` (`'B'`, `'C'`, `'D'`; §26.7.3), `topographic_factor_kzt` (K_zt, §26.8.2; at least 1.0 by Eq. 26.8-1), and `ground_elevation_factor_ke` (K_e, §26.9; positive) take the conventional values of `defaults.py` when omitted (`EXPOSURE_CATEGORY` B, `TOPOGRAPHIC_FACTOR_KZT` 1.0, `GROUND_ELEVATION_FACTOR_KE` 1.0), reported in `defaults_applied`. K_d = 0.85 (Table 26.6-1, MWFRS of buildings) and G = 0.85 (§26.11.1 and §26.11.4) are code values, reported with their clauses; the building is assumed rigid (fundamental frequency of at least 1 Hz, §26.2), which is not checked, and the result says so.
- Wall pressures (Eq. 27.3-1, Fig. 27.3-1): windward $C_p = 0.8$ with $q_z$ at each level; leeward $C_p$ from $L/B$ with $q_h$ at the roof, where L (parallel to the wind) and B (normal to it) come from the model's node extents in 3D or `building_width` on planar models (−0.5 for L/B up to 1, −0.3 at 2, −0.2 from 4, linear between, Note 2). Each level carries the net pressure times `tributary_width` times the story height below it.
- `wind_case_id`: target pattern (`Wind_X`/`Wind_Y` when omitted; suffixes `_X` and `_Y` with `direction="both"`).
- **Returns (`data`):** `{"wind_case_ids" | "wind_case_id", "wind_base_shear": {"X": ...} | {"X": ..., "Y": ...}, "wind_story_forces": {direction: {level: force}}, "wind_speed_used": {"value", "unit"}, "wind_speed_given"?: {"value", "unit"}, "wind_factors": {"exposure_category" | "K_d" | "G" | "K_zt" | "K_e": {"value", "source"}}, "velocity_pressure": {"unit", "K_z", "q_z", "q_h"}, "wind_plan": {direction: {"L", "B", "L_over_B", "leeward_Cp", "windward_Cp"}}, "messages", "defaults_applied"?}`

#### `apply_roof_loads`
Applies ASCE 7-22 roof snow (Chapter 7, Eq. 7.3-1 $p_f = 0.7 C_e C_t p_g$ and Table 7.3-4 low-slope minimum $p_m$) and/or Section 4.5 minimum roof live loads ($L_r$) to roof framing beams. (Programmatic Python/studio tool; not offered in LLM tool schemas.)
- **Signature:**
  ```python
  apply_roof_loads(project, *, tributary_width=None, one_way_span=None, two_way=None, ground_snow_load=None, roof_live_load=None, tributary_area=None, exposure_factor_ce=None, thermal_condition=None, roof_r_value=None, thermal_factor_ct=None, risk_category=None, snow_case_id=None, roof_live_case_id=None, existing_loads=None) -> ToolResult
  ```
- **Parameters & rules:**
  - `risk_category`: read from `Project.seismic_criteria` when stored (a differing stated value is refused); defaults to `defaults.RISK_CATEGORY` (`"II"`, reported) when neither exists.
  - `exposure_factor_ce`: defaults to `defaults.EXPOSURE_FACTOR_CE` (`1.0`, ASCE 7-22 Table 7.3-1 p. 61, reported in `defaults_applied`).
  - `thermal_condition` / `roof_r_value` / `thermal_factor_ct` ($C_t$ has **no** default; `THERMAL_FACTOR_CT` was removed per revised D10 of 12 December 2026): when `ground_snow_load > 0`, either specify `thermal_condition` (`'heated_unventilated'` with required `roof_r_value` per Table 7.3-3, `'unheated'` = `1.2`, `'freezer'` = `1.3`, or `'greenhouse'` = `0.85` per Table 7.3-2) or override directly with `thermal_factor_ct`. Stating both, or neither with positive snow load, is refused. For `'heated_unventilated'`, `roof_r_value` is in `h·ft²·°F/Btu` for models with inch or foot lengths and `m²·K/W` for SI models (`calculate_thermal_factor`: bilinear interpolation per Note a, `1.2` for `R_roof > 50` / `8.80` per Note b).
  - Stores a typed `SnowRecord` on the snow pattern (`LoadPattern.snow_record`) so `apply_seismic_loads` and `recompute_generated_loads` track $p_f$.
- **Returns (`data`):** `cases_created`, `pattern_ids`, `roof_live_load` (`case_id`, `value`, `unit`, `source`, optional `tributary_area`), `defaults_applied`?, and `snow` (`case_id`, `flat_roof_snow_load`, `ground_snow_load`, `unit`, `exposure_factor_ce`, `thermal_condition`, `thermal_factor_ct` with `value`/`source`/`table`/`row`/`column`, `p_m` with `value`/`unit`/`pf_basic`/`governs`/`table`, `risk_category`, and `roof_r_value` with `unit` when given).
- **Area load distribution (`distribute_area_loads`):** takes `(project, *, target_case_id=None, load_type_filter=None, design_action="moment", existing_loads=None)` and emits uniform tributary strip loads (`q * L / 2`) for one-way panels and equivalent uniform 45° yield-line loads for two-way panels matching `design_action`.

#### `recompute_generated_loads`
Not an LLM tool: the analysis and export tools call it once before they solve or write. Recomputes the stored member self-weight loads (frame and shell) of every pattern and the ELF story forces of each centered `apply_seismic_loads` pattern, with its eccentric patterns rebuilt in place with their stored eccentricity and $A_x$ of each diaphragm (`ax_by_diaphragm`, ASCE 7-22 §12.8.4.3). It never creates or removes a pattern, and it changes loads only, never a definition. An $A_x$ map that does not fit the rigid diaphragms of the model is refused. Imported ELF patterns (source SAP2000 or ETABS) are listed under `not_recomputed`. It writes nothing unless every pattern the run solves can be recomputed; otherwise the run is refused (`generated_loads_refused`) with the reason (no stored inputs in an older file, a mass source or modal case no longer defined, eccentric patterns without a rigid diaphragm, rigid diaphragms added after a run without torsion, a refusal of the generator). An unchanged model gets identical loads, so stored results stay current.
- **Signature:** `recompute_generated_loads(project, *, solved_case_ids=None) -> dict`
- **Returns:** `{"self_weight": {"case_ids", "changed"}, "elf": {pattern: {"direction", "method", "seismic_weight", "base_shear", "cs", "period", "mass_source", "previous_base_shear", "eccentric_patterns", "changed"}}, "not_recomputed": {pattern: reason}, "messages": [...]}`

#### `set_load_pattern_types`
Sets `load_type` and `direction` on existing load patterns (for example, patterns imported from SAP2000 or ETABS without a `load_type`, or wind/seismic patterns without `'x'` or `'y'`), or changes the type of a typed manual pattern.
- **Signature:**
  ```python
  set_load_pattern_types(project, patterns) -> ToolResult
  ```
- **Parameters:**
  - `patterns` (required): non-empty list of `{"pattern_id": str, "load_type": str, "direction": Optional[str]}` entries (`load_type` in `VALID_LOAD_TYPES`, `direction` `'x'` or `'y'` for wind and seismic patterns and omitted for all other types).
- **Rules:** `pattern_id` is matched without letter case and refused when ambiguous across letter cases (naming both patterns) or unknown. Every entry is validated with `struct_core.check_pattern_type` before any change (atomic). Generated patterns (holding `generated_by` loads, `elf_record`, or `snow_record`) and non-dead patterns carrying self-weight (`self_weight_multiplier` or `is_self_weight`) are refused.
- **Returns (`data`):** `changed` (`[{pattern_id, old_load_type, new_load_type, old_direction, new_direction}]`), optional `unchanged`, `affected_generated_combinations`, `affected_mass_sources`, and `messages` noting when `generate_load_combinations` or `define_mass_source` should be run again (it does not regenerate combinations or mass sources itself).

#### `generate_load_combinations`
Static `run_analysis` and this tool list loaded patterns outside every combination in `data["warnings"]`. Generate again after adding a pattern and check any remaining warnings. Neither tool automatically rebuilds combinations during analysis. Separate partition weight is mass only. The live load includes the partition allowance.

For `fluid` use ASCE 7-22 F with specified pressure and maximum height. The generator applies the basic D factors where required, excluding wind uplift and keeping the vertical seismic term on D. Soil (including groundwater pressure), temperature and other patterns require engineering decisions and stop generation by name. Define their combinations manually.

Generates standard factored strength design (LRFD) and serviceability (ASD) load combinations per ACI 318 / ASCE 7 (e.g. $1.4D$, $1.2D + 1.6L$, $1.4D + \rho E + 1.0L$), reading $S_{DS}$, per-direction $\rho$ and $\Omega_0$, SDC, and `vertical_seismic_effect` from `Project.seismic_criteria`.
- **Signature:**
  ```python
  generate_load_combinations(project, *, standard="ACI318_LRFD", orthogonal_seismic=True, include_overstrength=False, reduce_live_in_seismic=False) -> ToolResult
  ```
- Each load pattern needs its `load_type`, and each wind or seismic pattern its `direction`; neither is guessed from the ID. A rerun replaces only the combinations the tool created (`generated_by="combinations"`) and keeps the others (defined by the engineer or imported). A new combination ID equal to a kept one is refused and nothing changes. Untyped or undirected patterns can be set with `set_load_pattern_types` (in the studio: *Loads → Load Patterns…*); the agent has no tool that removes or renames a combination (in the studio: *Loads → Combinations → Define…*).
- **Returns (`data`):** `{"standard": str, "method": str, "n_combinations": int, "created_combination_ids": list, "replaced_combination_ids": list, "kept_combination_ids": list, "messages"?: list, "warnings"?: list}`

---

### 4. Validation Tool

#### `validate_model`
Validates model integrity per `struct_core` schema rules before solver execution: checks referential integrity (element start/end nodes, material and section references), flags duplicate IDs, catches zero-length elements, and confirms support fixity. When a model contains shell elements or shell sections, `data` also includes `n_shell_elements`, `n_shell_sections`, and `shell_warnings` (CSI §10.2.1 shape and normal warnings from `struct_core.geometry.check_model_shells`).
- **Signature:** `validate_model(model_or_project) -> ToolResult`
- **Returns (`data`):** the counts `n_nodes`, `n_elements`, `n_materials`, `n_sections`, `n_supports`; `errors` (messages); and `issues`, the structured `struct_core.ValidationIssue` of each error (`kind`, `objects` as (kind, ID) pairs, `message`). With errors the result is a failure with the same `errors` and `issues`. Every analysis tool runs it itself (`run_analysis`, `run_response_spectrum`, `run_time_history`; below).

---

### 5. Static & Modal FEM Analysis Tools (`fem2d` & `fem3d`)

> **Shell models:** `run_analysis`, `run_response_spectrum`, and `run_time_history` refuse models that contain shell elements (`shell_model_refusal`, `error_type="unsupported_model"`). The agent's load, result, and design tools handle frame members only until shell tools are added. Analyze shell models directly with `fem3d` (`fem3d.adapters.model_from_core`).

#### `run_analysis`
Cracked static runs identify ELF drift and stability cases through `project.model.elf_patterns()`.

Solves linear static equilibrium ($\mathbf{K}\mathbf{u} = \mathbf{f}$) or natural eigenvalue modal dynamics ($\mathbf{K}\boldsymbol{\phi} = \omega^2\mathbf{M}\boldsymbol{\phi}$). Automatically detects whether the structure is 2D or 3D and dispatches to `fem2d` or `fem3d`. Results are packaged into `AnalysisResult` and attached to `project.analysis_results`.
- **Signature:**
  ```python
  run_analysis(project, *, analysis_case_id=None, analysis_type="static", solver="auto", pattern_id=None, num_modes=None, include_self_weight=True, include_shear_deformation=None, mass_source=None) -> ToolResult
  ```
- **Parameters:**
  - `analysis_case_id` identifies a modal result. A stored modal case supplies its mode count and source. An ad hoc modal run needs `mass_source`.
  - `analysis_type`: `"static"` or `"modal"`. Any other type is refused (`unsupported_analysis_type`); a response spectrum or response history analysis has its own tool (`run_response_spectrum`, `run_time_history`).
  - `solver`: `"auto"` (recommended), `"fem2d"`, or `"fem3d"`.
  - `pattern_id`: Optional static load pattern to solve. A static run first recomputes the generated loads it solves (member self-weight, ELF story forces) from the current model and reports them in `data["generated_loads"]` (`previous_base_shear`: the V of the pattern's stored result, None without one); each solved ELF pattern's result stores the run's `ElfRunSummary` (`elf_summary`); a pattern that cannot be recomputed refuses the run with the reason.
  - `num_modes`: Number of natural vibration modes to extract (for modal). When omitted (`None`) on an ad hoc run or without a stored case, defaults to `defaults.MODAL_NUM_MODES` (`12`, reported in `defaults_applied`), and any count above the model's dynamic DOFs is capped and reported.

#### `define_modal_analysis`, `define_response_spectrum_function`, `define_response_spectrum_analysis`, `delete_analysis_case`, `delete_response_spectrum_function`, & `fill_seismic_definition_from_criteria`
- `define_modal_analysis(project, case_id, num_modes=None, *, mass_source_id, name=None)` creates or replaces a case. The source must exist. The tool reports the default 12 modes when the count is omitted.
- `define_response_spectrum_function(project, function_id, kind, *, parameters=None, points=None, damping_ratio=None) -> ToolResult`: creates or replaces a function of `model.response_spectrum_functions` (IDs unique). `kind="asce7_22_two_period"`: the ASCE 7-22 two-period design spectrum (§11.4.5 Exception 2, §11.4.5.2, Eqs. 11.4-3 to 11.4-5), 5%-damped, from S_DS, S_D1, and T_L. `parameters` gives any of `sds`, `sd1` and `tl`; a value left out is filled from `Project.seismic_criteria.site` and reported. `{"tl": None}` states that the function has no T_L, whatever the criteria hold; periods above 4 s are then refused, as when the criteria hold no T_L. `kind="user"`: `points` [(T [s], S_a/g), ...], strictly increasing in period, and `damping_ratio` (the damping the curve was made for; required, no default); the curve is used as given. A replaced function keeps the cases that name it, and their results become stale.
- `define_response_spectrum_analysis(project, case_id, direction, function_id, *, modal_case_id=None, modal_combination=None, damping_ratio=None, eccentricity_ratio=None, diaphragm_ax=None, spectrum_scale=1.0, design=None, name=None, paired_case_id=None) -> ToolResult`: creates or replaces a single-direction `ResponseSpectrumAnalysis` case (`'x'`, `'y'`, `'z'`) that names a function by `function_id` and multiplies it by the dimensionless `spectrum_scale` (normally `1.0`, reported). `design` is the case's design block (`SeismicDesignParameters`, D27 decision 3): omitted, a case naming an `asce7_22_two_period` function gets a block filled from `Project.seismic_criteria` for its direction (reported), and a case naming a user function is elastic; an object (possibly empty) makes the case design level, its values kept and the others filled from the criteria. A design-level case is divided by R/I_e of its block at run time (§12.9.1.2, D14), never by the project criteria. Refuses an unknown `function_id`, an `asce7_22_two_period` function without a design block, an unknown or non-`ModalAnalysis` `modal_case_id`, a design block on the vertical direction, and an invalid `diaphragm_ax`. Applies and reports defaults from `defaults.py` (`MODAL_COMBINATION` `'CQC'`, `MODAL_DAMPING_RATIO` `0.05`, `ECCENTRICITY_RATIO` `0.05` on 3D rigid-Z models), and sets and reports `Ax=1.0` when `diaphragm_ax` is omitted with `eccentricity_ratio > 0`.
- `delete_analysis_case(project, case_id) -> ToolResult`: removes an analysis case from `project.model.analysis_cases`; refused while referenced by a `ResponseSpectrumAnalysis.modal_case_id`, an ELF pattern's `ElfInputs.period_modal_case_id`, or a `load_combination`, naming every reference.
- `delete_response_spectrum_function(project, function_id) -> ToolResult`: removes a function from `model.response_spectrum_functions`; refused while a response spectrum case names it, naming every case (`data["references"]`).
- `fill_seismic_definition_from_criteria(project, definition_kind, definition_id) -> ToolResult`: replaces the seismic parameters of one definition with those of `Project.seismic_criteria` (`seismic_parameters_from_criteria`) and keeps every other setting. `definition_kind` is that of `struct_core.seismic_definition_differences`: `"elf_pattern"` (a centered ELF pattern; its story forces and eccentric patterns are recomputed in place), `"spectrum_function"` (an `asce7_22_two_period` function), or `"response_spectrum_case"` (a design block; the pair is kept). `data["changed"]` gives each parameter before and after, empty when the definition already agreed. Refuses a missing required criteria value, an eccentric or imported ELF pattern, a user function, and an elastic case.
- These tools (`define_mass_source`, `define_modal_analysis`, `define_response_spectrum_function`, `define_response_spectrum_analysis`, `delete_analysis_case`, `delete_response_spectrum_function`, `fill_seismic_definition_from_criteria`) are exposed in `llm/schemas.py` and the MCP `design` toolset.
  - `include_self_weight`: When `True` (default), automatically computes and includes member self-weight line loads via `struct_load` for any load patterns with `self_weight_multiplier > 0` without mutating the project schema.
  - With an ELF record and reduced concrete flexural stiffness, the ELF pattern result includes drift and stability checks.
  - `set_second_order_method(project, method)`: sets `Project.design_preferences.second_order_method` (`None` or `"aci_moment_magnification"`). Requires reduced flexural stiffness on every concrete frame (ACI 318-25 §6.6.3.1.1(a)); applies §6.6.4 during `evaluate_combination` and `run_design` without rerunning analyses.
- **Validation first (MCP_PLAN.md §3.3, P11):** every analysis path (`run_analysis` for static and modal analyses, `run_response_spectrum`, `run_time_history`, and the rerun of `verify_with_csi`) runs one check, `validation.model.check_model_for_analysis(project, analysis_type, tool)`, once, before it solves. The check runs `validate_model` and classifies each structured issue with the closed mapping `validation.model.ANALYSIS_READS` (issue kind and the kind of its first object) by the analysis types that read it (`static`, `modal`, `response_spectrum`, `time_history`). An issue the requested analysis reads refuses it (`error_type="invalid_model"`, the validation messages in `possible_causes`, the issues in `data["validation_errors"]`); an issue outside the mapping refuses every analysis. An issue it does not read is reported in the tool's `data["warnings"]` and the analysis runs: groups, story names and elevations, a section's cover or reinforcement material (design inputs), added mass on a degree of freedom without stiffness (fem2d has no such DOF and fem3d drops it), mass sources for a static analysis, load combinations for modal and time-history analyses, and, except for a response spectrum, the settings of the model's response spectrum cases. A time-history analysis reads what a modal analysis reads (geometry, sections, materials, supports, mass, the mass source and its load patterns, diaphragms). fem2d is then called with `validate=False`. `run_analysis` refuses an `analysis_type` other than `"static"` and `"modal"` before the check. When a spectrum run starts a static analysis for gravity loads, it forwards that run’s warnings and applied defaults. `verify_with_csi` runs the check (static, and modal with `include_modal`) before it reruns the ecosystem analysis and before SAP2000 or ETABS starts; results it compares from the project were checked when they were made.
- **Returns (`data`):** `solved_case_ids` for static or `analysis_case_id` for modal, `solver_used`, `analysis_type`, `n_element_results`, `stiffness_basis`, `reactions`, and, when they apply, `notes`, `warnings`, `defaults_applied`, `frame_checks` (`n_checks`, `all_passed`, `governing`), and for modal analyses `n_modes`, `fundamental_period`, `periods`, per-mode and cumulative `mass_participation_x` (and `*_y` in 3D Z-vertical), and `asce7_12_9_1_1` (`directions` with `cumulative`, `first_mode_reaching_90pct`, `exception_90pct_met`, `all_directions_met`, and `basic_100pct_checked=False` with `basic_rule_note`). The checks are also stored in `AnalysisResult.code_checks`, which `run_design` includes.
- **Example:**
  ```python
  res = run_analysis(project, solver="auto")
  ```

#### `inspect_analysis_results`
The extreme member forces of an analysis case, the support reactions, and the modes or the time history.
- **Signature:** `inspect_analysis_results(project, analysis_case_id, element_ids=None, stories=None, member_types=None, max_items=None, sort_by=None) -> ToolResult`
- **Returns (`data`):** `analysis_case_id`; `elements` (per member: `member_type` (`beam`, `column`, `brace` by orientation; `truss`, `spring`), `story`, `n_stations`, `max_axial`, `max_moment`, `max_shear`), ordered by the largest magnitude of `sort_by` (`"moment"`, `"shear"`, or `"axial"`; default `defaults.ANALYSIS_SORT_BY` = `"moment"`); `filter`; `reactions_summary`; and `modal` or `time_history` when the result has them.
- **Filters (MCP_PLAN.md §2.6):** `element_ids` (IDs of the result), `stories` (story names: a column belongs to the story at its top, a beam to the level it frames, a footing to the base level, as `describe_model` assigns them), `member_types`, and `max_items` (default `defaults.INSPECTOR_MAX_ITEMS` = 50). The members are listed governing first. The `filter` record states the filters applied, the order, `n_members`, `n_matching`, `n_returned`, `n_left_out`, `left_out_by_member_type`, and `how_to_see_more` when members were left out. A member ID or story the result does not have, or `max_items` below 1, is refused. With the defaults, each inspector's result on the 3D 4 x 4 bay, 8-story frame of §2.6 is under 40 000 characters.

---

### 6. Structural Dynamics Tools (`structdyn`)

#### `run_time_history`
Executes dynamic earthquake response history integration using `structdyn`. Bridges the model directly to an MDF dynamic system, runs numerical integration (modal superposition or Newmark-Beta), and envelopes peak member dynamic internal forces into an `AnalysisResult` ready for code design.
- **Signature:**
  ```python
  run_time_history(project, *, analysis_case_id, ground_motion, component=None, direction="x", dt=None, record_scale=1.0, damping_ratio=0.05, n_modes_damping=None, method="newmark_beta", solver="auto", mass_source=None, include_shear_deformation=None, envelope_member_forces=True) -> ToolResult
  ```
- **Parameters:**
  - `ground_motion`: record file path (PEER `.AT2`, or two-column `.csv` of time [s] and acceleration [g]), built-in event name (`"elcentro"`, `"loma_prieta"`, `"loma_prieta:hor2"`), `GroundMotion` object, or acceleration array in g.
  - Supply `dt` in seconds for arrays. For every form, the solver applies the samples in g × the model's gravity acceleration × `record_scale` (dimensionless, default 1.0). The result reports `unit_conversion`, `record_scale` and their product `acceleration_scale_factor`. For example, doubling a kN-m record gives 9.80665 × 2 = 19.6133 m/s² per g.
  - For Python objects, use `GroundMotion(acc_g, dt, scale_factor=1)` for automatic conversion or supply the model gravity acceleration (within 0.1% relative tolerance, e.g. `9.81` in `kN, m`; unit slips such as `9.7` or `386.4` in `kN, m` are refused). The caller's object stays unchanged, and the solver applies the model's exact conversion. The run stamp uses the effective factor, so changing amplitude invalidates the previous result.
  - `component`: Component of a built-in event (`"hor1"`, `"hor2"`, `"up"`). Inferred from `direction` if omitted.
  - `direction`: Excitation direction (`"x"`, `"y"`, or `"z"`).
  - `damping_ratio`: Modal damping ratio $\zeta$ (default: $0.05$).
  - `n_modes_damping`: Number of lowest modes that receive `damping_ratio`; the other modes are left undamped. `None` (default) damps every mode.
  - `envelope_member_forces`: When `True`, envelopes unfactored member $P, V, T, M$ at the stations of the static results (`struct_core.analysis_result.member_stations`) over all time steps.
  - `include_shear_deformation`: as in `run_analysis` (see "Shear deformation of the dynamic tools" below).
- **Seismic mass** comes from the required `mass_source` argument.
- **Validation:** the model check of `run_analysis` (P11, section 5) for a time-history analysis.
- **Returns (`data`):** `fundamental_period`, `peak_lateral_displacement`, `peak_base_shear` (from global equilibrium of restoring forces), member force envelopes, `n_steps`, `pga`, `stiffness_basis`, `shear_deformation`, `warnings` (validation issues the analysis does not read) when there are any, ...

#### `run_response_spectrum`
Response spectrum analysis (CQC/SRSS) via `fem3d.solve_response_spectrum_from_core` (3D) or `fem2d` (2D, `result_type="rsa"`), running either a stored `ResponseSpectrumAnalysis` case (`analysis_case_id=<id>`, optionally paired with an orthogonal `paired_case_id=<id>` for 100%-30% `direction="both"` envelopes) or an ad hoc elastic run (an `analysis_case_id` that names no stored case) from `ground_motion`, `spectrum_curve`, or `Sa` / `Sd` values. `Project.seismic_criteria` is not read for the analysis (D27 decisions 2 and 3). A stored case runs the function it names and, with a design block, is design level: $g \cdot \text{spectrum\_scale} \cdot I_e / R$ with R and I_e of its block (§12.9.1.2, D14). Its settings are read from the stored case(s), conflicting explicit arguments are refused, the mass source comes from the case's `modal_case_id`, and both cases are stamped (`stored_case_id`, `paired_case_id`, `modal_case_id`) so `analysis_case_statuses` reports them `current`. A change of the case or of its function marks it `stale`; a change of the criteria does not.
- **Signature:**
  ```python
  run_response_spectrum(project, *, analysis_case_id, paired_case_id=None, modal_case_id=None, spectrum_curve=None, ground_motion=None, component=None, dt=None, Sa=None, Sd=None, direction=None, modal_combination=None, n_modes=None, damping_ratio=None, eccentricity_ratio=None, diaphragm_ax=None, spectrum_scale=None, scale_factor=None, solver="auto", mass_source=None, include_shear_deformation=None) -> ToolResult
  ```
- **Recorded spectra.** For an ad hoc user spectrum, pass a record file, built-in event, Python `GroundMotion` or acceleration array in g. Supply a finite positive `dt` in seconds only for arrays. A `GroundMotion` must have `scale_factor=1` or the model gravity acceleration within 0.1% relative tolerance (scaled with the model's exact conversion). The solver receives a copy. For 3D `direction="both"`, each direction uses its own event component (`hor1` for X, `hor2` for Y); single-component inputs and events lacking `hor2` are refused. The result reports `unit_conversion` (model gravity), `spectrum_scale` (amplitude) and `acceleration_scale_factor` by direction. For elastic runs the factor is their product. Design-level runs also multiply by the directional `I_e/R`. The run stamp includes the resolved motion and amplitude for both directions.
- **Spectrum and design level:** a stored case whose function is `asce7_22_two_period` records `TWO_PERIOD_DESIGN_SPECTRUM_NOTE` (`"two-period design spectrum, ASCE 7-22 §11.4.5 Exception 2"`) in tool output, `rsa_summary["spectrum_note"]`, and `AnalysisResult.notes`. A case with a design block is divided by R/I_e of the block in each direction (§12.9.1.2). A case without one, and every ad hoc run, is elastic and records `"elastic: no R/I_e reduction, no design spectrum"`; a design-level recorded spectrum is a `user` function with a design block. `damping_ratio` defaults to `0.05` (reported in `defaults_applied`), sets CQC modal damping only (§12.9.1.3), and does not scale the 5%-damped design spectrum (§11.4.5). `eccentricity_ratio` defaults to `0.05` on 3D horizontal runs with rigid `axis='Z'` diaphragms (reported in `defaults_applied`). With `direction="both"`, directional responses are stored as `<analysis_case_id>_EX` / `_EY` with support reactions for footing bearing checks in `run_design`.
- **ELF scaling (ASCE 7-22 §12.9.1.4):** for a case with a design block, $V$ of §12.8 is computed in each direction from the parameters of that block by the ELF code itself (`struct_load.calculate_elf_story_forces`, which `apply_seismic_loads` also uses): the period of the mode with the largest mass participation in the direction, limited to $C_u T_a$; $h_n$ measured from the base (`model.base_elevation`, else the lowest support; `resolve_base_elevation`), not from the lowest node; and $W$, the sum of the story weights above the base from the mass source of the modal mass (§12.7.2). §12.9.1.4.1: where the modal base shear $V_t < V$, forces are multiplied by $V/V_t$. §12.9.1.4.2: where $S_1 \ge 0.6$ (so Eq. 12.8-7 applies) and $V_t < C_s W$ with $C_s = 0.5 S_1/(R/I_e)$ and the same $W$, every displacement is multiplied by $C_s W/V_t$, once: the node displacements of the directional results (`<id>_EX`, `<id>_EY`, and their centered and static torsion parts), the summary result, and the `<id>_design` envelope (built from them), and the largest and mean story drifts of the drift check. The story shear of $\theta$ takes the same factor, so $\theta$ (story stiffness $V_x/\Delta_{xe}$, Eq. 12.8-18) does not change. Commentary C12.9.1.4.2: displacements are scaled only where Eq. 12.8-7 controls. `data["elf_scaling"]` reports per direction `seismic_weight`, `ta`, `modal_period`, `period_used`, `cs`, `elf_base_shear`, `modal_base_shear`, `scale_factor`, `cs_eq_12_8_7`, `cs_w_eq_12_8_7`, and `drift_scale_factor`; `base_elevation`, `hn`, `mass_source`, `factors`, `drift_factors`, and `elf_patterns`: for each centered ELF pattern of an analysed direction, its mass source and $W$ (recomputed from its `ElfInputs`; stated by the program for an imported pattern). Where that source or $W$ differs from the response spectrum's, a message names both sources and both $W$ values; the ELF patterns are not changed. Response spectrum displacements are elastic ($\delta_e$ under the spectrum divided by $R/I_e$, §12.9.1.2) and do not include $C_d/I_e$ (§12.8.6.3); the drift check applies it (`data["displacement_basis"]`). Elastic runs (no design block) are not scaled (the reason is reported).
- **Case-only results and combinations.** `run_response_spectrum` stores one result per stored case ID (with embedded centered and signed torsion parts, `rsa_summary`, drift/stability checks, and `rsa_pattern_flexibility`). It stores no gravity re-solves, no combinations, no `<id>_design`, no pair summary, and no `dynamic_envelope`. Combinations are evaluated on demand by `evaluate_combination` and `run_design`.
- **Number of modes (ASCE 7-22 §12.9.1.1):** all modes are included unless `n_modes` is given (or constrained by a referenced `modal_case_id`). A given `n_modes` whose modes carry less than 90 % of the mass in a direction of response is refused (`insufficient_modes`).
- **Cracked sections and second order:** Story drifts and story shears are CQC combinations of the modal values; drift is checked against Table 12.12-1 (divided by per-direction $\rho$ per §12.12.1.1 and scaled per §12.9.1.4.2 when $S_1 \ge 0.6$) and $\theta$ against $\theta_{\max}$, with C_d and I_e of the case's design block (§12.8.6, §12.8.7) and the Risk Category, system, and $\rho$ of `Project.seismic_criteria` for the limit. Second-order magnification (ACI 318-25 §6.6.4) is controlled by `set_second_order_method(project, method)` and evaluated on demand using the stored `rsa_pattern_flexibility`.
- **Story results (`data["story_results"]`, for a story table):** for each horizontal direction of a design-level or cracked-section run of a frame with columns, the stories of `struct_core.frame_stories` from the bottom: `story` (1, 2, ...), `bottom_elevation`, `elevation` (top), `height`, `story_shear` (the CQC story shear times the §12.9.1.4.1 factor), `story_force` ($F_x = V_x - V_{x+1}$, so the forces sum to the base shear), `elastic_drift` (largest column-line drift times the §12.9.1.4.2 factor), and, where the drift checks ran (effective cracked stiffness with recorded criteria; `drift_checks` is then true), the values of `frame_stability.drift_and_stability_checks` (its `rows` output): `design_drift` ($C_d \delta/I_e$, with $1/(1-\theta)$ where $\theta > 0.10$), `drift_ratio`, `allowable_drift` and `allowable_drift_ratio` (Table 12.12-1, divided by $\rho$ per §12.12.1.1), `drift_passed`, `stability_coefficient` ($\theta$, §12.8.7), `stability_coefficient_max`, and `stability_passed`; otherwise these are `None`. Each direction also has `force_scale_factor`, `drift_scale_factor`, and `modal_participation` (per mode and cumulative, with the §12.9.1.1 check, from `modal_participation`). The modes of the RSA's `modal_result` carry the mass participation of the directions run.
- **Validation:** the model check of `run_analysis` (P11, section 5) for a response spectrum analysis, plus a separate static check when gravity results are needed.
- **Returns (`data`):** `combined_base_shear` (largest direction, after scaling), `base_shear_by_direction`, `elf_scaling`, `story_results`, `displacement_basis`, `stiffness_basis`, `shear_deformation`, `spectrum_scale`, `acceleration_scale_factor`, `r_factor_by_direction` & `importance_factor` (from the design blocks of design-level runs), `fundamental_period`, `static_analysis_run_first`, `defaults_applied`, `warnings` (validation issues the analysis does not read) when there are any, ...

#### Shear deformation of the dynamic tools
`run_response_spectrum` and `run_time_history` take `include_shear_deformation` as `run_analysis` does: `None` (the default) uses each frame element's own `include_shear_deformation` flag (Timoshenko beam theory where it is set); `True` or `False` overrides every element, also in the gravity cases of the design envelope. `data["shear_deformation"]` states what was used: `elements` (`"all"`, `"none"`, or `"mixed"`), `with_shear`, `frame_elements`, and `source` (`"element flags"` or `"run override"`). `AnalysisResult.stiffness_basis` records an override (`"gross, shear"`, `"gross, no_shear"`, and the `cracked` forms) and no qualifier where the element flags applied. The parameter is not in the LLM schemas (ROADMAP P3 "Tool parameters outside the schemas"). Before 14 December 2026 both tools defaulted to `False`, so a model whose elements request shear deformation was analysed without it.

#### Mass source of the dynamic tools
Model builders define `MS_ASCE7`. Its generated factors follow changes in the load patterns until that definition is edited.

Each run reports the mass source it used.
- A stored modal case supplies `mass_source_id` for modal and associated response spectrum runs.
- Pass `mass_source` to ad hoc dynamic runs without a modal reference.
- The response spectrum takes W of the §12.9.1.4.1 force scaling and of the §12.9.1.4.2 drift scaling from the same source as its modal mass, through the ELF code (above the base). An ELF pattern whose W comes from another source is named in a message, with both W values.

#### Result staleness and `analysis_case_statuses`
Results stay on the project after a model change. Each analysis tool passes the resolved inputs and the results it produced to `tools/model_state.py` for stamping (`stamp_results`). The stamp has two parts.
- `AnalysisResult.model_fingerprint` (`model_fingerprint(project)`): what every analysis shares. The model without its metadata, analysis cases, load patterns, mass sources, load combinations and response spectrum functions; the units. `Project.seismic_criteria` is not part of it.
- `AnalysisResult.case_fingerprint`: what this run depends on beyond that, as named parts `part=hash;...`. A static run (`run_kind="static"`) of an ELF pattern generated by struct_load (centered, or eccentric from such a pattern): `case` (the pattern's definition, `ElfInputs` with its seismic parameters, and the modal case named by `ElfInputs.period_modal_case_id`) and `mass_source` (the source the pattern names, `ElfInputs.mass_source_id`, and the source of that modal case); empty parts for every other pattern. A dynamic run (`run_kind="dynamic"`: modal, response spectrum, time history): `case` (the definitions of the stored case it ran, its spectrum function, and the modal case a response spectrum used) and `mass_source` (the content of the source `resolve_dynamic_mass_source` gives for the run).
- The part `loads` holds the loads that a run reads: those of its own pattern (an ELF pattern: also those of the patterns that can give its seismic weight), and for a dynamic run those of the patterns that its mass source turns into mass. So a new magnitude in LIVE leaves the result of DEAD current (reason `loads_changed` for LIVE).
- The part `stations` belongs to every result with member forces, not to modal results. It holds the stations of the elements, which come from the member loads of all patterns. A member load that is added, moved or removed makes these results stale (`load_positions_changed`), because combinations add them station by station. Tools that refuse a stale result state the reason.
- No stamp part holds `Project.seismic_criteria` (D27 decision 2): every analysis reads its seismic parameters from its own definition, so a criteria change leaves every result current. Design results (`design_fingerprint`) still hash the criteria, which Chapter 18 design reads.
- The references needed to recompute `case_fingerprint` without running anything are stored on the result: `stored_case_id` (the stored case `run_analysis(analysis_type="modal")` ran), `modal_case_id` (the modal case `run_response_spectrum` used), `requested_mass_source_id` (the explicit `mass_source` of a run without a stored or modal case), and `run_kind`.

`is_current(project, result, fingerprints=None)` checks both stamp parts. `stale_reasons` reports changes in the model, referenced source, analysis definition or run inputs.

**Ad hoc runs (C23).** When there is no stored case, `case_fingerprint` includes `run_inputs`, a hash of sorted-key JSON. Each result of a run shares this part, including both spectrum directions. Stored modal and spectrum cases keep their existing stamps. The model, units, mass source, named modal definition and C21 stiffness basis retain their existing coverage.

- Static runs record the solver, load selection, self-weight switch and second-order request. Ad hoc modal runs record the solver and requested mode count before capping.
- Spectrum runs record the solver, spectrum type and points (or the samples actually evaluated for a callable), Sa/Sd arrays or resolved records, scale, directions, combination rule, damping, unnamed mode count, eccentricity, diaphragm Ax, and second-order request.
- Time histories record the solver, resolved record samples, time step and scale, direction, damping, damping mode count, method and envelope option. Repeating a history refreshes `dynamic_envelope` when it points to that history.

A retained earlier result compared with its replacement can report `run_inputs_changed`. The replacement itself is current. A design of the earlier result reports `source_analysis_rerun` when the stamps differ. An identical repeat preserves currency.

A design and its detailing each retain their own `design_fingerprint` (model, defined mass sources, combinations, units and seismic criteria, excluding analysis cases). They also store `source_analysis_stamps` by each strength or reconstruction source key and each service key used in footing combinations. `run_design` copies these stamps from the results it reads. They include the two analysis fingerprints, run kind, case and mass source references, stiffness and shear basis, moment magnification, result type and factored action flag.

Both outputs are current only when their own stamp matches and each recorded key still holds a current result with the recorded stamp. For example, a cracked run that replaces a gross envelope leaves the old design stale. Restoring the original results by undo restores currency. Designs saved without source stamps need to be run again once. `stale_reason_text` explains the cause, including the reason for a stale source. `run_design` identifies the analysis to repeat. `generate_drawings` checks the design and detailing before producing reinforcement drawings.

`analysis_case_statuses(project) -> ToolResult` is read-only (MCP `design` toolset, class R). `data["rows"]` has one row per load pattern (`source="load_pattern"`, `type="static"`: the static group; combination and envelope results come from the same runs and carry the same stamps), one per stored modal, response spectrum, and time history case (`source="analysis_case"`), and one per other stored result that no stored case defines (`source="ad_hoc"`; keys holding the same result object share one row). Each row gives `case_id`, `type`, `source`, `status` (`not_run`, `current`, `stale`, or `unknown`), `result_keys`, and for a stale row `reason` and `reason_codes`. A result without a stamp is `unknown`, and so is a result stored under a stored case's ID that was not computed from that case. `data["counts"]` counts the rows by status.

#### `inspect_dynamic_results`
Summarizes peak dynamic responses, floor displacement envelopes, base shear time histories, and inter-story drift ratios.
- **Signature:** `inspect_dynamic_results(project, analysis_case_id) -> ToolResult`

---

### 7. RC Design & Detailing Tools (`aci318`)

#### `run_design`

Beam capacity shear, footing dead factors, ELF and RSA drift and stability, and member magnification
read the same `load_type` terms as generated combinations. Every pattern states its `load_type` (struct_core
requires it), and a pattern is never read as dead or live from its ID.
Designs the reinforcement and runs reinforced concrete code checks per **ACI 318-25** using `aci318`. Beams get top steel at each end and bottom steel along the span from the signed station moments of every strength combination (see below). Column longitudinal bars are designed between 1 % and 8 % of $A_g$ (6 % for special moment frames) for axial-flexural strength and, in special moment frames, strong-column/weak-beam. Evaluates beam flexure ($M_u \le \phi M_n$), beam shear ($V_u \le \phi V_n$), column axial-flexural P-M interaction, and shear ties, and reports stirrup schedules and demand-capacity ratios (DCR).
- **Signature:**
  ```python
  run_design(project, *, design_case_id, design_code=defaults.DESIGN_CODE, combination_ids=None, allowable_bearing_pressure=None, footing_cover=None, soil_depth=None, soil_unit_weight=None) -> ToolResult
  ```
- **Materials:** every member is designed with the concrete (f'c, unit weight for λ), bars (fy, fyt) and clear cover of its section; a section without them is refused with the reason (`modify_project` sets them).
- **Beam reinforcement (C36):** `ElementDesignResult.beam_flexure` lists the top and bottom steel at the start, in the span and at the end, and `flexure` is the governing entry. Collinear beams are designed as one line, with at least two bars through the joints in each face, the strength ratios of special and intermediate frames (ACI 318-25 §18.6.3.2, §18.4.2.2), and additional top bars cut from the moment envelope (§9.7.3.3, §9.7.3.8.4). In special moment frames the moments of a beam that yields at both column faces (Mpr, §18.6.5.1) also set the cutoff: the longer one applies, and the design notes and `beam_bars` name its diagram. The support moments are those at the joint centers or at the faces of the supports (§9.4.2.1), as `set_beam_support_moment` states; `data["beam_support_moment"]` gives the option and its default. A span with several elements has the bars of the undivided beam. The rules are in the `aci318` README.
- **Development and lap splices (C39):** every hook of a beam bar in a column joint, every additional top bar, the lap splice of every column (Class B, tension) and the column bars in every footing are checked: required against available length, with the limit states `development` and `lap_splice`, which count in `governing_dcr` and `passed`. An additional top bar that is too short is made longer, a footing that is too thin for the column bars is made thicker, and other bar sizes are tried where a hook or a splice does not fit. The design notes say so. `data["bar_coating"]` gives the coating and its default (`set_bar_coating`). The rules are in the `aci318` README.
- **Beam deflections (C37):** every beam span is checked against ACI 318-25 Table 24.2.2 with the first-order results of all gravity load patterns, which must be current. `data["deflection"]` gives the settings used with their defaults, the number of spans checked and failing, and the governing span: its limits, load levels (Ma, Ie, deflection), Ig, Mcr, λ_Δ, and the minimum depth of Table 9.3.1.1 (information only). The check counts in `governing_dcr` and `passed` with the limit state `deflection`. The method is in the `aci318` README, the settings under "Beam deflection settings".
- **Not checked:** `data["not_checked"]` lists provisions that the design does not cover, each with `item` and `reason`: lap splices of beam bars and of column bars of different sizes, the ends of the column bars in the top joints, the bars of the footings, the column bars where no footing was designed, slab bars in the effective flange, and beam spans whose deflection cannot be calculated. Report them as not checked, never as passed.
- **Unstable models (C40e).** Every tool that runs an analysis refuses a model that can move without resistance (`error_type="unstable_model"`). The message names the joint and the direction, and no result is stored. A missing mass has its own error.
- **Seismic definitions agree with the criteria (D27 decision 2).** A design whose combinations include an ELF pattern or a response spectrum case whose parameters differ from `Project.seismic_criteria`, which the Chapter 18 design reads, is refused (`error_type="seismic_definition_differs"`), naming each case, field, and both values (`struct_core.seismic_definition_differences`). Fill the case from the criteria (`fill_seismic_definition_from_criteria`) or restate the criteria.
- **Service sources.** Static envelopes and combinations use the loaded static patterns, including ELF.
  RSA replaces ELF with its recorded directional spectra and uses its own dead, superimposed dead,
  live, storage live and fluid results. Loaded wind, snow and roof live patterns require static
  results in both paths. Partition weight is mass only. ACI 318-25 R13.2.6.1 and §§13.2.6.3,
  13.3.1.1 (printed pp. 208, 211–212, PDF pp. 209, 212–213) distinguish allowable bearing
  from factored member strength. ASCE 7-22 §§2.4.1 and 2.4.5 (printed pp. 8–9, PDF pp. 69–70)
  supply the basic and seismic ASD combinations.
- **Stored outcome.** `DesignResult.foundations` and `data["foundations"]` share `status`
  (`checked`, `skipped` or `not_applicable` for no supports), `service_source_keys`,
  `missing_source_keys`, `reason`, count and governing footing and ratio. Any missing or stale
  source withholds the entire footing check. The design note names the keys and the tool to rerun.
  Repeat `run_response_spectrum` for older RSA envelopes without source maps.
- **Footings (ACI 318-25 Chapter 13):** an isolated footing under each supported column, sized and designed: the resultant inside the base and no net uplift (stability), the net soil pressure within `allowable_bearing_pressure` (model pressure unit; default 150 kPa, reported as a preliminary assumption) under the service-level reactions (ASCE 7-22 §2.4; with a response spectrum the combinations with +E and with -E, and the spectral moment and shear in the sense that increases the base moment), and one-way shear, punching (with moment transfer) and flexure under the factored ones, with `footing_cover` (model length unit; default 3 in). The vertical load includes the footing's own weight (the column concrete's unit weight) and `soil_depth` of soil of `soil_unit_weight` above it (model units; defaults 0.5 m and 18 kN/m³, reported), scaled by each combination's dead-load factor; the moment at the footing base includes the column shear times the thickness. The base grows for bearing and stability and the thickness for strength. The service reactions are the ASCE 7-22 §2.4 combinations of the stored load-pattern results; a response spectrum enters as ±0.7|E| on each reaction component (one result adds it to every component, a second subtracts it from the vertical reaction). Footings count toward the governing DCR; `data["foundations"]` reports the governing footing and any failing footing check with its message. Without stored load-pattern results the footings are not designed, and `data["foundations"]` says why. When a wind or seismic pattern has no direction (never guessed from its ID), the service combinations cannot be built: the members are designed, and `data["foundations"]` reports the footing check as not checked (`not_checked: true`) with the reason, which is also in `data["notes"]`.
- **Design basis.** Generate visible strength combinations, run static analysis and the referenced stored response spectrum cases or pairs, then call `run_design`. The tool uses per-call IDs first, then the saved selection, then all eligible combinations. It refuses an empty, invalid or unresolved scope. It never designs a partial set.
- **Provenance.** The result and tool output report `selection_source` (`all_eligible` or `selected`), `design_combination_ids` and a warning list `unreferenced_rsa_case_ids` for current spectrum cases outside the selection.
- **Frame checks:** beam-column joint shear for every frame (ACI 318-25 Chapter 15), plus the Chapter 18 checks of the frame type recorded in `project.seismic_criteria`: special frames get capacity-design shear, strong-column/weak-beam, confinement and joints; intermediate frames get capacity shear and joints. The capacity shear of beams runs over the clear span between supports and reads the current first-order results of the gravity load patterns, which `run_design` supplies and requires. The analysis checks (slenderness, drift, stability) are included too. When one of these governs, `governing_member_type` is `"frame"` and `governing_member_id` is `None`.
- **Analysis basis (MCP_PLAN.md §3.3, P12):** `data["analysis_basis"]` reports `stiffness_basis` (`AnalysisResult.stiffness_basis`), and `moment_magnified` (whether its member forces include ACI 318-25 §6.6.4 moment magnification; an envelope is magnified when one of its combinations is). For a gross-section basis, `data["warnings"]` cites ACI 318-25 §6.6.3.1.1 (p. 85), which requires the section properties of Table 6.6.3.1.1(a) or (b) for factored-load analysis "unless a more rigorous analysis is used". Because such an analysis is allowed, the design is warned, not refused.
- **Returns (`data`):** `governing_dcr`, `passed`, `governing_member_id`, `governing_member_type`, `governing_limit_state`, `dcr_flexure`, `dcr_shear` for the superstructure (beams and columns), `section_results` with `section_columns` (one row per section, failing sections first: members, failing members, governing member, ratio, limit state, remedy), plus `foundation_governing_dcr` for the footings, `foundations` (the bearing pressure and cover used, and the defaults among them), `analysis_basis`, and `warnings` when there are any. The design result's `inputs` (`DesignInputs`) records the code, materials, sections, bearing pressure, footing cover and `defaults_applied`. Beam DCRs are $M_u/\phi M_n$ of the selected bars and $V_u/\phi V_n$ of the designed stirrups (or the $8\sqrt{f'_c}b_w d$ section limit); a beam with no feasible reinforcement reports DCR > 1.

#### `inspect_design_results`
The governing summary of a design and the members' demand-capacity ratios.
- **Signature:** `inspect_design_results(project, design_case_id, element_ids=None, stories=None, member_types=None, max_items=None) -> ToolResult`
- **Returns (`data`):** `design_case_id`, `design_code`, the summary of `run_design` (`governing_dcr`, `passed`, the governing member and limit state, `section_results`, failing frame checks, notes), `beam_support_moment`, `bar_coating`, `elements` (per member: `member_type` (`beam`, `column`, `footing`), `governing_dcr`, `passed`, `story`, a footing's `length`, `width`, `thickness` in the model length unit, and a beam's `flexure` rows, one per location and face with the columns of `flexure_columns`: `location`, `face`, `required_steel_area`, `provided_steel_area`, `mu`, `joint_distance` (from the joint center to the section of `mu`, `None` in the span), `phi_mn`, `dcr`, `passed`, and its `deflection`, with the columns of `deflection_columns`; `bar_lengths`, the development and lap splice checks with the columns of `bar_length_columns`: `limit_state`, `required`, `available`, `dcr`, `passed`, the clause of a `failing_check`, and `length_set_by_design`), `not_checked`, largest `governing_dcr` first, and `filter`, which also counts the failing members left out (`n_left_out_failing`).
- **Filters (MCP_PLAN.md §2.6):** `element_ids` (IDs of the result), `stories` (story names: a column belongs to the story at its top, a beam to the level it frames, a footing to the base level, as `describe_model` assigns them), `member_types`, and `max_items` (default `defaults.INSPECTOR_MAX_ITEMS` = 50). The members are listed governing first. The `filter` record states the filters applied, the order, `n_members`, `n_matching`, `n_returned`, `n_left_out`, `left_out_by_member_type`, and `how_to_see_more` when members were left out. A member ID or story the result does not have, or `max_items` below 1, is refused. With the defaults, each inspector's result on the 3D 4 x 4 bay, 8-story frame of §2.6 is under 40 000 characters.

#### `inspect_detailing_results`
The reinforcement totals of a design and the bar schedules of its members.
- **Signature:** `inspect_detailing_results(project, design_case_id, element_ids=None, stories=None, member_types=None, max_items=None) -> ToolResult`
- **Returns (`data`):** `design_case_id`, `units`, `bar_system`, `length_unit`, `weight_unit`; the project totals `total_weight`, `n_schedule_items`, and `weight_by_bar_size`; `elements` (per member: `member_type`, `story`, `total_weight`, and its schedule lines `mark`, `bar_size`, `quantity`, `cut_length`, `total_length`, `weight`, `shape_code` (`STRAIGHT`, `90_HOOK`, `STIRRUP`, and `TIE` and `CROSSTIE` of columns), `location`, and a beam's `beam_bars`: `mark`, `face`, `bar_size`, `quantity`, `start` and `end` from its start node, `through_start`, `through_end`, and for additional top bars of special moment frames `start_cutoff` and `end_cutoff`, what sets the cutoff: `moment_envelope`, `probable_moments` or `development_length`; and, for the members named in `element_ids`, their `anchorage` with the columns of `anchorage_columns`: `mark`, `location`, `kind`, `required_length`, `available_length`, `ratio`, `clause`, `factors`, a hook's `tail_length` and `bend_diameter`, a lap splice's `splice_class` and `splice_start` from the lower end of the column; the column bars in a footing are listed with the footing), largest governing DCR of the same design case first; and `filter`. The project schedule is the members' schedules put together, so the members' lines carry all of it; it is not repeated as a separate list.
- **Filters (MCP_PLAN.md §2.6):** `element_ids` (IDs of the result), `stories` (story names: a column belongs to the story at its top, a beam to the level it frames, a footing to the base level, as `describe_model` assigns them), `member_types`, and `max_items` (default `defaults.INSPECTOR_MAX_ITEMS` = 50). The members are listed governing first. The `filter` record states the filters applied, the order, `n_members`, `n_matching`, `n_returned`, `n_left_out`, `left_out_by_member_type`, and `how_to_see_more` when members were left out. A member ID or story the result does not have, or `max_items` below 1, is refused. With the defaults, each inspector's result on the 3D 4 x 4 bay, 8-story frame of §2.6 is under 40 000 characters.

---

### 8. Production CAD Drawing Generation (`struct_draw`)

#### `generate_drawings`
Produces production-ready DXF drawings compatible with AutoCAD, LibreCAD, and BricsCAD. Supports both **General Arrangement (GA)** framing plans/elevations and **Reinforced Concrete Rebar Detailing** with Bar Bending Schedule (BBS) tables.
- **Signature:**
  ```python
  generate_drawings(
      project,
      *,
      output_path,
      drawing_type="auto",        # "framing", "detailing", or "auto"
      view_mode="both",           # "plan", "elevation", or "both"
      story_level=None,           # Specific story for framing plan (e.g. "FL1", 1)
      grid_line=None,             # Specific grid line for elevation (e.g. "1", "A")
      title=None,                 # Sheet title block text
      scale=None,                 # "1:50", "1:100", "1/4\"=1'-0\""
      unit=None,                  # "mm", "m", "in", "ft"
      design_case_id=None,        # Design case ID for RC detailing
      detailing_case_id=None,
  ) -> ToolResult
  ```
- **Returns (`data`):** `{"output_path": str, "drawing_type": str, "file_size_bytes": int}`
- **Examples:**
  ```python
  # 1. GA Framing drawing directly from model geometry
  generate_drawings(project, output_path="framing.dxf", drawing_type="framing", view_mode="both")

  # 2. RC Rebar Detailing sheet with BBS schedule table
  generate_drawings(project, output_path="detailing.dxf", drawing_type="detailing", design_case_id="ACI318_Design")
  ```

---

## Quick Start

### High-level (via StructAgent)

```python
from struct_agent import StructAgent

agent = StructAgent()
state = agent.run_demo_pipeline(
    output_dxf="out.dxf",
    save_json_path="project.json",
)
print(state.stage)        # "DRAWINGS_GENERATED"
print(state.tool_log)     # list of all tool calls with status
```

### Autonomous LLM Agent (via AgentRunner)

```python
import os
from struct_agent import AgentRunner

# Initialize autonomous runner (works with OpenAI, Ollama, DeepSeek, or any OpenAI-compatible endpoint)
runner = AgentRunner(
    provider="native",           # Zero external dependencies (uses standard urllib)
    model="gpt-4o",
    api_key=os.environ.get("OPENAI_API_KEY"),
)

# 1. Synchronous execution
response = runner.run("Create a 2-story RC frame in Reno, NV with office live loads, run analysis and design.")
print(response)

# 2. Event-driven streaming (ideal for GUI / web frontend integration)
for event in runner.run_stream("Apply wind lateral loads and export DXF drawings"):
    if event.type == "thought":
        print(f"[THOUGHT] {event.thought}")
    elif event.type == "tool_call":
        print(f"[TOOL] {event.tool_name}({event.arguments})")
    elif event.type == "tool_result":
        print(f"[RESULT] {event.tool_name} -> ok={event.ok}")
    elif event.type == "state_update":
        print(f"[STAGE] Advanced to: {event.stage}")
```

### MCP Server (`struct-agent-mcp`)

The MCP server offers the agent's tools to an MCP client (Claude Desktop, the ChatGPT desktop app and Codex, Gemini
CLI, VS Code, or any client that starts a local stdio server), so that the client's language model plans the calls.
Plan and milestones: `MCP_PLAN.md`. The server core (M1), the inspector filters (M2a), the size limit, the work
folder's path policy, and `save_project` and `open_project` (M2b), the assistant toolset's `list_programs`, instance
binding, prompts, and instructions (M3), and progress, cancellation, and the cleanup of the instances the server starts
(M4), the Windows release folder with `--print-config` (M5a), and the two `.mcpb` bundles (M5b) are done. M6 (this
user documentation and the smoke-test checklist, `MCP_SMOKE_TEST.md`) is prepared; it is done when the smoke test in
Claude Desktop and the ChatGPT desktop app is recorded.

**Your data.** The server runs on your computer, but every tool result goes to the client's model provider, as with
any chat. That includes model data, results, and file paths that a tool returns.

#### For engineers: using the release in a chat application

The release runs on Windows x64 and needs no Python, conda, or package installed. It comes as two files, one per
toolset. Install both to have both; each runs as its own server.

- `struct-agent-assistant.mcpb`: reads and checks the model you have open in SAP2000 or ETABS, without changing it.
- `struct-agent-design.mcpb`: modeling, analysis, ACI 318 design, drawings, and SAP2000 or ETABS exchange on the
  server's own project.

**The work folder.** Each server asks for one existing folder. It writes only there (exports, reports, saved
projects, and results too large for the chat) and never overwrites a file it did not write. It reads models from
anywhere. There is no default folder. Use a folder for this work only, outside your model folders.

**Claude Desktop** (Help Center, "Getting started with local MCP servers on Claude Desktop"):

1. Open *Settings > Desktop app* and select *Manage* next to *Extensions* (older layout: *Settings > Extensions*).
   Select *Advanced settings*, then *Install Extension…* in the *Extension Developer* section.
2. Choose the `.mcpb` file and follow the prompts. When asked for the **Work folder**, choose your folder.
3. To change the folder later, open the same *Extensions* page and select the extension to see its settings.
   If the tools do not appear, restart Claude Desktop.

**Other clients** (the ChatGPT desktop app, the Codex CLI, and any client that starts a local stdio server) start
the release's `python.exe` themselves. A `.mcpb` file is a zip archive: unpack it into a folder outside OneDrive (for
example `tar -xf struct-agent-design.mcpb -C C:\struct_agent\design` in a cmd window, after creating the folder).
Then let the release print the entry for your client:

```powershell
C:\struct_agent\design\python.exe -m struct_agent.mcp_server --print-config --toolset design --work-dir C:\Users\<name>\Documents\structures
```

It prints `command` (the release's `python.exe`), `args`, and `env` (empty for the release). Copy them:

- **Claude Desktop without the extension:** into `%APPDATA%\Claude\claude_desktop_config.json` (*Settings >
  Developer > Edit Config*), under `"mcpServers": {"struct-agent-design": {...}}`, as `command`, `args`, and `env`.
  In JSON, each backslash of a path is written twice. Quit Claude Desktop completely and start it again.
- **ChatGPT desktop app and Codex:** in the app, *Settings > MCP servers > Add server*, type *STDIO*, with the
  command and the arguments; or in `~/.codex/config.toml`, which the desktop app, the Codex CLI, and the IDE
  extension share. In TOML, single quotes keep backslashes as written:

  ```toml
  [mcp_servers.struct-agent-design]
  command = 'C:\struct_agent\design\python.exe'
  args = ['-m', 'struct_agent.mcp_server', '--toolset', 'design', '--work-dir', 'C:\Users\<name>\Documents\structures']
  tool_timeout_sec = 1200
  ```

  A non-empty `env` goes under `[mcp_servers.struct-agent-design.env]`. Restart the server after saving.

**Long calls and the tool timeout.** `verify_with_csi` starts SAP2000 or ETABS and runs for minutes. A client that
stops waiting reports a failed call, while the server runs the call to its end. Raise the client's tool timeout:

- Codex and the ChatGPT desktop app: `tool_timeout_sec` (seconds; default 60) in the server's entry, as above. The
  start-up timeout is `startup_timeout_sec` (default 10 s); the release starts well within it.
- Claude Desktop: its documentation names no tool timeout setting (read 10 December 2026).

The server sends progress messages every 5 seconds when the client asks for them; whether they reset the client's
timeout depends on the client.

**If the server is killed.** When the client stops the server normally, the server closes any SAP2000 or ETABS
that it started itself (only `verify_with_csi` starts one, hidden). If the server process is killed instead (Task
Manager's *End task*, or a client that terminates it at once), that instance may run on, hidden, with no window.
The server lists it on stderr at its next start on the same work folder, and the record stays in
`<work-dir>\mcp_started_processes\`. See "A hard kill of the server" below for how to find and end it. Your own
SAP2000 and ETABS are never closed. Claude Desktop keeps each server's stderr in `mcp-server-<name>.log` in its logs
folder: `%APPDATA%\Claude\logs` according to modelcontextprotocol.io, `%LOCALAPPDATA%\Claude\logs` according to the
Claude Help Center.

**Recent-file lists.** Each SAP2000 or ETABS that `verify_with_csi` starts writes its temporary model into the
recent-file list of `%LOCALAPPDATA%\Computers and Structures\ETABS 23\ETABS.ini` or `...\SAP2000 27\SAP2000v27.ini`,
replacing your entries (`ROADMAP.md` §1b). Copy the two files first if you rely on the lists.

#### For developers: the `structeng` environment

Install the optional extra into the `structeng` environment (from the workspace root). The core install does not
change:

```powershell
pip install -e "struct_agent[mcp]"
```

Start the server with one toolset and a work folder. Both arguments are required, and the folder must exist:

```powershell
struct-agent-mcp --toolset design --work-dir C:\Users\<name>\Documents\structures
python -m struct_agent.mcp_server --toolset assistant --work-dir C:\Users\<name>\Documents\structures
```

- `--toolset assistant`: reads and checks the model open in SAP2000 or ETABS (9 registry tools and the server tool
  `list_programs`). `--toolset design`: modeling, analysis, design, and exchange on the server's own project (28
  registry tools and the server tools `save_project` and `open_project`). The `propose_*` edit tools are not offered. A tool outside the toolset is not
  listed, and a call to it is refused with `tool_not_available`.
- **Arguments are checked against the tool's schema** (`AgentRunner.apply_tool_call`, the same for the agent, the
  studio, and the server). Every top-level argument must be a property of the schema the runner offers. Any other
  name, `project` included, is refused with `invalid_arguments`; the message lists the schema's parameters and
  suggests the closest one ("did you mean"). Parameters of a tool function that its schema does not offer (for
  example `program_path` of `verify_with_csi`, or `storage_live_cases` of `apply_seismic_loads`) are for direct Python
  calls only.
- The server keeps one project in memory between calls, until the client stops it. `save_project(path)` writes it as
  a JSON file, and `open_project(path)` reads such a file and replaces the server's project. They are tools of the
  server only (`mcp_server/host_tools.py`); the agent's tool list does not change. Each call goes through the
  runner's `apply_tool_call`, as a registry call does.
- **`list_programs`** (assistant toolset) lists the running SAP2000 and ETABS instances as data: for each, `program`,
  `key` (`'sap2000'` or `'etabs'`), `version`, `process_id`, `model_file` (null for a model never saved), and
  `problem` (why the instance could not be read, for example an open dialog). Each instance is attached to, read, and
  released (`struct_link.backends.csi.instances.list_instances`); nothing is changed.
- **The binding to one instance** (`mcp_server/binding.py`). Without a process ID, a read would attach to whichever
  instance COM calls active. So, before `import_open_model` or `import_open_results` without `process_id`, the server
  counts the instances of the named program by process ID (no attach). One: its ID is filled in. None: refused with
  `error_type="no_program_instance"`. Several: refused with `error_type="several_program_instances"`, the instances
  of that program in `data.instances` (each counted process read with `struct_link`'s `read_instance`; the other
  program's instances are not attached to), and a message that asks for `process_id`. A call that names `process_id` is
  passed on. After a successful read, the server is bound to the program and process ID it passed to that read; the
  next successful read replaces the binding, and a failed read keeps it. `select_objects` without `process_id` gets the
  bound ID; before any read it is refused with `no_model_read`, and with another ID with `process_not_read`, until that
  model is read with `import_open_model`. The binding lives only in the server process.
- **Instructions and prompts** (`MCP_PLAN.md` §3.3). The client's model never sees the agent's system prompt, and
  every safety rule is enforced in code. The engineering guidance goes to the client in two places. The server's
  `instructions`, sent at initialization, are short. `design`: never invent numbers, the `slab_type` rule, no
  invented story heights from a floor plan, no `preliminary_sizing` when sizes are given, and that the full workflow is
  the prompt `design`. `assistant`: never invent numbers, the model is read without being changed, and the binding
  rule. Each server also offers one MCP prompt, named as its toolset: `design` is the agent's system prompt
  (`build_system_prompt()`), and `assistant` is `build_assistant_prompt()`, the open-model lines of the system prompt
  without the edit line, with the binding rule. The shared lines are constants in `llm/prompts.py`, and the agent's
  system prompt is unchanged (its SHA-256 is pinned in `tests/test_mcp_assistant.py`).
- **The work folder.** A relative path resolves against `--work-dir`, and the tool receives the resolved absolute
  path. The path arguments are a closed mapping in `mcp_server/work_folder.py`. Written: `output_path` of
  `export_to_sap2000`, `export_to_etabs`, and `generate_drawings`, `path` of `export_model_check_report` and
  `save_project`. Read: `s2k_path` of `import_from_sap2000`, `e2k_path` of `import_from_etabs`, `path` of
  `open_project`, and `ground_motion` of `run_time_history` and `run_response_spectrum` when it names a record file
  (`.at2` or `.csv`, the tools' rule `tools.dynamics.is_record_file`; a built-in event name passes unchanged). A read
  path may lie outside the work folder.
- **The written-file rule.** A written path is resolved (`..`, symbolic links, and junctions) and refused outside the
  work folder. It is also refused when the file exists and this server process did not write it, so the server never
  overwrites your `.s2k`, `.e2k`, drawings, or reports. Both refusals have `error_type="path_not_allowed"` and a
  message that names the path and the work folder and asks for a new file name inside it. The server may write again
  to a file it wrote. The set of written files lives only in the process: a new server never overwrites the files of
  an earlier one.
- Each result is the tool's `ToolResult` as JSON, the same JSON the agent's model receives; a failure has
  `isError: true`. A non-finite number is written as the string `"NaN"`, `"Infinity"`, or `"-Infinity"`.
- **Large results (`mcp_results/`).** A result whose JSON text has more than 40 000 characters (about 10 000 tokens)
  is never cut. The server writes the full JSON to `<work-dir>/mcp_results/<tool>_<YYYYMMDD-HHMMSS-ffffff>.json`, a
  new file each time, and returns `output_too_large: true`, the size, the limit, and the file's path; the result's
  `status`, `tool`, `error`, and `next_suggested_stage`; in `data`, every scalar and the lists `defaults_applied`,
  `not_checked`, `not_read`, `messages`, `warnings`, and `notes`, whole; in `omitted`, every other list or object by
  its key, item count, and characters; and for the three result inspectors, `filter_arguments` (`element_ids`,
  `stories`, `member_types`, `max_items`). If even that reply is above the limit, it keeps only the path, the counts,
  the filter arguments, and the error. With their default filters, the inspectors' results stay under the limit.
- stdout carries only the protocol. Every other output, including `print` calls in the core packages, goes to
  stderr, which clients usually keep in their server log.
- **Progress** (`mcp_server/long_calls.py`, `MCP_PLAN.md` §2.7). Calls run one at a time on one thread. When the
  client sends a progress token with a call, the server sends a progress notification every 5 seconds while the call
  runs: the elapsed seconds as `progress`, no `total`, and a message such as `"verify_with_csi: running, 45 s"`, or
  `"inspect_project: waiting for verify_with_csi, 12 s"` while the call waits behind another. Without a token it sends
  none. Whether progress resets a client's tool timeout depends on the client.
- **Cancellation.** A cancelled call gets no response (MCP specification 2026-07-28, "Cancellation"). A call that
  still waits in the queue is removed and never runs. A running call cannot be stopped safely (a COM call or a solver
  does not stop midway), so it runs to its end, and everything after it happens as for any call: a successful call
  changes the project, the binding, and the files it writes, as usual. Only its result is discarded. The next result
  the client receives, from any tool, carries one entry per cancelled call in its top-level `host_notes`, once:
  `kind` (`cancelled_call_finished` or `cancelled_call_not_run`), `tool`, `finished_at` (or `cancelled_at`),
  `status` and `error_type` for a finished call, `binding` for a successful `import_open_model` or
  `import_open_results`, and a `message` sentence. `host_notes` is kept above the size limit.
- **The SAP2000 or ETABS instances the server starts** (`mcp_server/started.py`, `MCP_PLAN.md` §3.4). Only
  `verify_with_csi` starts one, hidden, and closes it when it finishes. Instances you run are never closed or killed.
  `struct_link` records the process ID of each instance a session starts (`started_processes`). While one runs, the
  server keeps the file `<work-dir>/mcp_started_processes/server_<server process ID>.json` with each instance's
  process ID, executable name, and start time, and deletes it when the instance is closed. When the client closes
  the server's input (it stops the server), or on Ctrl+C, Ctrl+Break, closing the console window, log-off, or system
  shutdown, the server first kills the process tree of each recorded instance that still runs as recorded (the same
  executable and start time), without COM, and nothing else. When a start cannot tell its process from another
  instance started at the same moment, nothing is recorded, and the server writes on stderr that it cannot close
  that instance.
- **A hard kill of the server is not covered.** If the server process is killed (Task Manager's *End task*, or a
  client that terminates it at once), the instance it started may run on, hidden. At its next start on the same work
  folder, the server lists each such instance on stderr (program, process ID, start time, and the record file) and
  does not close it. To recognise it: Task Manager, *Details*, the `SAP2000.exe` or `ETABS.exe` process with that
  process ID (add the *Start time* column if needed); it has no window. Save anything you need, then end it there.
  The server deletes a record file once none of its instances runs.

A client starts the command itself, without activating `structeng`, so its configuration gives the environment's
`python.exe` and the library folders on `PATH` (without them `python.exe` crashes on import). For example, in
Claude Desktop's `claude_desktop_config.json` (with `E` the `structeng` folder):

```json
{
  "mcpServers": {
    "struct-agent-design": {
      "command": "E\\python.exe",
      "args": ["-m", "struct_agent.mcp_server", "--toolset", "design", "--work-dir", "C:\\Users\\<name>\\Documents\\structures"],
      "env": {"PATH": "E;E\\Library\\mingw-w64\\bin;E\\Library\\usr\\bin;E\\Library\\bin;E\\Scripts"}
    }
  }
}
```

Other clients take the same command, arguments, and environment. `verify_with_csi` runs for minutes, so raise the
client's tool timeout ("Long calls and the tool timeout" above).

**`--print-config`** prints this configuration for the interpreter that runs it, as JSON, and starts nothing. Both
arguments are required, as for the server:

```powershell
python -m struct_agent.mcp_server --print-config --toolset design --work-dir C:\Users\<name>\Documents\structures
```

It gives `command` (the absolute path of that `python.exe`), `args` (`-m struct_agent.mcp_server --toolset ...
--work-dir ...`, the folder resolved), and `env`. In a conda environment (`conda-meta` in the interpreter's prefix),
`env` holds `PATH` with the environment's five folders shown above; for any other interpreter, the release's
included, it is empty. Copy the three into the client's entry: in `claude_desktop_config.json` as `command`, `args`,
and `env`; in Codex's `~/.codex/config.toml` as `command` and `args` under `[mcp_servers.<name>]` and the variables
under `[mcp_servers.<name>.env]`.

#### The Windows release folder (`packaging/`)

The release folder runs the server without Python, conda, or any package installed on the computer (`MCP_PLAN.md`
§1.3). It holds the official Python 3.11.9 embeddable distribution for Windows x64 from python.org, whose
`python.exe` is signed by the Python Software Foundation, and every package installed into `Lib\site-packages`. A
client starts it as `<release>\python.exe -m struct_agent.mcp_server --toolset <name> --work-dir <folder>`, with no
environment variable; `<release>\python.exe -m struct_agent.mcp_server --print-config ...` prints that entry.

Build it from the workspace root, in a shell where the `structeng` interpreter runs (its library folders on `PATH`).
The output folder is required, has no default, and must not be inside OneDrive (the build writes about 10 000
files):

```powershell
python struct_agent\packaging\build_release.py build --out C:\builds\struct_agent    # release\ and bundles\
python struct_agent\packaging\build_release.py lock --out C:\builds\struct_agent     # only after a dependency change
```

- **What it needs:** CPython 3.11 for Windows x64 (the `structeng` interpreter) to create the build environment, a
  venv in `<out>\venv` whose build tools (pip, setuptools, wheel) come from PyPI wheels pinned with hashes in
  `packaging/build-tools.lock.txt`; Node.js 18 or later with its `npm` (`node` on `PATH`, or `--node <node.exe>`),
  for the official `mcpb` CLI; `git`; PowerShell (the signature check); access to python.org, PyPI, and the npm
  registry; the nine package repositories next to each other, each with every change committed; and the
  workspace's `references/` folder, against which the release is checked. Nothing is taken from conda.
- **The lock files** (committed): `packaging/release.lock.txt` holds every third-party wheel of `struct_agent[mcp]`
  for CPython 3.11 on Windows x64, with its exact version and SHA-256. `lock` writes it with `pip lock` (PEP 751)
  from the nine packages' declared dependencies, at the versions installed in `structeng` where it has them, so the
  release runs the library versions the test suites run.
- **The steps of `build`:** refuse a package repository with uncommitted changes; check the embeddable
  distribution's size and the MD5 that python.org publishes, its SHA-256 recorded in the script (python.org
  publishes none for 3.11.9), and the PSF signature of `python.exe`, `pythonw.exe`, and `python311.dll`; set
  `python311._pth` to `python311.zip`, `.`, `Lib\site-packages`, and `import site` (which also runs pywin32's `.pth`
  file); install every wheel of the lock with `--require-hashes` and the nine packages as wheels built from their
  folders (not editable); check that every declared requirement is installed; remove the third-party test suites
  and pywin32's `Pythonwin.exe` and `pythonservice.exe` (`packaging/release_contents.py`, `PRUNE`, each with its
  reason) and the console launchers pip writes (new unsigned executables); gather the licence texts of Python and of
  every installed distribution into `licenses\` with `licenses\INDEX.md`, refusing a distribution without one;
  compile the bytecode (hash-based `.pyc` files, which stay valid when a client unpacks the bundle with new file
  times); import the server, pywin32, comtypes, and structdyn's ground motion records with the release's
  `python.exe` without conda on `PATH`; refuse a release that holds a CSI model file (`.sdb`, `.edb`, `.$2k`,
  `.e2k`, `.s2k`, and the ETABS text and backup files) or anything from a `references` folder; write
  `build_manifest.json` (the version, the commit of each repository, the hashes of the lock files and the
  distribution, the signers, the paths pruned, and the folder's size); and pack the two bundles.
- **The bundles** (`<out>\bundles\`, `packaging/release_bundles.py`): `struct-agent-assistant.mcpb` and
  `struct-agent-design.mcpb`, MCPB bundles of server type `binary` for Windows, each the release folder with a
  `manifest.json` that starts `python.exe -m struct_agent.mcp_server` with its toolset. At install, each asks for
  one thing: the **work folder** (`--work-dir`), an existing folder that the engineer chooses; nothing is
  preselected. The build validates and packs them with the official `mcpb` CLI (`@anthropic-ai/mcpb`, pinned in
  `packaging/mcpb-cli/package-lock.json`, installed into `<out>\mcpb-cli` by `npm ci` with no install scripts),
  then unpacks each and checks that it holds exactly the release and its manifest. The version comes from
  struct_agent's release tags `vX.Y.Z` (`X.Y.Z` at a tagged commit; otherwise a development build such as
  `0.0.0-dev.69+gcc08d7c`); the build never creates a tag. At a release tag, the build refuses a tag that differs
  from `project.version` in `pyproject.toml`. The build prints the path and version of the Node.js it uses. The
  bundles are not signed.
- The release's interpreter runs isolated (the `._pth` file): `PYTHONPATH`, `PYTHONHOME`, and the user's
  site-packages are ignored. comtypes writes the COM wrappers of SAP2000 and ETABS into the release's
  `Lib\site-packages\comtypes\gen` at the first live call, so the folder must be writable; otherwise comtypes falls
  back to `%APPDATA%\Python\Python311\comtypes_cache`.
- Tests of a build: `pytest --release <out>\release` runs T16, and with `--csi` also L4. With `--release
  <out>\bundles\<name>.mcpb` the same tests run from the bundle unpacked into a temporary folder (as a client
  installs it) after `mcpb validate`, and T16 also starts the server from the manifest's command.

### Dynamic Time-History Analysis

This example doubles the El Centro record in a kN-m model. The effective factor is 19.6133 m/s² per g.
The peak force envelope contains unfactored actions. Member design requires a separate analysis with factored combinations.

```python
from struct_agent import apply_gravity_loads, create_frame_model, run_time_history

model = create_frame_model(
    fc=27580.0, num_bays=2, bay_width=6.0, num_stories=3, story_height=3.5, dimension="2d"
)
assert model.ok, model.error
project = model.data["project"]
loads = apply_gravity_loads(project, occupancy="office", tributary_width=4.0, superimposed_dead=1.5)
assert loads.ok, loads.error

result = run_time_history(
    project, mass_source="MS_ASCE7", analysis_case_id="Earthquake_ElCentro", ground_motion="elcentro", record_scale=2.0
)
assert result.ok, result.error
data = result.data
print(data["unit_conversion"], "×", data["record_scale"], "=", data["acceleration_scale_factor"])
print("Peak base shear (kN)", data["peak_base_shear"])
print("Peak lateral displacement (m)", data["peak_lateral_displacement"])
```


### Multimodal Drawing-to-3D-Model Engine (VLM + Grid Compiler)

`struct_agent` features a robust, two-step hybrid pipeline for converting architectural floor plans and structural drawings (PNG, JPG, multi-page vector PDF) directly into analytical 3D structural models:

```
 User Drawing (PDF/PNG/JPG)
         |
         v
 [ VLM Semantic Transcription ]  <- Google Gemini 2.0, Ollama (gemma4:31b), OpenAI (gpt-4o)
         |
         | Transcribes written dimension strings ("24'-0"", "6.5 m") & grid labels (A-B-C / 1-2-3)
         v
  FloorPlanDraft (Pydantic)
         |
         v
 [ Deterministic Grid Compiler ]  <- Pure-Python compiler (struct_agent.vision.compiler)
         |
         | - Computes exact 3D nodal intersections
         | - Spans continuous columns across all stories
         | - Frames perimeter and interior floor beams
         | - Sets 6-DOF ground supports (Fixed/Pinned)
         | - Generates ASCE 7 load patterns (1.4D, 1.2D + 1.6L)
         v
 struct_core.Project (Ready for 3D FEA, modal analysis & ACI 318 design)
```

#### Why a 2-Step Hybrid Pipeline?
1. **Transcribe Dimensions, Don't Estimate Pixels**: VLMs excel at reading handwritten and CAD dimension annotations, identifying structural column grids, and noting story heights. However, relying on raw pixel coordinates or asking an LLM to guess 3D nodal arrays leads to non-coplanar framing, misaligned joints, and singular stiffness matrices.
2. **Pure-Python Deterministic Compiler**: By capturing dimensions in a strict semantic intermediate representation (`FloorPlanDraft`), the deterministic compiler handles exact coordinate math, column continuity, perimeter and interior beam topology, boundary conditions, and code load patterns with mathematical precision.
3. **Multi-Turn Story Clarification**: When a user uploads a floor plan drawing without elevations, the agent detects the missing vertical geometry and prompts the user for clarification (*"How many stories is this building and what is the typical story height?"*). Because multi-turn conversation history is preserved across prompts, the agent remembers the previously extracted floor plan once the user responds and compiles the complete 3D model.
4. **Multi-Format Drawing Ingestion**: Multimodal attachments (PNG, JPG, WEBP) and multi-page vector drawings (PDF) are ingested seamlessly. Vector PDFs are rendered into high-fidelity image buffers at 144 DPI using `pypdfium2` before transmission to local or cloud VLMs.

#### Programmatic Usage

```python
from struct_agent import create_model_from_plan_draft
from struct_agent.vision import (
    FloorPlanDraft,
    GridLineDraft,
    StoryDraft,
    build_project_from_draft,
)

# 1. Structured floor plan draft (produced by VLM or defined programmatically)
draft = FloorPlanDraft(
    title="2-Story Commercial Office",
    units="kN, m",
    grid_lines_x=[
        GridLineDraft(id="A", coordinate=0.0),
        GridLineDraft(id="B", coordinate=6.0),
        GridLineDraft(id="C", coordinate=12.0),
    ],
    grid_lines_y=[
        GridLineDraft(id="1", coordinate=0.0),
        GridLineDraft(id="2", coordinate=5.0),
        GridLineDraft(id="3", coordinate=10.0),
    ],
    stories=[
        StoryDraft(id="Story1", level=1, height=3.5),
        StoryDraft(id="Story2", level=2, height=3.0),
    ],
    support_type="fixed",
    fc=27600.0,  # concrete f'c in the draft's stress unit (kPa for kN, m; required)
)

# 2. Build 3D Project via ToolResult wrapper (or directly via build_project_from_draft)
result = create_model_from_plan_draft(draft)
project = result.data["project"]
print(f"Generated 3D Model: {len(project.model.nodes)} nodes, {len(project.model.elements)} elements.")
```

#### Multimodal Autonomous Execution via `AgentRunner`

```python
from struct_agent import AgentRunner

# Works with local Ollama (gemma4:31b, qwen2-vl) or cloud (Gemini, OpenAI)
runner = AgentRunner(
    provider="native",
    model="gemini/gemini-2.0-flash",  # or "ollama/gemma4:31b"
)

# Stream thought process and tool execution with drawing attachments
events = runner.run_stream(
    "Please read this architectural drawing, verify the dimensions, and create a 3D structural model.",
    attachments=["path/to/floor_plan.pdf"],
)

for event in events:
    if event.type == "thought":
        print(f"[REASONING] {event.thought}")
    elif event.type == "tool_call":
        print(f"[TOOL] Calling {event.tool_name} with {event.arguments}")
    elif event.type == "tool_result":
        print(f"[RESULT] {event.tool_name} -> success: {event.ok}")
```

---

## Tests

```powershell
# From workspace root with structeng conda environment active
pytest struct_agent/tests/ -v
# Also run the tests that start SAP2000 or ETABS (slow; needs the programs installed)
pytest struct_agent/tests/ -v --csi
```

| Test file | Coverage |
|---|---|
| `test_pipeline_smoke.py` | Full end-to-end pipeline; checks all 8 tools are called and DXF/JSON are produced |
| `test_fem3d_wiring.py` | Auto solver detection, 3D static and modal analysis, combination envelopes |
| `test_dynamics.py` | Dynamic time-history analysis, ground motion integration, modal analysis, peak force enveloping to ACI 318 |
| `test_link_tools.py` | SAP2000 & ETABS file import, export, and error handling |
| `test_verify_csi_mass_source.py` | `verify_with_csi` pushes and reruns each modal case with the mass source the analysis tools resolve; the pushed form gives the ecosystem's mass (stubbed session; live with `--csi`) |
| `test_mass_source_exchange.py` | Core step C15b (D17): a studio-like model through `.s2k` and `.e2k` and back (the same patterns, mass source, mass per direction, and periods; `MS_ASCE7` written 1:1, a reported `Dead_MASS` for a `Dead` with other loads); live with `--csi`, the push and the written files in SAP2000 27 and ETABS 23 |
| `test_model_check_rules.py` | Deterministic model checks MC01–MC10 and Rule 8 guards |
| `test_model_check_queries_report.py` | Read-only model queries (hand-checked load totals) and Markdown/HTML reports |
| `test_model_check_tools.py` | Open-model checker tools (`import_open_model`, `check_model`, `describe_model`, `export_model_check_report`) |
| `test_model_check_live.py` | Live `--csi` acceptance tests on raw-API seeded and clean models in SAP2000 27 and ETABS 23 |
| `test_results_read_tools.py` | `import_open_results` with a mocked session, and computed SAP2000 story drifts against a hand calculation |
| `test_results_checks.py` | Results checks RC01–RC03 with and without each problem, and every not-checked path, against hand calculations |
| `test_results_checks_live.py` | `--csi`: RC01–RC03 on seeded and clean models built by raw API calls in SAP2000 27 and ETABS 23 |
| `test_results_checks_r2b.py` | The code gate of every check, the case of a pattern, W from the masses, RC04, RC05, and the computed SAP2000 story forces and edge drifts, against hand calculations |
| `test_results_checks_r2b_live.py` | `--csi`: RC04 and RC05 on a torsionally irregular frame with a heavy soft story and a clean frame in SAP2000 27 and ETABS 23, against a hand calculation and the programs' tables |
| `test_results_checks_r3.py` | RC06 (errors, ratios, warnings, clean, design not run, unlocked, code gate), W from the modal case's mass source, and the RC04 reason, against hand-written program rows and hand calculations |
| `test_results_design_live.py` | `--csi`: a frame designed in the test fixture with one column too small, in SAP2000 27 and ETABS 23; RC06 names it with the program's message and numbers, equal to the program's design tables |
| `test_results_read_live.py` | Live `--csi` results read in SAP2000 27 and ETABS 23 against the programs' tables |
| `test_etabs_saved_text_live.py` | `--csi`: `import_open_model` and `import_open_results` on a locked and an unlocked ETABS 23 model leave its file name and lock state unchanged, and the next save needs no dialog (watchdog) |
| `test_model_edits.py` | The edit pipeline with a fake program (MODEL_EDITS_PLAN.md §8): the RC02 change list, no Set call from any tool or invented name, the host's confirmation and digest, copy, unlock, units, read-back and rollback, refusals, undo, the ETABS read guard, and COM errors during an edit |
| `test_model_edits_live.py` | `--csi`: the RC02 fix proposed, confirmed, applied, analysed, and undone in SAP2000 27 and ETABS 23 |
| `test_frame_edits.py` | Frame edits with the fake program: sections by group (locked model, unlock row), refusals, the ETABS story filter, SAP2000 levels and the story refusal, modifiers and the all-ones undo, unstable releases, springs in other units, a failed row rolled back |
| `test_frame_edits_live.py` | `--csi`: a group's section, a story's modifiers, all 16 frames in one list, and a story's releases applied, read back, and undone in SAP2000 27 and ETABS 23 |
| `test_load_edits.py` | Load, case, and combination edits with the fake program: added patterns, distributed loads, static case loads, combinations, and undo refusals across all pattern-referencing tables and unread places |
| `test_load_edits_live.py` | `--csi`: load patterns, distributed loads, static case loads, combinations, and live undo refusals (distributed, frame gravity, area uniform-to-frame, joint ground displacement) in SAP2000 27 and ETABS 23 |
| `test_edits_report.py` | The Edits part of the model check report (Markdown, HTML, empty log, `export_model_check_report`, corrupt-log failure) |
| `test_results_queries_report.py` | `describe_results` (every topic) on hand-written program rows, the results part of the report in Markdown and HTML, `check_results`, the tool schemas, and their input errors |
| `test_loads_integration.py` | Preliminary member sizing and ASCE 7 load generator tool integration |
| `test_vision_compiler.py` | Deterministic grid snapping, column generation, perimeter/interior beam framing, and ASCE 7 load combinations |
| `test_vision_agent.py` | Multimodal attachment encoding, pypdfium2 PDF rendering, and VLM multi-turn drafting |
| `test_tool_contracts.py` | Individual tool input validation (missing project, wrong types, etc.) |
| `test_workflow_state.py` | State machine: valid transitions, invalid transitions, idempotency |
| `test_llm_runner.py` | Autonomous multi-turn agent loop, event streaming, provider factory, and mock tool reasoning |
| `test_framing_drawing_tool.py` | GA framing plan & elevation generation directly from StructuralModel |
| `test_schema_arguments.py` | Arguments outside a tool's schema (function parameters the schema does not offer, `project`, names a `**kwargs` would take) are refused, also through the MCP server; the hint names a schema property |
| `test_mcp_toolsets.py` | The MCP toolsets: every registry and server tool placed once, a safety class for each, no edit tool offered; the path and filter mappings name parameters of their tools, and every tool that writes a file has a written path |
| `test_mcp_server.py` | The MCP server (skipped without the `mcp` extra): tool lists and hints, calls equal to the runner's JSON, refusals, toolset enforcement, stdout guard over stdio, non-finite numbers, one COM thread, required arguments; the size limit and its file, the work folder's path policy, and `save_project` and `open_project` |
| `test_mcp_assistant.py` | The MCP assistant toolset (skipped without the `mcp` extra): `check_model` and `describe_model` on the ETABS reference file read through a fake session, equal to the runner's JSON; the binding (several, one, or no instance; a named process; `select_objects` on the bound process, before any read, and with another process); `list_programs`; the prompts and instructions of each toolset, and the pinned hash of the system prompt |
| `test_mcp_assistant_live.py` | `--csi`: L1, the assistant toolset through the server on a SAP2000 27 and an ETABS 23 instance started by the test (`list_programs` to `select_objects`); the model files, the lock, the case status, and the model read back are unchanged |
| `test_mcp_long_calls.py` | T10 (skipped without the `mcp` extra): progress with and without a token, a call waiting in the queue, a cancelled call (direct and JSON-RPC cancellation) that finishes, changes the project or the binding, and leaves one host note, and a call cancelled in the queue that never runs |
| `test_mcp_started.py` | The instances the server starts: the record file, the unidentified start, the shutdown kill of recorded instances only, the console handler, closing the stdio stream with a started process running (a real child process), and the listing at the next start |
| `test_mcp_long_calls_live.py` | `--csi`: L2, `verify_with_csi` through the server (progress; the started SAP2000 recorded and closed); L3, the stdio stream closed during `verify_with_csi`: the server kills the started SAP2000 and nothing else |
| `test_mcp_launch_config.py` | T15: `--print-config` prints the interpreter's path and the `-m` arguments; `PATH` with the five folders for a conda interpreter, no variable otherwise; both arguments required; the printed configuration starts the server |
| `test_release_checks.py` | The release build's checks on fake folders: a repository with uncommitted changes refused; a CSI model file, a `references` folder, or a copy of a reference file in the release refused; the release's environment without conda or `PYTHON*` variables; the lock file's wheels and hashes |
| `test_release_t16.py` | `--release <folder>`: T16, the release's `python.exe` without conda over stdio: the tool lists and T3 and T4 equal the source's; start-up to the tool list under 10 s |
| `test_mcp_release_live.py` | `--csi --release <folder>`: L4, L1 and L2 with the release's `python.exe`; comtypes writes the wrappers into the release folder |

---

## Installation

```powershell
# From struct_agent/ with structeng conda environment active
pip install -e .
# With the MCP server (optional extra; adds the mcp package and the struct-agent-mcp command)
pip install -e ".[mcp]"
```

All library dependencies (`struct_core`, `struct_load`, `struct_interpret`, `struct_link`, `fem2d`, `fem3d`, `structdyn`, `aci318`,
`struct_draw`) must be installed first, from their folders: `pyproject.toml` declares them, but most are not on PyPI. Use the workspace-level `environment.yml` to
create the full `structeng` environment.

---

## What Is Already Built

| Feature | Owner |
|---|---|
| `StructuralModel` schema (nodes, elements, sections, materials, supports, loads) | struct_core |
| `Project` container with `AnalysisResult`, `DesignResult`, `DetailingResult` | struct_core |
| JSON serialization / deserialization of full `Project` | struct_core |
| Building code load generation (gravity, lateral ELF/wind, combinations) | struct_load |
| Commercial software link (SAP2000 & ETABS .s2k / .e2k import & export) | struct_link |
| 2D linear static FEM solver & envelope combinations | fem2d |
| `fem2d` <-> `struct_core` adapter (`model_from_core`, `result_to_core`) | fem2d |
| 3D linear static & eigenvalue modal analysis | fem3d |
| `fem3d` <-> `struct_core` adapter (`model_from_core`, `result_to_core`) | fem3d |
| ACI 318-19 RC member design (beams + columns) | aci318 |
| Reinforcement detailing (`DetailingResult` with bar schedules) | aci318 |
| `aci318` <-> `struct_core` adapter (`design_from_core`) | aci318 |
| DXF drawing generation (beams, columns, footings, staircases) | struct_draw |
| `struct_draw` <-> `struct_core` adapter (`draw_from_core`) | struct_draw |
| General framing plan + truss outline DXF generation (examples) | struct_draw |
| Structural dynamics — modal, time-history, SDF, MDF, ground motions, FEM bridges | structdyn |
| Dynamic time-history tool (`run_time_history`) with El Centro/Kobe/custom ground motions | struct_agent |
| Dynamic peak force envelope synthesis for downstream ACI 318 RC design | struct_agent |
| Dynamic results inspection tool (`inspect_dynamic_results`) | struct_agent |
| Multimodal drawing ingestion (PDF rasterization via `pypdfium2`, PNG, JPG, WEBP) | struct_agent |
| Deterministic grid compiler (`FloorPlanDraft` -> 3D `struct_core.Project`) | struct_agent |
| VLM plan drafting tool (`create_model_from_plan_draft`) | struct_agent |
| Multi-turn conversational memory & drawing context preservation across prompts | struct_agent |
| Workflow state machine (7 stages, transition enforcement) | struct_agent |
| Agent tool layer (18+ tools, structured `ToolResult`) | struct_agent |
| Automated solver selection (`auto`, `fem2d`, `fem3d`) | struct_agent |
| Deterministic demo orchestrator (`StructAgent`) | struct_agent |
| Autonomous cognitive LLM orchestration wrapper (`AgentRunner`) | struct_agent |
| Zero-dependency native HTTP client for OpenAI/Ollama API | struct_agent |
| Multi-provider LiteLLM adapter (Claude, Gemini, OpenAI, etc.) | struct_agent |
| Granular event streaming interface (`ThoughtEvent`, `ToolCallEvent`, `StateUpdateEvent`, etc.) | struct_agent |
| Grounded system prompt & 18+ tool schema function signatures | struct_agent |
| End-to-end pipeline, dynamics, vision compiler & LLM mock tests | struct_agent |

---

## Future Evolution & Gaps

The cognitive LLM wrapper and multimodal drawing engine are fully functional via `AgentRunner`! The remaining ecosystem roadmap items are:

| Feature / Integration | Description & Impact | Status |
|---|---|---|
| **StructStudio Desktop GUI** | Full-featured PySide6/PyVista desktop studio (`struct_gui`) consuming `AgentRunner.run_stream()` events with 3D CAD modeling, dynamic modal animations, drawing uploads, and real-time viewport synchronization | ✅ Available (`struct_gui`) |
| **Nonlinear dynamic analysis** | Material and geometric nonlinearity, plastic hinges, and inelastic time-history analysis | In Design |

---

## License

MIT License.
