# Changelog

All notable changes to `struct_agent` are recorded in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/). The code of the paper is the git tag `v2.1-paper`.

## [Unreleased]

### Changed — C40f (D26), 24 December 2026 (stations at the member loads, footings under a response spectrum)

- **Response spectrum and time history results have the stations of the static results**, with one at every member load. The tools have no new parameter.
- **Stamps: the loads are no longer a part of what all analyses share.** The part `loads` holds the loads that a run reads, and the part `stations` the stations of the member
  forces. A new magnitude of a load stales the results of its own pattern (`loads_changed`); before, it staled every result. A member load that is added, moved or removed
  stales every result with member forces (`load_positions_changed`), but no modal result. The design still depends on the whole model. Results of earlier versions
  are stale: run them again.
- The refusal of `run_design` and `inspect_analysis_results` states why a result is stale. `RequiredAnalysis.reason` holds it.
- **The service combinations with -E give the footings their least axial load.** The hand-made result `..._least_axial` is removed. Both have the same vertical reactions.
- **`run_time_history` of a 3D model holds the response to the ground motion alone** (found in the review). Before, the loads of all patterns acted too, suddenly at the
  start: a column of a test frame had 336 kN under a ground motion of 1e-9 g. 2D models were right.
- Combinations pass the vertical axis of the model to `superpose_results`, so -E no longer reduces the horizontal reaction fy of 3D models.
- Designs change as listed in the changelog of `aci318`.
- Tests: `tests/test_c40f.py`.

### Changed — C40e (D26), 24 December 2026 (unstable models, top bars of divided spans)

- **Every tool that runs an analysis refuses an unstable model** with the new error type `unstable_model`. The message names the joint and the direction, and no
  result is stored. A missing mass keeps its own error, and an unstable model no longer suggests one. The tool descriptions and the prompt name the
  error type.
- Designs change as listed in the changelog of `aci318`: the top bars and the check ln ≥ 4d of a span with several elements are those of the
  undivided beam.
- Tests: `tests/test_c40e.py`.

### Changed — C40d (D26), 23 December 2026

- `run_design` gives the current first-order result of every gravity load pattern, now also of fluid patterns, to `aci318` once, for the
  capacity shear and for the deflections of beams. A missing or stale result is refused with the name of the pattern, also where the pattern is
  in no selected combination. No tool or parameter changes.
- Designs change as listed in the changelog of `aci318`: the capacity shear of beams over the clear span between supports, one number of bottom bars per
  span, and Ktr along all bars of 80 ksi or more.

### Changed — C40c (D26), 23 December 2026

- Designs change as listed in the changelog of `aci318`: `run_design` reports the limit state `transverse_spacing` also for beams, and the bar
  schedule lists the crossties of beams. No tool or parameter changes.

### Changed — C40b Part 0 (D26), 23 December 2026 (S_1 required)

- `set_seismic_criteria` refuses site values without `s1`, `sds`, or `sd1` with one message that names the missing ones. The tool
  schemas and the prompt say so. The parameter `s1` of a seismic definition no longer accepts null.
- `apply_seismic_loads` no longer returns the note that Eq. 12.8-7 was not evaluated, because S_1 is always known.

### Added — C40 (D26), 23 December 2026 (splitting a section, design summary per section)

- `split_section(project, *, section_id, by, stories, element_ids, new_section_id)` (`tools/section_split.py`): one section becomes
  several with the same properties, `by` `"story"`, `"beam_line"` or `"members"`. It copies the records of the applied defaults
  and changes no property of a member. It lists the new sections with their members, and the beam lines that then have more than
  one section. A refused split changes nothing. The tool is in the LLM schemas and in the MCP toolset `design`.
- `plan_section_split` gives the same split without changing the project, for a preview.
- `run_design` and `inspect_design_results` return `section_results`, one short row per section with the columns
  `section_columns`, failing sections first. The MCP server keeps both when a result exceeds its size limit.
- The prompt says to resize the section that the summary names, and to propose a split when only some of its members need the
  larger size. The model splits only when the user asked for it or agreed. `allow_resizing=False` leaves the tool out.
- Tests: `tests/test_c40.py`.

### Changed — C40 Part 0 (D26), 23 December 2026

- The governing member, ratio, limit state and remedy of `run_design` and `inspect_design_results` are those of
  `DesignResult.governing_item()` (`struct_core`), and `governing_dcr` equals the stored one.
- `bar_length_columns` has the column `length_set_by_design`.
- Designs change as listed in the changelog of `aci318`.

### Added — C39 (D26), 23 December 2026 (development lengths, hooks and lap splices)

- `set_bar_coating(project, bar_coating)` (`tools/design_bars.py`): uncoated, zinc-coated, epoxy-coated, or zinc and epoxy
  dual-coated bars. It is in the LLM schemas and in the MCP toolset `design`. A change makes designs stale, never analysis
  results. `defaults.BAR_COATING` (`"uncoated"`): `run_design` reports it when no coating is stated and does not store it.
- `run_design` returns `data["bar_coating"]` and checks the limit states `development` and `lap_splice` (`aci318`).
- `inspect_design_results` returns `bar_coating` and the `bar_lengths` of every member (columns: `bar_length_columns`).
- `inspect_detailing_results` returns the `anchorage` of the members named in `element_ids` (columns: `anchorage_columns`).
  Without `element_ids` it says how to list it: the entries of 50 members exceed the size limit of a tool result.

### Changed — C39

- Designs change: longer additional top bars, other bar sizes where a hook or a splice does not fit, thicker footings, and
  more bar weight from hooks, laps and the column bars in footings (changelog of `aci318`).
- `generate_drawings` shows the calculated lengths and refuses a member without them by name (`struct_draw`).
- Tests: `tests/test_c39.py`.

### Fixed — C38 Part 0 (D26), 23 December 2026 (cantilever on a girder)

- `run_design`: the deflection limits of a cantilever on a girder without a column use the clear projection from the face
  of the girder (`aci318`). Limits become smaller.

### Changed — C38 (D26), 23 December 2026 (top bars of special moment frames, grade of the reinforcement)

- `run_design`: additional top bars of special moment frame beams become longer, because the moments of a beam that yields at
  both column faces also set their cutoff. The notes of the design name the governing diagram. Rules by grade treat
  420 MPa as Grade 60 and a steel between two grades as the higher one.
- `inspect_detailing_results`: `beam_bars` have `start_cutoff` and `end_cutoff` for these bars.
- Tests: `tests/test_c38.py`.

### Fixed — C37b Part 0 (D26), 23 December 2026 (partitions in the deflection check)

- `run_design` no longer needs a result of a partition pattern for the beam deflections, and the pattern is no longer a
  load of the check: it is seismic mass only (ASCE 7-22 §12.7.2). Deflections of models with a partition pattern
  become smaller. The texts of `sustained_live_fraction` say that the share includes the permanent partitions in the
  live load.

### Added — C37b (D26), 23 December 2026 (beam moments at the supports)

- `set_beam_support_moment(project, beam_support_moment)` (`tools/design_beams.py`): the beam moments at the joint centers
  or at the faces of the supports (ACI 318-25 §9.4.2.1). It is in the LLM schemas and in the MCP toolset `design`. A
  change makes designs stale, never analysis results.
- `defaults.BEAM_SUPPORT_MOMENT` (`"joint_center"`): `run_design` reports it when no option is stated and does not store it
  in the preferences.
- `run_design` returns `data["beam_support_moment"]`. `inspect_design_results` returns the option and the column
  `joint_distance` of the flexure rows.
- Shear, torsion, joint shear, columns and the service moments of the deflections do not depend on the option.
- Clear spans of beams change for some columns (changelog of `aci318`).
- Tests: `tests/test_c37b.py`.

### Added — C37 (D26 stage 3), 22 December 2026 (beam deflections in the design)

- `run_design` checks the deflection of every beam span (ACI 318-25 §24.2) with the current first-order results of the
  gravity load patterns, and reports it in `data["deflection"]`. `inspect_design_results` adds `deflection` to each beam,
  with `deflection_columns`.
- `set_deflection_preferences(project, *, deflection_category, sustained_live_fraction, attachment_months)`: the three
  inputs of the check. It is in the LLM schemas and in the MCP toolset `design`. A change makes designs stale, never
  analysis results.
- `defaults.DEFLECTION_CATEGORY` (nonstructural elements likely to be damaged, ℓ/480) and
  `defaults.SUSTAINED_LIVE_FRACTION` (1.0). `run_design` reports them in `defaults_applied` when no value is stated, and
  does not store them in the preferences.

### Changed — C37, 22 December 2026

- `run_design` needs current results of all gravity load patterns, also of those outside the selected combinations. A
  missing or stale one is refused by name with the analysis to run.
- `static_sources` of `tools/combination_evaluation.py` is public.
- Tests: `tests/test_c37.py`; `tests/test_c20_foundations.py` now leaves out only results that the design does not need.

### Fixed — C36b, 22 December 2026 (A_x, T_L, refusal texts)

- `recompute_generated_loads` rebuilds an eccentric ELF pattern with its stored `ax_by_diaphragm` (ASCE 7-22 §12.8.4.3),
  not with A_x = 1.0. A run writes loads only, never the definition of a pattern. A stored map that does not fit the
  rigid diaphragms of the model is refused, with the pattern and the diaphragms named.
- `define_response_spectrum_function` can define a function without T_L when the criteria hold one:
  `parameters={"tl": None}` states no T_L, and an omitted `tl` is filled from the criteria.
- Refusal texts for the engineer, without class names, field paths or tool names: a modal case without a mass source,
  `apply_seismic_loads` without a mass source, and `seismic_definition_differs`. The last one writes "C_d = 4.5
  (criteria 5.5)".
- `struct_agent/__init__.py` imports `recompute_generated_loads`, which `__all__` lists.

### Changed — C36b, 22 December 2026

- `define_response_spectrum_function(..., parameters=None, points=None, damping_ratio=None)`: `parameters` (`sds`, `sd1`,
  `tl`) replaces the arguments `sds`, `sd1` and `tl`, as in `apply_seismic_loads`. The LLM and MCP schemas follow.
- `AgentError.suggested_tool`: the tool that removes the cause of a refusal, for the agent.
- ELF and wind numbers in tool data have six significant digits (`tools/base.py` `rounded_copy`), because `struct_load`
  no longer rounds them. The project and its results keep full precision.
- Tests: `tests/test_c36b.py`; A_x > 1 and changed diaphragms in `tests/test_generated_loads.py`; every name of `__all__`
  in `tests/test_tool_contracts.py`. Expected ELF values are worked again without rounding, by hand or with the archived
  solver.

### Changed — C36, 22 December 2026 (beam top and bottom reinforcement)

- `run_design` returns `not_checked`: the provisions the design does not cover (development, anchorage and splices of
  the beam bars, slab bars in the effective flange). The summary of `inspect_design_results` has it too.
- `inspect_design_results`: each beam has `flexure` rows with the top and bottom steel at its start, in its span and
  at its end. `flexure_columns` names the columns.
- `inspect_detailing_results`: each beam has `beam_bars`, its bars in both faces with their start and end positions.
- `evaluate_combination` keeps the opposite spectral branch of each combination in
  `ElementResult.reversed_spectral_forces` (struct_core). Columns magnified per ACI 318-25 §6.6.4.5 drop it, because
  the member magnifier is computed for one branch.
- Tool descriptions, the design prompt and the README state the new outputs and that `not_checked` is never a pass.
- Tests: `tests/test_c36.py`. The archived DCR of `tests/test_c28.py` changes from 0.9982 to 0.9951, because the
  strength of a beam section now counts its compression bars.

### Added — D27 M11, 22 December 2026 (tools for the seismic definitions of the studio)

- `fill_seismic_definition_from_criteria(definition_kind, definition_id)`: replaces the seismic parameters of one ELF
  pattern, two-period spectrum function, or design-level response spectrum case with those of
  `Project.seismic_criteria` and keeps its other settings. An ELF pattern's story forces and eccentric patterns are
  recomputed in place (`generated_loads.redefine_elf_parameters`). The warning of `set_seismic_criteria` and the
  refusal `seismic_definition_differs` name the tool.
- `delete_response_spectrum_function(function_id)`: refused while a response spectrum case names the function, with
  the cases in `data["references"]`.
- Both are in the tool schemas, the design prompt, and the MCP `design` toolset (57 agent tools).

### Changed — D27 S3b, 22 December 2026 (generator outputs, design preferences, axis casing; schema stays 3.0.0)

- ELF run values on the results (D27 decision 10): `run_analysis` stores each recomputed ELF pattern's
  `ElfRunSummary` on the new results of the pattern and of its eccentric patterns (`attach_elf_summaries`,
  `elf_run_summary`); the previous V of the run report is the V of the stored result. `apply_seismic_loads` reports
  the numbers in `data["elf_summaries"]` (replacing `elf_records`) and stores none on the pattern. The recompute
  writes the eccentric patterns' `ax_by_diaphragm`. `GENERATOR_SOURCE` is replaced by struct_core's
  `ELF_GENERATOR_SOURCE`.
- Imported ELF patterns: the drift and stability checks use the C_d and I_e of `ElfRecord.program_values`; without
  both they stay `no_case_parameters`. The §12.9.1.4 comparison reads the program's W from `program_values`.
- Design preferences (D27 decision 11): `select_design_combinations` writes `Project.design_preferences.combination_ids`
  and returns `combination_ids`; `set_second_order_method` writes `design_preferences.second_order_method`; the
  combination evaluator, `describe_design_combinations`, `check_selected_design` and `design_fingerprint` read them;
  schemas, prompts and README updated.
- `run_design` refusal `seismic_definition_differs` names each case, field, definition value and criteria value
  ("EQ_X: cd = 4.5, criteria systems.x.cd = 5.5").
- The stamp of a stored response spectrum case hashes `diaphragm_ax` with sorted diaphragm IDs, so the same factors
  in another order leave the results current.
- `set_load_pattern_types` changes type and direction together (`LoadPattern.set_type`) and no longer returns
  `undirected_lateral_patterns`; the footing check no longer lists direction-less patterns (none can exist).
- Lower-case axes in the model tools, `define_rigid_diaphragms`, the solver choice and the create-model schema
  (`axis` enum `z`, `x`, `y`).
- Tests: `tests/test_d27_s3b.py`; tests updated for the moved fields, design preferences, lower-case axes and
  directions on lateral patterns. `tests/fixtures/equal_mass_baseline.json` regenerated by
  `scratch/d27s3b/baseline.py`.

### Changed — D27 S3a, 21 December 2026 (seismic parameters and spectrum functions; schema stays 3.0.0)

- New tool `define_response_spectrum_function(project, function_id, kind, *, sds, sd1, tl, points,
  damping_ratio)` (LLM schema, MCP `design` toolset, prompts): an ASCE 7-22 two-period function, its values not
  given filled from `Project.seismic_criteria.site` and reported, or a user function with its points and required
  damping.
- `define_response_spectrum_analysis(project, case_id, direction, function_id, *, ..., spectrum_scale=1.0,
  design=None, ...)`: the case names a function; `design` omitted fills a design block from the criteria for a
  two-period function (reported) and leaves a user-function case elastic; an object (possibly empty) makes the case
  design level, the values not given filled from the criteria. `spectrum`, `spectrum_points`, `design_level` and
  `function_name` are removed from the tool and its schema.
- `run_response_spectrum` runs a stored case from its function and design block and never reads the criteria for
  the analysis (§12.9.1.2 R/I_e and the §12.9.1.4 V from the block). Ad hoc runs are elastic (user curve, record, or
  `Sa`/`Sd`); the `spectrum` and `design_level` arguments are removed. A design-level recorded spectrum is a user
  function with a design block.
- `apply_seismic_loads(..., parameters=None)`: the ELF pattern holds its seismic parameters; the values not given
  are filled from the criteria per direction and reported as "filled from Project.seismic_criteria"
  (`data["seismic_parameters"]`). Every analysis recomputes the story forces from the pattern, never from the
  criteria.
- Staleness: the criteria part of the case stamp is removed. A static result hashes the ELF definition of its own
  pattern only (the definition with its parameters, its mass source, its period modal case); a response spectrum
  result hashes its function. Changing the criteria leaves every result current. Proof that the stamp changes are
  only these: `scratch/d27s3a/fingerprint_proof.py`.
- `set_seismic_criteria` returns `differences` (with a warning) instead of `stale_results`: the seismic definitions
  whose parameters differ from the new criteria. `run_design` refuses a design whose combinations include such a
  case (`error_type="seismic_definition_differs"`), naming each case, field, and both values. New model check MC11
  lists the same differences.
- Drift and stability of ELF and response spectrum results use C_d and I_e of the case; an imported ELF pattern
  without parameters is reported as not checked (`no_case_parameters`).
- CSI tools pass no criteria to the exchange validators. README, prompts, and the tests (`tests/rsa_helpers.py`,
  `tests/test_d27_s3a.py`, and the existing RSA and ELF tests) follow; the `equal_mass_baseline.json` fixture is
  regenerated.

### Changed — D27 S2, 21 December 2026 (names and closed sets; schema stays 3.0.0)

- Renamed tool parameters and outputs: `run_analysis(pattern_id=...)` (was `load_case_id`);
  `define_response_spectrum_analysis(..., modal_combination=...)` and `run_response_spectrum(..., modal_combination=...)`
  (was `combination`), with the output key `modal_combination`; `inspect_project` and the model summaries report
  `n_load_patterns` and `load_patterns`; the roof load tools report `pattern_ids`; mass source queries report
  `pattern_id`. Schemas, prompts, and MCP descriptions follow.
- Lower-case directions: response spectrum directions `'x'`, `'y'`, `'z'` (and `'both'` for an ad hoc run) are
  checked exactly, upper case refused; ELF, wind, mass source, §12.9.1.4 scaling, and §12.9.1.1 participation
  outputs are keyed `'x'`, `'y'` (`'z'`). Pattern IDs keep `EQ_X`, `RSX`.
- `set_load_pattern_types` no longer reports `untyped_patterns` (no pattern is untyped); `run_design` no longer
  checks for untyped patterns. The vision `GridLineDraft.direction` is `'x'` or `'y'`.
- `create_project`, `create_frame_model` and the vision compiler create every project with units
  (`defaults.UNITS` when none is stated, reported in `defaults_applied`).
- Text says "load pattern" for a pattern and "case" or "analysis case" for a case.
- Tests: `tests/test_d27_schema.py` (unit default, round trip of ELF and response spectrum projects with the S2
  names); existing tests and the `equal_mass_baseline.json` fixture use the new names; the example project files are
  regenerated by their scripts.

### Changed — D27 S1, 21 December 2026 (schema 3.0.0)

- `define_modal_analysis` requires `mass_source_id`, also in its tool schema. ELF needs a mass source ID or the stated
  §12.7.2 selection. An ad hoc modal run needs an explicit source.
- `record_seismic_analysis` is removed. Drift checks, the load tools and the spectrum tool read the seismic cases from
  the model definitions (`StructuralModel.elf_patterns()`, `analysis_cases`).
- `verify_with_csi` uses the source of each modal case and lists the cases it cannot compare. Both program preflights
  receive the project's seismic criteria. They refused valid design spectra as missing criteria.
- `create_project` without units applies and reports `defaults.UNITS` for a model object and for the empty model, as
  it already did for a model dictionary.
- Old files: the pre-D17 mass source installation on open, the old result-stamp recipes, and the fixtures
  `project_saved_before_d17.json` and `pre_c23_stamps.json` are removed. The example projects are regenerated by
  their scripts.
- `tests/test_mass_source_exchange.py`: the live round trip selects the source read back by the modal case's
  `mass_source_id`, not by list position. ETABS keeps its template `MsSrc1` when it opens an .e2k and lists it first.
  A fast test covers this order.

### Changed — C35, 21 December 2026 (D26 stage 1)

- Tagged `CodeCheckResult.limit_state` in `tools/frame_stability.py` (`"slenderness_sway"`,
  `"slenderness_buckling"`, `"slenderness_second_order_ratio"`).
- `governing_frame_summary`, `run_design`, and `inspect_design_results` now read `governing_limit_state` and
  `remedy` / `governing_remedy` strictly from the structured `struct_core` fields (no text parsing or derived
  fallback: pre-C35 stored designs without those fields report `None`). Added `limit_state` and `remedy` to
  `failing_system_checks`, `failing_footing_checks`, and per-member entries in `inspect_design_results`.
- Replaced the hardcoded remedy mapping in `llm/prompts.py` (`REFLECTION_STAGE`) with an instruction to follow
  the reported `governing_remedy`.
- Updated `run_design` and `inspect_design_results` tool schema descriptions (also served by MCP) and added
  `"governing_remedy"` to `mcp_server/output.py` `KEPT_KEYS`.
- Tests: `tests/test_limit_states_and_remedies.py`.

### Added — C34, 21 December 2026

- Regression test `tests/test_c34_no_made_up_pass.py`: a design made from detailing alone lists no member in
  `inspect_design_results` and does not pass (`aci318` no longer makes up a pass for detailing-only members). No
  code change: `governing_frame_summary`, `inspect_design_results`, `inspect_detailing_results` and
  `validate_design` already treat a member without an element design result as not designed.

### C33, 21 December 2026

- Static runs reject `analysis_case_id` and modal runs require it. Removed the demo’s static ID, `SelectedDesignCheck.primary_case_id` and the first return item of `resolve_selected_combinations`. Removed `COMBINATIONS_CHANGED` from analysis currency. Spectrum runs forward prerequisite warnings and defaults. Footing rerun advice follows stored pairs. Renamed `run_time_history(envelope_to_design)` to `envelope_member_forces` and `dynamic_design_pipeline.py` to `time_history_pipeline.py`.

### Changed — C32, 20 December 2026 (D25 stage 2)

- **Case-only analysis storage:** `run_analysis` (and `analyse_validated_model`) stores only load pattern results with per-pattern ASCE 7-22 drift/stability checks (`_attach_elf_drift_checks`, invoked only when solving all patterns); no combinations, `envelope`, `Total`, or summary key. `run_response_spectrum` stores one result per stored case ID (`RSX`, `RSY`, or ad hoc ID) with embedded `rsa_centered_result` / `rsa_static_torsion_result`, per-direction `rsa_summary`, drift/stability checks, and **always** `rsa_pattern_flexibility` (2 added solves per 3D paired run) so switching `second_order_method` never requires a rerun. `run_time_history` stores only its own result.
- **C32 correction (B1, B2, B4):** When `run_response_spectrum` will check drift and stability and any dead or live pattern result is missing, non-static-case, or stale, it first runs `run_analysis` for all load patterns (same solver and `include_shear_deformation`), stores and stamps them under their pattern IDs, reports `data["static_analysis_run_first"]`, and logs a message citing ASCE 7-22 §12.8.7 (`Px`); with no dead pattern it keeps the `missing_input` refusal. Removed live-pattern filters in `_rsa_drift_checks` and `_attach_elf_drift_checks` and removed `"no_gravity_results"`. `_select_verification_inputs` in `tools/link.py` catches `ValueError` per combination from `evaluate_combination` and records that combination in `not_compared`. `agent.py` imports `STRENGTH_ENVELOPE_ID` from `struct_load`.
- **Added `set_second_order_method(project, method)`** (exported in `__init__.py`, `tools/__init__.py`, `llm/schemas.py`, `llm/runner.py`, `llm/prompts.py`, `mcp_server/toolsets.py` as `CHANGES_PROJECT`; tool schema count 53 -> 54) with the same ACI 318-25 §6.6.3.1.1 cracked-stiffness refusal as `evaluate_combination`.
- **Consumers switched to `evaluate_combination`:** `run_design` evaluates selected `linear_add` LRFD strength combinations (excluding `envelope`), derives refusals from `RequiredAnalysis`, and records case keys in `source_analysis_stamps`. Footings (`service_result_keys`) read static patterns and stored RSA case IDs directly, expanding `paired_case_id` so the complete paired service set is preserved. `inspect_analysis_results` evaluates combination IDs on demand. `analysis_case_statuses` returns `data["combinations"]` derived from case dependencies. `verify_with_csi` (`_select_verification_inputs`) evaluates static `linear_add` combinations and excludes `envelope`, RSA, and magnified combinations from linear comparisons.
- **Cache pass-through:** `evaluate_combination` and `evaluate_combination_with_sources` accept optional keyword-only `fingerprints=None` (pure cache pass-through, matching `analysis_case_statuses`).
- **Removed public names, modules, and parameters:** `second_order` parameter from `run_analysis`, `analyse_validated_model`, `run_response_spectrum`, and `RequiredAnalysis`; module `struct_agent/tools/design_sources.py`; `_read_rsa_case`, `_apply_second_order`, `_rsa_design_envelope`, `rsa_gravity_case_id`, `_explicit_rsa_unavailable_error`, `explicit_rsa_envelope_combinations`, `envelope_criteria`, `rsa_criteria_read`, `same_dynamic_run`, `_rsa_combination_stamp_text`, `_flexibility_matches`, `_check_reconstruction_basis`, `CRITERIA_COMBINATIONS`, and obsolete test `tests/test_rsa_gravity_keys.py`.
- Tests: `tests/test_c32.py`.

