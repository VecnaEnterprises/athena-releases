#!/usr/bin/env python3
"""Install and run Athena's fixed local 22:00–07:00 Pacific training schedule."""
import argparse
import datetime as dt
import fcntl
import getpass
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

LABEL = "com.athena.battle-for-moscow.nightly"
PACIFIC = ZoneInfo("America/Los_Angeles")
ROOT = Path("/Volumes/Athena Storage/Games/VASSAL/AthenaBridge")
HOME = Path.home()
BASE = HOME / "Library" / "Application Support" / "AthenaScheduler"
AGENT = HOME / "Library" / "LaunchAgents" / (LABEL + ".plist")
PYTHON = str(Path(sys.executable).resolve())
ENV_PATH = "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
MIN_REMAINING = 12 * 60
MAX_PREFLIGHT_ATTEMPTS = 3

def window(now):
    """One local evening identifier, including post-midnight and DST."""
    now = now.astimezone(PACIFIC)
    if now.hour >= 22:
        date = now.date()
    elif now.hour < 7:
        date = now.date() - dt.timedelta(days=1)
    else:
        return None
    start = dt.datetime.combine(date, dt.time(22), PACIFIC)
    deadline = dt.datetime.combine(date + dt.timedelta(days=1), dt.time(7), PACIFIC)
    return date.isoformat(), start, deadline

