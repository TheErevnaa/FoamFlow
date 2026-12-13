# FoamFlow 1.1.0 — release notes (draft)

FoamFlow 1.1.0 follows 1.0.0 (2026-11-17). FoamFlow targets OpenFOAM 13: every
option, bound and default it offers comes from OpenFOAM 13 (tag 20260212).

From this release on, FoamFlow and its assistant (MCP) tools carry the same
version number, 1.1.0.

## New

- **FoamMesh hand-off (.foammesh).** FoamFlow opens a mesh prepared in FoamMesh
  (`File > Load Mesh > FoamMesh file (.foammesh)`, or `FoamFlow <project> <file>.foammesh` on the command line; `Mesh > FoamMesh Import Summary...` shows what was filled).
  The import fills the mesh details, boundary links, rotating parts, frame,
  domain, surfaces, jump surfaces (fan and porous, written as non-conformal
  couples), regions, bodies and datums, and matches materials to the material
  library. A later re-import of the same file keeps every item by its stable id,
  with a reset arrow to go back to the imported value.
- **Packaged Windows build.** `FoamFlow-1.1.0-win64.zip` holds `FoamFlow\FoamFlow.exe`;
  no Python installation is needed to run it. `FoamFlow.exe --version` prints the
  version and build. The build command is
  `tools/build/build_foamflow.py --package` (pixi environment `package`).
- **Host environment file.** OpenFOAM's location, the WSL machine and the run
  folder can be set in one file or by environment variables; staged runs and a
  solver environment managed by another program are supported
  (see `docs/HOST_ENVIRONMENT.md`).
- **Linear solvers per region.** The Linear Solvers dialog has a Region selector
  for multi-region cases.
- **Function-object starters.** 50 OpenFOAM 13 function objects are offered as
  starting templates; surface monitors write OpenFOAM 13 `probes` and
  `volFieldValue` on a cell zone; streamlines take their velocity field;
  b, Su and Xi monitors for flame-speed combustion.
- **Structural regions.** Solid regions can be structural (OpenFOAM 13
  solidDisplacement per region), with displacement and equivalent-stress fields
  in Results.
- **Multiphase.** Free Stream works on multiphase cases (per-phase volume
  fractions and velocities); multicomponent and reacting Euler phases are
  supported, with a notice when a reacting phase has no combustion model.
- **Results.** Contour and vectors on a mid-plane are one menu entry away; the
  DPM and mesh graphic editors set the legend font and orientation; the case
  report exports to Word.
- **Local API.** Inlet flow rates (`boundary.fields.set` with an opening flow
  rate) and many more operations are available to scripts and the assistant
  tools; the API and the window share one code path for every save.
- **Hosted look.** When FoamFlow runs inside Erevnaa.AI it follows the host's
  light or dark theme for that run; your own choice in Settings still wins.

## Changed

- **Defaults from OpenFOAM 13.** Values FoamFlow used to invent are gone: Young's
  modulus and Poisson's ratio of solids come from cited room-temperature data
  (or must be entered), an Euler pair starts with lift and virtual mass set to
  none, and the turbulent Prandtl number of the energy model defaults to 1 (wall
  functions keep 0.85).
- **Save checks.** Combinations OpenFOAM 13 cannot run are refused at Save with
  the reason and what would make them acceptable (for example steady or
  local-time-step solvers with a moving mesh, an isothermal film coupled to a
  solid, a reacting phase without its chemistry). Options OpenFOAM 13 does not
  support are no longer offered (for example the metis decomposition method).
- **Numerics.** fvSolution writes `p` and `pFinal` by name and `pcorr` as its own
  group; relaxation factors have their own rows; transonic pressure handling
  follows the solver module; Moving Mesh rows appear only when the mesh moves;
  solver, preconditioner and smoother lists follow OpenFOAM 13's tables.
- **Window.** One 32 px title row carries the menus; panels over the 3D view share
  one rounded corner and no edge lines. Several hidden, empty panels were removed.
- **WSL runtime installer.** `tools/openfoam13/install_wsl_runtime.ps1` now puts
  its runtime folder inside the checkout (`.runtime\openfoam13`, ignored by git)
  unless `-RuntimeRoot` names another folder.

## Fixed

Many fixes across boundary conditions, materials, dynamic mesh, DPM, radiation,
combustion, film and Results editors, each checked against OpenFOAM 13. Among
them: buoyant flame-speed cases write `pRef` and `hRef`; a DPM injection without a
size distribution type is refused at Save; a Topology Tools choice refused at
Save stays in the panel; crashes in the custom boundary editor and on start-up
with a stale layout were removed.

## Known test failures

