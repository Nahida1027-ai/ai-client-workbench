# v0.16 development checkpoint — 2026-11-10

## Final delivery checkpoint, 2026-11-11

- v0.16.0 is actually published in `outputs/v0.16.0/`, 20 files, 122 source ZIP entries, 78 API paths, schema13. EXE SHA `F66C3B7C8531CEED948E4A3BE74000474E8D2F79AF981F7EF2B882868C831D37`, 15,355,947 bytes. Release and independent whole-folder verification both passed before starting v0.17. Output v0.15 and root v0.14 hashes independently checked.
- Matching 266 full tests, 15 actual EXE UI suites, frozen parser, real Windows backup, dependency32/0unknown/0active and all six capacity stages. Recovery216.943s,679178240 bytes,201032 records,100005 events,459751424 peak working bytes. Export100000 unique rows in90.20s. Recovery-count stage reused matching counts already checked by current recovery run. Latest verification process PID14496 terminal0. UI helpers, ready files, cookie caches and test scheduled tasks cleaned up. No user data or real platform calls.
- `work/delivery-v16.json` hashes all20 delivery files and22 preserved evidence files in `work/evidence-v16/`. The old verifier compares archives against the live source, so verify historical copies with the archived manifest after v0.17 source changes. Do not overwrite released directories.
- Current ROOT SOURCE is now v0.17.0 development, SHA `92452817dc53c91d191ae83a18ff76f8946e44efdeb1140e065cc66ed4fc1ed0`. Merged exactly11 intended files from isolated next-version snapshot after successful v0.16 publication and evidence archival. `work/V17_NEXT.md` holds next steps. Latest actual EXE is v0.16.0. Full goal ACTIVE and INCOMPLETE.

## Superseding live checkpoint, 2026-11-11

- On goal resumption, old exec64018 was missing, log ended mid-regression, no matching Python/build process existed, and candidate/manifest still described0.15. This was interrupted, not a test failure. Attempt to copy partial log used unsupported PowerShell `-NoClobber`; the new build started, so do not claim the original partial log was archived. Two earlier terminal failures remain preserved.
- Started durable owned background build PID12152 using work/run-v16-build.ps1. Actual terminal0 in build-v16-status.json, 266/266 full tests passed. Source SHA `0b9fe717e774d1d8a7de8eb189d814322de852350543682337c1f9f838ffab7f`, candidate EXE SHA `F66C3B7C8531CEED948E4A3BE74000474E8D2F79AF981F7EF2B882868C831D37`, 15,355,947 bytes. Candidate is v0.16.0, schema13. The original app/tests tree MUST remain frozen until release finishes.
- work/run-v16-gates.ps1 coordinates actual candidate parser/task/dependency/UI/capacity with durable process identity and terminal status. Parser four formats +179999 chars + blank rejection passed. Real Windows backup task passed and removed itself. Dependency32/0unknown/0active passed. All match current source/EXE.
- UI first attempt PID14040 passed five then failed ui_v15 waiting on a request which the product correctly canceled when the form changed before file.arrayBuffer() finished. Changed ONLY test harness to wait for actual request and hold it until form edit, then await real response and processing completion. First failed evidence copied with first- prefixes. Second attempt PID36424 passed14 total then ui_v08 fixture refused v16 directory name. Fixed ONLY seed_failed_event.py explicit fixture prefix guard, retaining owned folder checks. Second failed evidence copied with second- prefixes. Third attempt resumed14 verified suites on same EXE and isolated data and passed ui_v08. Final report ui-release-v16-results.json:15/15, same EXE SHA, prefix marked reused. No product rebuild for harness fixes.
- CURRENT verification owner PID14496, exact script work/run-v16-gates.ps1, fresh metadata work/gates-v16-process.json. It finished UI and started six sequential capacity measurements. Latest verified stages import35.891s outer (read precise JSON), baseline5.812s, search5.266s, export90.953s outer, recovery live stage through validate134750/201033, peak459751424 at that observation. Do NOT run CPU-heavy tests while measurement is active. Check actual process and status pid match: gates-v16-status.json still shows old terminal PID36424 until current PID writes its own completion. Do not restart based on stale status.
- Source docs SCORING, USER_GUIDE, API_GUIDE and FILE_PROCESSING prepared for0.16. Latest-release README and IMPLEMENTATION_STATUS still0.15 until actual capacity passes. Removed redundant version-string requirement for stable/historical specialist guides; main documents still must name0.16 and whole folder contents/source ZIP must verify. Existing v15 output/evidence untouched. Release_v16.py NOT yet executed.
- Independent next-version implementation in work/v17-dev, exact copy of frozen app/tests plus next-version daily scoring freshness changes. New app/freshness.py and tests/test_freshness.py; changes to scoring_rules.py/analysis.py, scoring.py/service.py, server.py/restore_stage.py, app/__init__.py and app/web/scoring.js. Reuses source-analysis grant, retained source version and policy snapshot, China-local daily checkpoint, preserves model evidence/human/CRM fields, atomic history and audit. AST parses; tests NOT run while capacity measurement. Continue there after v16 release. Do not copy stage into root until actual release and evidence archival. Still requires batch regrade on policy publication and remaining PRD scope.