def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def write_json(path, data):
    if path.is_symlink():
        raise RuntimeError("Unsafe receipt path")
    fd, name = tempfile.mkstemp(prefix=".receipt-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def controller_command(*args):
    return [PYTHON, str(ROOT / "Remote" / "athena_recovery.py"), *args]

def controller_status():
    result = subprocess.run(controller_command("--training-action", "status"),
                            cwd=ROOT / "Remote", text=True, capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError("Controller status failed: " + result.stderr[-250:])
    result = json.loads(result.stdout)
    if not isinstance(result, dict) or result.get("status") not in (
            "not_started", "running", "completed", "stopped", "stopped_at_boundary"):
        raise RuntimeError("Unrecognized controller status")
    return result

def is_current_batch(status, start):
    if status["status"] == "not_started":
        return False
    created = dt.datetime.fromisoformat(status["created_utc"])
    if created.tzinfo is None:
        raise RuntimeError("Batch timestamp missing time zone")
    return created >= start

def choose_action(status, start):
    # Do not start a second session after any batch created in this night,
    # including one explicitly stopped by its owner.
    if is_current_batch(status, start):
        return "existing_nightly_batch"
    if status["status"] == "running":
        return "defer_running_batch"
    return "start"

def run_schedule(current=None):
    current = current or dt.datetime.now(PACIFIC)
    w = window(current)
    if w is None:
        return 0
    night, start, deadline = w
    if (deadline.astimezone(dt.timezone.utc) - current.astimezone(dt.timezone.utc)).total_seconds() < MIN_REMAINING:
        return 0
    if not (ROOT / "Remote" / "athena_recovery.py").is_file() or not (ROOT / "Tests").is_dir():
        print(utc(), "Athena storage unavailable; will check again within the window", flush=True)
        return 0
    receipts = BASE / "receipts"
    logs = BASE / "logs"
    receipts.mkdir(mode=0o700, parents=True, exist_ok=True)
    logs.mkdir(mode=0o700, exist_ok=True)
    if receipts.is_symlink() or logs.is_symlink():
        raise RuntimeError("Unsafe receipt or log directory")
    fd = os.open(BASE / "scheduler.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        receipt = receipts / (night + ".json")
        if receipt.is_symlink():
            raise RuntimeError("Unsafe nightly receipt")
        previous = json.loads(receipt.read_text()) if receipt.exists() else None
        if previous is not None and (previous.get("state") != "retryable_preflight_failure" or
                                     previous.get("attempts", 0) >= MAX_PREFLIGHT_ATTEMPTS):
            return 0
        try:
            status = controller_status()
            action = choose_action(status, start)
        except Exception as exc:
            print(utc(), "Preflight deferred:", str(exc)[:250], flush=True)
            return 0
        if action == "defer_running_batch":
            print(utc(), "Existing earlier batch running; no duplicate", flush=True)
            return 0
        data = {"schema": 1, "night": night, "window_start": start.isoformat(),
                "deadline": deadline.isoformat(), "recorded_utc": utc(),
                "preflight_status": status, "state": action,
                "attempts": 1 if previous is None else previous["attempts"] + 1}
        if action == "existing_nightly_batch":
            write_json(receipt, data)
            return 0
        # Durable claim precedes actual launch. If interrupted, do not
        # silently replay a potentially partially applied campaign.
        data["state"] = "claimed"
        write_json(receipt, data)
        logfile = logs / (night + ".log")
        if logfile.is_symlink():
            raise RuntimeError("Unsafe nightly log")
        command = controller_command("--training-action", "start", "--approved-training",
                                     "--training-until", deadline.isoformat())
        try:
            with logfile.open("ab", buffering=0) as out:
                out.write((utc() + " local nightly launch\n").encode())
                data["state"] = "controller_invoked"
                write_json(receipt, data)
                result = subprocess.run(command, cwd=ROOT / "Remote", stdout=out,
                                        stderr=subprocess.STDOUT)
            data["return_code"] = result.returncode
            data["state"] = "controller_exited"
        except Exception as exc:
            data["state"] = "launch_error"
            data["error"] = str(exc)[:250]
        data["finished_utc"] = utc()
        try:
            data["final_status"] = controller_status()
            # Only retry a known terminal invocation that failed without
            # creating or changing a batch. This is NOT game replay or recovery
            # of an uncertain controller exit.
            if (data.get("return_code") not in (None, 0) and
                data["final_status"] == status and
                not is_current_batch(status, start) and
                data["attempts"] < MAX_PREFLIGHT_ATTEMPTS):
                data["state"] = "retryable_preflight_failure"
        except Exception as exc:
            data["final_status_error"] = str(exc)[:250]
        write_json(receipt, data)
        print(utc(), "Nightly receipt:", receipt, flush=True)
        return 0 if data.get("return_code") == 0 else 1
    finally:
        os.close(fd)

def plist_config(script, python):
    return {"Label": LABEL, "ProgramArguments": [python, str(script), "--run"],
            "RunAtLoad": True, "StartCalendarInterval": {"Hour":22,"Minute":0},
            "StartInterval": 300, "ProcessType": "Background",
            "WorkingDirectory": str(BASE),
            "EnvironmentVariables": {"PATH": ENV_PATH, "HOME": str(HOME)},
            "StandardOutPath": str(BASE / "scheduler.stdout.log"),
            "StandardErrorPath": str(BASE / "scheduler.stderr.log")}

def domain():
    return "gui/" + str(os.getuid())

def ensure_host():
    if platform.system() != "Darwin" or getpass.getuser() != "athena":
        raise RuntimeError("Run on Athena's logged-in macOS account, not another computer")
    if not (ROOT / "Remote" / "athena_recovery.py").is_file():
        raise RuntimeError("Athena Storage or training controller is missing")

def installed():
    return subprocess.run(["/bin/launchctl","print",domain()+"/"+LABEL],
                          capture_output=True,text=True).returncode == 0

def install():
    ensure_host()
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    AGENT.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    script = BASE / "athena_nightly.py"
    desired = Path(__file__).read_bytes()
    config = plistlib.dumps(plist_config(script, PYTHON), fmt=plistlib.FMT_XML, sort_keys=True)
    if installed():
        if script.is_file() and AGENT.is_file() and script.read_bytes()==desired and AGENT.read_bytes()==config:
            print("ALREADY INSTALLED — schedule active")
            return
        raise RuntimeError("An existing scheduler is loaded with different files; do not replace an active agent")
    for path, data in ((script, desired),(AGENT, config)):
        if path.is_symlink() or (path.exists() and path.read_bytes()!=data):
            raise RuntimeError("Existing different file; no overwrite: " + str(path))
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o700 if path==script else 0o600)
            with os.fdopen(fd,"wb") as f:
                f.write(data);f.flush();os.fsync(f.fileno())
    subprocess.run(["/usr/bin/plutil","-lint",str(AGENT)],check=True)
    subprocess.run(["/bin/launchctl","enable",domain()+"/"+LABEL],check=True)
    subprocess.run(["/bin/launchctl","bootstrap",domain(),str(AGENT)],check=True)
    if not installed():
        raise RuntimeError("LaunchAgent registration could not be verified")
    print("INSTALLED AND VERIFIED:", LABEL)
    print("Schedule: 10 p.m.–7 a.m. Pacific, every night")
    print("Receipts and logs:", BASE)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--install",action="store_true")
    group.add_argument("--run",action="store_true")
    group.add_argument("--status",action="store_true")
    args=parser.parse_args()
    try:
        if args.install:install();return 0
        if args.run:return run_schedule()
        ensure_host()
        print("LaunchAgent loaded:",installed())
        print(json.dumps(controller_status(),indent=2))
        receipts=BASE/"receipts"
        if receipts.exists():
            for path in sorted(receipts.glob("*.json"))[-2:]:
                print(path.name, path.read_text())
        return 0
    except Exception as exc:
        print("STOP:",str(exc),file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
