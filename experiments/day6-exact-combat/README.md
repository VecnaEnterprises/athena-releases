# Athena Day 6 — exact-enumeration combat scoring
**Status:** Tested candidate; authorized for separate experimental branch staging only. Not published, installed or integrated into VASSAL.
**Source:** https://github.com/VecnaEnterprises/athena-releases/commit/1f5b9b812f96d5072f2750575b9318f86e99689a
The three baseline files are byte-identical to the Git blobs at that commit:
- MonteCarloCombatScorer.java: d036c782df2ea3afb93acf35d1feb5dafb158b9b
- MonteCarloCombatScorerTest.java: eb6d2d8155a69158544a6264ae418080688d6f99
- HardenedCampaignAgent.original.patch: fa1b75b5c43fa152e3b3cb9cce451f49b33dc9cd

## Proposed implementation
For a row of six equally probable native die outcomes with utilities u_i, compute
mean = sum(u_i)/6; downside = count(u_i < 0)/6; score = mean - risk * downside.
Use the original adjustment scale of 3 with mathematically exact rounding for the
current integer utilities and penalties: round((sum - risk * count)/2).
The order of operations avoids errors at half-integer boundaries. Zero is not downside.
Existing weights from the experimental patch are unchanged; German risk=2; Soviet risk=4.
The exact method rejects unknown factions rather than treating any non-Soviet name as German;
confirm the actual native faction identifiers before integration. Six outcomes must be
equiprobable; if that assumption changes, a weighted enumeration would be required.

The original experimental branch and baseline patch remain intact. The proposed patch
is an ALTERNATIVE to the original experimental agent patch, applied to the same
unmodified agent source, not on top of the old patch. It reads the existing runtime
native property and adds only the exact adjustment to the original attack priority,
keeping the legality checks, Soviet attack restrictions, and actual native rolls unchanged.
No native outcome table, map or save data is embedded. No release, signing, scheduler,
recovery or deployment files are changed. The full agent source was not present in
the pinned repository tree (only its patch and a packaged JAR), so the proposed
patch was syntax-checked with git apply --stat, not applied to or compiled with
the real agent. Do not deploy it until source-level and live VASSAL tests pass.

## Tests
Run: bash run-tests.sh (Java 17+; run used OpenJDK 21.0.13.1, Linux x86-64,
AMD EPYC 9V74; not the 2014 Mac mini).
- Original baseline test passes.
- 46,656 ordered synthetic utility rows × 2 risk settings = 93,312 oracle cases pass,
  including 46,592 half-integer boundaries. Invalid inputs, row indexing,
  deterministic repeat, and permutation invariance on the integer vocabulary pass.
- Fixed-seed sampler is reproducible; exact scorer needs no seed. A second sampler
  seed demonstrates approximation sensitivity. Original sampler uses the same
  seed per odds row, so its approximation errors are correlated, not independent.
- Compare 4,096 synthetic six-row phases, each faction, 24,576 rows per faction.
  In a synthetic decision, only odds 2..6 are considered (matching the original
  candidate odds filter), and a seeded integer base priority is added to each.
  The test picks the first maximum and uses exact rounded priority as its oracle.
  Real board positions, base priorities, conflicts, and native tie-breaking are
  not modeled. Results are not outcomes of played games.
- German: raw score MAE 0.041948, max 0.152995; 6,026/24,576 adjusted scores
  differ (24.52%), max integer difference 1; 155/4,096 top selections differ,
  81 are strictly worse under the exact rounded objective (1.98%).
- Soviet: raw score MAE 0.050015, max 0.176432; 5,999/24,576 adjustments
  differ (24.41%), max difference 1; 155/4,096 top selections differ,
  79 are strictly worse under the exact rounded objective (1.93%).
  Remaining differing top selections are equal-value ties under this oracle.
- No gameplay strength claim: exact is optimal for the one-step mathematical
  objective, not necessarily for winning a campaign; its utility weights are hypotheses.

