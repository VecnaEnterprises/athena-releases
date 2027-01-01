# Athena Day Six — S1 Soviet-defense experiment
2027-01-01 (Pacific). Local, **not published or deployed**.

## Purpose and baseline
Day Six priority: improve Soviet self-play against the pinned German G2.
Last reported overnight comparison: G2 won 22 of 23 games; Soviets won 1 of 23.
That is historical context, not an S1 test result. Use the original Soviet policy as S0.
Baseline is the user-authored Java source and matching AthenaNextTurn.jar in
Athena_BFM_German_Strategy_Trial_Source_028.zip, candidate/ directory.
Baseline JAR SHA-256: 52bf9e9b6b562ec8925179586ed8c56c525a4e4193d868fcf8f4799997de5c8b.
The baseline source compiled to the exact shipped Game.class.

## First candidate
- Occupancy-aware, deterministic defense around the objective: pre-position
  a supported outer screen when the closest German unit approaches, reinforce
  threatened inner approaches, and prefer marginal coverage of otherwise
  unoccupied, uncovered threatened approaches. Treat the moving unit as
  absent from both comparisons, and don't mistake the fixed objective
  garrison for a movable field defender. Favor locally supported fortified
  or forest positions.
- Rebuild supported defenders in contact near the objective; the same
  position scoring also affects existing legal deployment choices.
- If the objective is lost, favor assembly of a supported retaking force.
- Reject optional marginal Soviet attacks away from the immediate objective,
  especially when committing valuable inner-screen units. Still consider
  native eligible 2:1 opportunities against the objective or immediate
  surrounding threat. The threshold is a hypothesis, not a game rule.
- All new strategic scoring is Soviet-only. German G2 scoring, route
  generation, legality, reinforcement limits, odds calculation and
  verification, native combat resolution, game assets and existing
  controller remain unchanged. The separate Day Six exact-combat
  candidate was deliberately excluded to isolate S1.

## Verification
33 synthetic fixture assertions passed (including threat detection, moving
unit exclusion, attacked/captured objective, constrained bonuses, attack
screen preservation, and minimum odds). Matching source compiled on Java 21.
The patch re-applied cleanly and compiled against the pinned G2 baseline.
Full-verification JVM class linkage smoke passed. The candidate JAR differs
from the original JAR in exactly one replaced entry (Game.class) and one
added entry (SovietDefensePolicy.class); all original remaining entries and
manifest bytes were preserved. This is an unsigned experimental JAR, not a
signed Athena release. No native VASSAL match or installed-host performance
test was performed. German invariance was checked by source review/guards
and class preservation, not an actual native gameplay parity run.
Native game legality is not established by synthetic fixtures. Workload and
play strength are unverified; thresholds could be overconservative and
screen scoring may be too local. Do not promote this artifact on that basis.

## Next steps: controlled self-play
1. Verify release 036 on Athena and allow the active batch to finish.
   Use isolated candidate files and independent logs/saves; no production
   replacement. First do a native VASSAL preflight and one smoke game using
   G2 versus S1, with complete route/odds/recovery receipt checks.
2. Keep the German policy G2 identical and alternate baseline S0 / S1:
   20 valid completed games each as a smoke comparison; expand to 100 each
   if viable, matching versions, scenario, starting conditions and, only
   when supported by the native test harness, random seeds. Do not reuse or
   cherry-pick failed runs. Retain outcomes of invalid/incomplete runs
   separately. Do not conflate the archived earlier baseline with a new A/B.
3. Report Soviet win rate, German victory rate, objective retention,
   time/turn of capture or recapture if logged, legal-action failures,
   crashes, recoveries, completions, runtime and low-odds attacks; compare
   uncertainty and sample size. Promotion requires verified native
   compatibility, reliability and sustained improvement, not one winning
   game. If S1 underperforms, inspect replay evidence and revise weights.
4. Keep the exact combat candidate separate until this comparison finishes.
   Any public commit, signed release, or installation requires authorization.

## Contents
S1-agent.patch: changes to archived HardenedCampaignAgent.java.
SovietDefensePolicy.java: new pure policy helper.
SovietDefensePolicyTest.java: synthetic strategic tests.
AthenaS1Linkage.java: JVM class linkage smoke test.
build_candidate.py: reproduces the local candidate using original user source
and hash-verified original JAR; requires Java 21+ with jdk.compiler and patch.
build-test.txt: recorded test and packaging results.
AthenaNextTurn-S1-EXPERIMENTAL.jar: local candidate, not a deployable signed release.
SHA256SUMS.txt: artifact fingerprints.