### Added — C31, 20 December 2026

- Added `evaluate_combination` for static and RSA results, including envelopes, structured rerun requests and selection-independent sway. The design fingerprint includes the project method. RSA directions retain existing auxiliary flexibility for solve-free evaluation.

### Changed — C30, 20 December 2026

- Removed `design_case_refusal`, `design_analysis_basis`, `run_design(analysis_case_id)`, `analysis_case_default` and `run_response_spectrum(envelope_to_design)`. C30 still solved gravity for stability even without eligible visible RSA combinations. C32 reads current pattern results and runs static analysis first when needed.

- Design resolves all eligible visible strength combinations unless selected. The shared check reports required analyses, pairs, currency and order. Removed per-case design and internal RSA combination generation. Updated tools, prompts, examples and provenance checks.

### Fixed

- C29 (20 December 2026) — Reconstruct a single selected RSA direction using the full paired
  run for second-order sway magnification. Track all contributing sources while retaining
  only the selected combinations in the strength envelope.

### Added
- **M8 public design-selection inspection helpers (20 December 2026, Decision D23 part 2).** Added
  `DesignCombinationOption`, `UnresolvedDesignSelection`, `DesignCombinationCatalog`, `SelectedDesignCheck`,
  `describe_design_combinations(project)`, and `check_selected_design(project)` to
  `struct_agent/tools/design_selection.py` (exported in `struct_agent/__init__.py`). They classify combinations
  from structured `model.load_cases` and `model.analysis_cases` (`static`, `rsa`, `mixed`, `empty`), report
  eligibility and unresolved saved IDs (`missing`, `ineligible`, `duplicate`) without mutating the project, and
  dry-run resolve `Project.design_combinations` with zero FEM solves. No new LLM/MCP tool schema or default was
  added. Tests: `tests/test_m8_design_selection_helpers.py`.
- **C29, 20 December 2026 (Decision D23 part 1; B1–B9 corrections complete).** Clarified reset comments on
  20 December 2026. Added
  `select_design_combinations(project, *, combination_ids)` (registered in `__init__.py`, `tools/__init__.py`,
  `llm/runner.py`, `llm/schemas.py`, and `mcp_server/toolsets.py` as `CHANGES_PROJECT`; tool schema count
  52 → 53) with required `combination_ids` (`None` resets with `mode="analysis_case_default"` so `run_design`
  uses the combinations of the selected `analysis_case_id` — owner-approved B4 reset semantics; explicit lists
  must be non-empty, unique, and existing `kind="strength"`, `method="LRFD"` combinations). Tracked
  `Project.design_combinations` in `design_fingerprint` only (preserving pre-C29 stamps when `None`), so
  changing the selection invalidates designs and detailing without staling analysis results. `run_analysis`
  skips combinations referencing `ResponseSpectrumAnalysis` cases (reporting them in
  `skipped_rsa_combinations`), refuses requesting one explicitly, and attaches `story_flexibility` when
  `second_order=True`. `run_response_spectrum` superposes explicit LRFD combinations (gravity + RSA, including
  `second_order=True` with `story_flexibility` stored on `<id>_design` and each stored RSA combination) into
  `project.analysis_results[comb.id]`, expands accidental-torsion branches per D16 Item 6 (one eccentric
  direction's `±|f_d| * static_torsion[d]` per branch, never summing X and Y simultaneously) with
  collision-safe `reserved_ids` while keeping branch-keyed `combination_factors` intact and recording visible
  model combination IDs separately in `source_combination_factors` (B5), refuses unavailable explicit RSA
  combinations without falling back to internal combinations, and keeps the internal path unchanged when no
  explicit RSA combinations exist (oracle unchanged byte-for-byte).
  `tools/model_state.py` adds `same_dynamic_run`, `_rsa_combination_stamp_text`, `_flexibility_matches`, and
  `_check_reconstruction_basis` (wired into `_design_status`) so factor edits, additions, removals, same-ID
  replacements, and eligibility changes stale explicit RSA combinations and `<id>_design` with
  `combinations_changed` while keeping raw directional RSA and gravity results current (B1), and rerunning
  an originating envelope with a different analysis order, stiffness basis, flexibility, or case definition
  (or deleting it) stales reconstructed designs and detailing (B9).
  Split selection into `tools/design_sources.py` (561 lines) and `tools/design_selection.py` (444 lines),
  every function ≤ 80 lines: validates stored combination identity/provenance/branch factors/collision safety
  (B5), validates expanded torsion-branch dependencies during second-order zero-solve reconstruction (B6),
  preserves the complete paired C20 footing service set regardless of strength selection and withholds
  footings when any required service direction is missing or stale (B7), carries newly computed ACI 318-25
  §6.6.4 checks plus structured ASCE 7-22 drift checks from `checks_from_drift_report` without obsolete or
  duplicate checks (B8), records `ReconstructionBasisStamp` on both first-order and second-order
  reconstructions (B9), and resolves directional sources independently of `active_analysis_case` (B3).
  `tools/design.py` reads `source_combination_factors` first in `_recorded_combination_ids` (so `RSX_design`
  records 26 visible IDs instead of 82 internal branches) and stamps `reconstruction_basis` on both
  `DesignResult` and `DetailingResult`. `_ServiceKeys.matches_run` enforces directional provenance for C20
  footing service checks and clears `model.analysis_cases` when generating ASD service combinations.
  Tests: `tests/test_design_combinations_c29.py`, `tests/test_c29_corrections.py`, `tests/test_c29_b5_b9.py`.
- **C19, 18 December 2026.** Static envelopes, RSA cases and their design envelopes retain
  `drift_stability`. Shared ASCE 7-22 checks now run in `struct_interpret`.
- **Standard dead and live pattern ID constants in `defaults.py` (decision D18, 16 December 2026).**
  Added `DEAD_CASE_ID` (`"Dead"`) and `LIVE_CASE_ID` (`"Live"`) beside `SUPER_DEAD_CASE_ID` in `struct_agent/defaults.py`
  so the studio wizards reuse the ecosystem pattern IDs without duplicating literals. Test:
  `tests/test_schema_defaults.py::test_gravity_case_id_defaults_match_struct_load` checks both against
  `struct_load.LoadGenerator.apply_gravity_loads`.

### Changed
- **19 December 2026.** Updated the MCP plan for the C28 stiffness tool and C29 combination selection.
- **C27 bidirectional recorded-motion RSA, 0.1% `GroundMotion` gravity tolerance, `migrate_mass_source`, and `analysis_case_statuses` fixes (19 December 2026).**
  - `tools/dynamics.py` (C27): 3D recorded-motion RSA now builds `spectrum_points` inside the directional loop from
    each direction's own resolved record (`resolved_gm_by_dir[d_dir]`, `sf_by_dir[d_dir]`) instead of reusing
    `dirs_to_run[0]`. On `_frame_3d()` with `ground_motion="elcentro"` and `direction="both"`, Y base shear matches
    separate `direction="y"` (`240.0384`, not `297.2624`). Bidirectional calls refuse single-component inputs
    (record file, array, `GroundMotion`, explicit `component`, `:component`/`/component` suffix) and events lacking
    a second horizontal component (such as `elcentro_chopra`).
  - `tools/dynamics.py` (approved 18 December 2026): `_resolve_ground_motion` accepts `GroundMotion.scale_factor`
    within `0.1%` relative tolerance of model gravity (`math.isclose(..., rel_tol=1e-3, abs_tol=0.0)`) or `1.0`
    (`abs_tol=1e-12`), scaling with the model's exact gravity conversion while still refusing unit slips (e.g.
    `9.7` or `386.4` in `kN, m`, `9.81` in `kip, in`).
  - `tools/mass_sources.py`: `migrate_mass_source` returns immediately without rewriting `None` `mass_source_id`
    on `ModalAnalysis` or `LoadCase.elf_record.inputs` when `model.mass_source` is already active and registered in
    `model.mass_sources` (generated `MS_ASCE7` or user-edited). Genuine pre-D17 projects still migrate as before.
  - `tools/analysis_cases.py`: `analysis_case_statuses` deduplicates alias keys (e.g. `dynamic_envelope` pointing
    to `RSX_design`) by matching `analysis_case_id` and result value/stamps instead of Python object identity
    `id(res)`, so JSON round-trips produce identical rows with no extra ad hoc row. Distinct-content results sharing
    an `analysis_case_id` (such as pre-C8/pre-C14 stamp fixtures) remain separate rows.
  - Tests: `tests/test_core_cleanup_c27.py` (8 tests: 7 failed and 1 pre-D17 preservation test passed against
    archived `HEAD`; all 8 pass).
- **C28, 19 December 2026.** Added `apply_aci_stiffness_modifiers` to Python, the runner and the MCP design toolset.
  Analysis, RSA, generated modal periods, time history, MC09, design and CSI verification use explicit model
  properties. Removed `cracked_sections` from analysis and RSA definitions, schemas and prompts.
  Drift and second-order guidance identify incomplete reductions. Stored RSA definitions need a fresh run.
- **Generator targets (C17, D20, 17 December 2026).** Expose existing_loads and deleted_loads for all five generator tools. Register roof and area distribution schemas and handlers. Preserve other loads during ELF regeneration.
- **Self-weight multiplier (C16, 17 December 2026).** Report the numeric self-weight multiplier in project inspection and load tools. Accept it for a named pattern in `apply_self_weight`. Compute gravity totals from applied loads independently of the mass source. Load refresh and gravity totals preserve separate assignments alongside a multiplier.
- **The exchange side of D17: the mass source the engineer sees is the one SAP2000 and ETABS get, and the one an
  import gives back (core step C15b, 15 December 2026).**
  - *Export report.* `export_to_sap2000` and `export_to_etabs` write the mass sources in the one form of every writer
    (`struct_link` `mapping.csi_mass_source_forms`; the generated `MS_ASCE7` 1:1) and report it:
    `mass_sources_written` (each source as the program gets it), `mass_only_patterns` (each `<pattern>_MASS` the writer
    added for a pattern that carries the self-weight and other loads, with the pattern it copies, the sources, and the
    reason, CSI Analysis Reference Manual §17.21.1), and `messages` (the writer's notes, not reported before).
  - *`verify_with_csi`* pushes with the writers' form (`match_mass_source` is removed from `struct_link`), and
    `_verification_mass_source` no longer carries descriptions or a third branch: since C15a each case takes its
    `mass_source_id` or the active source (or is refused), so the pushed source is the model's default mass source if
    a case uses it, else the first case's source. Results unchanged (`tests/test_verify_csi_mass_source.py`).
  - *MC06* still reports a double-counted element self-mass when the reader drops that source (partial import, as
    `import_open_model` reads): a source dropped only because the ecosystem cannot count its self-mass
    (`mapping.imported_element_mass`, recomputed from the program inventory) is checked in the inventory, not listed as
    not checked. Test: `tests/test_model_check_rules.py::test_mc06_still_reports_a_double_counted_self_mass_that_the_reader_dropped`.
  - Tests: `tests/test_mass_source_exchange.py` (a studio-like model, 2D and 3D, through `.s2k` and `.e2k` and back:
    the same patterns, `Superimposed Dead` intact, the same source, total mass per direction, and periods to 1e-9; a
    `Dead` with an extra line load, a pinned beam, and a joint mass gets a reported `Dead_MASS` and keeps its mass);
    live (`--csi`): `test_the_studio_model_round_trips_through_the_programs` in the same file (SAP2000 27 and ETABS 23:
    the push, its periods to the verification tolerance, and the written `.s2k` and `.e2k` opened, with
    `Superimposed Dead` and `MS_ASCE7` as written).
  - `tests/test_verify_csi_mass_source.py::test_live_joint_mass_and_self_weight_pattern` expected a `Dead_MASS` push
    message; since C15a `Dead` holds the self-weight alone and is not listed, so it now expects none (the live
    test was not run in C15a; found in the C15b live run).

- **The seismic mass source is defined while modeling and is visible; nothing is built at run time (core step C15a,
  decision D17, 15 December 2026).**
  - *Superimposed dead load in its own pattern.* `apply_gravity_loads` puts the superimposed dead load in the pattern
    `Superimposed Dead` (load type `super_dead`), created when absent; `Dead` keeps the member self-weight. The ID is
    the default `defaults.SUPER_DEAD_CASE_ID` (approved by the user in D17), reported in `defaults_applied` and
    `Project.defaults_applied`; the new argument `super_dead_case_id` names another target, and the ID of the dead
    pattern puts both in it. The result adds `super_dead_case_id`, `total_super_dead_load`, and `n_super_dead_loads`;
    `total_dead_load` keeps its meaning (self-weight plus superimposed dead load). The combinations factor the pattern
    as dead load D (1.4D, 1.2D, 0.9D, D of ASD at the factor of `Dead`).
  - *`MS_ASCE7` from model creation.* `create_frame_model` and `create_model_from_plan_draft` (the vision compiler)
    create the active source `MS_ASCE7` (element and added mass, the §12.7.2 patterns by load type), marked
    `generated_by="asce7_mass_source"` (new module `tools/mass_sources.py`). The tools that add, remove, retype, or
    load patterns (`apply_gravity_loads`, `apply_seismic_loads`, `apply_wind_loads`, `apply_roof_loads`,
    `distribute_area_loads`, `apply_self_weight`, `set_load_pattern_types`) rebuild it through one decorator,
    `keeps_generated_mass_source`, and report each rebuild in `messages` and `mass_source_updates` ("Mass source
    MS_ASCE7 updated: Superimposed Dead added ×1.0; PartitionWeight added ×1.0."), with the builder's notes and one
    line per dead pattern that carries the self-weight and other loads. `define_mass_source` on `MS_ASCE7` (or another
    source made active) makes it the engineer's, reported once; `define_mass_source(asce7_auto=True)` (its `name` now
    defaults to `MS_ASCE7` with `asce7_auto`, else `Default`) makes it generated again, and its result says
    `generated`.
  - *No run-time source.* `resolve_dynamic_mass_source` no longer builds the automatic §12.7.2 source: a modal case
    without `mass_source_id` uses the active source, and a run without one is refused with a message that names
    `define_mass_source(asce7_auto=True)`. Every caller follows: `run_analysis` (modal), `run_response_spectrum`
    (modes and the §12.9.1.4 W), `run_time_history`, the ELF W (`generated_loads.elf_mass_source`: the named source,
    else the §12.7.2 selection that the pattern lists or p_f state, else the active source) in `apply_seismic_loads`,
    `recompute_generated_loads`, and the RSA comparison of ELF W, `verify_with_csi` (`_verification_mass_source`), and
    the result stamps (`model_state`; the stamp of a source excludes its generated mark, and a static run with ELF
    patterns on the active source stamps that source). A run that reads a generated source that no longer matches the
    load patterns (changed without a rebuild) is refused with the reason (`generated_source_problem`); the source built
    for that check is never used. `define_modal_analysis` loses `automatic_mass_source`; `AUTOMATIC_MASS_SOURCE` and
    `active_source_message` are removed. Tool schemas and the system prompt state the active source.
  - *Old projects.* `load_project` (and the MCP server's `open_project`) runs `migrate_mass_source`: a model without an
    active source whose modal or response spectrum cases or ELF patterns relied on the automatic source gets
    `MS_ASCE7` (generated, active); with an active source, those cases are pointed at an `MS_ASCE7` of the engineer.
    Loads are not moved; the rebuild names a dead pattern that holds the superimposed dead load with the self-weight.
  - The analysis numbers do not change: on the M6 chain frame the MODAL periods, the RSA V_t, and the ELF V and W
    equal those of the code before C15a to 1e-9 (`tests/test_generated_mass_source.py`, values recorded from a
    `git archive` copy of the earlier HEAD). Tests updated for the new pattern and source (hand-made models now define
    their source): `test_dynamics`, `test_dynamic_mass_source`, `test_modal_case`, `test_modal_results_m2` (the
    `automatic_mass_source` tests replaced), `test_mass_source_by_type`, `test_verify_csi_mass_source`, and others;
    `tests/fixtures/project_saved_before_d17.json` was saved with the earlier code.

### Fixed
- **Footing service coverage (C20, 18 December 2026).** Static design uses static patterns including ELF.
  RSA design uses the selected envelope's gravity and spectral keys. A missing or stale source withholds
  the entire footing check. The stored design and tool output identify the sources or the reason to rerun.
  A previous RSA run no longer makes a static design require seismic criteria.
- **Static checks after RSA (C18, 18 December 2026).** Cracked static runs read the retained ELF cases
  for drift and stability. Updating one ELF direction after RSA preserves the other direction.
- **Combination coverage (C26, 18 December 2026).** Static analysis and combination generation
  warn about loaded patterns outside all combinations. RSA design envelopes solve fluid cases
  and the footing service check uses those results. Automatic combinations refuse soil,
  temperature and other patterns by name. A refusal in the bearing check explains why the
  footings were not checked. Tool schemas are unchanged.
- **Recorded-motion response spectra (C25, 18 December 2026).** Both dynamic tools now use one
  record builder and unit check. In 2D and 3D, `run_response_spectrum` applies `spectrum_scale`
  and any directional design reduction to a copy of a caller's record. The result includes
  `unit_conversion` and the stamp uses the effective record. The Python and shared agent/MCP
  interfaces accept arrays in g with an explicit `dt` in seconds. Both tools reject nonpositive
  and nonfinite array time steps.
- **Time-history amplitude (C24, 18 December 2026).** `run_time_history` applies `record_scale` to
  arrays, files, events and copies of caller records. A `GroundMotion` must specify 1 or the model's
  exact gravity acceleration. The result reports `unit_conversion`, `record_scale` and their product
  `acceleration_scale_factor`. C23 stamps that product. Removed the deprecated tool keyword `scale_factor`
  and updated the prompt and shared agent and MCP schema.
- **Gravity pattern selection (C22, 18 December 2026).** ELF and RSA drift, stability, member
  magnification and RSA service result lookup use the combination generator's typed D and L terms.
  An untyped pattern is refused by ID. RSA reports the refusal before recomputing gravity loads.
- **Ad hoc analysis currency (C23, 18 December 2026).** Record the resolved run inputs in the case stamp of
  every ad hoc output. Repeating a run with other inputs makes the prior design and detailing stale.
  Earlier ad hoc stamps require a rerun. Stored cases retain their existing stamps. Refresh a time history's
  own dynamic envelope when it is repeated.
- **Design currency (C21, 17 December 2026).** `run_design` records the selected result and the service results
  used for footings on both outputs. A stale, replaced or removed source now invalidates both. Restoring the
  matching sources restores currency. Older designs need a new design run. Drawing generation checks both
  outputs and no longer substitutes the last detailing case for a missing one. A refusal names the reason
  and the analysis to repeat.
- **A change of the seismic criteria stales only the results that read them, with its own reason (core step C14,
  15 December 2026).** `model_state._fingerprint` hashed `Project.seismic_criteria` into `model_fingerprint`, the
  stamp every analysis result shares. After `set_seismic_criteria(project, r_factor_x=7.0)` on the studio's Phase 3
  chain project, `analysis_case_statuses` reported every row stale as "the model changed", MODAL included, although a
  rerun gives the same periods. The shared stamp no longer holds the criteria. Every case stamp now has one criteria
  part for what its run read: `criteria` (all values except `sources`, which no analysis reads) for a static run of a
  model with struct_load ELF patterns (`recompute_generated_loads`) and for a design-level response spectrum run (D14
  R and I_e; the design spectrum; the §12.9.1.4 V; the drift checks), stored, paired, or ad hoc;
  `combination_criteria` (S_DS, SDC, E_v policy, rho; the new `dynamics.envelope_criteria`, also used by
  `_rsa_design_envelope`) for an elastic response spectrum run that builds a design envelope; `criteria=-` for a run
  that reads none (modal, time history, static without ELF patterns, elastic without an envelope). A change gives
  the new reason `seismic_criteria_changed` ("the seismic criteria changed"). `design_fingerprint` keeps the criteria,
  so designs go stale as before. A result stamped before C14 has no criteria part: it is stale with the new reason
  `computed_before_criteria_staleness` ("computed before the seismic criteria had their own stamp; re-run") until it
  is run again, and `run_design` refuses it. `stamps_results`, `stamp_results`, and `stamp_stored_rsa_results` take
  a required `criteria_read` (`run_response_spectrum` gives `dynamics.rsa_criteria_read`; `run_analysis` and
  `run_time_history` give None). The `analysis_case_statuses` schema lists the new reasons. Benchmark and oracle
  results are unchanged. Tests: `tests/test_criteria_staleness.py` (new); `tests/test_rsa_case.py` (the D14 reason).
- **`verify_with_csi` compares each modal case with the program solving the same mass (core step C13, 14 December
  2026).** A modal case without `mass_source_id` on a model without an active mass source is solved by `run_analysis`
  with the automatic ASCE 7-22 §12.7.2 source `MS_ASCE7`. The tool pushed no such source, so SAP2000 and ETABS used
  element mass only, and the rerun did the same: the studio's small 3D frame gave T1 = 0.1396 s stored against
  0.0834 s in SAP2000. The tool now resolves the mass source of every modal case it pushes as `run_analysis` does,
  and of every response spectrum case with the source of its modal case as `run_response_spectrum` does
  (`resolve_dynamic_mass_source`; `_verification_mass_source`). It passes that `MassSource` to `struct_link` for the
  push (the program's default mass source, in the form whose program mass equals the ecosystem's) and for the rerun,
  and states it in `notes`. The programs hold one default mass source for their modal cases, so when cases resolve
  to different sources the pushed one is the model's default mass source if a case uses it, else the source of the
  first case. Each case on another source is listed in `not_compared_cases` with the reason, and is left out of the
  push and of the compared results. The export check now runs on the copy that is pushed, after this choice and
  before SAP2000 or ETABS starts. No tool schema, prompt, or default changes. Tests:
  `tests/test_verify_csi_mass_source.py` (offline, stubbed live session); live in `tests/test_link_tools.py`.

### Changed
- **`verify_with_csi` imports the public `struct_link.compare.run_ecosystem_with_loads` (core step C11, 14 December
  2026)**, which was the private `_run_ecosystem_with_loads`. Behaviour unchanged.

### Added
- **What a response spectrum run stores for the studio, and stored 100%-30% pairs (studio Phase 3 M3, 14 December
  2026).** Changes a tool schema (`research_paper/experiment_run.md`, 14 December 2026).
  - `tools/rsa_results.py` (new): `build_rsa_run_summary` and `rsa_drift_check_status`. `run_response_spectrum`
    stores `AnalysisResult.rsa_summary` (struct_core `RsaRunSummary`) on the result of `analysis_case_id` and, for a
    paired run, of `paired_case_id`: the values of its data (`elf_scaling`, `story_results`,
    `acceleration_scale_factor`, `r_factor_by_direction`, `importance_factor`, `mass_source`, `displacement_basis`)
    and why the drift checks did or did not run. A reopened project shows them without a run. The data keys are
    unchanged; `elf_scaling["directions"][d]` gains `cu` and `period_basis` (`modal`, or `cu_ta` where T > C_u T_a,
    §12.8.2).
  - `define_response_spectrum_analysis(paired_case_id=...)` (and the LLM schema): pairs the case with the stored
    orthogonal case it names (one X and one Y case, 3D models, ASCE 7-22 §12.5.1.2(a)); both cases then name each
    other. None keeps the pair of a redefined case. A paired case with other settings than its partner is stored with
    a message: the paired run refuses until they match. Pairing with a third case, the same direction, or a 2D model is
    refused. `tools/rsa_pairs.py` (new) holds the pair checks, with `validate_rsa_pair` moved from `rsa_cases.py`.
  - `run_response_spectrum`: a stored paired case runs only with `paired_case_id` naming its partner; the LLM schema
    says so.
  - `delete_analysis_case`: deleting one case of a pair leaves the other unpaired (`data["unpaired_case_id"]`).
  - Tests: `tests/test_rsa_summary_m3.py`.

### Fixed
- **A response spectrum run no longer replaces the static results of the gravity patterns (core step C12, ROADMAP
  P1, 14 December 2026).** Changes stored result keys and a tool schema (`research_paper/experiment_run.md`, 14
  December 2026).
  - `_rsa_design_envelope` solved the dead and live patterns for the `<id>_design` envelope and stored them under the
    pattern IDs (`Dead`, `Live`), replacing the results of `run_analysis` with the RSA's stiffness (cracked when the
    case is cracked) and the RSA's stamp. A static run followed by a cracked RSA run then showed the cracked `Dead`,
    `verify_with_csi` compared it, and an edit of the RSA case made `Dead` stale. The gravity cases are now solved on
    a working copy and stored under the run's own keys, `<id>_<pattern>` (`dynamics.rsa_gravity_case_id`, for example
    `RSX_Dead`), with the run's stamp, as its directional and envelope results. The pattern IDs hold only the
    results of `run_analysis`. The `<id>_design` envelope, its drift checks, and the tool output are unchanged
    (compared force by force before and after, gross and cracked, 2D and a 3D 100-30 pair).
  - `run_design`: the footing check (ASCE 7-22 §2.4 service combinations, ACI 318-25 R13.2.6.1) reads the gravity
    results of the analysis it designs (`design.service_result_keys`): the design of `<id>_design` reads `<id>_Dead`
    and `<id>_Live`, the results the envelope used; any other design reads the pattern IDs. Before, it read whichever
    run last wrote the pattern IDs. A response spectrum run without a static run designs its footings as before.
  - `run_time_history` solves no gravity cases and writes only `<id>` (and `dynamic_envelope` when absent; ROADMAP
    P3 item), so it is unchanged.
  - Tests: `tests/test_rsa_gravity_keys.py`; `test_dynamics.py` and `test_engineering_inputs.py` read the new keys.
