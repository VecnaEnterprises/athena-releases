# Reusable Athena training — review candidate 031

**Status:** Source and offline tests only. This branch does not update the signed release request, publish a release, alter Athena's installed files, or register TRIGGERcmd commands.

## Local command interface

After separate review and deployment of both controller files through the existing signed-release workflow, use the installed `Remote/athena_recovery.py` with the same trusted Python interpreter used by the existing fixed Athena commands.

```sh
cd "/Volumes/Athena Storage/Games/VASSAL/AthenaBridge/Remote"
python3 athena_recovery.py --training-action start --approved-training --training-minutes 360
python3 athena_recovery.py --training-action status
python3 athena_recovery.py --training-action stop --approved-training
```

The start command also accepts exactly one timezone-aware ISO 8601 deadline, e.g. `--training-until 2026-12-30T19:00:00-08:00` instead of minutes. That example is historical; the actual deadline must be in the future. Supported windows: 10 minutes to 24 hours; up to 400 games per batch. The controller reserves at least eight minutes before starting a game; a game already in progress may finish after the deadline. This protects verified checkpoints.

## TRIGGERcmd setup (owner/local registration required)

Keep the existing one-shot resume and update commands as-is. Register distinct fixed commands for Training Status, Stop Training, and preset durations such as Train 1h, 3h, 6h, 9h, 12h, and 24h. Use literal numeric minutes and the fixed installed Python script and interpreter, not a shell interpolation of arbitrary remote parameters. Leave arbitrary parameters disabled. Exact ad hoc deadlines can use the validated local CLI; exposing user-specified times remotely requires a separately reviewed narrow parameter transport. Do not register an unrestricted shell, alter update verification, or override the old resume command.

Status and stop are intentionally independent of the native workflow locks. They can read the active ledger or set only its stop-after-game marker, without touching VASSAL or saved games. Start takes the existing workflow locks plus the reusable training lock.

## Preserved behavior

- Starts a uniquely named batch at the next contiguous, fully verified campaign ID, never recreating or replacing old game data.
- Retains signed native JAR pins, original recovery-anchor checks, fresh campaign checks, archived checkpoint verification, local Ollama requirement and 5 GiB free-space reserve.
- Alternates the two pinned German policy versions; includes compatible previous batch receipts in cumulative comparisons, and does not promote a strategy automatically.
- Requests distinct German and Soviet assessments of verified facts from Ollama. This is advisory analysis, not model-weight training or automatic strategy modification.
- Does not clear a legacy global STOP_AFTER_GAME marker or automatically resolve an unfinished game or stale running batch. Those conditions need inspection and recovery before another run.
- Existing one-shot release 030 and its repeat protection remain intact.

## Validation

Run offline tests from the repository root:

```sh
PYTHONPATH=payloads python3 -m unittest discover -s tests -p test_reusable_training.py -v
python3 -m py_compile payloads/athena_play.py payloads/athena_recovery.py
```

Ten tests passed in the development environment, including consecutive independent batches, cumulative receipt accounting, deadline and window bounds, explicit authorization, separate status/stop, safe stop after a mock verified game, old ledger immutability and stale-batch protection. Native VASSAL and TRIGGERcmd integration have not been tested against the actual Mac. 

## Deployment gate

Before activating: verify current installed controller hashes match the reviewed base, confirm no active or unresolved campaign, review source changes and fixed command registration, publish through the existing signed workflow without changing its signing or allowlist policy, then perform a short bounded native test and verify the resulting ledger, stop behavior, and checkpoint integrity before unattended runs. No software was deployed from this review branch.
