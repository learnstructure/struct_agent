# Results questions on the open SAP2000 or ETABS model

Plan for `ROADMAP.md` §1c **Stage 2**. Written 29 November 2026. Status: Stage 2 complete (R1, R2, R2b, R3, and R4, 29 November 2026). It builds on Stage 1
(`MODEL_CHECK_PLAN.md`), whose rules all apply here.

## 1. Goal

The engineer has analysed (and perhaps designed) the model in SAP2000 27 or ETABS 23. The ecosystem attaches to the
running program, reads the results the program has, and returns:

- **results checks:** deterministic findings on the program's results, each with the objects, the clause, and the
  numbers (demand, limit, ratio), and where a fix is a number, that number (for example the scale factor that brings
  the response spectrum base shear up to the ELF base shear);
- **answers to results questions** (case status, base reactions, modal periods and mass participation, story drifts,
  governing and failing design members), with program labels;
- the same report as Stage 1, with a results part.

A suggested change is only text in Stage 2. Applying it is Stage 3 (edits with confirmation).

## 2. Rules (in addition to those of `MODEL_CHECK_PLAN.md` §2)

1. **Results are read, never produced.** The assistant never runs an analysis or a design, never unlocks the model,
   and never deletes results. A case that has not been run, or a design that has not been run, gives "not checked:
   case 'RS-x' has not been run in the program" (from `Analyze.GetCaseStatus` and the design status calls).
2. **The program's numbers are the data.** Base shears, drifts, periods, and design ratios come from the program's
   results. The ecosystem computes only what the program does not report (for example story drifts in SAP2000,
   which has no stories, from the joint displacements at the story levels), with the functions named in §4.
3. **Seismic values as the model states them.** R, Cd, Ie, Ω0, the period used, and the seismic design category come
   from the inventory (auto seismic definitions, design preferences), never assumed. A check that needs a value the
   model does not state is "not checked" with the reason.
