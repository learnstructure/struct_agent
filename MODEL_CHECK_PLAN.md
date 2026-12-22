# Model checker and model queries on the open SAP2000 or ETABS model

Plan for `ROADMAP.md` §1c **Stage 1**. Written 27 November 2026. Status: Stage 1 complete (29 November 2026).

## 1. Goal

An engineer has a model open in SAP2000 27 or ETABS 23. The ecosystem attaches to the running program, reads the
model, and returns:

- **findings:** modeling errors, each with its severity, the SAP2000/ETABS objects it concerns, the clause or reason,
  and a short explanation;
- **a "not checked" list:** everything that could not be read or checked, each with its reason;
- **answers to read-only questions** about the model (sections and where they are used, load patterns and their
  totals by story, cases, combinations, mass source, materials);
- **a report** (Markdown and HTML) of all of the above.

The checker is deterministic and needs no language model. The agent tools call it; the LLM only plans and reports.
This is the engine of the assistant. The windows (`struct_gui` Phase A), the MCP server, and the plugins come later.

## 2. Rules

1. **A real model is never refused** (`ROADMAP.md` §1c). The checker reads what it can and lists the rest as "not
   checked: reason". Only a model that cannot be read at all (no joints, units the program does not report) gives a
   report that says so, with the reason.
2. **One reading path.** The checker reads through the existing live sessions (`BaseLiveSession.attach`,
   `read_model`) with `allow_partial_import=True`. This flag gets one meaning everywhere: *every* item that cannot be
   imported is dropped and listed with its reason, never raised. The strict path (`allow_partial_import=False`) is
   unchanged, because the solvers and the verification rely on it.
3. **The program's model is not changed.** Stage 1 reads only. It may change the selection in the program (later, for
   the GUI). It never saves, closes, or edits the user's model, and it never closes the program.
4. **Object names are the program's names.** The readers already keep CSI names as `struct_core` IDs. Every finding
   names the objects as the engineer sees them (joint, frame, area, load pattern, case, combination, mass source).
5. **No assumed engineering values.** A check that needs a value the model does not give (for example S_DS for the
   vertical seismic term) is listed as "not checked: S_DS is not stated in the model", not run with a default. A
   tolerance or threshold is a visible parameter with a user-approved default, reported in the output (Q1).
6. **Clauses from the code text.** Every clause a finding cites is checked against `references/standards`
   (ASCE 7-22, ACI 318-25), with the page in the code comment.
7. **Reuse.** Use the existing functions named in §4 before writing new ones.
8. **No finding from missing data.** A check runs only on data that were read completely for its purpose. If an
   object type it depends on was dropped (for example slabs for "joints with no element", or area loads and slab mass
   for the mass source), the check is "not checked" with that reason, or it runs only on the part that the dropped
   data cannot affect, and says so. A false finding costs the engineer's trust more than a missing one.

## 3. Where the code goes

| Part | Package | Contents |
|---|---|---|
| Schemas | `struct_core` (new module `struct_core/model_check.py`, exported) | `ModelReadReport` (program, version, model file, units, read time, dropped items, read messages, the program labels of the objects, and the program inventory of §3.1), `ModelCheckFinding` (check ID, severity `error`/`warning`/`info`, objects as (kind, ID) pairs shown with their program labels, clause, message), `NotChecked` (item or check, the objects as (kind, ID) pairs, reason), `ModelCheckReport` (the read report, findings, not checked) |
| Reading that never refuses | `struct_link` readers and live sessions | the `allow_partial_import=True` meaning of Rule 2; attach to a running instance by program and optional process ID |
| Checks, queries, report writer | `struct_agent` (package folder `struct_agent/model_check/`: since M3c one module per group of checks, `joints.py`, `loads.py`, `mass.py`, `combinations.py`, `stiffness.py`, with shared helpers in `common.py`, the registry in `registry.py`, the code gate in `codes.py`, and `queries.py`, `report.py`, `names.py`) | one function per check: `(project, read_report) -> (findings, not_checked)`; a registry of checks; Markdown and HTML writers |
| Agent tools | `struct_agent/tools/model_check.py`, schemas in `llm/schemas.py` | `import_open_model`, `check_model`, `describe_model`, `export_model_check_report` (§5) |

