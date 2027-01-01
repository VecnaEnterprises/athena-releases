# Day Five read-only process-loss recovery — release 036

Base: installed reporting release 035 (play controller SHA-256 verified from Athena Update Status). This controller-only change does not modify the native JAR, rule implementation, strategy pins, module, launchd configuration, saved games, or previous batch receipts.

## Changes
- A positively observed loss of the exact isolated Player at startup, preview or checkpoint reload can trigger a bounded retry of the same campaign using the same pinned native policy.
- Before retry: require the same campaign, exact source hash and phase lineage, no unresolved apply or rollback, matching controller hashes, exact journal-owned PID absent, no other known Player holding that checkpoint, and a matching process-loss receipt. A native assertion, contradictory save/action receipt, unknown startup dialog, or ambiguous ownership remains a hard stop.
- At most two recoveries per campaign (durable journal counter). Respect the existing stop marker, deadline reserve, free-space reserve and sleep assertion. Preserve prior failed evidence; count a recovered exit as verified only after the full campaign passes the final native reload.
- A process disappearance before native APPLY attaches is handed to the existing phase transaction recovery guard, which still prohibits unproved dice replay.
- Reliability wall time now accumulates across stopped/retried invocations, rather than losing the first attempt duration.

## Validation
Run from the repository root:
```sh
PYTHONPATH=payloads:tools python3 -m unittest discover -s tests -v
python3 -m py_compile payloads/athena_play.py payloads/athena_recovery.py
```
45 offline regression/unit tests pass. These include 12 new fault-injection tests for read-only exit, apply boundary, final reload, rule assertion, unsafe receipt, live or duplicate Player, matching transaction evidence, retry caps, same-policy continuation and accumulated wall time. There is no live VASSAL fault injection in this environment.

## Activation and Day Six gate
Verify an idle, non-ambiguous native controller state on Athena before applying the signed update through its existing fixed update command. Do not install during an unresolved campaign or ongoing training. Verify installed SHA after update; perform a short native test, then deliberate private-process fault tests with verified reloads and an uninterrupted overnight acceptance run. The existing scheduler and operator recovery commands stay unchanged. No controller-process watchdog or automatic recovery of a stale running batch is claimed by this release; those remain Day Six integration work.