4. **Results belong to the model that was read.** CSI deletes the results when the model is unlocked and changed.
   Verify this in the API documentation; if it holds, finished case status means current results, and the read
   report records the lock state and the read time.
   Verified 29 November 2026 (decision A, approved by the user): the API pages are silent; the program manuals state
   that the lock prevents changes that would invalidate the results (SAP2000 27 Getting Started p. 4-26, ETABS 23
   User's Guide p. 11-4), and Model-Alive analysis keeps results on an unlocked model. Results are therefore read
   only from a locked model; on an unlocked model every case and combination is "not read: the model is unlocked".

## 3. Where the code goes

| Part | Package | Contents |
|---|---|---|
| Schemas | `struct_core/model_check.py` | `ResultsReadReport` (case status per case and combination, what was read, what was not and why, design status); results findings use `ModelCheckFinding` |
| Reading | `struct_link` live sessions | case status, base reactions, joint displacements at story points, modal results, ETABS story drifts (`Results.StoryDrifts`), concrete frame design summaries; reuse `pull_results` |
| Checks, queries, report | `struct_agent/model_check/` (new module `results.py`, and `results_queries.py`) | checks RC01–RC06, the results topics, the results part of the report |
| Agent tools | `struct_agent/tools/model_check.py` | `import_open_results`, `check_results`, `describe_results` (§5) |

## 4. Results checks

| ID | Check | Severity | Reuse | Basis (verify in the code text) |
|---|---|---|---|---|
| RC01 | Modal mass participation below 90% in a horizontal direction for the modes the model has | warning | modal results of `pull_results` | ASCE 7-22 §12.9.1.1 |
| RC02 | Response spectrum base shear V_t below the ELF base shear V in a direction; the finding gives V, V_t, the period basis of V (C_u·T_a cap), and the factor V/V_t | warning | base reactions of the RSA case and of the auto seismic pattern | §12.9.1.4.1 (100% of V) |
| RC03 | Design story drift above the allowable drift: Δ = C_d δ_xe / I_e (and §12.9.1.4.2 for RSA drifts), against Table 12.12-1, divided by ρ where §12.12.1.1 requires it | error | `struct_load` `calculate_design_story_drift`, `allowable_story_drift`, `check_story_drift_limit`; `struct_agent` `frame_stability.story_drifts` | §12.8.6, §12.9.1.4.2, §12.12.1, Table 12.12-1 |
| RC04 | Torsional irregularity Type 1a or 1b from the drifts at the story edges | warning | `struct_load` `evaluate_tir_from_edges` | §12.3.2.1, Table 12.3-1 |
| RC05 | Stability coefficient θ above θ_max | error | `struct_load` `stability_coefficient`, `max_stability_coefficient`; `drift_and_stability_checks` | §12.8.7 |
| RC06 | Concrete frame design: members that fail, or carry design errors or warnings, in the program's design results | error / warning | the programs' design summary calls (check the API names in `references/CSI_OAPI_html*`) | the program's design code, as stated in its design preferences |

Risk category for Table 12.12-1: CSI models state I_e, not the risk category. I_e maps to the risk category by ASCE
7-22 Table 1.5-2 (1.00: I or II, which share a drift column; 1.25: III; 1.50: IV); the finding says it used that
mapping. The row of Table 12.12-1 (structure type) is not stated in the model: see Q1.

## 5. Agent tools

| Tool | What it does |
|---|---|
| `import_open_results(program, process_id=None)` | attaches, reads the case status, the results of finished cases, and the design summary where design was run; stores a `ResultsReadReport` on the project; detaches without changing anything |
| `check_results(project, checks=None)` | runs RC01–RC06 (or the listed IDs) |
| `describe_results(project, topic)` | `topic`: `case_status`, `base_reactions`, `modal`, `story_drifts`, `design_summary` |

`export_model_check_report` includes the results part when results were read.

## 6. Milestones

| M | Scope | Tests |
|---|---|---|
| **R1** (done 29 November 2026) | **Reading results.** `ResultsReadReport`; case status; base reactions; joint displacements at story points; modal results; ETABS story drifts from the program and SAP2000 story drifts computed from joint displacements; `import_open_results`. | Live (`--csi`): a two-story frame built and analysed by raw API calls in the test; every value read equals the program's own table (base reactions, periods, ETABS story drifts); a case that was not run gives the not-checked entry. |
| **R2** (done 29 November 2026) | **Seismic inventory and checks RC01–RC03.** The inventory states the seismic values the checks need (auto seismic patterns: direction, eccentricity, R, Ω0, Cd, Ie, period option and values, S_DS, S_D1; response spectrum cases: modal case, directions, function, scale factors). One Table 12.12-1 function in `struct_load` with the four rows of the table. RC01–RC03, every clause verified in `references/standards` (page cited). | Offline per check: results built in with the problem, and without it. Live: seeded models with too few modes, an unscaled spectrum, and a drift above the limit. |
| **R2b** (done 29 November 2026) | **Checks RC04 and RC05.** Reads of the story edge drifts and the story forces that the checks need. | Offline per check, with and without the problem. Live: a seeded torsional irregularity and a story with θ above θ_max. |
| **R3** (done 29 November 2026) | **Design results and RC06.** Read the concrete frame design summary of both programs (only when design was run). | Live: a model designed in the test fixture with one member that fails; RC06 names it with the program's message. |
| **R4** (done 29 November 2026) | **Queries, report, tools, documentation, acceptance.** `describe_results`, the results part of the report, tool schemas, one system-prompt line, README and CHANGELOG entries, `ROADMAP.md` §1c Stage 2 marked done. | Offline: queries on known results. Acceptance on the user's models after the user runs the analysis (and design) on copies in the programs. |

## 7. Decisions (approved by the user on 29 November 2026)

- **Q1. Row of Table 12.12-1.** The model does not state the structure type. A parameter
  `drift_limit_structure_type` with default "all other structures" (the strictest row except the masonry rows),
  defined once in `struct_agent/defaults.py` and reported, with the other rows selectable.
- **Q2. The user's models.** For the acceptance run of R4, the user runs the analysis (and, for RC06, the concrete
  design) in the programs on copies of the models in `references/csi_models/`, because the assistant never runs
  them.
- **Q3. P_x and β of §12.8.7** (approved 29 November 2026). P_x is the vertical design load at and above the
  story per §12.8.6.1 (expected gravity load, no load factor above 1.0; Eq. 12.8-18). Program pattern types Dead
  and Super Dead count as D; Live and Reducible Live count as L_0; Roof Live is not included. Each mapping is
  reported. β = 1.0 (permitted as conservative by Eq. 12.8-19, and not less than 1.25/Ω0) is a reported default
  in `struct_agent/defaults.py`.
- **Q4. Codes the checks apply** (approved 29 November 2026; applies to Stage 1 and Stage 2). The ecosystem checks
  ASCE 7-22 and, for concrete, ACI 318-19 and ACI 318-25. A check that applies a code limit runs only where the
  values it uses come from a supported code. Where the model states another code (for example an ASCE 7-16 auto
  seismic pattern or spectrum, or ACI 318-14), the check is "not checked" with the stated code. Where the model
  states no code, the check runs against ASCE 7-22 (or ACI 318-25) and the finding says so. Results such as
  drifts, base reactions, and periods are read and reported whatever the code. Checks that use no code (joints,
  stability, connectivity) always run.