The schemas live in `struct_core` because the GUI, the agent, and later the MCP server read them.

### 3.1 The model and the program inventory

The imported `struct_core` model holds only what was imported correctly, so that an analysis of it is never wrong
without notice. A dropped item is not kept as an empty or partial object (for example an auto seismic pattern without
its loads), because an analysis would then use it as if it were complete.

What the program contains is recorded separately in `ModelReadReport.inventory`, read from the same tables and
`.e2k` lines, whether or not it could be imported: load patterns (name, program type, self-weight multiplier, auto
load and its code), analysis cases (name, type, and for response spectrum cases the function and its type),
combinations (name, type, terms), mass sources as the program states them (elements, added masses, loads and
multipliers), and diaphragms (name, rigid or semi-rigid, and whether they are assigned to joints or areas). The
checks read the inventory for these facts and the model for geometry, loads, and properties.

### 3.2 Object names in findings

IDs stay as they are: SAP2000 names, and ETABS unique names in the live read. ETABS engineers know objects by label
and story, so `ModelReadReport` keeps the label and story of every ETABS joint, frame, and area
(`PointObj.GetLabelFromName` and its frame and area counterparts), and findings show both, for example "C5 at Story3
(unique name 123)". The offline `.e2k` reader keeps the same labels; its numbering of joints is only for tests.

## 4. Checks of Stage 1

Each check has an ID, the data it needs, the function it reuses, and the clause or reason. A check whose data were
not read is listed as "not checked" with that reason.

| ID | Check | Severity | Reuse | Basis |
|---|---|---|---|---|
| MC01 | Model integrity: duplicate IDs, references to missing objects, zero-length elements | error | `struct_core` `validate_structural_model(model, raise_error=False)` | consistency |
| MC02 | Coincident joints that are not connected to each other (two joints within the tolerance of Q1) | warning | new; spatial grid or sort | modeling error (members meant to meet do not) |
| MC03 | Joints with no element, no support, and no mass | warning | new | modeling error |
| MC04 | No restrained joint, or restraints that leave the model free in a global direction | error | new (restraint count per DOF); the full mechanism check is a later item | stability |
| MC05 | Self-weight: no load pattern carries self-weight, or more than one does (counted twice) | error if twice, warning if none | the self-weight multipliers of the program inventory (`ProgramLoadPattern.self_weight_multiplier`; `mapping.self_weight_pattern_ids` until core step C15b) | ASCE 7-22 §2.3 dead load D |
| MC06 | Mass source counts element mass twice (element self-mass on and a self-weight pattern in the mass source), or omits the dead patterns of the seismic weight | error / warning | the rule found in accidental torsion M4 (CSI Analysis Reference Manual §17.21.1; since core step C15b `mapping.imported_element_mass`, which also decides when a reader drops such a source), `struct_load` `calculate_mass_source` | ASCE 7-22 §12.7.2 |
| MC07 | Load patterns without a recognized load type (design type) | warning | `load_type_from_csi`, `classify_load_pattern` | needed by MC08 |
| MC08 | Combinations: those of ASCE 7-22 §2.3.1 (and §2.3.6 for seismic patterns) that are missing, compared by load type and factor | warning | `struct_load` `generate_asce7_combinations` | ASCE 7-22 §2.3.1, §2.3.6, §12.4.2 (verify) |
| MC09 | Concrete frames with gross stiffness in a model with lateral load patterns | warning | element `stiffness_modifiers` | ASCE 7-22 §12.7.3, ACI 318-25 §6.6.3.1.1 (verify) |
| MC10 | Rigid diaphragm assumption: reuse the existing §12.3.1.2 checker where its inputs were read | warning | the §12.3.1.2 checker in `struct_agent` (grep for it) | ASCE 7-22 §12.3.1.2 |