## Benchmarks
6 rows × 2,048 draws = 12,288 sampled draws versus 36 enumerated outcomes,
a 341.33× reduction in outcome evaluations (99.707%).
Three warmed JVM processes; per-process medians, alternating order, varying synthetic
inputs and consumed checksums. Scoring-only benchmark uses predecoded rows;
pipeline adds native-property string splitting, label lookup, and returned arrays
but excludes VASSAL property I/O and full board planning. Not JMH, not a whole-game
benchmark, not Athena host timings.
- Scoring-only: exact 113.3–129.6 ns/phase vs sampler 37.206–42.508 us/phase;
  observed paired speedup 287.14–336.32x.
- Pipeline: exact 1.460–2.041 us/phase vs sampler 49.530–54.585 us/phase;
  observed paired speedup 26.59–36.50x.
- Absolute saving in the pipeline is only about 48–53 microseconds per phase
  on this host. Overall game speed could be dominated by native UI/game actions.
See results.txt for individual benchmark runs.

## Where real multi-step Monte Carlo helps
Do not sample a single six-sided die to estimate an immediately enumerable expectation.
Instead, consider hybrid expectimax/rollouts with exact first-combat chance branches
and sampled continuations when multiple legal choices and opponents make the tree large.
Start with bounded, read-only cloned state generated from the native game (never the
live session or canonical save directory), verified legal action generator and deterministic
replay. Avoid coding a replacement rule system until native transitions are validated.
1. Compare complete legal attack sequences (order, competing unit commitments, downstream
   opportunities); score one-turn final board rather than isolated utility.
2. Compare plausible opponent counterattacks and defensive/reinforcement choices over
   1–2 full turns. Evaluate territory/objective progress, unit losses and mobility alongside
   victory prospects, including asymmetric faction objectives.
3. Evaluate strategic alternatives over longer horizons only if validation and timing allow.
   Preserve existing strategies as rollout policies; add bounded search as opt-in.
Proposed initial budget (not implemented): shortlist 3–8 legal alternatives, 16–64
paired continuation samples per alternative, fixed logged seeds, a time cap and rollback
on invalid or timed-out simulation. Measure effective samples/sec and marginal decision
quality rather than indiscriminately adding samples. Keep analysis seeds separate from
live native RNG; no rollout may change real board, random stream, or saves.

## Approval and subsequent gates
1. After explicit approval only, create a separate Day 6 experimental GitHub branch
   from the pinned commit and add the exact scorer, tests, comparison, and alternative
   patch. First check remote branch still points to the expected base and that a push
   cannot trigger a publishing workflow; otherwise pause. Do not modify existing branches,
   release requests, signed artifacts or deployment. Obtain separate approval for each
   subsequent publication or installation.
2. Obtain the matching source and verify property schema, six uniform outcomes,
   label/odds mapping, actual faction identifiers, legal candidates, native integration
   build, exception handling, and unchanged real die resolution. Smoke-test in isolated
   working directory with copies of saves, no modification of production saves. Confirm
   same seed plus same decisions yields same game trace; exact is independent of analysis seed.
3. Proposed paired self-play protocol: compare unchanged signed strategy, experimental
   sampler, and exact candidate separately, replacing only the tested side at a time
   and holding opposing policy fixed. Use identical scenario, common logged native seed
   where supported and independently verified, and randomized/alternated run order.
   Begin with 20 matched pairs per faction per comparison for integration/smoke tests;
   follow with at least 100 matched pairs for an initial strength estimate, expanding
   based on confidence intervals and effects. Record wins, objective timing, surviving
   units, invalid moves, crashes, resume integrity, wall-clock throughput. Estimate paired
   differences and uncertainty; separately assess German and Soviet strategies. Do not
   promote on speed or synthetic ranking alone. Require no new reliability regressions,
   stable legal play and evidence supporting improvement or equivalence within agreed
   margins. No win-rate target or equivalence margin has been specified yet.