No census has run on the code of this release yet. The 30 tests below compare
against census records and stay red until the next census rewrites them; they
are known failures of this release, not product defects.

- `tests/test_an_undeclared_merge_does_not_govern_phase7.py::test_check_report_finds_no_disagreement`
- `tests/test_the_ceiling_of_the_campaign_as_constituted.py::test_the_installed_l1_ledger_is_now_the_runtime_ledgers_era`
- `tests/test_the_census_that_shrinks_when_it_gets_better.py::TestAgainstTheDirectoryItself::test_every_island_on_disk_is_in_the_census`
- `tests/test_the_comparand_that_matched_nothing.py::TestTheVerdictNowSeparatesTheGoodSetFromTheBadOne::test_the_two_promotion_sets_no_longer_agree`
- `tests/test_the_fallback_that_prefers_a_partial_run.py::TestTheLiveDirectory::test_every_island_has_a_bare_artifact_so_the_fallback_is_unreached`
- `tests/test_the_fallback_that_prefers_a_partial_run.py::TestTheLiveDirectory::test_no_island_resolves_through_the_archive_today`
- `tests/test_the_filter_that_six_callers_repeat.py::TestTheLiveDirectory::test_the_predicate_changes_nothing_on_this_corpus`
- `tests/test_the_filter_that_six_callers_repeat.py::TestTheLiveDirectory::test_the_report_really_does_carry_the_current_stamp`
- `tests/test_the_freshness_guard_moved_house.py::TestTheVerdictNowSeparatesTheGoodSetFromTheBadOne::test_the_correct_promotion_set_is_fresh`
- `tests/test_the_freshness_guard_moved_house.py::TestTheVerdictNowSeparatesTheGoodSetFromTheBadOne::test_the_superseded_run_is_caught_and_named`
- `tests/test_the_hash_that_invalidated_what_it_did_not_touch.py::TestTheLiveLedger::test_every_island_is_admitted_and_nothing_is_rejected`
- `tests/test_the_hash_that_invalidated_what_it_did_not_touch.py::TestTheLiveLedger::test_the_ledger_is_stamped_against_the_current_space`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestACrossingIsNeverUnobserved::test_and_the_hard_bucket_actually_shrank_on_this_corpus`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestACrossingIsNeverUnobserved::test_no_obligation_ever_enters_the_hard_bucket`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestACrossingIsNeverUnobserved::test_the_proven_movable_set_only_grows`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestTheOtherBucketLosesMembers::test_obligations_leave_it_when_the_census_widens`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestTheOtherBucketLosesMembers::test_they_do_not_leave_because_a_crossing_was_lost`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestTheSplitPublishesWhichBucketIsABound::test_direction_of_error_names_every_bucket`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestTheStageOrderingIsMeasuredNotRead::test_no_island_reports_both_the_early_and_the_late_refusal`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestTheStageOrderingIsMeasuredNotRead::test_the_departures_are_late_stage_refusals`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestWhatSurvivedAndWhatFell::test_a_reason_the_entry_listed_as_uncrossed_now_crosses`
- `tests/test_the_movable_bucket_is_not_a_bound.py::TestWhatSurvivedAndWhatFell::test_the_flagship_claim_survives_twenty_islands`
- `tests/test_the_product_moved_and_nothing_said_so.py::TestTheArtifactsNowCarryIt::test_no_unstamped_artifact_is_at_the_era_the_corpus_counts`
- `tests/test_the_product_moved_and_nothing_said_so.py::TestTheArtifactsNowCarryIt::test_the_stamp_the_artifacts_carry_is_the_one_this_module_computes`
- `tests/test_the_published_gating_counts_are_the_live_ones.py::test_counting_every_false_check_reproduces_no_published_number`
- `tests/test_the_published_gating_counts_are_the_live_ones.py::test_phase7_matches_the_obligation_ledger_and_not_the_runtime_one`
- `tests/test_the_published_gating_counts_are_the_live_ones.py::test_the_false_gating_clauses_are_exactly_these[7]`
- `tests/test_the_template_the_driver_wrote_down.py::TestTheLiveCensus::test_the_live_population_joins_completely`
- `tests/test_the_template_the_driver_wrote_down.py::TestTheLiveCensus::test_the_split_is_published_again`
- `tests/test_three_eras_of_one_campaign.py::TestTheThreePoliciesSelectDifferently::test_policy_a_and_policy_b_are_on_different_eras`

Measured on the release code (foamflow-v1 1156843a, the census data on the build machine): 30 failed, 178 passed, 1 skipped in these 14 files. In a checkout without the census data on disk most of them skip instead.

## Credits

See README.md and NOTICE.