Full user goal remains ACTIVE and INCOMPLETE. Do not mark the PRD complete on passing this increment. Latest user confirmation: Douyin superadmin and enterprise/sole-proprietor entity verification completed; application creation, capability approval and per-account authorization still unconfirmed. Official creation and website launch docs checked again this turn; docs/DOUYIN_APPLICATION.md records the steps and remaining website/callback work.

## Preserve

- outputs/v0.15.0 is immutable, 18 files, EXE SHA256 9C4D0219178115CD61B1BCA9A05DC2D65CDCE6751788DEDB58D8C844BCDC583E. Root outputs EXE remains v0.14. No edits to either release this turn.
- work/evidence-v15 and work/delivery-v15.json preserve previous measurements. New source is VERSION 0.16.0, schema13, expected78 API paths.
- No subagents spawned; latest developer forbids proactive delegation. No memory hits or skills used. No real platform calls or user data touched.

## Implemented source

- app/scoring_rules.py: normalized literal phrase rules, two UNPUBLISHED presets (general / 三角洲护航), inquiry/social/support/peer/rejection categories, traceable original Unicode spans, fixed D/I/F/T/B/N weights, UNKNOWN contact status. Not an independently calibrated model.
- app/scoring.py: account-scoped drafts, immutable publication, historical-version-to-draft restore, optimistic revisions, owner password/MFA on HTTP writes; operator preview/read; fresh role/account checks; encrypted evaluations with full pageable history and policy/source/model provenance.
- Service.analyze snapshots rules, rejects in-flight changes to rules/source/member rights, preserves human review/CRM/owner/tags. Lead, full history, event, dedup and audit commit atomically. Model metadata comes from actual gateway configuration/run, not model output.
- Delete/cleanup removes score tables; restore validates all historical policies, configuration fingerprints and account/source/lead associations, preserves CURRENT active policy/draft and rotates editing versions; old schema12 migration supported.
- app/web/scoring.js provides owner/operator views, presets/preview, save/publish/restore, version and lead history. Stale preview cannot cross account/page; draft conflicts visible. All seven methods on six distinct new paths wired and documented.
- docs/SCORING.md describes exact behavior and gaps. README and IMPLEMENTATION_STATUS still explicitly say 0.16 source validation, latest delivered0.15. Daily freshness scheduling and publish-triggered batch rescoring remain unimplemented; independent200 business samples still unavailable.

## Actual checks this turn

- First focused run: failed one test expectation (failed password correctly adds audit) and accidentally discovered imported WorkflowTests too. Fixed test expectation and changed imports to MODULE (not TestCase) to avoid duplicate test discovery. No product change for that failure.
- 20 scoring rule/service/HTTP tests passed14.580s at work/v16-scoring-unit.log. Added three restore/model tests and stronger restore validation afterwards.
- 34 focused+existing restore/OpenAPI tests passed25.380s at work/v16-scoring-integration.log.
- Additional whole-account deletion + old backup restore HTTP test passed1.512s at work/v16-cleanup.log. Total new scoring tests now24; expected full suite266 (verify actual).
- Real source browser work/ui_v16.cjs passed, work/ui-v16-dev.log. Covers draft/publish/v2/history-to-draft, concurrent edit conflict, PII preview, delayed response/account switch,12 history entries pagination, operator limited account+readonly editing+preview. Browser errors empty. All three screenshots visually inspected.
- Source helper parent41340 and ready-file main PID were guarded by exact full launcher/data/ready/headless identity then stopped. ready file and MFA cookie cache removed. Synthetic work/v16-dev-scoring-20261110-data retained. No source helper intentionally running.

