# Athena Day Six — controlled Soviet strategy trial (proposed 037)
January 1, 2027, Pacific. **Locally tested publication candidate; no Athena installation or live S1 trial has been verified.**

## Purpose and changes
Athena's default alternating German original/G2 training remains unchanged.
An explicit new soviet-s1 profile alternates G2/S0 and G2/S1, using separate
strategy labels, receipt cohorts, and pinned JAR paths, while preserving
the original contiguous campaign archive, existing shared locks, stop
markers, deadline/free-space checks, native legality, checkpoint/reload
verification, and bounded read-only Player-exit recovery. The same profile
and prior pinned native hash must be used when a stopped trial is resumed
through the existing authorized maintenance action. A lost final game
receipt or inconsistent assignment stops future games rather than silently
omitting a result. Standard sessions and trial sessions can be interleaved
at verified campaign boundaries; historical German-strategy receipts are
never counted as Soviet trial controls.

The first explicit S1 invocation is capped at two valid finished games
(one per policy); if the first window allows only one, the next explicit
invocation may finish the smoke pair. Review those receipts before another
explicit invocation. Subsequent trial windows collect a maximum of 20 valid
complete games per Soviet policy in total. A further launch after reaching
the cap is rejected pending review. No automatic promotion.

The reports include Soviet win rates, Wilson 95% intervals, descriptive
difference, objective capture/recapture, average recorded campaign time,
and counts of planned Soviet attacks and low-odds planned attacks. These
are not executed-attack counts or causal conclusions. Native dice are
independent, not matched, and 20 games per group is an exploratory pilot.
Existing reliability receipts remain available; absence of actual
telemetry is not a zero-crash claim.

## Verified baseline and authorized deployment prerequisites
Main commit 48966c5e92ed999cd23052e5e5270a6a04af86de (signed release 036).
Both original controller Git blobs match the source on main; the proposed
release-request.json includes exact installed-before and candidate-after
SHA-256 pins. Confirm Athena's installed hashes and idle state before
any actual publication/install. The request was constructed from signed release 036; the signed publication workflow must complete before installing the new controller.

S1 Java candidate already published on branch day6-soviet-s1-candidate at
commit 3bc1f91fb99ea6e819bcc5066a518d3bb4ddefe9. Candidate hash:
1dd0c4e78b9b30e7d66c2c93eb66978c3769e9cfce16dde50b6de12e716f9027.
The signed publisher/updater already allows the two controller paths,
but not a new JAR path. Do not widen its allowlist or replace the production
G2 JAR. Stage the exact S1 binary separately under
Remote/Experiments/AthenaNextTurn-S1-EXPERIMENTAL.jar using the provided
local helper. The helper checks the current G2 hash, candidate hash and
JAR structure, acquires the same native workflow and reusable training
locks, refuses symlinks/conflicts, and never replaces any existing file.
The proposed signed controller itself pins and rechecks the separate
candidate bytes before each game.

## Reproduce candidate locally
Obtain exact main sources from commit 48966c5e92ed999cd23052e5e5270a6a04af86de.
Apply both patches from repo root with patch -p1. Copy the new tests and
staging helper into tests/ and tools/. Run:
  PYTHONPATH=payloads:tools python3 -m unittest discover -s tests -v
  python3 -m py_compile payloads/athena_play.py payloads/athena_recovery.py tools/stage_s1_candidate.py
Verify SHA-256 of each modified controller against release-request.json.
Do not invoke the actual signing/publishing workflow without authorization.

## Proposed fixed command registrations (AFTER signed controller and S1 staging are verified)
Local account Athena only. Root = /Volumes/Athena Storage/Games/VASSAL/AthenaBridge.
Existing authorized launcher/feedback settings must be verified first:
  --training-action start --training-profile soviet-s1 --approved-training --training-minutes 240
  --training-action status --training-profile soviet-s1
Invoke the verified Remote/athena_recovery.py with Athena's existing fixed
Python interpreter, not a generic shell. First command will stop at the
verified smoke pair even if time remains. The second is strictly read-only,
reports the latest S1 ledger even after intervening normal training, and
distinguishes another training profile recorded running. Neither command
asserts host launch confirmation merely because TRIGGERcmd accepted it.
The user's Day Seven return-output/startup receipt work remains necessary;
do not register or advertise working remote commands until prerequisites
are verified. The existing generic stop targets the active reusable batch.

For staging, after downloading the pinned candidate from the published
commit to a local file, review and run the helper locally as the non-root
athena macOS account only after the current game session ends:
  python3 tools/stage_s1_candidate.py --install /path/to/AthenaNextTurn-S1-EXPERIMENTAL.jar
The controller package and staging helper are separate. No secrets,
native game assets, or saves are included here.

## Tests
61 Python tests (45 existing and 16 new) passed, 33 separate user-agent
Java policy fixtures passed previously. The release packaging path was
exercised with a disposable local signing key; actual Athena key was not
used. Native S1 gameplay, installed macOS execution, remote command
feedback, and strategy superiority are unverified. This is a candidate
checkpoint, not an operational signed release.