Not in Stage 1 (updated 29 November 2026):
- the response spectrum scaled to the ELF base shear (ASCE 7-22 §12.9.1.4), drifts, torsional irregularity, and
  stability: they need the program's results and are the Stage 2 checks RC02–RC05 (`RESULTS_QUESTIONS_PLAN.md`);
- P-Δ settings: read since Stage 2 R2b, where RC05 uses them;
- load totals against the pressures shown in the program: area loads are read since M1b, and `describe_model`
  topic `load_patterns` gives the totals by story, but no check compares them with the stated pressures (open);
- every object type the readers drop (for example rigid-zone offsets) is listed in the report as a dropped item,
  and the checks it affects are "not checked" by Rule 8.

MC08 needs S_DS for the vertical seismic term and ρ for E (§12.4.2). If the model does not state them (for example in
an auto seismic pattern), MC08 checks the structure of the combinations (which load types appear with which signs)
and lists the factor check as "not checked: S_DS (or ρ) is not stated in the model".

## 5. Agent tools

| Tool | What it does |
|---|---|
| `import_open_model(program, process_id=None)` | attaches to the running SAP2000 or ETABS (the only instance, or the one with `process_id`), reads the model with Rule 2, returns the project and the read report (dropped items, messages). Detaches without closing anything. |
| `check_model(project, checks=None)` | runs all checks (or the listed IDs) and returns a `ModelCheckReport` summary: counts by severity, the findings, and the "not checked" list |
| `describe_model(project, topic)` | read-only answers; `topic` is one of `sections`, `load_patterns`, `cases`, `combinations`, `mass_source`, `materials`, `stories`. `load_patterns` includes the total load of each pattern by story and direction |
| `export_model_check_report(project, path, format)` | writes the report as Markdown or HTML |

Tool results carry summaries and IDs, never whole models. Each tool schema states that the model in the program is
not changed.

## 6. Milestones

Each milestone ends with a report for review: files, the self-check greps of `.agents/rules/update_rule.md`, test
counts per tier, and questions. Never commit.