## Currently running

First build3428 finished with266 tests and one ERROR after281.998s. The legacy event fault test injected an exception in lead.analyzed audit, which now correctly belongs INSIDE the scoring transaction. Thus no lead was committed, contrary to that test's old postcommit assumption. Preserved work/build-v16-first-failure.log and test-results-v16-first-failure.json. Product transaction was not weakened.

Updated test_events fault injection to wrap Service.analyze and throw AFTER it returns, before event completion; now additionally asserts exactly one evaluation and one audit after retry. Also tightened malformed account/revision IDs and integer revision metadata in scoring.py, with negative input coverage. Focused events+scoring24 tests passed30.018s in work/v16-events-scoring.log.

Second full build.ps1 now exec session78466, work/build-v16.log. It installs/checks32 locked dependencies, runs full regression, packages candidate and binds work/build-candidate.json. Check actual session/log BEFORE any other build. No v16 EXE completion claimed yet. Do not mutate app/tests while running.

### Superseding third-build note

Second build78466 finished with266 tests and ONE timing FAIL after280.431s: real CPU limit test hit its5second WALL deadline instead of Windows periodic CPU-limit enforcement. Preserved build-v16-second-failure.log and test-results-v16-second-failure.json. No candidate16 was generated by either failed build.

Read primary Microsoft Basic Limit and Basic Accounting docs. Windows checks accumulated USER CPU periodically; no exact kill-at-threshold promise. Diagnostic with20second wall window observed actual5.1875CPU seconds, proving an initially proposed4second CPU assertion was also invalid; that diagnostic failed and did NOT produce a passing evidence JSON. Do not claim it passed.

Final test correction keeps real1second configured CPU limit but permits20second test wall window, queries native Job limits (CPU flag and10000000ticks), verifies native TotalTerminatedProcesses=1 BEFORE closing Job, reads actual process USER CPU>=1, still checks all process/pipe/thread reaping and rejects fallback timeout. Product20CPU/30wall settings are unchanged. docs/FILE_PROCESSING.md now explains periodic enforcement accurately. All12 file-parsing tests passed9.208s, work/v16-file-limits.log.

THIRD full build is now running in exec session64018, work/build-v16.log. Poll it before restart. No app/tests edits while it runs. Source fingerprint has changed because this test was improved.

Prepared v16-only wrappers: verify_release_ui_v16.cjs (15 suites), verify_capacity_v16.py, file_parsing_v16.py (uses existing owned v15-parser-fixtures for UI15 compatibility, but distinct v16 report), windows_backup_v16.py (fresh v16 candidate fixture/report), dependency_audit_v16.py, release_v16.py, verify_delivery_v16.py. Six Python helpers AST-parse successfully. Release scripts are prepared only, NOT executed. Expected20deliveryfiles with scoring and Douyin guides; final docs must describe16 only after actual gates. Verifier requires0.16 text in all delivered guides; existing older guide headers still need honest update. Source ZIP allowlist includes new helpers and scoring files.

## Next

1. Poll3428; inspect any failures and final tests/source SHA and candidate SHA. If full check succeeds, do not repeat unless source changes justify it.
2. Verify actual frozen candidate file parser, Windows backup task, all15 UI suites (old14 + ui_v16), six capacity stages and fresh dependency report. Current helper scripts often use v15 filenames but record actual VERSION/hash; old evidence already preserved. Prefer v16 wrapper/report names and fresh isolated v16-exe data. BundledNode is C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe.
3. work/verify_release_ui.cjs currently lists14 suites; make a v16 copy adding ui_v16. work/verify_capacity_v15.py can be copied to v16 naming, underlying stage scripts unchanged. Never run packaging/tests/UI concurrently with measured capacity suite. Preserve failed evidence.
4. Release scripts still v15 only. A v16 release must require actual266 tests (verify),78paths,15UI,schema13, all matched source/exe/input hashes, include scoring and Douyin guides (20deliveryfiles), current docs/README, versioned outputs/v0.16.0. No output overwrite. Independent source ZIP and whole-directory verification before publication.
5. Preserve new evidence and stop only exact owned helpers/tasks. Full PRD remaining work in IMPLEMENTATION_STATUS stays tracked after v16.