- `tools/dynamics.py` (`_scale_rsa_result_forces`): an element result without combination forces kept
  `combination_forces=None` after the §12.9.1.4.1 scaling (`model_copy` does not validate), so a project with a scaled
  3D response spectrum result was saved with `null` and could not be opened again. It is now `{}`.

### Changed
- `define_response_spectrum_analysis` LLM schema: `design_level` states `"default": false` (elastic for a user
  spectrum, the tool's rule for None), so the studio's RSA case editor reads its prefill with `schema_default`
  (studio M3 review, 14 December 2026). `tools/rsa_cases.UNAMPLIFIED_AX` (1.0) names the Ax the tool sets and reports
  when `diaphragm_ax` is omitted with an eccentricity above 0 (ASCE 7-22 §12.8.4.3); the editor shows it.
- **ASCE 7-22 §12.9.1.4 scaling of response spectrum results, shear deformation of the dynamic tools, and story results (studio Phase 3 step C9; ROADMAP §2 P2 items "The RSA scaling V and the ELF V can use different W and h_n" and "Shear deformation in dynamic tools"; 14 December 2026).** Changes benchmark results (`research_paper/experiment_run.md`, 14 December 2026).
  - `tools/dynamics.py` (`_elf_base_shear_scaling`): V of §12.9.1.4.1 is computed by the ELF code, `struct_load.calculate_elf_story_forces`, with W from the response spectrum's mass source (the sum of the story weights above the base, as the ELF rounds them) and h_n measured from the base (`resolve_base_elevation`), not as the highest node minus the lowest. The S_DS cap of §12.8.1.3 now sees the number of stories, as in the ELF. Reports `base_elevation`, `hn`, `mass_source`, and per direction `seismic_weight`. New `elf_patterns`: the mass source and W of each centered ELF pattern of an analysed direction (recomputed from its `ElfInputs`; stated by the program for imported patterns), with a message naming both sources and both W values where they differ. The ELF patterns are not changed.
  - §12.9.1.4.2: the factor C_s W/V_t (C_s of Eq. 12.8-7 from `struct_load.minimum_cs_eq_12_8_7`, the same W) is computed with the force factor and reported per direction (`cs_eq_12_8_7`, `cs_w_eq_12_8_7`, `drift_scale_factor`, `drift_factors`). It is applied once to every displacement: the node displacements of the directional results and their centered and static torsion parts (`_scale_rsa_result_displacements`, `_scale_rsa_result`), hence of the summary result and the `<id>_design` envelope; and the largest and mean story drifts of the drift check. Before, only the largest story drift was scaled (`_rsa_drift_checks`, with W from `calculate_mass_source` without the ELF's base and rounding). The story shear of θ takes the same factor, so θ (story stiffness V_x/Δ_xe, Eq. 12.8-18) is unchanged. The scaling of drifts now follows the §12.9.1.4 gate (design-level spectrum with site values, not a recorded motion or `Sa`/`Sd`); before, a recorded-motion design-level run with S_1 >= 0.6 scaled its largest drift. Displacements stay elastic (no C_d/I_e); `data["displacement_basis"]` says so.
  - `run_response_spectrum` and `run_time_history`: `include_shear_deformation: Optional[bool] = None` (was `False`); None uses each frame element's flag, as `run_analysis`. `data["shear_deformation"]` (`analysis.shear_deformation_use`) states `elements` (`all`, `none`, `mixed`), `with_shear`, `frame_elements`, and `source`. `stiffness_basis` records an override only: the response spectrum, its design envelope, and its gravity cases recorded `"gross"` for a `False` override before; the time history result now records its basis (it had the schema default). Still outside the LLM schemas (ROADMAP P3).
  - `data["story_results"]` of `run_response_spectrum` (`_rsa_story_results`): per horizontal direction, the stories of `frame_stories` with elevation, story shear (times the §12.9.1.4.1 factor), story force (V_x - V_(x+1)), largest elastic drift (times the §12.9.1.4.2 factor), and, where the drift checks run, design drift, drift ratio, allowable drift and ratio, pass/fail, and θ; plus the per-direction cumulative modal participation (`modal_participation`). The story response is now computed for every design-level run, not only cracked-section runs. The RSA's `modal_result` modes carry the mass participation of the directions run.
  - `tools/frame_stability.py` (`drift_and_stability_checks`): optional `rows` receives each check's values as data (for the story table; no second drift check).
  - Tests: `tests/test_rsa_scaling_c9.py` (basement frame V equals the ELF V with h_n from the base; the note for another mass source; all displacements scaled once where Eq. 12.8-7 applies; element shear flags in RSA and time history; the story table); `tests/test_dynamics.py`, `tests/test_rsa_criteria_m3.py`, `tests/test_dynamic_mass_source.py` compare W and V with the ELF's own rounding.
- **Design-level stored RSA cases follow `Project.seismic_criteria` `R` and `I_e` dynamically (studio Phase 3 decision D14, 13 December 2026).**
  - `tools/rsa_cases.py`, `tools/dynamics.py`, `llm/schemas.py`: `define_response_spectrum_analysis` stores dimensionless `spectrum_scale` (normally `1.0`, reported in `data["spectrum_scale"]`) on `ResponseSpectrumAnalysis` instead of baking `g * I_e / R` into `scale_factor`. Stored/paired runs compute the acceleration scale factor at run time via `struct_core.rsa_acceleration_scale_factor` (`g * spectrum_scale * I_e / R` for design-level cases using current `Project.seismic_criteria` directional `R` and `I_e`, and `g * spectrum_scale` for elastic cases), without re-checking a frozen `scale_factor` against `check_rsa_design_scale_factor` (retained for ad hoc inputs).
  - `validate_rsa_pair` and `_check_stored_spectrum_conflicts` compare dimensionless `spectrum_scale`; `run_response_spectrum` reports `spectrum_scale`, `acceleration_scale_factor`, and (when design-level) `r_factor_by_direction` and `importance_factor` in `data`. Because `Project.seismic_criteria` is hashed in `model_fingerprint`, changing `R` or `I_e` marks stored RSA cases `stale` in `analysis_case_statuses`, and re-running uses the updated `R` / `I_e`.
  - Tests: `tests/test_rsa_case.py` (including `test_d14_design_rsa_follows_criteria_r_and_ie_change_at_run_time`), `tests/test_m5_accidental_torsion_tools.py`, `tests/test_modal_case.py`, `tests/test_model_check_queries_report.py`, `tests/test_model_check_rules.py`, `tests/test_rsa_criteria_m3.py`.

### Added
- **Response spectrum analysis (RSA) stored cases, paired X+Y runs, and schema/result completeness (studio Phase 3 step C7b, 13 December 2026).**
  - `defaults.py`: added `MODAL_COMBINATION` (`"CQC"`, ASCE 7-22 §12.9.1.3 pp. 127–128).
  - `tools/rsa_cases.py`, `__init__.py`, `tools/__init__.py`, `llm/runner.py`, `llm/schemas.py`, `mcp_server/toolsets.py` (`CHANGES_PROJECT`, `design` toolset, now 49 registry tools / 52 total): added `define_response_spectrum_analysis(project, case_id, direction, spectrum, ...)` creating or replacing a single-direction `ResponseSpectrumAnalysis` case (`'X'`, `'Y'`, or `'Z'`). Refuses unknown or non-`ModalAnalysis` `modal_case_id`, user spectrum without `spectrum_points`, design spectrum with `spectrum_points` or `design_level=False` or missing `Project.seismic_criteria`, invalid `diaphragm_ax`, and `cracked_sections=True` when frame members already carry `I2/I3` modifiers. Reports omitted `combination` (`'CQC'`), `damping_ratio` (`0.05`), and `eccentricity_ratio` (`0.05` on 3D rigid-Z models, else `0.0`) in `defaults_applied`, and reports `Ax=1.0` when `diaphragm_ax` is omitted with `eccentricity_ratio > 0`.
  - `tools/dynamics.py` (`run_response_spectrum`) & `tools/model_state.py` (`_dynamic_parts`, `stale_reasons`, `stamp_results`, `stamp_stored_rsa_results`):
    - Running `run_response_spectrum(analysis_case_id=<stored RSA ID>)` reads the stored case's settings, resolves mass source from its modal case (CSI §17.21.3), refuses conflicting explicit arguments or ad hoc inputs (`ground_motion`, `component`, `Sa`, `Sd`), and stamps results with `stored_case_id` and `modal_case_id`.
    - Added `paired_case_id` to run two stored single-direction RSA cases (one `'X'`, one `'Y'`, identical in every other field; refused otherwise naming the differing field) together through `direction="both"` for 100%-30% envelopes; stamps combined/envelope results with `paired_case_id` and stores directional results under both case IDs so both stored cases show as `current` in `analysis_case_statuses`.
    - Added optional `diaphragm_ax` parameter matching `define_response_spectrum_analysis` (and reports `Ax=1.0` when omitted with `eccentricity_ratio > 0`).
    - Exposed `spectrum_curve` in `run_response_spectrum`'s LLM schema for ad hoc user runs while `define_response_spectrum_analysis` uses `spectrum_points`.
    - Set `result_type="rsa"` on 2D `fem2d` RSA results (`analysis_result` and `directional`).
  - `tools/analysis_cases.py`: `delete_analysis_case` also checks `load_combinations` referencing analysis cases and clears RSA case defaults (`MODAL_COMBINATION`, `MODAL_DAMPING_RATIO`, `ECCENTRICITY_RATIO`, `MODAL_NUM_MODES`).
  - `llm/prompts.py`: added Stage 4 guidance bullet for `define_response_spectrum_analysis` and paired `paired_case_id` runs; `SYSTEM_PROMPT_SHA256` renewed (`55b10b6c...d7d7`).
  - Tests: `tests/test_rsa_case.py`, `tests/test_modal_case.py`, `tests/test_m5_accidental_torsion_tools.py`, `tests/test_schema_defaults.py`, `tests/test_tool_contracts.py`, `tests/test_mcp_toolsets.py`, `tests/test_mcp_assistant.py`.

- **Explicit automatic mass source and ASCE 7-22 §12.9.1.1 participation check (ROADMAP §2 P2, studio Phase 3 M2,
  13 December 2026).**
  - `tools/analysis_cases.py` (`define_modal_analysis`) & `llm/schemas.py`: added `automatic_mass_source: bool = False`
    (default `False`, approved by user). When `True`, stores `mass_source_id=None` (the automatic ASCE 7-22 §12.7.2
    source) regardless of any active `model.mass_source` and reports it; passing `automatic_mass_source=True` together
    with `mass_source_id` is refused (`invalid_input`). `ModalAnalysis` schema and CSI exchange are unchanged (`None`
    already denotes the automatic source).
  - `tools/analysis.py` (`modal_participation`): extended to return `asce7_12_9_1_1` per horizontal direction (`X` in
    2D; `X` and `Y` in 3D Z-vertical) with `cumulative`, `n_modes`, `last_mode`, `first_mode_reaching_90pct`,
    `exception_90pct_met`, `all_directions_met`, `basic_100pct_checked=False`, and `basic_rule_note` stating that the
    basic 100% modal mass participation rule is not checked (no residual rigid mode for $T < 0.05\text{ s}$ is
    computed). Carried by `run_analysis(analysis_type="modal")`, `inspect_analysis_results`, and
    `inspect_dynamic_results`.
  - Tests: `tests/test_modal_results_m2.py` (7 tests) and `tests/test_modal_case.py`.

- **`analysis_case_statuses(project, fingerprints=None)` (studio Phase 3 M1, 13 December 2026).** A caller that
  already has `model_fingerprints(project)` passes them, as it can to `is_current`; None computes them as before.
  The studio's model tree and Run Analysis dialog read the statuses on every change of the document, and without the
  argument the model was fingerprinted twice per change (`struct_gui` test
  `test_the_fingerprint_is_computed_once_per_document_change`). Python only: the LLM and MCP schemas do not offer it,
  and the runner refuses it (`tests/test_schema_arguments.py`; listed as hidden on purpose in
  `tests/test_tool_contracts.py`). Results and stamps are unchanged.
  Test: `tests/test_case_staleness.py::test_statuses_use_the_fingerprints_a_caller_computed`.
- **Per-case staleness and `analysis_case_statuses` (studio Phase 3 step C8, decision D2, 13 December 2026).**
  Before, the stamp of a dynamic result hashed the whole model except the load combinations: the active mass source,
  every entry of `model.mass_sources`, and none of the analysis case definitions. Editing a mass source that no case
  used made every modal and static result stale, and editing a modal case's `num_modes`, or the modal case an ELF
  pattern takes its period from, made nothing stale.
  - `tools/model_state.py`: each result is stamped in two parts (`stamp_results`, applied by `stamps_results`).
    `model_fingerprint(project)` (now one argument) hashes what every analysis shares: the model without metadata,
    analysis cases, mass sources, and load combinations; the seismic criteria; the units. `case_fingerprint` holds
    named parts: for a static run the load combinations, the mass sources named by the centered ELF patterns
    (`ElfInputs.mass_source_id`) and by the modal cases they name, and those modal cases
    (`ElfInputs.period_modal_case_id`); for a dynamic run the stored case it ran, the modal case a response spectrum
    used, and the content of the mass source `resolve_dynamic_mass_source` resolves (so a change of the active source
    stales an ad hoc run that used it). The run's references (`stored_case_id`, `modal_case_id`,
    `requested_mass_source_id`, `run_kind`) are stored on the result. `stale_reasons(project, result, fingerprints)`
    gives the reasons (`STALE_REASONS`); `is_current` keeps its signature and is true when both parts match. A
    result with a `model_fingerprint` and no `case_fingerprint` (stamped before C8) is stale with the reason
    "computed before per-case staleness; re-run", so `run_design` refuses it; an unstamped result passes as before.
    `ModelFingerprints` is now a small cache class (shared and design stamps, static parts, dynamic parts per run
    reference); `model_fingerprints(project)` is used as before. Design and detailing results are stamped with the new
    `design_fingerprint(project)`, the static recipe of before C8, so their stale behaviour and the stamps of saved
    designs are unchanged (`tools/design.py`).
  - `tools/analysis_cases.py`: `analysis_case_statuses(project)`, read-only. One row per load pattern (the static
    group), per stored modal, response spectrum, and time history case, and per other stored result (an ad hoc run),
    each with `case_id`, `type`, `source`, `status` (`not_run`, `current`, `stale`, `unknown`), `result_keys`, and
    for a stale row `reason` and `reason_codes`. Exported from `struct_agent.tools` and `struct_agent`, registered in
    `AgentRunner._tool_map`, in `llm/schemas.py`, in the MCP `design` toolset as `READS` (the toolsets are disjoint,
    and the reads of the server's project are in `design`), and in `MCP_PLAN.md` (48 registry tools: 9 assistant + 34
    design + 5 not offered; 51 `TOOL_CLASSES`).
  - `llm/prompts.py`: one Stage 4 line on `analysis_case_statuses` (approved by the user); `SYSTEM_PROMPT_SHA256`
    renewed in `tests/test_mcp_assistant.py`.
  - Tests: `tests/test_case_staleness.py` (new); `tests/test_design_case_refusal.py` and
    `tests/test_dynamic_mass_source.py` use the new API; tool counts in `tests/test_mcp_toolsets.py` and
    `tests/test_modal_case.py`.

### Changed
- **A stored modal case decides the mass source, with no exceptions (CSI Analysis Reference Manual §17.21.3;
  13 December 2026).** `resolve_dynamic_mass_source` (`tools/analysis_cases.py`) now also refuses an explicit
  `mass_source` when the stored modal case uses the automatic ASCE 7-22 §12.7.2 source (`mass_source_id=None`);
  before, the explicit source was used. This applies to `run_analysis` on a stored case and to
  `run_response_spectrum(modal_case_id=...)`. The message names the automatic source and the remedy (omit
  `mass_source`, or `define_modal_analysis(case_id=..., mass_source_id=...)`). An explicit source equal to the case's
  named source is still accepted.
- **System prompt (Stage 4, `run_response_spectrum`):** W of §12.7.2 is "computed from the mass source of the
  analysis (that of `modal_case_id`, else the active mass source, else the automatic §12.7.2 source by load
  type)", no longer "from the active mass source". The prompt shares this sentence with the `run_response_spectrum`
  schema (`_SEISMIC_WEIGHT_DESC` in `llm/schemas.py`, used only there), which carries the same wording;
  `tests/test_tool_contracts.py` keeps them identical. The `define_mass_source` docstring keeps "from the active mass
  source", which is right for the source it defines. `SYSTEM_PROMPT_SHA256` in `tests/test_mcp_assistant.py` renewed.
  Tests: `tests/test_dynamic_mass_source.py` (both refusals), `tests/test_tool_contracts.py`.

### Fixed
- **Dynamic runs no longer assign `model.mass_source`; a response spectrum case uses its modal case's mass source
  (C7a follow-up, 13 December 2026).** `run_response_spectrum` and `run_time_history` called
  `ensure_seismic_mass_source`, which set `model.mass_source = MS_ASCE7` without adding it to `model.mass_sources`.
  A later `define_modal_analysis` then failed ("Active mass source 'MS_ASCE7' is not in model.mass_sources"), and
  the changed model marked earlier dynamic results stale.
  - `tools/analysis_cases.py`: renamed `resolve_modal_mass_source` to `resolve_dynamic_mass_source(project, *,
    subject, stored_case, explicit_mass_source)`, which now serves every dynamic tool. With a stored `ModalAnalysis`
    its `mass_source_id` applies (`None` = automatic source) and a different explicit source is refused; otherwise
    the explicit source, else the active `model.mass_source`, else the automatic ASCE 7-22 §12.7.2 source. An active
    source that `model.mass_sources` does not hold (an older saved project) is used and noted, with the remedy
    (`define_mass_source`).
  - `tools/dynamics.py`: removed `ensure_seismic_mass_source`. `run_time_history` and `run_response_spectrum`
    resolve the source and pass it to the fem2d/fem3d adapters, `_build_3d_spectrum_points`,
    `fem3d.solve_response_spectrum_from_core`, and to W of the §12.9.1.4.1 scaling (`_elf_base_shear_scaling`) and
    of the §12.9.1.4.2 drift scaling (`_rsa_drift_checks`), which read `model.mass_source` before. With
    `modal_case_id`, the RSA uses that modal case's source (CSI Analysis Reference Manual §17.21.3). Both report the
    source in `data["mass_source"]`.
  - `define_modal_analysis`: the refusal of an active source missing from `model.mass_sources` names the remedy
    (pass `mass_source_id`, or register the source with `define_mass_source`); the source is not adopted.
  - `llm/schemas.py`: removed `"default": 12` from `run_analysis.num_modes` (the Python default is `None`, and a
    stored modal case with another count refuses an explicit `num_modes`); the description still states 12. The
    `modal_case_id` description of `run_response_spectrum` now names the mass source.
  Tests: `tests/test_dynamic_mass_source.py` (new), `tests/test_dynamics.py`, `tests/test_equal_mass_baseline.py`,
  `tests/test_schema_defaults.py`, `tests/test_mass_source_by_type.py`.

### Added
- **Modal analysis case tools and single modal mode-count default (ROADMAP §2 P2, studio Phase 3 step C7a, decision D12, 13 December 2026).**
  - `defaults.py`: added `MODAL_NUM_MODES = 12` (`EngineeringDefault` with `"as ETABS; ASCE 7-22 §12.9.1.1 requires 90% participation, checked separately"`), widening `EngineeringDefault.value` to `Union[int, float, str]`.
  - `tools/analysis_cases.py` (`define_modal_analysis`, `delete_analysis_case`, `cap_modal_modes`, `resolve_modal_mass_source`, exported from `struct_agent.tools`, `struct_agent`, and registered in `AgentRunner._tool_map`):
    - `define_modal_analysis(project, case_id, num_modes=None, mass_source_id=None, name=None)`: creates or replaces a `ModalAnalysis` case; applies and reports `MODAL_NUM_MODES` (12) when `num_modes` is omitted; uses the active `model.mass_source` when `mass_source_id` is omitted and reports it (else stores `None` and reports the automatic ASCE 7-22 §12.7.2 source); refuses an unknown named `mass_source_id`.
    - `delete_analysis_case(project, case_id)`: removes an analysis case unless referenced by a `ResponseSpectrumAnalysis.modal_case_id` or an ELF pattern's `ElfInputs.period_modal_case_id` (refused naming every reference).
  - `llm/schemas.py`, `mcp_server/toolsets.py`, `MCP_PLAN.md`: added LLM schemas and MCP `design` toolset entries (`CHANGES_PROJECT`) for `define_modal_analysis`, `delete_analysis_case`, and the previously Python-only `define_mass_source` (47 registry tools total: 9 assistant + 33 design + 5 not offered; 50 `TOOL_CLASSES` including 3 server tools).
  - `llm/prompts.py`: added one bullet under Stage 4 on defining modal cases with `define_modal_analysis`; renewed `DEFAULT_SYSTEM_PROMPT` SHA-256 (`356c6d434def0c7cb24b612c295beb71331155309bb7d5a5433c888fba5930e2`).
  - `validation/model.py`: added `("missing_reference", "analysis_case")` to `ANALYSIS_READS` for `modal` and `response_spectrum`, checking referenced mass sources for modal cases.

### Changed
- **Stored-case modal execution, no `model.mass_source` mutation, removed hidden mode-count defaults, and vertical-axis `modal_participation` (C7a, 13 December 2026).**
  - `tools/analysis.py` (`run_analysis`, `analyse_validated_model`): changed `num_modes` default from `6` to `Optional[int] = None`; when `analysis_type="modal"` and `analysis_case_id` names a stored `ModalAnalysis`, uses its `num_modes` and `mass_source_id` (`None` = automatic §12.7.2 source); ad hoc modal runs default to `MODAL_NUM_MODES` (12, reported) and active source else automatic §12.7.2 source; caps requested counts above dynamic DOFs and reports it; stores `AnalysisResult(..., result_type="modal")` under `analysis_case_id` without mutating `project.model.mass_source`.
  - `tools/analysis.py` (`modal_participation`): selects active horizontal directions from `struct_core.vertical_axis(project.model)` instead of `abs(n.z)`.
  - `tools/dynamics.py` (`run_time_history`, `_rsa_design_envelope`): replaced `min(3, ndof)` in `run_time_history` with `MODAL_NUM_MODES` (12) capped by `cap_modal_modes` and reported; removed `num_modes=6` from static `_rsa_design_envelope` call.
  - `tools/generated_loads.py` (`modal_periods`): calls `analyse_validated_model` using the stored `ModalAnalysis` case (`analysis_case_id=str(modal_case_id), num_modes=None, mass_source=None`).
  Tests: `tests/test_modal_case.py`, `tests/test_schema_defaults.py`, `tests/test_mcp_toolsets.py`, `tests/test_mcp_assistant.py`, `tests/test_tool_contracts.py`, `tests/test_mass_source_by_type.py`, `tests/test_equal_mass_baseline.py`, `tests/test_loads_integration.py`.

### Added (earlier)
- **Agent tool `set_load_pattern_types` (ROADMAP §2 P1, 13 December 2026).**
  - `tools/load_patterns.py` (`set_load_pattern_types`, exported from `struct_agent.tools` and `struct_agent`, registered in `AgentRunner._tool_map`): sets `load_type` and `direction` on existing load patterns atomically using `struct_core.check_pattern_type` and `struct_load.engine.self_weight.carries_self_weight`. Matches `pattern_id` case-insensitively and refuses unknown IDs, case-only ID clashes (naming both), duplicate entries, generated patterns (holding `generated_by` loads, `elf_record`, or `snow_record`), invalid type/direction pairs, and self-weight on non-dead patterns. Reports changed patterns (old → new type and direction), remaining `untyped_patterns` and `undirected_lateral_patterns`, and generated combinations or mass sources that reference a changed pattern (noting to rerun `generate_load_combinations` / `define_mass_source`) without regenerating them.
  - `llm/schemas.py`: added `set_load_pattern_types` schema (44 tools total) with `VALID_LOAD_TYPES` and `PATTERN_DIRECTIONS` enums.
  - `mcp_server/toolsets.py` & `MCP_PLAN.md`: added `set_load_pattern_types` as `CHANGES_PROJECT` (`P`) in `TOOLSETS["design"]` (30 design tools, 44 registry tools total).
  - `llm/prompts.py`: added one bullet under Stage 2 for setting untyped or undirected patterns with `set_load_pattern_types`; renewed `SYSTEM_PROMPT_SHA256` (`ebfefdec5ac57dcd8aae3fded178194dc0f5576d9c6694630535cb4417ae70a8`) in `tests/test_mcp_assistant.py`.
  Tests: `tests/test_set_load_pattern_types.py`, `tests/test_mcp_toolsets.py`, `tests/test_mcp_assistant.py`.

### Changed
- **Footing check refusal message updated (ROADMAP §2 P1, 13 December 2026).**
  `tools/design.py` (`_footings_not_checked`): updated wording to `"Set them with set_load_pattern_types (in the studio: Loads → Load Patterns…)"` instead of `"Set them in the studio (Model > Load Patterns…)"`. Test: `tests/test_generate_combinations_tool.py`.

### Added (earlier)
- **M6 review: resolved gravity/roof outputs, single occupancy source, and dead-arg cleanup (12 December 2026).**
  - `tools/loads.py` (`apply_gravity_loads`): `data` now includes `live_load` (`{value, unit, source}`), `partition_weight` (`{value or None, unit, reason}` taken directly from `_seismic_partition_pressure`), and `self_weight_case_id` (`dead_case.id` or `None`).
  - `tools/loads.py` (`apply_roof_loads`): `data` now includes `roof_live_load` (`{case_id, value, unit, source, tributary_area?}`) and `data["snow"]["p_m"]` (`{value, unit, pf_basic, governs, table}` from `struct_load.calculate_minimum_roof_snow_load`).
  - `llm/schemas.py`: `apply_gravity_loads` `occupancy.enum` now reads `struct_load.OCCUPANCY_LIVE_LOADS` directly instead of duplicating the 13 keys.
  - `tools/loads.py` (`distribute_area_loads`): removed the dead `use_equivalent_uniform` parameter and documented that one-way panels emit uniform tributary strip loads (`q * L / 2`) while two-way panels emit equivalent uniform 45° yield-line loads matching `design_action` (`"moment"` or `"shear"`).
  Tests: `tests/test_roof_snow_area_loads.py`.
- **`building_width` for wind loads on planar frames (ROADMAP §2 P2 item 1, 12 December 2026).** `tools/loads.py` (`apply_wind_loads`) and `llm/schemas.py` add optional `building_width` (model length unit, no default): required for planar models (2D frames and planar frames in 3D coordinates, where `L` is the frame's extent along the wind and `B` is `building_width`), refused for 3D models with plan extent in both horizontal directions. Reports `L`, `B`, `L/B`, and leeward `C_p` in `wind_plan` as for 3D models. Tests: `tests/test_wind_loads.py`.
- **Roof snow conventional default (ROADMAP §2, studio Phase 2 step C4, user decision D10 of 11 December 2026 revised 12 December 2026).** `defaults.py`: new `EXPOSURE_FACTOR_CE` (`1.0`, ASCE 7-22 Table 7.3-1 p. 61: partially exposed roof in Roughness B or C). `THERMAL_FACTOR_CT` was removed per revised D10 (12 December 2026) because `C_t` is computed from ASCE 7-22 Tables 7.3-2 and 7.3-3 rather than defaulted to `1.0`.

### Changed
- **Roof inputs (`C_t` computed from Tables 7.3-2/7.3-3), recorded `p_f` into ELF seismic weight, mass source units, and area-load marker (C4 & C4 review, 12 December 2026).**
  - `tools/loads.py` (`apply_roof_loads`): `exposure_factor_ce` and `risk_category` default to `None` in the signature; `risk_category` is read from `Project.seismic_criteria` when stored (a differing stated value is refused), else `defaults.RISK_CATEGORY` (`"II"`) applies and is reported alongside `EXPOSURE_FACTOR_CE` via `merge_defaults_applied` when positive snow loads run. Thermal factor `C_t` has no default: callers pass `thermal_condition` (`'heated_unventilated'` with required `roof_r_value` in `h·ft²·°F/Btu` for in/ft models or `m²·K/W` for SI models per Table 7.3-3, `'unheated'` = `1.2`, `'freezer'` = `1.3`, or `'greenhouse'` = `0.85` per Table 7.3-2) or override explicitly with `thermal_factor_ct` (stating both, or neither with positive snow load, is refused). Stores `SnowRecord` on the snow `LoadCase` and returns `data["snow"]` including `thermal_factor_ct` (`value`, `source`, `table`, `row`, `column`) and `roof_r_value` (`value`, `unit`) when applicable.
  - `tools/loads.py` (`apply_seismic_loads`) & `llm/schemas.py`: removes literal `0.0` default of `flat_roof_snow_pressure` (`Optional[float] = None`). When omitted and snow patterns enter `W`, `p_f` is read from their `SnowRecord` (largest when several, reported); manual snow patterns without a record and without a stated `p_f` are refused with the reason. `ElfInputs.flat_roof_snow_pressure = None` ensures `recompute_generated_loads` at analysis follows the current snow pattern records.
  - `tools/loads.py` (`define_mass_source`) & `tools/dynamics.py` (`ensure_seismic_mass_source`): pass `project.metadata.units` to `create_asce7_mass_source` (which now refuses unknown units).
  - `tools/loads.py` (`distribute_area_loads`): underlying generator marks distributed loads with `generated_by="area"`, replaces its own loads on rerun without doubling, refuses patterns holding manual or other-generator loads, and returns `pattern_ids`, `created_pattern_ids`, and `replaced_pattern_ids` in `data`.
  Tests: `tests/test_roof_snow_area_loads.py`, `tests/test_wind_loads.py`.
- **Wind inputs in the schema, the wind speed unit by the model, and reported wind factors (ROADMAP §2 P1 "The
  lateral tool schemas lack inputs and state the wind speed in m/s only", user decisions of 12 December 2026).**
  - The `apply_wind_loads` schema described `wind_speed` as m/s, but struct_load reads V in mi/h in a model with inch
    or foot lengths, so an agent in a kip-ft model that converted 115 mph to 51.4 m/s got (51.4/115)^2 = 0.20 of the
    pressures. The schema now states the unit by the model's length unit, and the new optional `wind_speed_unit`
    ('mph' or 'm/s') states another unit, converted to the one struct_load reads. The result reports the V used with
    its unit (`wind_speed_used`, and `wind_speed_given` with a message when converted).
  - Basic wind speed range 20 to 150 m/s (`units_input.REALISTIC_RANGES['wind_speed']`, `check_wind_speed`; approved
    by the user on 12 December 2026), checked after the conversion.
  - The schema offers `exposure_category` (B, C, D; default B, §26.7.3, reported), and the new arguments
    `topographic_factor_kzt` and `ground_elevation_factor_ke` with the new reported conventional defaults
    `defaults.TOPOGRAPHIC_FACTOR_KZT` (1.0, §26.8.2) and `defaults.GROUND_ELEVATION_FACTOR_KE` (1.0, §26.9 and Table
    26.9-1 Note 1). A stated factor replaces the record of its default from an earlier call.
  - The result reports K_d (0.85, Table 26.6-1) and G (0.85, §26.11.4) with their clauses, and says that the building
    is assumed rigid and that this is not checked (`wind_factors`, `messages`); K_z, q_z, and q_h
    (`velocity_pressure`); and per direction L, B, L/B, and the leeward C_p of Fig. 27.3-1 (`wind_plan`), which now
    follows the model's plan instead of a fixed L/B = 1.0. A model without plan extent in a direction (a plane frame)
    is refused. `wind_base_shear` and `wind_story_forces` are directional dictionaries, as those of
    `apply_seismic_loads`. Direction 'y' in a 2D model is refused before the generator runs.
  - The `apply_seismic_loads` schema offers `storage_live_cases`, `partition_cases`, `snow_cases`, and
    `flat_roof_snow_pressure`, as the function takes them (C6: an omitted list takes the patterns by load type, a list
    is used exactly, a list is refused with `mass_source_id`). `flat_roof_snow_pressure` has no schema default.
    `tests/test_tool_contracts.py` no longer hides these and `exposure_category`.
- **Generated loads follow the model at analysis time (ROADMAP §2, studio Phase 2 steps C2 and C3, decision D9, 12
  December 2026).**
  - **`apply_lateral_loads` is split** into `apply_seismic_loads` (ELF only) and `apply_wind_loads` (wind only), at every
    call site, in the registry, the runner, the MCP design toolset, the schemas, and the system prompt. A wind call no
    longer regenerates the ELF patterns. The unused `code` argument goes. Each schema lists only its own inputs. The
    registry has 43 tools (42 before).
  - `apply_seismic_loads` stores its inputs on each centered pattern (`struct_core` `ElfInputs` on `ElfRecord.inputs`)
    and takes:
    - `mass_source_id`: a defined mass source that gives W. None uses the automatic ASCE 7-22 §12.7.2 source, and the
      result says when an active mass source was not used. The `mass_source` object argument goes. An ID that names
      no mass source is refused.
    - `custom_period` (s) or `period_modal_case_id` (a `ModalAnalysis` case): the period T, limited to C_u T_a
      (§12.8.2). The modal case runs first, and T_mode is the period of the mode with the largest mass participation
      in the direction, as ETABS does for "Program Calculated". The result reports T_a, C_u, C_u T_a, the T used, and
      whether the limit applied. Without either, T = T_a.
    - The result adds `seismic_weight`, `period`, and `mass_source` per direction.
    - It generates each direction on a copy and writes all patterns at once, so a refusal changes nothing.
    - The 5% eccentricity default is recorded once in `defaults_applied` (it was appended at every call).
  - **New `recompute_generated_loads`** (`tools/generated_loads.py`, exported, not an LLM tool). The static
    `run_analysis`, `run_response_spectrum`, `verify_with_csi`, `export_to_sap2000`, and `export_to_etabs` call it once,
    before their model check, and report it in `data["generated_loads"]`. It recomputes:
    - the stored member self-weight loads of every pattern, frame and shell (`modify_project` renewed only frame
      loads);
    - the ELF story forces of each centered pattern from its inputs and the current criteria, with W, V, Cs, T, the
      mass source, the previous V, and whether the loads changed.

    Eccentric patterns are rebuilt in place under their own IDs, and `ax_by_diaphragm` follows the current
    diaphragms. Patterns are never created or removed. Imported ELF patterns (source SAP2000 or ETABS) are listed
    under `not_recomputed`. The work happens on a copy, so a refusal leaves the project unchanged. An unchanged model
    gets identical loads, so stored results stay current. A pattern the run solves that cannot be recomputed refuses
    the run (`generated_loads_refused`), and the message says what to do. The refusals are: no stored inputs (an
    older file); a mass source or modal case no longer defined; eccentric patterns without a rigid diaphragm; rigid
    diaphragms added after a run without torsion (§12.8.4.2); and a refusal of the generator.
  - The RSA §12.9.1.4 scaling keeps its own V, computed at run time from the current mass. `run_response_spectrum`
    recomputes the self-weight of the dead and live patterns its design envelope solves.
  - In the MCP toolsets the exports stay class F (they write a file), and MCP_PLAN.md records them as "F, and P", as
    `verify_with_csi` is "C, and P".
  Tests: `tests/test_generated_loads.py` (12 tests, hand values in the module docstring) and rewritten tests in
  `test_frame_stability.py`, `test_seismic_criteria_elf.py`, `test_load_target_patterns.py`, `test_modify_project.py`,
  `test_loads_integration.py`, `test_tool_contracts.py`, `test_mcp_toolsets.py`, and `test_mcp_assistant.py` (prompt
  hash).

### Removed
- **The edit-time refresh of generated loads (C3).** `modify_project` (and `preliminary_sizing` through it) no longer
  regenerates the self-weight and ELF loads (private `_refresh_self_weight`, `_refresh_seismic_loads`). Its result
  drops `self_weight_updated_cases`, `total_dead_load`, and `seismic_loads` and says in `generated_loads` that the next
  analysis recomputes them.
- `set_seismic_criteria` no longer reports `stale_elf_cases`, because the next analysis recomputes the ELF patterns
  against the current criteria. `record_seismic_analysis` no longer carries `elf_inputs`.

### Fixed
- **The automatic §12.7.2 mass sources picked patterns by name (ROADMAP §2 P1, step C6 before studio Phase 2 M4, 12 December 2026).** `struct_load.create_asce7_mass_source`
  now selects patterns by `load_type` (see `struct_load` CHANGELOG). Effects on the tools:
  - `apply_lateral_loads` without a mass source: the ELF seismic weight counts dead patterns whatever their ID, and
    `messages` lists each pattern left out of W with the reason.
  - `define_mass_source(asce7_auto=True)` returns the same report in `data["messages"]`, and a line when the given
    `factors` replace automatic ones. A `factors` ID that names no pattern is refused (it was stored and skipped
    without a message).
  - The default mass source of `run_analysis` (modal), `run_response_spectrum`, and `run_time_history`
    (`ensure_seismic_mass_source`, which now returns the report). `run_analysis` puts the report in
    `data["notes"]` and the result notes; the other two put it in `data["messages"]`. A pattern without a load type
    is refused with `invalid_input`.
  Tests: `tests/test_mass_source_by_type.py`.
- **`generate_load_combinations` keeps manual combinations (ROADMAP §2 P1, step C5 of studio Phase 2, 11 December 2026).** The tool (agent, MCP design toolset, studio
  wizards) removed every combination it had not created. It now replaces only its own (`struct_load`
  `generated_by="combinations"`), keeps the others, and refuses a new ID equal to a kept one with nothing changed.
  `data` lists `created_combination_ids`, `replaced_combination_ids`, and `kept_combination_ids` (replacing
  `combination_ids`); `messages` reports the kept and replaced ones. The docstring and the schema description say
  so; the MCP design toolset takes the same description.
- **No type or direction guesses on the combination paths (ROADMAP §2 P1, step C5 of studio Phase 2, 11 December 2026).** The combinations refuse an untyped pattern, or a
  wind or seismic pattern without a direction (`struct_load.check_combination_patterns`), instead of guessing them
  from IDs: in `generate_load_combinations`; in `run_design`'s footing service combinations (`tools/design.py`
  `_service_results`, which also dropped seismic patterns by a name guess under RSA); and in the response spectrum
  design envelope
  (`tools/dynamics.py` `_rsa_design_envelope`, gravity patterns). The demo pipeline (`agent.py`) types its
  `Gravity` pattern as dead. Tests: `tests/test_generate_combinations_tool.py`; `tests/test_roll_angle_180.py`
  gives its wind pattern a direction.
- **`run_design` designs the members when the footing service combinations cannot be built (ROADMAP §2 P1, step C5 of studio Phase 2, 11 December 2026).** When a load
  pattern of the stored results has no type, or a wind or seismic pattern has no direction, the ASCE 7-22 §2.4
  service combinations of the footing bearing check (ACI 318-25 R13.2.6.1) cannot be built. The members are designed;
  `foundations` reports `designed: false`, `not_checked: true`, and the reason, which is also a note of the design
  result and of the governing summary (`notes`). The reason names each cause ("Footings not checked: untyped
  pattern LIVE." or "... pattern WIND has no direction."). `_footings_not_checked` reads the pattern IDs with
  `struct_load.untyped_patterns` and `undirected_lateral_patterns` on the same model as `_service_results`
  (`_service_model`). Test: `tests/test_generate_combinations_tool.py`.
- **Partition weight below the ASCE 7-22 minimum (ROADMAP §1c, 10 December 2026).** `apply_gravity_loads` passes the
  messages of `struct_load`'s `LoadGenerator.apply_gravity_loads` into `data["messages"]`. They say when the
  §12.7.2 item 2 minimum (10 psf, 0.48 kPa) is used, and why: a given `partition_weight` > 0 is a provision for
  partitions (any occupancy, also with `custom_live_load`), and §4.3.2 requires one for an office whose specified
  live load (Table 4.3-1, without the partition allowance, or `custom_live_load`) is below 80 psf (3.83 kPa). The tool docstring, the `partition_weight` schema
  description (`llm/schemas.py`), and `README.md` state this rule. Regression test in
  `tests/test_loads_integration.py`. In `tests/test_load_target_patterns.py`, the super_dead test gives the minimum,
  so that the super_dead note stays its only message, and the "no partition case" test uses a live load of 4.0 kPa,
  at the §4.3.2 Exception.

### Added
- **`define_rigid_diaphragms`, rigid diaphragms on named stories (ROADMAP §2 P1, step C1 of studio Phase 2,
  11 December 2026).** A public tool, `define_rigid_diaphragms(project, story_ids, *, slab_type=None,
  diaphragm_opening_ratio=None)` (`tools/diaphragms.py`), registered in the agent (`AgentRunner`, schema) and in
  the MCP design toolset (class P; the design toolset has 28 registry tools, the registry 42):
  - `story_ids` is required: a list of story names (`model.stories`) or `"all"`. An unknown or repeated name, a
    model without named stories (the message names `create_frame_model`'s `Story{i}`, `create_model_from_plan_draft`,
    `create_project`, the SAP2000 and ETABS imports, and the studio's stories editor), and a 2D model are refused.
  - Each story gets `D{i}` (i is the story's position among all stories of the model, from the bottom; name `Diaphragm
    <story>`), joining every joint at the story elevation (`struct_load.elevated_floors`). Only the diaphragms of the
    stories named are replaced; the others are kept (the internal `apply_rigid_diaphragms` replaced every diaphragm).
    When a kept diaphragm has `D{i}`, the story takes the smallest free `D{k}`; `diaphragm_ids` lists the IDs given and
    `messages` names each such story. Before (fixed 12 December 2026, from the studio M3 review), `D{i}` could clash
    with a kept diaphragm: with `Story2` defined alone (`D1`) and `Story1` added below it, `['Story1']` was refused with
    "Duplicate Diaphragm ID found: 'D1'". The builders start with no diaphragms, so their stories still take `D1`..`Dn`
    (the 16 builder cases are byte-identical to the code before the fix, apart from the build timestamp).
  - A story cannot take a diaphragm when it has fewer than two joints above the base at its elevation, or a joint
    with a fixed in-plane restraint (`struct_core.in_plane_support_dofs` of the vertical axis: ux, uy, rz). The tool
    takes 3D models with a vertical Z axis only (a Y-vertical model is refused). The base level is not part of
    `"all"`: a story at or below the base has no joints above it. `"all"` skips such stories and reports each with
    its reason (`skipped_stories`,
    `messages`); it is refused only when no story can take one. A listed story that cannot take one is refused, and
    so is a new diaphragm that fails `struct_core` validation (a joint in another diaphragm, an ID taken); nothing
    changes then.
  - The ASCE 7-22 §12.3.1.2 report (p. 117) per story: the construction and the span-to-depth ratio of the story,
    and Table 12.3-1 Types 2-5 (p. 118) of the structure, each `met`, `not_met`, or `not_checked` with its reason,
    its clause, and how it is evaluated. The diaphragms are defined as asked in every case; `messages` states each
    condition not met or not checked, and that §12.3.1 then requires the analysis to consider the diaphragm
    stiffness.
  - One path: `apply_rigid_diaphragms` is removed. `create_frame_model` and `create_model_from_plan_draft` call
    `builder_rigid_diaphragms` (their auto, forced, and opt-out choice), which defines the diaphragms through the
    tool's core on `"all"`. Their models and `diaphragm_assumption` are unchanged (16 cases compared with HEAD at
    two fixed hash seeds). A skipped story is listed in `diaphragm_assumption["skipped_stories"]` (was
    `skipped_floors`, for floors with an in-plane fixed support); the builders' models have supports only at the
    base, so nothing is skipped there.
  - The ELF and RSA messages on accidental torsion without a horizontal rigid diaphragm name the tool.
  - Tests: `tests/test_define_rigid_diaphragms.py` (with the ID clash and a full redefinition with `"all"`, which
    gives `D1`..`Dn`); `tests/test_mcp_toolsets.py` counts 42 registry tools.
    `README.md` and `MCP_PLAN.md` updated.

- **MCP milestone M6 prepared (`MCP_PLAN.md` §1.1, §6; 10 December 2026). No server code, tool schema, prompt,
  default, solver, or design check changed:**
  - The release version check (`packaging/release_bundles.py`, `check_release_version`, called by
    `build_release.py build` before the long steps): when HEAD of struct_agent carries a release tag `vX.Y.Z`, the
    build refuses a tag whose `X.Y.Z` differs from `project.version` in `pyproject.toml`. A development build is not
    checked. `release_tag_at_head` is shared with `bundle_version`. The build prints the path and version of the
    Node.js it uses (`find_node`). Tests in `tests/test_release_bundles.py`.
  - README, MCP section: "For engineers: using the release in a chat application" (installing each `.mcpb` in Claude
    Desktop and choosing the work folder; the `--print-config` entry in `claude_desktop_config.json` and in Codex's
    `config.toml` or the ChatGPT desktop app's settings; the tool timeout per client; what a hard kill leaves; the
    recent-file lists), "For developers: the `structeng` environment", and a fuller data note. Checked against the
    client documentation read on 10 December 2026 (`MCP_PLAN.md` §1.1).
  - `MCP_SMOKE_TEST.md`: the checklist and record of the smoke test in Claude Desktop and the ChatGPT desktop app
    (Codex and Chat sessions), for both toolsets, with the build under test (`0.0.0-dev.70+gae05b17`, T16 passed on
    both bundles).
- **MCP milestone M5b: the two `.mcpb` bundles (`MCP_PLAN.md` §1.3, §5, §6; 10 December 2026). The build only; no
  tool schema, prompt, default, solver, or design check changed:**
  - The bundles (new `packaging/release_bundles.py`): `struct-agent-assistant.mcpb` and `struct-agent-design.mcpb`,
    server type `binary`, MCPB manifest version 0.3, Windows only (`compatibility.platforms: ["win32"]`). Each starts
    `${__dirname}/python.exe -m struct_agent.mcp_server --toolset <name> --work-dir ${user_config.work_dir}`; the
    work folder is a `user_config` entry of type `directory`, required, with no default (Q7). The version comes from
    struct_agent's release tags `vX.Y.Z`: `X.Y.Z` when HEAD carries one; otherwise a development build,
    `X.Y.(Z+1)-dev.N+g<commit>` after the highest release tag, or `0.0.0-dev.N+g<commit>` without one. The paper
    tags are not release tags, and the build never creates or moves a tag. Validated, packed, and unpacked with the
    official `mcpb` CLI 2.1.2, pinned with its dependency tree in `packaging/mcpb-cli/package-lock.json` and
    installed by `npm ci --ignore-scripts` into the output folder; it needs Node.js 18 or later (`node` on `PATH`, or
    `--node`). Each bundle is unpacked again and refused unless it holds exactly the release and its manifest and
    passes the M5a checks (no CSI file, nothing from `references/`); `bundles/bundles.json` records them.
  - The output folder (`build_release.py --out`) is required, has no default, and is refused inside a OneDrive folder
    (the `OneDrive*` environment variables; `release_checks.check_output_folder`). The build environment, downloads,
    release, and bundles all go there; `packaging/build/` is no longer used.
  - Pruning (new `packaging/release_contents.py`, `PRUNE`): the test suites of scipy, pandas, numpy, matplotlib and
    its toolkits, comtypes, pywin32, jsonschema, jsonschema-specifications, and referencing, and pywin32's
    `Pythonwin.exe` and `pythonservice.exe`, each pattern with its reason. A pattern that matches nothing is refused.
    The release shrinks from 310.6 MiB to 270.4 MiB before the bytecode (3 908 files).
  - Licence texts (`collect_licences`): the licence files of Python and of every installed distribution, the nine
    packages included, in the release's `licenses/` folder with `licenses/INDEX.md` (distribution, version,
    licence, files). A distribution without a licence file is refused by name.
  - The bytecode is compiled as unchecked hash-based `.pyc` files (PEP 552), because a client unpacks the bundle with
    new file times, which would make timestamp-based `.pyc` files stale.
  - Tests: `tests/test_release_bundles.py` (the output folder, the pruning, the licences, the manifest, and the
    version rule, on fake folders and repositories). `pytest --release <name>.mcpb` unpacks and validates the bundle
    with the official CLI and runs T16 from the unpacked folder, with a new T16 test that starts the server from the
    manifest's command and arguments. L1 (`tests/test_mcp_assistant_live.py`) opens its own COM apartment, so that
    it passes after T16 in the same run.
- **MCP milestone M5a: the Windows release folder (`MCP_PLAN.md` §1.3, §2.1, §6; 10 December 2026). No tool schema,
  prompt, default, solver, or design check changed:**
  - `--print-config` (new `mcp_server/launch_config.py`): `struct-agent-mcp --print-config --work-dir <folder>
    --toolset <name>` prints, as JSON, the `command` (the absolute path of the running interpreter), the `args` (`-m
    struct_agent.mcp_server --toolset ... --work-dir ...`), and the `env`: in a conda environment (`conda-meta` in
    `sys.prefix`), `PATH` with the environment's five folders; otherwise none. Both arguments are required, as for
    the server. T15: `tests/test_mcp_launch_config.py`, where the printed configuration also starts the server over
    stdio.
  - The build (new `packaging/`). `build_release.py lock` refreshes `build-tools.lock.txt` and `release.lock.txt`
    with `pip lock` (PEP 751) in a venv, at the base interpreter's versions where it has them. `build_release.py
    build` makes `packaging/build/release` (ignored by git): the Python 3.11.9 embeddable distribution for Windows
    x64 from python.org (size and MD5 as published, SHA-256 pinned, `python.exe`, `pythonw.exe`, and `python311.dll`
    validly signed by the Python Software Foundation); `python311._pth` with `Lib\site-packages` and `import site`;
    every third-party wheel of the lock with `--require-hashes`; and the nine packages as wheels built from their
    repositories, not editable. It refuses a repository with uncommitted changes and records each commit in
    `build_manifest.json`, checks that the installed distributions satisfy every declared requirement, removes pip's
    console launchers, compiles the bytecode, imports the server, pywin32, comtypes, and structdyn's records with the
    release's `python.exe` in a clean environment, and refuses a release folder with a CSI model file, a `references`
    folder, or a copy of a file of a `references` folder (`packaging/release_checks.py`).
  - Tests: `tests/test_release_checks.py` (the build's checks on fake folders); T16 (`tests/test_release_t16.py`) and
    L4 (`tests/test_mcp_release_live.py`) run only with `pytest --release <folder>` (new option and marker
    `release`), L4 also with `--csi`.
- **MCP milestone M4: long calls (`MCP_PLAN.md` §2.7, §3.4, §6; 10 December 2026). The server only; no tool schema,
  prompt, default, solver, or design check changed:**
  - Progress (new `mcp_server/long_calls.py`, `CallQueue`): while a call runs or waits on the worker thread, the
    handler reports every `PROGRESS_INTERVAL_S` (5 s) the elapsed seconds, no total, and `"<tool>: running, <s> s"`
    or `"<tool>: waiting for <running tool>, <s> s"`, through the SDK's `report_progress`, which sends nothing
    without a progress token.
  - Cancellation: the SDK cancels the handler and sends no response (MCP specification 2026-07-28). A call still in
    the queue is removed and never runs. A running call finishes, and the binding, the work folder's record, and the
    overflow file follow it as for any call; only its result is discarded. The next result carries one entry per
    cancelled call in a top-level `host_notes` (`kind`, `tool`, `finished_at` or `cancelled_at`, `status`,
    `error_type`, `binding` for a successful read, and `message`), once (`HostNotes`). The size limit keeps
    `host_notes` (`output.counts_only`).
  - The instances the server starts (new `mcp_server/started.py`): `StartedRecord` keeps
    `<work-dir>/mcp_started_processes/server_<pid>.json` equal to `struct_link`'s `started_processes()` while one
    runs, and logs a start without a process ID. At shutdown (`server.shut_down`: stdin closed or Ctrl+C) and on a
    console control event (`install_console_handler`, Win32 `SetConsoleCtrlHandler`), `kill_started` kills the
    process tree of each recorded process that still runs with the recorded executable name and start time, without
    COM, and nothing else. At start, `report_left_running` lists on stderr the recorded processes of servers that no
    longer run, if they still run, and does not kill them; a record file whose processes have all ended is deleted.
  - Tests: `tests/test_mcp_long_calls.py` (T10), `tests/test_mcp_started.py`, and the live L2 and L3
    (`tests/test_mcp_long_calls_live.py`, `--csi`).

### Changed
- **Complete dependency declarations** (`MCP_PLAN.md` §6, M5a; 10 December 2026), found by an AST scan of the
  package's imports: `pyproject.toml` also declares `fem3d`, `structdyn`, `struct_load`, `struct_link[com]`,
  `numpy>=1.24`, and `pydantic>=2.0`; the `mcp` extra also declares `mcp-types>=2.3,<3` and `anyio>=4.0`, which
  `mcp_server` imports directly. No code changed.
- **MCP server internals (M4).** `ToolWorker.run` is removed; the server awaits calls through
  `long_calls.CallQueue`. `ToolWorker.shutdown(timeout)` waits at most `timeout` seconds and returns whether the
  thread ended (`server.SHUTDOWN_WAIT_S` = 10 s). `ToolHost.call_tool` returns a `CallOutcome` (the tool result, the
  MCP reply, the notes it carries, and the binding). `output.encode_tool_result(result, host_notes)` takes the
  pending notes.

### Fixed
- **A record file without a field stopped the MCP server at start** (M4 review, 10 December 2026).
  `mcp_server/started.py`: `left_running` read `server["pid"]` and each process's fields outside its `try`. The new
  `_read_record` checks, inside the `try`, every field that `left_running` and `report_left_running` read (types
  included); such a file is logged and left as it is, as an unreadable one is. Regression tests in
  `tests/test_mcp_started.py`.
- **A closed stream no longer waits for a running call (M4).** The handler awaited the worker's future in a thread
  that ignored cancellation (`anyio.to_thread.run_sync` without `abandon_on_cancel`), so when the client closed the
  stream during a long call, the server stayed until the call ended. The handler now gives up its wait at once.

### Fixed
- **Arguments are checked against the offered schema (M2b review follow-up, `MCP_PLAN.md` §3.3 P18; 10 December
  2026).** `AgentRunner._execute_tool` checked arguments against the tool function's signature, so a caller (the
  agent's model or an MCP client) could pass parameters the schema does not offer (33 parameters of 13 tools, for
  example `verify_with_csi(program_path=...)`, which starts that executable), `project` itself, and any name to
  `create_model_from_plan_draft`, whose `**kwargs` skipped the check. Now every top-level argument must be a
  property of the tool's schema in `runner.tools` (registry or host tool); any other name is refused with
  `invalid_arguments`, and the "did you mean" hint and the parameter list come from the schema. The order is
  unchanged: `tool_not_available` first, then the argument check. No schema changed; the hidden parameters stay for
  direct Python calls. Tests: `tests/test_schema_arguments.py` (the list of hidden parameters is built from the
  signatures). `tests/test_llm_runner.py`: the minimax C04 call with a top-level `elements` is now refused at the
  argument check, and the undefined-node refusal is tested through the schema's `model`. `tests/test_mcp_server.py`
  T9 passes its tag as a schema property, and its wait is bounded.

### Added
- **MCP milestone M3: the assistant toolset (`MCP_PLAN.md` §2.5, §3.3, §6; 10 December 2026). The server and new
  prompt constants only; the agent's system prompt, tool schemas, and defaults are unchanged:**
  - Server tool `list_programs` (`mcp_server/host_tools.py`, class R, assistant toolset): the running SAP2000 and
    ETABS instances from `struct_link`'s `list_instances`, as data (`program`, `key`, `version`, `process_id`,
    `model_file`, `problem`). No parameters.
  - The binding to one instance (new `mcp_server/binding.py`, applied before the runner's call, as the work-folder
    policy is). `import_open_model` and `import_open_results` without `process_id`: the instances of the named
    program are counted with `program_pids` (no attach); one is filled in; none is refused with
    `no_program_instance`; several are refused with `several_program_instances` and that program's instances in
    `data.instances`. A named `process_id` is passed on. A successful read binds the server to the program key and
    process ID it passed to the read (from the call's arguments, never from a message); a failed read keeps the
    binding. `select_objects` without `process_id` gets the bound ID; before any read it is refused with
    `no_model_read`, and with another ID with `process_not_read`. The binding lives only in the process.
  - MCP prompts and instructions (`MCP_PLAN.md` §3.3): one prompt per toolset through the SDK's `on_list_prompts`
    and `on_get_prompt` (`design`: `build_system_prompt()`; `assistant`: the new `llm/prompts.py`
    `build_assistant_prompt()`), and short `instructions` per toolset, passed to the SDK's `Server(instructions=...)`.
    An unknown prompt name, or any prompt argument, is a protocol error (`INVALID_PARAMS`).
  - `llm/prompts.py`: the lines that the system prompt shares with the assistant prompt and the instructions are
    constants (`NO_INVENTED_NUMBERS`, `NO_INVENTED_STORIES`, `NO_SIZING_WHEN_GIVEN`, `SLAB_TYPE_RULE`,
    `OPEN_MODEL_READ`, `OPEN_RESULTS_READ`, `SELECT_OBJECTS`), put into the template by `build_system_prompt`; new
    `READ_WITHOUT_CHANGE` and `BINDING_RULE`. `DEFAULT_SYSTEM_PROMPT` is byte for byte the same (SHA-256
    `20e6a4ed…c822b7`, pinned in a test), and so is `build_system_prompt` with `allow_resizing=False` or custom
    instructions.
  - Tests: `tests/test_mcp_assistant.py` (T11, T12, T14, `list_programs`); `tests/test_mcp_server.py` T1 and
    `tests/test_mcp_toolsets.py` T2 now place `list_programs`; live L1 `tests/test_mcp_assistant_live.py` (`--csi`).
    L1 runs the client on a second thread while the test's thread dispatches window messages: the test's thread
    holds its own API object of the program, and the server worker's attach waits on a call into its apartment.
  - Review of 10 December 2026:
    - The several-instances refusal reads only the counted processes (`struct_link`'s `read_instance`, formerly
      `_read_instance`), so `data.instances` equals the count and the other program's instances are not attached
      to. T12 checks that `list_instances` is not called.
    - `tools/model_check.py`: `_attach_args` is public as `attach_args` (used by `binding.py`).
    - `llm/prompts.py`: new constant `NUMBERS_FROM_TOOLS` ("Every number you report comes from a tool result."),
      used with P1 in both `instructions` and in `build_assistant_prompt`. `DEFAULT_SYSTEM_PROMPT` is unchanged.
    - ETABS L1 found that every ETABS read cleared the engineer's selection; fixed in `struct_link`
      (`selection.kept_selection`, see its changelog).
- **MCP milestone M2b: output size, work folder, and the server tools (`MCP_PLAN.md` §2.5, §2.6, §6; 10 December
  2026). The server only; no agent tool schema, prompt, or default changed:**
  - Size limit (`mcp_server/output.py`, `limit_output`): a result whose JSON text has more than 40 000 characters
    goes whole to `<work-dir>/mcp_results/<tool>_<YYYYMMDD-HHMMSS-ffffff>.json`, a new file each time, recorded as
    written by the server. The reply carries `output_too_large`, the size, the limit, the path, the top-level fields
    other than `data`, the scalars of `data`, the closed set of kept keys (`KEPT_KEYS`: `defaults_applied`,
    `not_checked`, `not_read`, `messages`, `warnings`, `notes`) whole, every other entry as key, item count, and
    characters (`omitted`), and the filter arguments of the three inspectors (`FILTER_ARGUMENTS`). When that reply is
    still above the limit, only the path, the counts, the filter arguments, and the error remain.
  - Work-folder policy (new `mcp_server/work_folder.py`): closed mappings of written paths (`WRITTEN_PATHS`), read
    paths (`READ_PATHS`), and `ground_motion` record files (`RECORD_PATHS`). Relative paths resolve against
    `--work-dir`, and the tool gets the resolved absolute path. A written path outside the work folder (after `..`,
    links, and junctions), or onto an existing file this process did not write, is refused with
    `error_type="path_not_allowed"`. The set of written files lives in the process only.
  - `tools/dynamics.py` `is_record_file` (and `RECORD_FILE_SUFFIXES`): the tools' rule for a `ground_motion` that
    names a record file, now public and used by `_resolve_ground_motion` and the server.
  - Server tools `save_project` and `open_project` (new `mcp_server/host_tools.py`), in the design toolset, built on
    `tools/model.py` `save_project` and `load_project`. `open_project` is in `REPLACES_PROJECT` (destructive hint).
  - `AgentRunner.add_host_tools(functions)`: tools of one host for one runner instance. They go through
    `apply_tool_call` with the registry tools' checks; the server registers its tools on every toolset's runner and
    offers them by schema, so a call outside the toolset is `tool_not_available`.
  - Tests: T6 and T13 (`MCP_PLAN.md` §5) and the server tools in `tests/test_mcp_server.py`; the mappings and the
    server tools in `tests/test_mcp_toolsets.py`.
- **MCP milestone M2a: inspector filters, validation before analysis, and the design's analysis basis (`MCP_PLAN.md`
  §2.6, §3.3 P11 and P12, §6; 9 December 2026). The agent, the studio, and the MCP server get them alike:**
  - `inspect_analysis_results`, `inspect_design_results`, and `inspect_detailing_results` take `element_ids`,
    `stories`, `member_types`, and `max_items` (and `sort_by` for the analysis: `moment`, `shear`, `axial`). They
    list at most `defaults.INSPECTOR_MAX_ITEMS` = 50 members by default, governing first (largest force; largest
    design DCR), and every result carries a `filter` record: the filters, the order, the counts matched, returned,
    and left out (by member type; the failing ones for the design), and how to list the rest. An unknown member ID
    or story, or `max_items` below 1, is refused. New module `tools/result_filters.py`; stories are assigned by
    `model_check._query_helpers._StoryResolver` (the rule of `describe_model`), whose read report is now optional.
    Each analysis member gets `member_type` and `story`. Sizes on the 4 x 4 bay, 8-story frame of §2.6, before and
    after: 64 081 and 8 950 (analysis), 49 900 and 7 774 (design), 419 570 and 28 746 (detailing) characters.
  - `inspect_detailing_results` no longer repeats the project schedule (`schedule`, 1 410 lines on that frame) next
    to the members' schedules: aci318 builds the project schedule from the members' lines, which now carry all its
    fields (`total_length`, `shape_code`, `location` added). It adds `weight_by_bar_size`.
  - P11: `run_analysis` runs `validate_model` first. An issue the requested analysis reads refuses it
    (`error_type="invalid_model"`, the validation messages and the structured issues); an issue it does not read is
    reported in `warnings` and the analysis runs (the user's decisions of 9 December 2026). The closed mapping is
    `validation.model.ANALYSIS_READS`; an issue outside it refuses. fem2d is called with `validate=False`, so a 2D
    model with an issue fem2d does not read (for example a group naming a missing joint) is analysed and warned
    instead of refused.
  - `validate_model` returns `issues`, the structured `struct_core.ValidationIssue` of each error, beside `errors`.
  - P12: `run_design` returns `analysis_basis` (the analysis case, its `stiffness_basis`, and `moment_magnified`)
    and, for a gross-section basis, a warning citing ACI 318-25 §6.6.3.1.1. It does not refuse.
  - Tests: `tests/test_inspector_filters.py`, `tests/test_analysis_design_basis.py`, `tests/test_schema_defaults.py`.

### Changed
- **Third follow-up of the M2a review (10 December 2026):**
  - `preliminary_sizing` records its defaults on `project.defaults_applied` too (run_design, the reports and the
    studio read them there), besides its result. The merge of `modify_project` is now the helper
    `tools/model.py` `merge_defaults_applied(project, applied, overridden)`, used by both: sizing again leaves one
    record per (name, applies_to), and a `min_beam_width` or `min_col_dim` the caller gives later removes its record.
  - `DEFAULT_SYSTEM_PROMPT` is unchanged (byte-identical); a test holds the defaults it names (units, Grade 60 rebar,
    150 pcf concrete, 1.5 in cover, 150 kPa bearing pressure, 0.5 m of 18 kN/m³ soil, Risk Category II) against
    `defaults.py` through `in_units`, so a changed default fails it.
  - `unit_text.py` docstring: no model reads the drafting schemas' field descriptions.
  - Tests: `tests/test_schema_defaults.py`.
- **Second follow-up of the M2a review (10 December 2026):**
  - `run_analysis` takes `"static"` and `"modal"`, as its schema says. It no longer hands `"response_spectrum"` or
    `"rsa"` over to `run_response_spectrum`, which dropped `cracked_sections`, `second_order`, `mass_source`,
    `include_self_weight`, `include_shear_deformation`, and `load_case_id` without a word; those types are refused
    (`unsupported_analysis_type`) with a message naming `run_response_spectrum`. The refusal no longer offers
    'response_spectrum'. No caller in the monorepo passed these types except one test.
  - `verify_with_csi` runs the model check (`check_model_for_analysis`, static, and modal with `include_modal`)
    before it reruns the ecosystem analysis and before SAP2000 or ETABS starts: an invalid model is refused
    (`invalid_model`), and the issues the analysis does not read are reported in `warnings`. Before, the rerun
    (struct_link, fem3d) analysed and compared an invalid model. Stored results are compared without a check.
  - `analyse_validated_model` has no parameter defaults: every parameter is keyword-only and required, and
    `_rsa_design_envelope` passes the values it used before (6 modes, self-weight, no mass source, no second
    order), so nothing changes.
  - `preliminary_sizing` reports the rounding step and the least beam depth in `defaults_applied`, and the least
    beam width and column size when `min_beam_width` or `min_col_dim` is not given, from the set it used (metric
    or US customary) and in the model units.
  - `defaults.REBAR_UNIT_WEIGHT` (490 pcf, unchanged): source "conventional unit weight of steel; the ASTM A615
    nominal bar weights equal 3.40 lb/ft per in² of nominal area (489.6 pcf)".
  - The `FloorPlanDraft` field descriptions the vision model reads name their defaults from `defaults.py`
    (`TRIAL_COLUMN_SIZE`, `TRIAL_BEAM_WIDTH`, `TRIAL_BEAM_DEPTH`, `REBAR_FY`, `CONCRETE_UNIT_WEIGHT`, `COVER`). The
    text now reads 0.3 m, 0.5 m, and "60 ksi, ASTM A615 Grade 60" where it read 0.30 m, 0.50 m, and "Grade 60".
  - New module `unit_text.py`, which imports no tool: `value_text` and `sizing_minimum_text` (from the deleted
    `llm/default_text.py`) and `unit_label` with its unit tables (from `tools/units_input.py`). Importing
    `llm/default_text.py` from `vision/schemas.py` was circular (`llm/__init__` imports the runner, which imports the
    tools, which import `vision/schemas.py`). The imports are renamed in `defaults.py`, `llm/schemas.py`,
    `model_check/common.py`, and `tools/design.py`, `loads.py`, `materials.py`, `units_input.py`.
  - README: the signatures of `run_analysis`, `run_time_history`, and `run_response_spectrum` are written from the
    tools; the response spectrum text no longer names `spectrum_points` or a required `spectrum`; the example of
    `run_time_history` passes `record_scale` (it passed `scale_factor`, which the tool refuses).
  - Tests: `tests/test_analysis_design_basis.py` (the response spectrum refusal, `verify_with_csi`, no defaults;
    the one-check test now calls `run_response_spectrum`), `tests/test_schema_defaults.py` (sizing records, rebar
    unit weight, plan-draft descriptions).
- **One model check for every analysis tool (M2a review follow-up, `MCP_PLAN.md` §3.3 P11, 9 December 2026):**
  - `validation.model.check_model_for_analysis(project, analysis_type, tool)` is the P11 check: the tool's refusal
    (`invalid_model`, the validation messages and issues) or the list of warnings. `run_analysis` (static, modal),
    `run_response_spectrum`, and `run_time_history` call it once, before they solve. Before, only `run_analysis` ran
    it: in 3D the two dynamic tools analysed an invalid model unchecked (fem3d does not validate), and in 2D they
    refused, through fem2d's own validation, issues that static and modal analyses only warn about.
  - `ANALYSIS_READS` has the analysis type `time_history`, which reads what a modal analysis reads (no load
    combination, no analysis case of the model). `analysis_issues` refuses an unknown analysis type.
  - `run_analysis` refuses an unknown `analysis_type` before the check, and hands `"response_spectrum"` (`"rsa"`)
    over to `run_response_spectrum` before it. Its static and modal solution is `analyse_validated_model`, which the
    gravity cases of the response spectrum design envelope now use: they run under the response spectrum's check
    and add no warnings of their own. Before, each gravity case ran the check again.
  - fem2d's `model_from_core` is called with `validate=False` in `run_response_spectrum` (also the auxiliary
    second-order cases) and `run_time_history`, which report the warnings in `data["warnings"]`. Their schema
    descriptions state the check, as `run_analysis`'s does.
- **Decisions on the M2a questions (9 December 2026):**
  - `defaults.INSPECTOR_MAX_ITEMS` and `ANALYSIS_SORT_BY`: approval recorded with its date.
  - `REBAR_UNIT_WEIGHT` (490 pcf, unchanged): source "steel density of the ASTM A615 nominal bar weights".
    `REBAR_FU` (90 ksi, unchanged): source "ASTM A615 Grade 60 minimum tensile strength (ASTM table not in
    references/)". `MODAL_DAMPING_RATIO`: source names the 5% damping of the design spectrum of ASCE 7-22 §11.4.5.
  - The JSON `default` of the required `run_design.design_case_id` ("ACI318_25") and
    `run_response_spectrum.analysis_case_id` ("RSA_X") is removed; no other required parameter had one.
  - The preliminary sizing step and minimums are public values of `defaults.py` (`SIZING_STEP_*`,
    `MIN_BEAM_WIDTH_*`, `MIN_BEAM_DEPTH_*`, `MIN_COLUMN_SIZE_*`, `_METRIC` and `_US`), unchanged. The beam width
    cites ACI 318-25 §18.6.2.1(b) (10 in; 250 mm in ACI 318M-25); the others are conventional sizing values.
    `tools/sizing.py` (`SIZING_RULES`) and `llm/default_text.py` read them; `sizing_minimum_text` takes the two
    defaults.
  - `FloorPlanDraft.units` and `normalize_floor_plan_dict` use `defaults.UNITS` instead of a "kN, m" literal.
  - `DEFAULT_SYSTEM_PROMPT`: the footing dimensions are listed by `inspect_design_results` with
    `member_types=["footing"]`.
  - Tests: `tests/test_analysis_design_basis.py` (dynamic tools, unknown type, one check),
    `tests/test_schema_defaults.py` (required parameters, sizing minimums, rebar unit weight),
    `tests/test_design_code_default.py`.
- **Tool schema text from the applied values (M2a item 5, 9 December 2026):**
  - `create_frame_model`'s `col_b` and `col_h` said "trial size 0.40 m"; the tool applies 0.45 m
    (`defaults.TRIAL_COLUMN_SIZE`). Every default a schema description names is now built from the value the tool
    applies (`llm/default_text.py`: `value_text`, `sizing_minimum_text`), and so are the JSON defaults of `units`,
    `eccentricity_ratio`, and `damping_ratio`. The text now reads 0.45 m, 0.3 m, 0.5 m, 0.15 kcf, and 23.56 kN/m3
    where it read 0.40 m, 0.30 m, 0.50 m, 0.150 kcf, and 23.6 kN/m3, and the reported beta default reads 1.
  - `inspect_project` returns the sections (ID, type, material, dimensions), the materials, the load cases (ID,
    load type, number of loads, self-weight), the load combination IDs, and the analysis case IDs, beside the counts;
    its description states exactly that. Its units come from `project.metadata.units.label`, not from a
    `getattr(..., "kN, m")` fallback.
  - The inspector, `validate_model`, `run_analysis`, and `run_design` descriptions state the filters, the validation,
    and the analysis basis.
  - `defaults.CONCRETE_UNIT_WEIGHT`: source "reinforced normal-weight concrete (stone aggregate), ASCE 7-22 Table
    C3.1-2" (was "normal-weight concrete (ACI 318-25 §19.2.4)"; §19.2.4 defines lambda). The value, 150 pcf, is
    unchanged. `ECCENTRICITY_RATIO` cites §12.8.4.2.2 item 2 (was §12.8.4.2), and `MODAL_DAMPING_RATIO` cites
    Commentary C12.9.1.3 (was §12.9.1.3, which requires CQC but states no damping).
  - `tests/test_equal_mass_baseline.py`: the former `diaphragm_3d` model's modal analysis now carries one warning
    (added mass on the unconnected joint CM1); its numbers are unchanged.

### Added
- **MCP server, milestone M1: the server core (`MCP_PLAN.md` §6, 9 December 2026):**
  - `pyproject.toml`: the optional extra `struct_agent[mcp]` (`mcp>=2.3,<3`; installed in `structeng` as mcp 2.3.0)
    and the console script `struct-agent-mcp`. The core install does not change, and the core never imports `mcp`.
  - `mcp_server/server.py`: a stdio server on the SDK's low-level `Server`, started by `struct-agent-mcp` or
    `python -m struct_agent.mcp_server` (`__main__.py`). `--toolset {assistant,design}` and `--work-dir` are
    required, and the work folder must exist; otherwise the server does not start and says on stderr how to set
    them in the client's configuration. `ToolHost` holds one `AgentRunner`, whose project persists between calls,
    limited to the toolset's tools. The tool list is the toolset's registry schemas (`get_tool_schemas`) with the
    hints of §3.2 (`readOnlyHint` for class R, `destructiveHint` for `REPLACES_PROJECT`, `openWorldHint` false).
    Every call goes through `AgentRunner.apply_tool_call`, so a tool outside the toolset is refused with
    `tool_not_available` and a new registry tool needs no server code. At start, the server keeps a duplicate of
    descriptor 1 for the protocol and points descriptor 1, the Win32 standard handle, and `sys.stdout` to stderr.
  - `mcp_server/worker.py`: `ToolWorker`, one thread that runs every call in arrival order inside
    `struct_link.backends.csi.instances.com_apartment`.
  - `mcp_server/output.py`: a result is serialized with `serialize_tool_result`, as for the agent's model, and
    encoded as strict JSON; a non-finite number becomes `"NaN"`, `"Infinity"`, or `"-Infinity"`. A failure is
    returned with `isError: true`.
  - Tests: `tests/test_mcp_server.py` (T1, T3, T4, T5, T7, T8, and T9 of §5, and the required arguments), with the
    SDK's in-memory client; T7 starts the server over stdio. Skipped without the `mcp` extra.
- **MCP server, milestone M0 (`MCP_PLAN.md`, 9 December 2026):** the design plan `MCP_PLAN.md` (decisions of
  9 December 2026 recorded in §7), and `mcp_server/toolsets.py`: the toolsets `assistant` (9 tools) and `design`
  (27 tools), the five `propose_*` tools not offered in v1, the safety class of each of the 41 registry tools, and
  the tools whose result replaces the project. Data only; it needs no `mcp` package. Tests:
  `tests/test_mcp_toolsets.py` (every name is a registry tool, every registry tool is placed once, every tool has a
  class, no tool that would change the engineer's model is offered, and a project-replacing tool replaces the
  runner's project while `modify_project` does not).

- **One check of the design cases, fingerprints computed once (studio Phase 1 item 6 follow-up, 8 December 2026):**
  - `tools/design.py` `design_case_refusal(project, analysis_case_id, fingerprints=None)`: the `AgentError` that
    `run_design` returns for a case it refuses, or None. It holds `run_design`'s case checks, moved without a change
    of message or order: the case exists, it is not a seismic-only response spectrum result, it is current, it carries
    factored actions, it has no allowable-stress combinations, and a response spectrum design has
    `Project.seismic_criteria`. `run_design` calls it. The studio's design dialog lists the cases with it.
  - `tools/model_state.py` `model_fingerprints(project)` (`ModelFingerprints`: static and dynamic) computes both
    fingerprints of a project once. `is_current(project, result, fingerprints=None)` takes them; without them it
    behaves as before. No tool schema changed. `tests/test_design_case_refusal.py`.
- **`describe_model` topic `seismic_criteria` and MC08 user-source rule (`struct_core/SEISMIC_PARAMETERS_PLAN.md` M4, 6 December 2026):**
  - Added `"seismic_criteria"` to `VALID_TOPICS`, `model_check.queries.query_seismic_criteria`, `model_check.__all__`, `tools/model_check.py`, and the `describe_model` schema in `llm/schemas.py`, returning imported criteria (`format_criteria_summary`), `ModelReadReport.seismic_criteria_import` (agreed values/sources, disagreements, invalid values, missing required fields, `not_checked`, notes), and program seismic inventory.
  - Updated `model_check/codes.py` to reuse `struct_core`'s `CODE_LABELS` / `code_key` and added `is_user_seismic_source` / `is_non_program_seismic_source`.
  - Guarded `model_check/combinations.py` (`MC08`) so `Project.seismic_criteria` entries are added only where `kind == "user"` (avoiding double-counting imported `"program"` criteria) and `model_check/results_drift_check.py` (`RC03`) with `is_non_program_seismic_source` so Stage 1 and 2 checks (`RC01`–`RC06`) continue reading what the program states unchanged.
  - Added tests in `tests/test_m4_seismic_criteria_queries.py`.

### Fixed
- **Forward `notes` from `aci_cracked_stiffness_modifiers` and enforce pre-cracked refusal across callers (6 December 2026):**
  - Updated `tools/analysis.py` (`run_analysis`), `tools/dynamics.py` (`_rsa_design_envelope`, `run_response_spectrum`), and `tools/link.py` (`verify_with_csi`, checking before program availability) to pass `notes` into `aci_cracked_stiffness_modifiers` and surface both double-cracking refusals and the ACI 318-25 Table 6.6.3.1.1(a) `"braces taken as columns"` assumption (`tests/test_frame_stability.py`).

### Changed
- **`serialize_tool_result` (`MCP_PLAN.md` M0, 9 December 2026):** the runner's private `_serialize_for_llm` is
  public as `struct_agent.llm.serialize_tool_result`, renamed at every call site (`llm/runner.py`,
  `tests/test_model_check_tools.py`, `tests/test_results_read_tools.py`), so that the MCP server serializes tool
  results as the agent does. No behaviour change.
- **`defaults.DESIGN_CODE` (struct_gui `IMPLEMENTATION_PLAN.md` §1.1 B16, 6 December 2026):** the default design code
  of `run_design`, `"ACI 318-25"`, is defined once in `defaults.py`. `run_design`'s `design_code` and the `run_design`
  tool schema (`llm/schemas.py`) read it; the value is unchanged, so tool schemas, prompts, and results are the same
  (not logged in `research_paper/experiment_run.md`). struct_gui reads it for its design code picker. Test:
  `tests/test_design_code_default.py`.
- **Response spectrum analysis on `Project.seismic_criteria` (`struct_core/SEISMIC_PARAMETERS_PLAN.md` M3, 6 December 2026):**
  - `tools/dynamics.py` (`run_response_spectrum`) & `llm/schemas.py` / `llm/prompts.py`: removed `params`, `sds`, `sd1`, `s1`, `tl`, `r_factor`, `importance_factor`, `system_type`, `site_class`, and `risk_category` from `run_response_spectrum`; added `spectrum` (`"design"` or `"user"`), `design_level: bool = False` (approved Q8), and `modal_case_id` (`ModalAnalysis` case check). `"design"` runs read `S_DS`, `S_D1`, `T_L` from `Project.seismic_criteria.site`, force `design_level=True` (÷ `R/I_e` per direction), and emit `TWO_PERIOD_DESIGN_SPECTRUM_NOTE` (`"two-period design spectrum, ASCE 7-22 §11.4.5 Exception 2"`). Design-level runs enforce `check_rsa_design_scale_factor` (`scale_factor == g * I_e / R`) and apply per-direction `R` and `T_a` in §12.9.1.4 scaling, while elastic recorded-motion / user-curve runs without criteria remain allowed (A2).
  - `tools/seismic_criteria.py` & `defaults.py`: removed `validate_rsa_against_criteria`, `_check_rsa_site_args`, `_check_rsa_system_args`, and `defaults.SITE_CLASS` (Q5); updated `build_rsa_analysis_record`.
  - `validation/model.py` (`validate_model`): calls `struct_core.validate_project` so RSA `modal_case_id` and criteria consistency are checked.
  - `tools/frame_stability.py`: reuses `ACI_CRACKED_INERTIA` and `aci_cracked_stiffness_modifiers` from `fem3d`.
  - Updated `README.md`, `tests/fixtures/equal_mass_baseline.json`, `tests/`, and added `tests/test_rsa_criteria_m3.py`.
- **Combinations, drift/stability readers, RSA envelope/drift, and `run_design` on `Project.seismic_criteria` (`struct_core/SEISMIC_PARAMETERS_PLAN.md` M2b, 5 December 2026):**
  - `tools/loads.py` (`generate_load_combinations`) and `llm/schemas.py` / `llm/prompts.py`: removed `sds`, `rho`, `omega_0`, and `seismic_design_category` arguments and the `"Omit for no vertical seismic effect."` schema text; combinations now read `S_DS`, per-direction `rho` and `Omega_0`, SDC, and `vertical_seismic_effect` from `Project.seismic_criteria`, and fix 100-30 citations to ASCE 7-22 §12.5.1.2(a) (p. 122).
  - `tools/seismic_criteria.py` (`set_seismic_criteria`, `format_criteria_summary`, `validate_rsa_against_criteria`, `build_rsa_analysis_record`): added `vertical_seismic_effect` (`"asce7"` or `"omit"` when site values are omitted), allowed system-less criteria directions only alongside omitted site values, refused `"omit"` when site values are set, surfaced `ev_note` / `missing_systems`, and replaced the `first_sys` pick in `build_rsa_analysis_record` with per-direction `systems`.
  - `tools/frame_stability.py` (`drift_and_stability_checks`): read `C_d`, `I_e`, and `rho` per direction (supporting missing `risk_category` via Table 1.5-2 `I_e`, refusing missing `C_d` or missing `S_1` when §12.12.1.1 may apply, and reporting `C_d`/`I_e`/`rho`/`§12.12.1.1`).
  - `tools/dynamics.py` (`_rsa_design_envelope`, `_rsa_drift_checks`) and `tools/design.py` (`_service_results`, `governing_frame_summary`): replaced `first_sys` picks with per-direction criteria reading (`rho_by_dir`, `S_DS`, `sdc`, `vertical_seismic_effect`, per-direction `R`), skipped the ASCE 7 envelope with a message when `seismic_criteria is None` on elastic recorded-motion RSA, guarded `c.dcr is not None` across DCR aggregations (`analysis.py`, `design.py`, `dynamics.py`), and surfaced `DesignResult.notes` and `failing_system_checks` in `run_design` and `inspect_design_results`.
  - `model_check/combinations.py` (MC08) and `model_check/results_drift_check.py` (RC03): passed explicit `rho` and `vertical_seismic_effect` for MC08's template when `S_DS` is absent, and read per-direction `rho`, `system_type`, `C_d`, and `I_e` from `Project.seismic_criteria` where the CSI program omits them without overriding stated program values.
  - Updated `README.md`, `tests/test_tool_contracts.py`, `tests/test_seismic_criteria_elf.py`, `tests/test_frame_stability.py`, `tests/test_model_state.py`, `tests/test_link_tools.py`, and added `tests/test_m2b_seismic_criteria_readers.py`.

### Added
- **Seismic criteria tool and ELF on criteria (`struct_core/SEISMIC_PARAMETERS_PLAN.md` M2a, 5 December 2026):**
  - Added `set_seismic_criteria` in `tools/seismic_criteria.py` (replacing `tools/seismic_basis.py`), its schema in
    `llm/schemas.py`, and its workflow instruction in `llm/prompts.py`. Sets `Project.seismic_criteria` with optional
    `SeismicSite` (when all site args are omitted, `site` is `None`, `sources["site"]` records `"site values not given"`,
    and the output lists `unavailable_without_site` for recorded-motion RSA), Risk Category (approved
    `defaults.RISK_CATEGORY` `"II"`, reported) and `I_e`, and required per-direction `SeismicSystem` (`system_type` or
    `system_type_x`/`system_type_y`; removed `SYSTEM_TYPE` from `defaults.py`). Records `SeismicValueSource` per
    field, computes SDC (§11.6) when `site` is set, reports Table 12.2-1 limitations without refusing (D6), enforces
    §12.3.4 `rho` rules (requiring `rho` when `sdc` is D–F or unset), and lists changed fields and stale results/ELF
    cases on update.
  - Added `record_seismic_analysis`, `validate_rsa_against_criteria`, `build_rsa_analysis_record`, and
    `format_criteria_summary`. `run_response_spectrum` reads and checks `Project.seismic_criteria` without mutating
    it (refuses missing criteria for design-spectrum or design-level RSA and refuses any argument differing from
    criteria; recorded-motion elastic RSA runs without criteria and records `SeismicAnalysisRecord.note`, while
    `run_design` and §12.9.1.4 scaling refuse without criteria naming `set_seismic_criteria`).

### Changed
- **ELF, readers, and run records moved to `seismic_criteria` / `seismic_analysis` / `elf_record` (`SEISMIC_PARAMETERS_PLAN.md` M2a, 5 December 2026):**
  - Removed the seismic value arguments (`params`, `sds`, `sd1`, `s1`, `tl`, `r_factor`, `importance_factor`,
    `system_type`, `site_class`, `risk_category`) from `apply_lateral_loads` and its LLM schema; ELF now reads
    `Project.seismic_criteria` per direction, refuses missing criteria naming `set_seismic_criteria`, records
    `Project.seismic_analysis` (`SeismicAnalysisRecord`), and stores `elf_inputs` for member-resize regeneration.
  - Moved `tools/model.py` (`_refresh_seismic_loads`), `tools/model_state.py` (`model_fingerprint` hashes full
    `seismic_criteria`), `tools/analysis.py`, `tools/frame_stability.py`, `tools/design.py`, `tools/dynamics.py`,
    `model_check/combinations.py`, and `model_check/results_drift_check.py` (removed `determine_seismic_design_category`)
    from `seismic_basis` / `seismic_params` to `seismic_criteria`, `seismic_analysis`, and `elf_record`.
  - Regenerated `examples/portal_frame_project.json`, `examples/demo_pipeline_project.json`, and
    `tests/fixtures/equal_mass_baseline.json`; added `tests/test_seismic_criteria_elf.py` and updated existing tests.

### Added
- **Load tools refuse patterns with manual loads (`ROADMAP.md` §2, 5 December 2026):** `apply_gravity_loads`,
  `apply_lateral_loads`, and `apply_roof_loads` refuse a target pattern that holds loads their generator did not
  create, and self-weight when another pattern already carries it (`apply_self_weight` too); the message gives the
  loads found and a free pattern ID (rules in `struct_load` and its changelog). A rerun replaces the tool's own
  patterns. When the dead loads go into a `super_dead` pattern, `apply_gravity_loads` says in `data["messages"]`
  that the pattern keeps its type and now carries the dead loads (and the member self-weight, if included). The LLM
  schema descriptions of the target IDs state the rule. Tests: `tests/test_load_target_patterns.py`.

- **Target pattern IDs in the load tools (`ROADMAP.md` §2, 5 December 2026):** `apply_gravity_loads` takes
  `dead_case_id`, `live_case_id`, and `partition_case_id`; `apply_lateral_loads` takes `seismic_case_id` and
  `wind_case_id`; `apply_roof_loads` takes `snow_case_id` and `roof_live_case_id`. The names are those of
  `struct_load.LoadGenerator`, and omitted IDs leave the generator's own (`Dead`, `Live`, `PartitionWeight`,
  `EQ_X`/`EQ_Y`, `Wind_X`/`Wind_Y`, `Snow`, `RoofLive`). A target that names an existing pattern of another load type
  (or another direction), and two targets with the same ID, are refused before any load is applied; for
  `apply_lateral_loads` the seismic and wind targets are checked together. The LLM schemas of `apply_gravity_loads`
  and `apply_lateral_loads` expose the new arguments (without defaults). The stored ELF inputs
  (`seismic_basis.elf_inputs`) include `seismic_case_id`, so a member resize regenerates the ELF loads into the same
  patterns. Tests: `tests/test_load_target_patterns.py`.

### Changed
- `modify_project` (`_refresh_self_weight`): the recomputed member self-weight loads keep the `generated_by` mark of
  the loads they replace, so a later `apply_gravity_loads` still replaces its own dead pattern.

### Fixed
- `apply_gravity_loads` reported the partition case by looking for the ID `PartitionWeight` in the model; it now
  reports the case the call created (`LoadGenerator.partition_case`), or None.
- The design envelope of `run_response_spectrum` found the gravity patterns by ID keywords ("dead", "sdl", "live")
  and missed patterns such as a `super_dead` pattern named `Finishes`. It classifies them by load type
  (`_dead_and_live_ids`, as `run_analysis` does) and combines every live pattern, not only the first.
- **MC08 and `describe_model` did not see the combinations ETABS generates for design (`ROADMAP.md` §1c, found 5
  December 2026):** the live ETABS read now takes them from the API (`struct_link` changelog), so MC08 checks them
  instead of reporting "No load combinations are defined in the model". `describe_model` topic `combinations` gives
  `generated_by_design` for each combination (True, False, or None where the program does not state it). MC08 reports
  a missing ASCE 7-22 combination only when the read saw every combination: a dropped combination item that names no
  combination of the inventory (the generated combinations of an `.e2k` read without ETABS) gives the not-checked
  item "MC08 (missing combinations)" instead, and the combinations that were read are still checked (rule 8 of
  `MODEL_CHECK_PLAN.md` §2). The seismic code gate is unchanged.
- `struct_agent.testing`: the fake model has `RespCombo.GetCaseList_1` and the ETABS table 'Load Combination
  Definitions' (field IsAuto, from `auto_combos`), as probed in ETABS 23.3.2.
- Tests: `tests/test_model_check_api_combinations.py` (offline, with the fake: combinations only in the API, in both,
  differing, only in the text, and the `.e2k` read); `tests/test_etabs_generated_combinations_live.py` (`--csi`: a
  model the test builds, whose generated combinations reach the project, `describe_model`, and MC08).

### Added
- **For the assistant window's trial fixes (`struct_gui` IMPLEMENTATION_PLAN.md Phase A, A3, 5 December 2026).**
  - `llm/runner.py`: `AgentRunner.queue_host_note(text)` puts a host note on the queue of the confirm and reject
    outcomes (`_host_messages`), given as one `[host]` message at the start of the model's next turn. The assistant
    window uses it to tell the chat the findings of its check buttons, which run outside the conversation. Empty
    text is refused. Not a tool.
  - `tools/model_check.py`: each finding row of `check_model` and `check_results` has `has_fix`
    (`ModelCheckFinding.fix is not None`), so that a host enables *Propose fix* from data, not from the check ID.
  - `testing/edit_fakes.py`: the fake program has `View.RefreshWindow(0)` and `View.RefreshView(0, zoom)`, which
    record the call and the selection at each redraw (`refreshed_selections`), for the display call that
    `struct_link` `select_objects` now makes. As ETABS 23 did, `RefreshWindow` of an ETABS fake returns -99.
  - `tools/selection.py`: `select_objects` passes the read model's program to `struct_link` `select_objects`, which
    now needs it to choose the redraw call.
  - Tests: `tests/test_model_edits.py` (a host note reaches the next turn once, after the prompt),
    `tests/test_results_queries_report.py` (`has_fix` of RC02 and of RC05/RC06), `tests/test_selection_tool.py`
    (the redraw after the selection, and no call but identity reads, selection calls, and that display call).
- **Selection in the program and the rows of the items not imported, for the assistant mode (`struct_gui`
  IMPLEMENTATION_PLAN.md Phase A, A2, 5 December 2026).**
  - `tools/selection.py`: the tool `select_objects(objects, process_id=None)` clears the selection of the program
    that holds the read model and selects its joints, frames, and areas (`{kind, id}` with the IDs of the read model,
    as a finding's `raw_objects` give them), through `struct_link.backends.csi.selection.select_objects`. It changes
    only the selection. Objects of other kinds are returned as `not_selectable`; none to select, an unknown ID, an
    ETABS object without a unique name, or another open model is refused before any selection call.
    `program_object_name` gives the program's own name (SAP2000 name, ETABS unique name) from the read report.
    Schema in `llm/schemas.py`, one line in the system prompt, and the runner's tool map.
  - `model_check/report.py`: `dropped_item_rows(read_report)`, one row per item the read could not import (kind,
    label, objects by program name, reason), kinds in order. `check_model` and `check_results` return them as
    `dropped_items`.
  - `struct_agent.testing` (shipped): the fake SAP2000/ETABS program of the offline edit tests, moved from
    `tests/edit_fakes.py` and `tests/edit_fakes_loads.py` to `struct_agent/testing/edit_fakes.py` and
    `edit_fakes_loads.py`, so that hosts (`struct_gui`) test against it without this repository's test folder. It
    gains the selection calls (`SelectObj.ClearSelection`, `GetSelected`, and `SetSelected` of points, frames, and
    areas, as their API pages state) and `CallRecorder`, which records every call made through the session when
    `FakeModel.api_calls` is a list.
  - Tests: `tests/test_selection_tool.py` (selection calls only, ETABS unique names, refusals before any call, the
    runner and schema) and `tests/test_model_check_tools.py` (the dropped-item rows). The edit tests import the fake
    from `struct_agent.testing.edit_fakes`.
- **Edits by prompt, milestone E4 (`MODEL_EDITS_PLAN.md` §7, 2 December 2026): "Edits" part of the model check
  report and documentation.**
  - `model_check/edits_report.py`: `edits_view` builds the structured edits section directly from `EditLog`, with
    log metadata, summary counts, and per-entry tables (purpose, status, undo state, confirmation, copy folder, lock
    transitions, change list rows with object labels/old/new/status, messages, and defaults applied).
  - `model_check/report.py`: `render_markdown`, `render_html`, and `write_report` accept `edits: Optional[EditLog] = None`
    and render `## Edits` (plus the `Edits:` summary line/badge) reusing the existing table and default helpers.
  - `tools/model_check.py` (`export_model_check_report`) and `llm/schemas.py`: automatically loads the model's edit
    log (`edits.load_log`) when present beside `read_report.model_file`, passes it to `write_report`, and returns
    `edit_entries` in the tool output.
  - `edits/summary.py`: extracted shared `target_label` helper (exported in `edits/__init__.py`) reused by both
    `change_list_lines` and `edits_report.py`.
  - Tests: `tests/test_edits_report.py` (Markdown/HTML rendering, empty logs, `export_model_check_report` with and
    without an edit log, corrupt-log failure, schema check).

### Fixed
- **Part 0 fix to E3 (`MODEL_EDITS_PLAN.md` §4.5, 2 December 2026): complete load-pattern usage check across all
  deletion paths.**
  - `edits/kinds.py`: `deletion_users` and `write_state` pass `program` and call `struct_link`'s canonical
    `load_pattern_deletion_users` (used at proposal, pre-apply check, and write).
  - `edits/proposals.py` and `edits/load_proposals.py`: updated undo limit and proposal notes to reflect the full
    database-table, auto-load, case-load, mass-source, and combination check.
  - Tests: updated `tests/edit_fakes_loads.py`, `tests/test_load_edits.py` (area uniform-to-frame, frame gravity,
    joint displacement, notional base patterns, ETABS shell uniform load sets and P-Delta, and unread-place refusals),
    and `tests/test_load_edits_live.py` (`--csi`, live SAP2000 frame gravity and area uniform-to-frame refusals and
    ETABS joint ground displacement refusal).

### Added
- **Edits by prompt, milestone E3 (`MODEL_EDITS_PLAN.md`, 2 December 2026): loads, cases, and combinations in
  SAP2000 27 and ETABS 23.**
  - Agent tools `propose_load_edit(add_pattern=None, frame_loads=None, case_loads=None, process_id=None)` (exactly
    one) and `propose_combination_edit(combination, terms, combo_type=None, process_id=None)` (`tools/model_edit.py`,
    schemas, the system prompt line). They only propose, like the other edit tools.
  - `edits/load_proposals.py`: `load_change_list` (an added pattern, with every argument required; the distributed
    force load of one pattern on a selection of `expand_selection`, which replaces the pattern's loads on each frame,
    in model units with `force_unit` and `length_unit` overrides; pattern loads of a linear static case set or added,
    the others kept). `edits/combination_proposals.py`: `combination_change_list` (a new combination with
    `combo_type`, or terms of an existing one changed or added; its type is never changed).
  - Edit kinds `load_pattern`, `frame_distributed_loads`, `static_case_loads`, and `combination` in the closed
    `KINDS` map. `kinds.deletion_users`: an added pattern, case, or combination is deleted by an undo only while
    nothing names it; the undo proposal, the apply check, and the write each refuse otherwise and name the users.
  - `tools/units_input.REALISTIC_RANGES["line_load"]`: a frame line load magnitude from 0.001 to 100 kip/ft (approved
    by the user on 2 December 2026); a value outside it is refused as a unit slip. Moment loads are not proposed.
  - Tests: `tests/test_load_edits.py` (fake program: every kind applied and undone, each undo refusal, the refusals
    of each tool argument) and `tests/test_load_edits_live.py` (`--csi`, both programs, with a locked model).

### Changed
- **The rows of a frame modifier or section edit show the section's modifiers and the effective product** before and
  after (`frame_proposals._Sections`, `PropFrame.GetModifiers`). SAP2000 and ETABS multiply the object modifiers by
  those of the frame's section (CSI Analysis Reference Manual §7.8, p. 7-18); when a section modifier is not 1, a
  note says so with an example of the effective value.
- `kinds.read_state` and `write_state` take the row's `EditTarget` (and `write_state` the program), so that a kind
  can use the target's load pattern.

### Fixed
- An unknown group or ETABS story in `propose_frame_edit` came back as `csi_attach_or_read_failure`; the proposal
  layer now converts the `CsiApiError` to `edit_refused`.

### Added
- **Edits by prompt, milestone E2 (`MODEL_EDITS_PLAN.md`, 2 December 2026): frame edits in SAP2000 27 and ETABS 23.**
  - Agent tool `propose_frame_edit(selection, section=None, modifiers=None, releases=None, process_id=None)`
    (`tools/model_edit.py`, schema, one system prompt line). It only proposes, like the other edit tools.
  - `edits/frame_proposals.py`: `expand_selection` (frame names, a group, or a story with `members` from
    `MEMBER_ROLES`; ETABS stories by `GetNameListOnStory` and the design orientation; SAP2000 levels of the read
    model, by the upper end of each frame, else refused with "SAP2000 has no stories; use a group or names"),
    `modifier_updates`, `releases_state` (unstable sets refused by the rule of the `SetReleases` API pages; partial
    fixity springs of released degrees of freedom, with `force_unit` and `length_unit` overrides), and
    `frame_change_list` (one row per frame object and kind whose state changes; ETABS label and story; a missing
    section and frames with an auto select list refused).
  - Edit kinds `frame_section`, `frame_modifiers`, and `frame_releases` in the closed `KINDS` map.
  - Tests: `tests/test_frame_edits.py` (fake program, every kind, the undo of all-ones modifiers, the story filter,
    the SAP2000 story refusal, unstable releases, a failed row rolled back) and `tests/test_frame_edits_live.py`
    (`--csi`, both programs).

### Fixed
- **A COM error during an edit (E1):** `check()` turns a nonzero return code into `CsiApiError`, but a comtypes
  `COMError` (the program busy or showing a dialog) passed through `apply_rows`, `apply_change_list`, and
  `AgentRunner.confirm_edit`. It left an applied row without its restore, the log entry `in_progress`, and no message
  to the model. It is now handled like `CsiApiError` (`struct_link.backends.csi.com.CSI_CALL_ERRORS`): the row is
  restored, the entry is logged as `rolled_back` or `failed`, and the host message is queued. A COM error when the
  engineer's units are set back after an applied list is logged on the entry, which keeps its status. The edit tools
  return a COM error as a failure.

### Added
- **Edits by prompt, milestone E1 (`MODEL_EDITS_PLAN.md`, 1 December 2026): the edit pipeline with the RC02 scale
  factor, end to end, in SAP2000 27 and ETABS 23.**
  - `edits/` package: `proposals.py` (`rsa_fix_change_list`: the scale factor of the RC02 finding's
    `ModelCheckFinding.fix` times V/V_t, rounded up by `round_up` to `defaults.SCALE_FACTOR_SIGNIFICANT_FIGURES`;
    `undo_change_list`; `check_fix_basis` reads V_t and V again through the API and requires the finding's numbers),
    `session.py` (`EditSession`: one pending change list per model, `register`, `confirm` only by a host control
    `gui` or `cli` with the digest shown, `apply` only of a confirmed list, `reject`), `apply.py` (model file, lock,
    and old states checked; save to its own name and copy of the model's files; unlock; each row applied and read
    back exactly; rollback of the list when a row fails; the log written after each step), `log.py` (one log per
    model, `<model folder>/struct_agent_edits/<stem>_edit_log.json`; `unsaved_edit_time`), `kinds.py` (closed map
    of edit kinds to program calls), `attach.py` (`EditRefused`; attach by process ID, or the only instance), and
    `summary.py` (text of change lists and log entries for the host and the model).
  - Agent tools `propose_fix`, `propose_undo`, and `describe_edits` (`tools/model_edit.py`, schemas, one system
    prompt line). They only propose: no tool applies or confirms an edit.
  - `AgentRunner.edit_session`, `confirm_edit(change_list_id, digest, host)`, and `reject_edit(change_list_id)` for
    the host; `EditProposalEvent` after a `propose_*` result.
  - `import_open_model` and `import_open_results` refuse an ETABS model with edits applied after its last save,
    because the `.$et` of the last save does not hold them.
  - Defaults `SCALE_FACTOR_SIGNIFICANT_FIGURES` (4) and `EDIT_FOLDER_NAME` (`struct_agent_edits`), approved
    1 December 2026 (`MODEL_EDITS_PLAN.md` §9 Q5, Q3), reported in every change list.
  - RC02 findings carry `fix` (`SuggestedFix`) where V_t is below V.
  - Tests: `test_model_edits.py` (offline, with the fake program of `edit_fakes.py`, including a scripted model
    that calls every tool and invented names and gives no Set call), `test_model_edits_live.py` (`--csi`), and the
    RC02 `fix` in `test_results_checks.py`. With `--csi`, the test session restores `ETABS.ini` and
    `SAP2000v27.ini` (conftest).

### Added
- **Results queries, report, and tools (`RESULTS_QUESTIONS_PLAN.md` R4, 29 November 2026; Stage 2 complete):**
  - `model_check/results_queries.py`: `describe_results_topic(project, topic)` with the topics `case_status`,
    `base_reactions`, `modal`, `story_drifts`, `story_forces`, and `design_summary` (`VALID_RESULTS_TOPICS`; one
    `query_*` function per topic). Every value is the program's, from the `ResultsReadReport`, in the model's units
    (six significant digits), with program labels. Objects are named through `ModelReadReport.format_object`, and
    name lists are cut at `OBJECT_LIST_LIMIT`. What was not read is listed with its reason. Results are reported
    whatever code the model states; `design_summary` says whether RC06 checks that code. `design_summary` reuses the
    RC06 grouping and names the member with the largest value of each quantity.
  - The results part of the model check report (`model_check/results_report.py`, `ResultsPart`, rendered by
    `report.py`): the results read, the case status table, the combinations read and not read, the entries not read
    with their reasons, the findings of RC01-RC06 by severity, the grouped not-checked entries, and the applied
    defaults (`drift_limit_structure_type`, `beta_stability`), in Markdown and HTML, with the M4b rules.
    `render_markdown`, `render_html`, and `write_report` gain `results` (None: no results part). The model check
    report may be None when only the results checks were run. The Stage 1 report is unchanged (byte-identical on
    both user models).
  - Agent tools `check_results(project, checks=None, drift_limit_structure_type=None, beta_stability=None)` (stores
    `project.results_check_report`) and `describe_results(project, topic)`, with schemas, runner registration, and
    one system-prompt line after the Stage 1 line. `check_results` refuses a row outside Table 12.12-1 and a beta
    that is not a positive number. `export_model_check_report` writes the results part when `check_results` was run,
    and needs `check_model`, `check_results`, or both. Its result gains `results_counts`. `import_open_results` resets
    `results_check_report`.

### Fixed
- `import_open_model` and `import_open_results` no longer change the engineer's ETABS model (`ROADMAP.md` §1c,
  1 December 2026; `struct_link/CHANGELOG.md`): an ETABS model is read from the `.$et` of its last save. Both tools
  return `saved_state` ("Read from the model as last saved at <time>; changes made after that save are not
  included."; None for SAP2000), and the model check report shows it in its header as "Saved State". Tests:
  `tests/test_model_check_queries_report.py` (the report row) and `tests/test_etabs_saved_text_live.py` (`--csi`).
- RC03: a not-checked reason taken from a not-read entry ended with two periods ("drift envelope..") in the
  acceptance run on the SAP2000 user model. Both RC03 reasons now use `results_common.sentence`.
- Results checks, code gate of a response spectrum case (`ROADMAP.md` §1c, Stage 2 follow-up (3), 1 December 2026):
  RC03 of a case whose function states another code (ASCE 7-16) gave the reason of the §12.9.1.2 scale, because the
  design spectrum test came before the code gate (`RESULTS_QUESTIONS_PLAN.md` §7 Q4). RC01, RC02, and RC03 now test
  the code of the case's functions first; such a case gets the code-gate reason whatever else the check lacks.
  RC02 and RC01 had the same order (a load not along X or Y, or no stated modal case, came first).
- RC03 and RC05 recorded the defaults `drift_limit_structure_type` and `beta_stability` as applied even when no case
  was compared with the limit (for example an ASCE 7-16 model, or no drift rows). They are now recorded only when at
  least one case was compared with Delta_a (RC03) or with theta_max (RC05).

### Added
- **Results check RC06 (`RESULTS_QUESTIONS_PLAN.md` R3, 29 November 2026; `model_check/results_design_check.py`):**
  the program's concrete frame design results. Error: a member with error text, or a PMM ratio (check option) or joint
  shear ratio above 1.0. Warning: a member with warning text and no error. The beam/column capacity ratio is reported
  but not judged, because the API documentation and the CSI design manual define it oppositely. Members are grouped
  by design type, section, and the program's exact text. Each finding names them by program label, with the section,
  the design combinations, the largest values, and the text, quoted verbatim. The clause is the program's design
  code. Gated by `codes.design_code_gate` on the code the program states (ACI 318-19 or 318-25). Not checked where the
  design was not run or the model is unlocked.
- `import_open_results` reads the concrete design summary. Its summary gains `concrete_design_code` and
  `n_concrete_design_rows`, and its schema description says so.

### Changed
- **RC03, W of §12.9.1.4.2 (R2b review):** W uses the mass source of the response spectrum case's modal case
  (`results_common.modal_mass_source`, `case_mass_source`). That is the mass source the program states for the case.
  Otherwise, by CSI Analysis Reference Manual §17.21.3, it is the default mass source for a case from zero initial
  conditions, or the mass source of the case whose stiffness it uses. V / C_s is used only where the pattern's case
  uses the same mass source (§17.21.4). The finding names the mass source. A mass source that the read does not
  hold, a modal case of unknown mass source, or missing joint masses of that mass source gives "not checked" with
  the reason.
- **RC04 (R2b review):** without a stated rigid or semirigid diaphragm, the reason says whether the model defines no
  diaphragm or assigns none, and how to get the check (a diaphragm assignment at the story levels).

### Added
- **Results checks RC04 and RC05 (`RESULTS_QUESTIONS_PLAN.md` R2b, 29 November 2026):** in the registry of
  `run_results_checks`, which gains `beta_stability`.
  - RC04 (`model_check/results_torsion_check.py`; ASCE 7-22 §12.3.2.1.1, Table 12.3-1, Table 12.3-1a, §12.8.4.2.1):
    TIR = Delta_max / Delta_avg of each story under the linear static case of each auto seismic pattern with
    accidental torsion, the largest over the steps. Warning above 1.2 (Type 1 torsional irregularity) and above 1.4
    (the further rows of Table 12.3-1a; ASCE 7-22 has no Types 1a and 1b). Not checked for a pattern without
    eccentricity, or where the model states no rigid or semirigid diaphragm.
  - RC05 (`model_check/results_stability_check.py`, inputs in `results_stability_inputs.py`; §12.8.6.1, §12.8.7,
    Eqs. 12.8-18 and 12.8-19): theta = P_x (Delta_xe / h_sx) / V_x of each story against theta_max (error) and 0.10
    (info). P_x = 1.0 D + 0.5 L with L = 0.8 L_0 or 0.4 L_0 by the intensity of each live pattern's uniform area loads
    (above 100 psf and 4.79 kN/m2 or not); Dead and Super Dead as D, Live and Reducible Live as L_0, Roof Live left out
    (plan §7 Q3), each pattern reported. Delta_xe at the center of mass (ETABS diaphragm displacements), else the
    largest story drift (an upper bound, said so), and at the edges where TIR > 1.2 (§12.8.6.5). A case the program
    ran with P-delta has theta divided by (1 + theta), and the finding states the P-delta of the case.
  - `defaults.BETA_STABILITY` (1.0, plan §7 Q3, approved 29 November 2026): beta of Eq. 12.8-19, reported in
    `defaults_applied`, checked against 1.25 / Omega_0 (not checked when Omega_0 is not stated).
  - SAP2000 story forces (from the column end forces at the top of each story) and edge drifts (the extreme column
    lines) computed by `model_check/results_story_computed.py` in `import_open_results` (source "computed"); not
    computed where walls, braces, or dropped objects carry load across a story.
- **Code gate (`model_check/codes.py`; plan §7 Q4, approved 29 November 2026):** one closed mapping `CODE_LABELS` from
  the code labels of auto seismic patterns, spectrum function types, and concrete design preferences to a code key; a
  label outside it is unclassified and unsupported. RC01-RC05 run only where the pattern and the spectrum function of
  each case state ASCE 7-22 or no code; MC06, MC10, and the seismic combinations of MC08 only where every stated
  seismic code is ASCE 7-22; MC09 only where the concrete code is ACI 318-19 or 318-25. Another code gives "not
  checked" with the stated code; no stated code runs against ASCE 7-22 (ACI 318-25) and the finding says so.
- Tests: `tests/test_results_checks_r2b.py` (offline: each gate, the case lookup, W from the masses, RC04, RC05, the
  computed story results) and `tests/test_results_checks_r2b_live.py` (`--csi`: a torsionally irregular frame with
  a heavy soft story and a clean frame in SAP2000 27 and ETABS 23, against a hand calculation and the programs'
  tables); `tests/test_frame_stability.py` (the reported drift-row default).

### Changed
- **The case of an auto seismic pattern (R2b):** RC02 and RC03 find the results of a pattern through the linear static
  case(s) whose loads are that pattern alone at scale factor 1.0 (`results_common.pattern_cases`), not by the
  pattern's name; a pattern without such a case is not checked, with that reason.
- **W of §12.9.1.4.2 (R2b):** where the program reports no C_s (ETABS), RC03 takes W from the program's assembled
  joint masses of the default mass source, restrained joints excluded, times g; V / C_s is kept where SAP2000
  reports C_s. The finding states which source gave W.
- `tools/frame_stability.drift_and_stability_checks` takes the list of applied defaults and records
  `DRIFT_LIMIT_STRUCTURE_TYPE` in it; `run_analysis` and `run_response_spectrum` report it in `defaults_applied`.
- `import_open_results` and the `import_open_results` and `check_model` tool schemas describe the new reads and the
  code gate.

### Added
- **Results checks RC01-RC03 (`RESULTS_QUESTIONS_PLAN.md` R2, 29 November 2026):** `run_results_checks(project,
  checks=None, *, drift_limit_structure_type=None, defaults_applied=None)` returns a `ModelCheckReport` of the checks
  on a project read by `import_open_results` (new modules `model_check/results.py`, `results_drift_check.py`, and
  `results_common.py`; a registry of `ResultsCheckSpec`). Every value comes from the results report or the inventory.
  A check that lacks a value is "not checked" with the reason, and on an unlocked model every check is.
  - RC01 (ASCE 7-22 §12.9.1.1, p. 127): summed modal mass participation of the modal case of each response spectrum
    case, in each horizontal direction the case loads, below 0.90.
  - RC02 (§12.9.1.4 and §12.9.1.4.1, p. 128): V_t of a response spectrum case below V of the auto seismic pattern in
    the same direction, with V/V_t, the scale factor that brings V_t to V, and the period basis of V. A user period
    above C_u T_a (Table 12.8-1 and Eq. 12.8-8, p. 125, from the stated C_t, x, S_D1, and the model height) is
    reported, because V then does not follow §12.9.1.4.1.
  - RC03 (§12.8.6.5, §12.9.1.2, §12.9.1.4.2, §12.12.1, §12.12.1.1, Table 12.12-1): C_d d / I_e against
    Delta_a / h_sx, for the auto seismic patterns and for the response spectrum cases whose function is the ASCE 7-22
    design spectrum. Their drifts are brought to the scale of §12.9.1.2 by g I_e / (R SF), and multiplied by
    C_s W / V_t where S1 >= 0.6 (C_s of Eq. 12.8-7, p. 124). The Risk Category comes from I_e by Table 1.5-2 (p. 5),
    and the finding says so. Where the SDC is D-F (stated, or from S_DS and S_D1 by
    `determine_seismic_design_category`) and rho > 1, drifts between Delta_a / rho and Delta_a are a warning, because
    the model does not state the system. SAP2000 response spectrum cases are not checked (no envelope drifts).
- `defaults.DRIFT_LIMIT_STRUCTURE_TYPE` ("all_other", plan §7 Q1, approved 29 November 2026): the row of Table
  12.12-1, reported in every RC03 finding and in `defaults_applied`. `tools/frame_stability.py` passes it to
  `struct_load.allowable_story_drift`, so its results do not change.
- Tests: `tests/test_results_checks.py` (offline: every check with and without its problem, and every not-checked
  path) and `tests/test_results_checks_live.py` (`--csi`: seeded and clean models in SAP2000 27 and ETABS 23).
- **`import_open_results(program, process_id=None)` (`struct_agent/RESULTS_QUESTIONS_PLAN.md` R1, 29 November
  2026):** attaches to the running SAP2000 or ETABS, reads the model (as `import_open_model`) and its results through
  `CsiLiveSession.read_results()`, stores the `ResultsReadReport` on `project.results_read_report`, and detaches
  without closing or changing anything. The tool result carries a summary (case status, counts, and the reasons of
  everything not read); the values stay on the project. Registered in `AgentRunner` and `llm/schemas.py`, exported
  from `struct_agent.tools` and `struct_agent`. The argument checks of `import_open_model` moved into the shared
  helper `_attach_args`.
  - SAP2000 story drifts are computed from the joint displacements by `computed_story_drifts` (new module
    `struct_agent/model_check/results_drifts.py`), which reuses `tools.frame_stability.story_drifts` and
    `struct_core.frame_stories`: the relative displacement of largest magnitude over the column lines of each story,
    and its ratio to the story height. Response spectrum cases are listed as not computed, because the difference of
    two envelope displacements is not the drift envelope.
  - Tests: `tests/test_results_read_tools.py` (offline: drifts against a hand calculation, the tool with a mocked
    session, the schema) and `tests/test_results_read_live.py` (`--csi`: a two-story frame built and analysed by raw
    API calls in SAP2000 27 and ETABS 23; base reactions, periods, mass ratios, and ETABS story drifts equal the
    program's display tables within their rounding; the SAP2000 drifts equal a hand calculation from the joint
    displacements; a case left unrun gives its not-read entry; the model stays locked and unchanged).

### Changed
- **Model checker M4c (`struct_agent/MODEL_CHECK_PLAN.md` §3.2, 29 November 2026):**
  - MC03 reads the joints that frame auto-meshing connects from `ModelReadReport.frame_mesh_joints`. The regex over
    the "AtJoints(...)" read messages is deleted (`update_rule.md` rule 13). The MC03 results on both user models are
    unchanged.
  - The report groups dropped items of one kind with the same reason into one row that lists their objects, for
    example "8 dropped combinations" with "8 combinations: UDCON5, ..., UDCON12". The heading shows "N entries in M
    rows" when rows are grouped.
  - Tests: `test_report_groups_dropped_items_with_the_same_kind_and_reason`. The MC03 test now feeds the structured
    record and checks that an "AtJoints" message is not read back. The fixtures that stand for ETABS live reads state
    `unique_name`.
- **Model checker M4b: a readable check report (`struct_agent/MODEL_CHECK_PLAN.md` §3.2, 29 November 2026).** Presentation
  and message text only. On both user models, every check gives the same findings (check, severity, objects, clause)
  and the same number of not-checked entries as before.
  - Added `struct_agent/model_check/names.py`: `OBJECT_LIST_LIMIT = 10` (presentation only), natural sort order, and the
    object lists of messages and reports, built from (kind, ID) data through `ModelReadReport.format_object`.
  - Rewrote `report.py`: findings are ordered by severity, check ID, and the natural order of the first object's name
    (UDCON5 before UDCON10) in both formats. An object list shows its count and at most 10 names ("310 frames: 1, 2, …,
    10 and 300 more"), and the full list goes in an appendix at the end. Not-checked entries with the same item and
    reason are one row that lists their objects. Dropped items name their objects with program labels. Markdown
    findings, not-checked entries, and dropped items are numbered blocks, so long text wraps at spaces and no line
    exceeds 400 characters.
  - Check messages name joints and frames with their program labels (MC02, MC03) and carry structured
    `NotChecked.objects` (MC01 dropped references, MC03, MC08 unrecognized patterns, MC10 semi-rigid diaphragms). The
    MC08 load factors read as expressions ("1.3 DEAD + 1 LIve - 1 EQx"), not dict syntax. The MC02 default note and the
    MC01 dropped-objects reason no longer use brackets or internal type names. Dropped-item samples end with "and N
    more", not "...".
  - `check_model` returns the labeled objects of each not-checked entry.
  - Added tests in `tests/test_model_check_queries_report.py`: a model with 300 flagged frames (line length, the appendix
    holds every frame), no Python list or dict syntax in any message, ETABS labels in findings and not-checked entries,
    grouped rows, and natural order. Updated `tests/test_model_check_rules.py` and `tests/test_model_check_live.py`.

### Added
- **Model checker M4: read-only queries, Markdown/HTML reports, agent tools, and live acceptance (`struct_agent/MODEL_CHECK_PLAN.md` §5, §6 M4, §7, 29 November 2026):**
  - Added read-only model queries in `struct_agent/model_check/queries.py` (with helpers in `_query_helpers.py`) covering `sections`, `load_patterns` (integrated joint, frame, shell, and self-weight totals by story and global direction), `cases`, `combinations`, `mass_source` (program-stated and mapped `struct_core`), `materials`, and `stories`, naming objects with program labels and listing items not included with reasons.
  - Added Markdown and self-contained HTML report writers in `struct_agent/model_check/report.py` (`render_markdown`, `render_html`, `write_report`), rendering model metadata, findings grouped by severity with program labels and clauses, `not_checked` entries, dropped items grouped by kind, and `defaults_applied`.
  - Updated `run_checks` (`registry.py`) to record applied defaults on `ModelCheckReport.defaults_applied`.
  - Added `check_model`, `describe_model`, and `export_model_check_report` in `struct_agent/tools/model_check.py`, exported from `struct_agent.tools` and `struct_agent`, registered in `AgentRunner` and `llm/schemas.py` (each stating the program model is not changed), and updated `import_open_model` to store `read_report` on `project.read_report`.
  - Added one system-prompt line in `llm/prompts.py` on when to use `import_open_model` and `check_model`.
  - Added offline tests in `tests/test_model_check_queries_report.py` and `tests/test_model_check_tools.py`, and live `--csi` acceptance tests in `tests/test_model_check_live.py` (raw-API seeded six-error and clean two-story frames in SAP2000 27 and ETABS 23).
  - Updated `struct_agent/README.md`, root `README.md`, `ROADMAP.md`, and `struct_agent/MODEL_CHECK_PLAN.md`.

### Changed
- **Model checker M3c cleanup (`struct_agent/MODEL_CHECK_PLAN.md` §6 M3c, 28 November 2026):**
  - Split `struct_agent/model_check/checks.py` into focused modules (`common.py`, `joints.py`, `loads.py`, `mass.py`, `combinations.py`, `stiffness.py`, `registry.py`) keeping all functions <= 80 lines and preserving the public exports of `struct_agent.model_check` unchanged.
  - Updated `check_mc01` (`joints.py`) to read structured `ValidationIssue` records from `struct_core.validate_structural_model_issues` directly, removing `_extract_mc01_objects` and `_parse_python_list_suffix`.
  - Updated `run_checks` (`registry.py`) to emit one `NotChecked` entry for each `"unclassified"` dropped item stating that the table was not read and is not classified so checks may miss data it holds (`tests/test_model_check_rules.py`).

### Added
- **Model checks M3: structured dropped items, MC06 severity, and MC07–MC10 (`struct_agent/MODEL_CHECK_PLAN.md` §4 & §6 M3, 28 November 2026):**
  - Replaced free-text `_dropped_*` helpers in `struct_agent/model_check/checks.py` with structured `DroppedItem.kind` filtering (`_dropped_by_kinds`), and updated `AgentRunner` (`llm/runner.py`) read-report serialization to include `dropped_counts_by_kind` and structured `dropped_items`.
  - Updated `MC06` so floor live load included in a mass source without storage live patterns emits `severity="info"` rather than `"warning"`, noting §12.7.2 Item 1 and asking for confirmation.
  - Added `COMBINATION_FACTOR_TOLERANCE = 0.01` (`struct_agent/defaults.py`, approved 28 November 2026) and implemented `MC07` (unrecognized/blank pattern types), `MC08` (ASCE 7-22 §2.3.1 / §2.3.6 / §12.4.2 load combinations via `generate_asce7_combinations`, checking stated `S_DS`/`rho` including design-preference `rho` fallback with explicit source reporting and conflicting `S_DS` warning per §12.4.2.2, and checking explicit design-preference automatic combination flags when no combinations exist without assuming defaults), `MC09` (concrete frames with gross stiffness in lateral-load models per ASCE 7-22 §12.7.3 / ACI 318-25 §6.6.3.1.1, grouped by section), and `MC10` (reusing `check_rigid_diaphragm_eligibility` per ASCE 7-22 §12.3.1.2 / Table 12.3-1, with `NotChecked` for semi-rigid diaphragms).
  - Updated and expanded tests in `tests/test_model_check_rules.py` and `tests/test_model_check_tools.py`.

### Added
- **Deterministic model checks MC01–MC06 and check registry (`struct_agent/MODEL_CHECK_PLAN.md` §4, M2, 27 November 2026):**
  - Added `COINCIDENT_TOLERANCE` (`0.001 m`, approved 27 November 2026) in `struct_agent/defaults.py`, converted to
    model length units and recorded in `defaults_applied` / `project.defaults_applied`.
  - Added `struct_agent/model_check/` (`checks.py`, `__init__.py`) exporting `CHECK_REGISTRY`, `CheckSpec`,
    `CheckFn`, `run_checks`, and `check_mc01`–`check_mc06` with Rule 8 `dropped_items` / `inventory` guards:
    - `MC01`: model integrity via `struct_core.validate_structural_model(model, raise_error=False)`.
    - `MC02`: coincident unconnected joints via 3D spatial hash grid within `coincident_tolerance`.
    - `MC03`: joints with no frame/shell, support, or added mass, treating joints on auto-meshed frame spans or
      auto-meshed shells as connected or `NotChecked` when auto-meshing was dropped.
    - `MC04`: support restraint check for global `UX`, `UY`, `UZ` (2D: `UX`, `UY`), excluding rigid diaphragms and
      recording the full mechanism check as `NotChecked`.
    - `MC05`: self-weight load pattern check against `read_report.inventory.load_patterns` (ASCE 7-22 §2.3, §3.1.1).
    - `MC06`: mass source check against `read_report.inventory.mass_sources` and ASCE 7-22 §12.7.2 (double-counted
      self-mass, omitted dead/super-dead loads, storage vs ordinary/roof live loads, and default vs non-default
      mass sources).
  - Added offline unit tests in `tests/test_model_check_rules.py`.
- **Open CSI model attachment tool (`struct_agent/MODEL_CHECK_PLAN.md` §5, M1, 27 November 2026):**
  Added `import_open_model(program, process_id=None)` in `struct_agent/tools/model_check.py`, exported from
  `struct_agent.tools` and `struct_agent`, registered in `llm/schemas.py` (`ENGINEERING_TOOL_SCHEMAS`) and
  `AgentRunner` (`llm/runner.py`, storing `self.read_report` and summarizing `object_labels`/`inventory` for LLM
  context), which attaches to a running SAP2000 or ETABS instance via `BaseLiveSession.attach`, reads the open
  model with `allow_partial_import=True`, and detaches without closing the program or changing the open model,
  with offline and live `--csi` tests in `tests/test_model_check_tools.py`.

### Changed
- **Accidental torsion, modal damping, and core RSA solver (`struct_load/ACCIDENTAL_TORSION_PLAN.md` M5, 27 November 2026):**
  - Added `eccentricity_ratio` (`Optional[float] = None`, default `0.05` on 3D rigid `axis='Z'` diaphragm models,
    defined once in `defaults.ECCENTRICITY_RATIO` and reported in `defaults_applied`) and `MODAL_DAMPING_RATIO`
    (`0.05` in `defaults.py`, used and recorded in `defaults_applied` when `damping_ratio=None` in
    `run_response_spectrum`) to `apply_lateral_loads` (`tools/loads.py`) and `run_response_spectrum`
    (`tools/dynamics.py`), with one-sentence ASCE 7-22 §12.8.4.2 descriptions in `llm/schemas.py` and `README.md`.
    When a model has no horizontal rigid diaphragm and `eccentricity_ratio` is omitted, both tools report in
    `messages` that accidental torsion (§12.8.4.2) was not applied; when `eccentricity_ratio > 0` is given on such
    a model, both refuse with an explicit input/clause error. Any mismatch between `damping_ratio` and
    `params.damping_ratio` is refused via `validate_modal_damping`.
  - Moved 3D `run_response_spectrum` onto `fem3d.solve_response_spectrum_from_core`, keeping the §12.9.1.1 90%
    mass participation check and `cracked_sections` / `second_order` options, combining centered RSA and static
    torsion results in `_rsa_design_envelope`, and updating `run_response_spectrum` schema text for `damping_ratio`
    to clarify CQC modal damping only against the 5%-damped ASCE 7 design spectrum (§11.4.5).
  - Removed the `system_type or "rc_smf"`, `damping_ratio ... else 0.05`, and `redundancy_factor or 1.0` body
    fallbacks (`tools/dynamics.py`, `tools/design.py`), and reported `"damping_ratio"` from `run_response_spectrum`
    and `run_time_history` and `"eccentricity_ratio"` from `apply_lateral_loads` and `run_response_spectrum`
    (`tests/test_m5_accidental_torsion_tools.py`).

### Changed
- **CSI import and export tool descriptions (`struct_load/ACCIDENTAL_TORSION_PLAN.md` M4 Part 2, 26 November
  2026):** `import_from_sap2000` / `import_from_etabs` state that omitted keys take the program's default (reported),
  that missing geometry, section properties, and load values are refused, and how auto seismic patterns and user
  spectra are imported; `export_to_sap2000` / `export_to_etabs` state that load cases are written as explicit loads,
  spectra as user functions, and that a response spectrum case without a spectrum or scale factor is refused.

### Changed
- Tests marked `live`, and any test that would start or attach to SAP2000 or ETABS, run only with `pytest --csi`
  (`tests/conftest.py`). A plain `pytest` skips them.

- **Design pass status and procedural torsion findings (`struct_load/ACCIDENTAL_TORSION_PLAN.md`, M2 follow-up):**
  - Updated `governing_frame_summary` (`tools/design.py`) so failing procedural `TorsionFinding` entries in `DesignResult.torsion_report` mark `passed = False` without altering `governing_dcr`, and added `procedural_findings` (non-`"pass"` `{clause, status, message}` records, empty list when absent) explaining why `passed` is False (`tests/test_tool_contracts.py`).

- **Rigid diaphragm eligibility relocation & accidental torsion default (`struct_load/ACCIDENTAL_TORSION_PLAN.md`, M1):**
  - Removed `RigidDiaphragmEligibility` and `check_rigid_diaphragm_eligibility` from `tools/diaphragms.py`; `apply_rigid_diaphragms` now calls the canonical checker in `struct_load` directly with no re-export (`tests/test_diaphragms.py`).

### Added
- `defaults.TORSION_MODE`: added `"auto"` default for ASCE 7-22 §12.8.4.2.1 accidental torsion screening (`tests/test_diaphragms.py`).

### Changed
- **Canonical weight naming and schema/prompt disambiguation (Item 0 & M6 follow-up, post-M5):**
  - Renamed `define_mass_source` output key `"total_weight"` to canonical `"seismic_weight"` (no alias; matching `run_response_spectrum` `elf_scaling["seismic_weight"]`).
  - Updated `llm/schemas.py` (`apply_gravity_loads`, `apply_lateral_loads`, `run_response_spectrum` and `r_factor`), `llm/prompts.py` (Stage 2 and Stage 4), and `tools/loads.py` (`define_mass_source` docstring) with identical mass-source-scoped `seismic_weight` text (including only ASCE 7-22 §12.7.2 items whose load cases are in the active mass source, excluding unrepresented item 6 fluids/bulk material, and disambiguating against whole-model `total_dead_load`); added contract and tool tests (`tests/test_tool_contracts.py`, `tests/test_loads_integration.py`, `tests/test_equal_mass_baseline.py`).
  - `run_analysis` (modal) also populates 3D `ModeShape.mass_participation_z` (tool return shape unchanged); updated `README.md`.

### Added
- `tests/test_loads_integration.py::test_mass_source_and_elf_always_report_fixed_directional_shape`,
  `tests/test_dynamics.py::test_response_spectrum_scaling_weight_always_reports_fixed_directional_shape`, and
  `tests/test_link_tools.py` unit/live checks (`test_verify_with_csi_forwards_six_components_and_lateral_only`,
  `test_verify_with_csi_live_sap2000_unequal_six_component_mass`,
  `test_verify_with_csi_live_etabs_unequal_six_component_mass`) covering fixed directional tool outputs and
  live 6-DOF unequal added mass + `lateral_only` verification in SAP2000 27 and ETABS 23.
- `tests/test_frame_stability.py::test_p_delta_stability_uses_vertical_load_px_not_directional_w`: confirms ASCE 7-22
  §12.8.7 stability coefficient theta on a 3D frame with unequal `W_X` and `W_Y` uses vertical gravity load `Px` (`1.0D + 0.4L`), never directional `W`.

### Changed
- **Fixed directional tool outputs (`struct_core/DIRECTIONAL_MASS_PLAN.md` M5):**
  - `define_mass_source` (`tools/loads.py`): always returns directional dicts for `total_weight` and `story_masses`
    (`{"X": ...}` in 2D, `{"X": ..., "Y": ...}` in 3D), and `total_mass` across active global axes
    (`{"X", "Y"}` in 2D, `{"X", "Y", "Z"}` in 3D), removing the `equal_xy` scalar branch.
  - `apply_lateral_loads` (`tools/loads.py`) and `modify_project` (`seismic_loads`): always return directional dicts
    for `seismic_base_shear` and `seismic_story_forces` (`{"X": ...}` in 2D or single-direction X, `{"Y": ...}` for
    single-direction Y, `{"X": ..., "Y": ...}` in 3D `direction="both"`).
  - `_elf_base_shear_scaling` (`tools/dynamics.py`): `elf_scaling["seismic_weight"]` always returns a directional dict
    (`{"X": ...}` or `{"X": ..., "Y": ...}`).
- **Schemas, prompts, and `verify_with_csi` (`llm/schemas.py`, `llm/prompts.py`, `tools/link.py`):** updated tool
  descriptions and system prompt for directional above-base seismic weights, fixed directional tool output dicts, and
  6-component added mass / `lateral_only` forwarding in `verify_with_csi` (no new defaults; node mass assignment not
  exposed to the LLM). Fixed stale `"SAP2000"` docstring/error labels in `verify_with_csi`.
- `tests/test_parse_model_nodal_mass.py`, `tests/test_equal_mass_baseline.py`, `tests/test_loads_integration.py`,
  `tests/test_dynamics.py`, and `tests/test_frame_stability.py` updated for the fixed directional output shapes and all
  six `added_mass` fields (with 2D D3 refusal checks).
- `tools/loads.py` and `tools/dynamics.py` updated for `struct_load` M3 directional `MassSourceResult`, above-base
  `total_seismic_weight`, and `apply_lateral_seismic` outputs:
  - `_elf_base_shear_scaling` and `_rsa_drift_checks` look up `total_seismic_weight[dir]` (mass above the restrained base
    times `g`, matching ELF `W` per ASCE 7-22 §12.7.2) and `_elf_base_shear_scaling` refuses single-elevation models
    where `W` above the base is not defined; `_case_total` uses `total_mass["X"] * gravity_accel` so whole
    gravity case totals retain ground-story base reactions.
  - `define_mass_source` and `apply_lateral_loads` preserve the pre-M5 scalar contract for equal-mass and 2D models while
    exposing directional dicts when X and Y differ ahead of M5 schema updates.
- `tests/test_dynamics.py` and `tests/test_equal_mass_baseline.py` updated for directional, above-base `MassSourceResult`
  (`test_response_spectrum_scaling_w_excludes_restrained_base_and_matches_elf` verifies §12.9.1.4 scaling `W` against
  ELF `W`; `test_d6_changes_only_...` confirms D6 UZ removal no longer alters `define_mass_source` or `run_analysis(modal)`
  under D4 Rule R1).
- `parse_model_dict` (`tools/model.py`) reads a node's `added_mass` (`ux`, `uy`, `uz`, `rx`, `ry`, `rz`) and refuses
  the replaced keys `mass` and `inertia` with a message that names the replacement (`struct_core/DIRECTIONAL_MASS_PLAN.md`, M1). The LLM tool schemas
  do not expose node masses and are unchanged. `examples/portal_frame_project.json`,
  `examples/demo_pipeline_project.json`, and `examples/dynamic_design_pipeline.py` use the new field. Tests:
  `tests/test_parse_model_nodal_mass.py`, `tests/test_equal_mass_baseline.py` (fixture
  `tests/fixtures/equal_mass_baseline.json`).

### Added
- **Rigid floor diaphragms & ASCE 7-22 §12.3.1.2 eligibility (`fem3d/DIAPHRAGM_PLAN.md` M6 & pre-M7):**
  - Added deterministic ASCE 7-22 §12.3.1.2 / Table 12.3-1 eligibility checker (`check_rigid_diaphragm_eligibility`) and
    floor diaphragm generator (`apply_rigid_diaphragms`) in `struct_agent.tools.diaphragms` evaluating diaphragm
    construction (`slab_type`), span-to-depth ratio (`<= 3.0`), and Table 12.3-1 Type 2–5 horizontal irregularities.
  - Integrated `slab_type`, `rigid_diaphragm` (`None`/`"auto"`, `False` opt-out, `True` override with warning),
    `diaphragm_opening_ratio`, and reported `diaphragm_assumption` into `create_frame_model`,
    `create_model_from_plan_draft`, `create_project` / `parse_model_dict`, `inspect_project`, `validate_model`,
    `verify_with_csi`, `vision/schemas.py`, `vision/compiler.py`, `llm/schemas.py`, and `llm/prompts.py`.
  - Updated `llm/prompts.py` so when `slab_type` is unknown or omitted by the engineer on a 3D frame, the agent must
    ask for `slab_type` or explicitly report that the diaphragm assumption is undetermined rather than leaving it out
    silently.
  - Updated `tools/analysis.py` and `tools/dynamics.py` (`_detect_solver`, modal eigenvectors, `_rsa_support_reactions`,
    `_rsa_story_response`, `run_time_history`) to use `expand_displacements`, `influence_vector`, and `structure.M`
    with zero direct `free_dofs` indexing on `fem3d`.
  - Verified against all agent analysis tools (`run_analysis` gross/cracked/P-delta/modal, `run_response_spectrum`,
    `run_time_history`, `inspect_analysis_results`, mocked & live SAP2000 `verify_with_csi`).
    Tests: `tests/test_diaphragms.py`, `tests/test_tool_contracts.py`.

### Changed
- **ETABS live verification in `verify_with_csi` (ROADMAP §1b, ETABS Milestone 4):** extended `verify_with_csi`
  (`struct_agent.tools.link`), its LLM tool schema (`llm/schemas.py`, `program.enum = ["sap2000", "etabs"]`), and
  system prompt (`llm/prompts.py`) to `program="etabs"` via `struct_link.compare.etabs_availability` and
  `verify_project_with_etabs`. Validates 3D frame-only ETABS export capabilities (`validate_etabs_export`) before COM
  startup, propagates gross/cracked stiffness basis and modal cases, and forwards section-property verification
  modifier notes (`JMod`, `As2Mod`, `As3Mod`) into the verification report. Tests: `tests/test_link_tools.py`,
  `tests/test_tool_contracts.py`.
- **`apply_lateral_loads` (`struct_agent.tools.loads`):** removed the `MS_ASCE7` mass-source guard around
  `LoadGenerator.apply_lateral_seismic` after fixing `LoadGenerator.calculate_model_seismic_weight` in `struct_load` to
  check `dl.is_self_weight`; both paths now produce identical effective seismic weight across all 7 ELF benchmark cases
  regardless of whether modal analysis ran earlier. Test: `tests/test_loads_integration.py`.
- **Named stories (ROADMAP §1a):** updated `create_project` (and its LLM schema), `create_frame_model`,
  `create_model_from_plan_draft`, and `vision.compiler.build_project_from_draft` to use `base_elevation` and
  `stories: List[Story]` instead of `story_elevations` (refusing `story_elevations` in `create_project`).
  `apply_lateral_loads` forwards `LoadGenerator.messages` when `base_elevation` is inferred from lowest supports.
  Tests: `tests/test_tool_contracts.py`, `tests/test_vision_compiler.py`.

### Added
- `verify_with_csi` agent tool (`struct_agent.tools.link`, wired into `AgentRunner` and `llm/schemas.py`, ROADMAP §1b):
  builds the current frame model in SAP2000 through `struct_link`, runs it, and compares displacements, reactions,
  global equilibrium, frame forces, and modal periods/participating mass ratios against the project's current stored
  analysis results (rerunning the ecosystem analysis only when no stored results exist or the model changed after the
  analysis, and stating which in the report). Takes the stiffness basis (`gross` or `cracked`, plus any run-level
  `include_shear_deformation` override recorded in `AnalysisResult.stiffness_basis`) from the analysis the agent ran
  rather than accepting a tool parameter, sets SAP2000 modal convergence tolerance `EigenTol = 1e-11` (and reports it),
  compares primary load cases and first-order combinations while listing ACI 318-25 §6.6.4 magnified combinations as
  `not compared: moment magnification (ACI 318-25 §6.6.4)`, and refuses shell models, models with objects SAP2000
  push refuses, non-SAP2000 programs, and absent SAP2000 installations with clear errors.
- `generate_load_combinations` now includes `messages` in its result when `struct_load.LoadGenerator` omits any load
  case from the generated combinations (e.g., `other`, `temperature`, `soil`, `fluid`, `partition`, or duplicate
  directional cases).
- `inspect_project` and `validate_model` report shell elements (counts, `shell_analysis_supported: False` in
  `inspect_project`, and the shape and normal warnings of CSI Analysis Reference Manual §10.2.1 in `validate_model`)
  when a model has them. The keys appear only then, so frame-model outputs are unchanged.
- `shell_model_refusal`: `run_analysis`, `run_response_spectrum`, and `run_time_history` refuse a model with shell
  elements (`error_type="unsupported_model"`). fem3d analyzes shells since fem3d/SHELL_PLAN.md M5, but the agent's
  load, result, and design tools handle frame members only, so shell results would be computed and ignored. The
  refusal stays until the shell tools are added (ROADMAP.md §4). Test: `tests/test_shell_reporting.py`.

### Fixed
- `run_analysis(..., analysis_type="modal")` no longer rounds stored `ModeShape.mass_participation_x` and
  `mass_participation_y` to 4 decimal places, preserving full double precision for comparison with SAP2000.