| M | Scope | Tests |
|---|---|---|
| **M1** | **Reading that never refuses, and the schemas.** (a) Inventory: list every `raise` in the SAP2000 and ETABS readers and live read paths that still stops a read with `allow_partial_import=True`, with file and line; read the two user models of §7 (text exports offline, copies of the `.EDB`/`.sdb` live) and list every dropped item and message, the checks of §4 each one affects (Rule 8), and the form of their area objects (nodes per area, section types, load types). Report it before changing code. (b) Make each one drop the item and list it, except the whole-model cases of Rule 1. (c) `struct_core` schemas of §3. (d) `import_open_model` with attach by program and process ID. | Offline: one `.s2k`/`.e2k` per inventory item, read with `allow_partial_import=True` gives the dropped item and its reason; strict import still raises. Live (`--csi`): attach to an instance the test started, read, detach; the program is still running and the model unchanged. |
| **M1b** | **Area objects for checking.** Read SAP2000 and ETABS area objects with 3 or 4 joints into `ShellElement` and `ShellSection` (thickness, material, shell or membrane, thin or thick), and their uniform gravity loads into `ShellLoad`, offline and live. What `struct_core` cannot hold is dropped per object and listed (stiffness, mass, and weight modifiers; cardinal-point offsets; auto-mesh; one-way load distribution; decks; areas with more than 4 joints; non-uniform loads). Area-assigned rigid diaphragms become joint diaphragms on the areas' joints; semi-rigid diaphragms are not approximated as rigid (inventory only). The `.s2k`/`.e2k` writers refuse a model with shell elements they cannot write, with a clear error, instead of dropping them. | Offline: small `.s2k`/`.e2k` files with each area form; the two user models read with their slabs, loads, and (SAP2000) self-weight and mass from the slabs. Live: one SAP2000 and one ETABS model with slabs, read and compared with the offline read. |
| **M2** | **Checks MC01–MC06** and the check registry. | Offline, per check: a small `struct_core` model with the error built in gives exactly that finding with the right objects; the same model without the error gives none. |
| **M3** | **Structured dropped items first, then checks MC07–MC10**, with every clause verified in `references/standards` (page cited). (a) Each dropped item in `ModelReadReport` carries a `kind` from a closed set (joint, frame, area, restraint, joint mass, frame mesh, area mesh, area property, frame property, material, section, load pattern, load, analysis case, combination, mass source, diaphragm, design data), the object IDs, and the reason, set at the place where the reader drops it (a required argument of `_refuse_or_drop` and its helpers, no default). A whole table that is not read gets the kind of the objects it holds. The checks use the kinds instead of matching text. (b) MC06: floor live load in the mass source of a model without storage patterns is `info`, not `warning` (§12.7.2 Item 1 requires it only in storage areas; including it raises W and the base shear, which engineers often do on purpose). (c) MC07–MC10. | As M2. For MC08: a model with all §2.3.1 combinations gives no finding; removing one gives that finding. |
| **M3c** | **Cleanup, no behaviour change** (rules 13 and 14 of `update_rule.md`, added 28 November 2026). Split `model_check/checks.py` (about 2,400 lines; `check_mc08` and `check_mc06` over 340 lines each) into modules by responsibility, with the Rule 8 helpers in one module. `struct_core` validation returns structured issues (kind, object IDs, message), so the MC01 message parser is deleted. The readers classify unread tables with an explicit map of the table names they know; an unknown table is `unclassified` and reported, never put in a harmless kind. | The findings and not-checked entries on both user models, and every test, are identical before and after. A test that every table name in the user models and the test fixtures is classified. |
| **M4** | **Queries, report, tools, documentation, live acceptance.** `describe_model`, `export_model_check_report`, the tool schemas, one system-prompt line on when to use the checker, README and CHANGELOG entries, `ROADMAP.md` §1c Stage 1 marked done. | Offline: queries and report on a known model (totals by story equal to a hand sum). Live acceptance (`--csi`) in SAP2000 27 and ETABS 23 on test models with seeded errors (§7). |
| **M4b** | **Readable report** (29 November 2026; presentation and message text only). Object lists show their count and at most `OBJECT_LIST_LIMIT` (10) names, with the full lists in an appendix. Every object is named through `ModelReadReport.format_object` (§3.2). Messages are built from structured data, with no Python list or dict syntax. Not-checked entries with the same item and reason are one row. Findings are ordered by severity, check ID, and the natural order of the first object's name. Dropped-item reasons are written for the engineer, and internal remedies stay in the read messages. | No line over 400 characters for a model with 300 flagged frames; no Python syntax in any message; ETABS labels in findings and not-checked entries; grouped rows; natural order; the appendix holds every object. Findings and not-checked counts of both user models unchanged. |
| **M4c** | **Program names and mesh joints** (29 November 2026). ETABS objects are named by label, story, and the program's unique name (`ProgramObjectLabel.unique_name`), never by the `struct_core` ID. The readers record the joints that frame auto-meshing creates (`frame_mesh_joints`), and MC03 reads them instead of matching text. Dropped items are grouped by kind and reason in the report. | Offline and live: unique names in findings; a joint on an auto-meshed frame gives no MC03 finding; findings of both user models unchanged except the corrected MC03 entry. |

## 7. Acceptance models

Expected findings come from errors put in on purpose, never from the code under test (rule 7 of `update_rule.md`).

**The user's models** in `references/csi_models/` (added 27 November 2026; the root is not under git, so they are
never copied into a package, and the originals are never opened in the programs: copy them to a scratch folder
first):

| Model | Files | Contents (from a first offline read, 27 November 2026) |
|---|---|---|
| ETABS 23.3.2 | `etabs/course_project.EDB`, text export `course_project.$et` (an `.e2k`) | 10 stories, 370 joints, 602 frames, slabs; patterns Dead (self-weight), Live, three Super Dead, EQx/EQy (ASCE 7-16 auto seismic with ±5% eccentricity); RSA cases RS-x/RS-y with an ASCE 7-16 spectrum function; semi-rigid diaphragms D1–D10 assigned to areas; **no load combinations** |
| SAP2000 | `sap2000/demo_building.sdb`, text export `demo_building.$2k` (an `.s2k`) | 144 joints, 310 frames, area objects with uniform area loads; 6 patterns, 16 combinations, 3 analysis cases |

Today both are refused by strict import (ETABS: the ASCE 7-16 spectrum function; SAP2000: the uniform area loads)
and read with `allow_partial_import=True`, which drops: ETABS: area connectivity and shell loads, the area-assigned
diaphragms, frame insertion-point offsets, frame and area auto-meshing, the two RSA cases, and the two ASCE 7-16
auto seismic patterns; SAP2000: area connectivity, sections, design procedures, uniform loads, and auto-mesh
assignments. Under Rule 8, area objects must be read (at least their connectivity, section, and uniform loads)
before the joint, load, and mass checks can run on these models. M1 decides how, from its inventory.

These two models are used for the M1 inventory and for the acceptance run of M4. Their findings are reviewed by
the user, not asserted in tests. The asserted tests use the seeded models below.

- **Seeded models**, built in each program by raw API calls in the test fixture (not by the ecosystem's writers): a
  two-story frame with (1) a joint that duplicates another without connecting, (2) a joint with no element,
  (3) self-weight in two dead patterns, (4) a mass source with element mass on and the self-weight pattern included,
  (5) a missing §2.3.1 combination, (6) gross stiffness with a lateral pattern. Expected: exactly these six findings
  (with their objects), and nothing else except "not checked" items.
- **A clean version** of the same model: no findings.
## 8. Decisions

- **Q1. Tolerance of coincident joints (MC02)** (approved 27 November 2026): a parameter `coincident_tolerance` with
  default 0.001 m (1 mm), converted to the model's units, defined once in `struct_agent/defaults.py` and reported in
  the output.
- **Q2. Report format** (approved 27 November 2026): Markdown and HTML.
- **D1. Inventory decisions** (M1 step 1 review, 27 November 2026):
  - All 37 proposals of the inventory table are accepted: item errors are dropped and listed under
    `allow_partial_import=True`; missing units, a story without height, an unreadable table list, an unsaved
    attached ETABS model (the engineer saves it first; the checker never saves it), and connection failures are
    whole-model cases.
  - Mass source mapping. `struct_core` counts element self-mass only through `include_element_mass`, so the readers
    map the program's "elements off, self-weight pattern × 1" to `include_element_mass=True`. This keeps the mass
    right, but it must be reported, and a self-weight pattern with a multiplier other than 1 cannot be represented:
    it is refused under strict import and dropped and listed under partial import. MC06 judges the mass source from
    the inventory (as the program states it), not from the mapped `MassSource`.
  - Silent substitutions found by the inventory: a load on an undefined pattern is an item error (the load is
    dropped and listed; no pattern is made up); a non-coplanar diaphragm with `Axis=Auto` is an item error; a line
    that cannot be split into tokens is an item error. A program default used for an omitted key (`MSSSRC1`,
    `GLOBAL`, the diaphragm type, `LoadSF = 1`, a blank design type) is allowed only as the program's own default,
    and it is reported in the messages.
  - ASCE 7-16 auto seismic loads and spectrum functions are not computed: the ecosystem implements ASCE 7-22, and the
    ASCE 7-16 site coefficients are not in `references/`. They appear in the inventory and as "not checked".
