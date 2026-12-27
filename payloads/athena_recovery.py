#!/usr/bin/env python3
"""Resume the existing verified Athena Turn 2 checkpoint, with read-only startup-dialog details. No game assets or rules engine included."""
import argparse
import base64
import signal
import time
import datetime as dt
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import zipfile

DEFAULT_ROOT = Path("/Volumes/Athena Storage/Games/VASSAL/AthenaBridge")
T2 = "Athena_Turn02_Start.vsav"
T3 = "Athena_Turn03_Start.vsav"
OLD = "Athena_BFM_Live_Workflow"
MAX_LOG = 96 * 1024
MAX_TOTAL = 2 * 1024 * 1024

class Halt(RuntimeError):
    pass

def load_base(root):
    p = root / "Engine" / OLD / "athena_live.py"
    if not p.is_file():
        raise Halt(f"Existing live workflow missing: {p}")
    spec = importlib.util.spec_from_file_location("athena_live_existing", p)
    mod = importlib.util.module_from_spec(spec)
    # Existing workflow is a known installed program, not a newly downloaded module.
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod, p

def read_json(p):
    try:
        value = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("not an object")
        return value
    except (OSError, ValueError) as e:
        raise Halt(f"Unreadable journal, cannot safely continue: {p}: {e}") from e

def checkpoint(base, p, marker):
    try:
        return base.validated_checkpoint(p, marker)
    except Exception as e:
        raise Halt(f"Checkpoint not verified — no replay: {p}: {e}") from e

def select_action(tests, base, force_reload=False):
    histories = []
    for p in sorted(tests.glob("Athena_Live_Run_*/journal.json")):
        # The separate Turn 3 controller verifies its own stage-3 receipts.
        if p.parent.name.startswith(("Athena_Live_Run_Turn3_","Athena_Live_Run_Turn4_","Athena_Live_Run_Turn5_","Athena_Live_Run_Turn6_","Athena_Live_Run_Turn7_")):
            continue
        j = read_json(p)
        a, c = j.get("apply_started_stage", 0), j.get("completed_stage", 0)
        if type(a) is not int or type(c) is not int or a not in (0,1,2) or c not in (0,1,2):
            raise Halt(f"Invalid stage counters in {p}")
        if a > c:
            raise Halt(f"An earlier apply may have changed the board: {p}. Review the evidence; no automatic replay.")
        histories.append((p,j))

    candidates = {}
    for name, marker in [(T2, "TURN RUN PASSED"), (T3, "FULL TURN PASSED")]:
        paths = sorted(tests.rglob(name))
        if len(paths) > 1:
            raise Halt(f"Multiple {name} checkpoints; select the correct one after review. No replay.")
        if paths:
            p = paths[0]
            if p.is_symlink() or not p.is_file() or tests.resolve() not in p.resolve().parents:
                raise Halt(f"Unsafe checkpoint path: {p}")
            h = checkpoint(base,p,marker)
            candidates[name] = (p.resolve(),h)

    # A verified saved file is required to substantiate prior claimed completion.
    for journal, j in histories:
        c = j.get("completed_stage",0)
        if not c:
            continue
        k = T2 if c == 1 else T3
        if k not in candidates:
            raise Halt(f"Prior journal claims completion but checkpoint is missing: {journal}")
        p, h = candidates[k]
        if j.get("sha256") != h or Path(j.get("checkpoint","")).resolve() != p:
            raise Halt(f"Prior journal and checkpoint disagree: {journal}")

    if T3 in candidates:
        p,h = candidates[T3]
        if T2 not in candidates:
            raise Halt("Turn 3 exists but verified Turn 2 is missing; review prior records.")
        if not force_reload:
            for journal,j in histories:
                if (j.get("status") == "passed" and j.get("completed_stage") == 2
                    and j.get("last_event") == "native Turn 3 reload verified"
                    and j.get("sha256") == h and Path(j.get("checkpoint","")).resolve() == p):
                    return "already_verified",p,h,str(journal)
            for receipt in sorted(tests.glob("Athena_Diagnostics_*/continuation.json"), reverse=True):
                j = read_json(receipt)
                if (j.get("status") == "verified_reload" and j.get("checkpoint_sha256") == h
                    and Path(j.get("checkpoint","")).resolve() == p):
                    return "already_verified",p,h,str(receipt)
        return "reload_final",p,h,None
    if force_reload:
        raise Halt("No verified Turn 3 checkpoint to reload.")
    if T2 in candidates:
        p,h = candidates[T2]
        return "resume_turn2",p,h,None
    return "start",None,None,None

def redact(text):
    # Only bounded workflow logs are gathered, never environment variables or shell history.
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}", "[REDACTED]", text)
    text = re.sub(r"(?im)(\b(?:api[_ -]?key|access[_ -]?token|authorization|password)\s*[:=]\s*)([^\n]+)",r"\1[REDACTED]",text)
    return text

def tail(path):
    with path.open("rb") as f:
        f.seek(max(0,path.stat().st_size-MAX_LOG))
        return redact(f.read(MAX_LOG).decode("utf-8","replace"))

class Evidence:
    def __init__(self, tests):
        self.tests=tests
        self.folder=Path(tempfile.mkdtemp(prefix="Athena_Diagnostics_",dir=tests))
        self.transcript=self.folder/"terminal.txt"
        self.receipt={}
        self.say(f"DIAGNOSTICS: {self.folder}")
    def say(self,msg):
        print(msg,flush=True)
        with self.transcript.open("a",encoding="utf-8") as f:
            f.write(redact(str(msg))+"\n")
    def record(self,**kw):
        self.receipt.update(kw)
        p=self.folder/"continuation.tmp"
        p.write_text(json.dumps(self.receipt,indent=2),encoding="utf-8")
        p.replace(self.folder/"continuation.json")
    def env(self,base):
        lines=[f"Python: {sys.version.split()[0]}",f"Platform: {platform.system()} {platform.release()} {platform.machine()}",
               f"UTC: {dt.datetime.now(dt.timezone.utc).isoformat()}"]
        try:
            h=base.java_home()
            lines.append(f"Full JDK: {h}")
            for title,args in [("Java version",[str(h/"bin/java"),"-version"]),
                               ("Java instrumentation",[str(h/"bin/java"),"--list-modules"]),
                               ("Player detection",[str(h/"bin/jcmd"),"-l"])]:
                try:
                    r=subprocess.run(args,capture_output=True,text=True,timeout=15)
                    s=r.stdout+r.stderr
                    if title=="Java instrumentation":
                        s="\n".join(x for x in s.splitlines() if x.split("@")[0] in ("java.instrument","jdk.attach"))
                    elif title=="Player detection":
                        s="\n".join(x for x in s.splitlines() if "VASSAL.launch.Player" in x) or "(no Player found by jcmd)"
                    lines.append(f"{title} (exit {r.returncode}):\n{s.strip()}")
                except Exception as e:
                    lines.append(f"{title}: {e}")
        except Exception as e:
            lines.append(f"JDK discovery: {e}")
        (self.folder/"environment.txt").write_text(redact("\n".join(lines)+"\n"),encoding="utf-8")
    def collect(self):
        # Gather bounded text only from up to three newest existing workflow runs.
        runs=sorted([p for pattern in ("Athena_Live_Run_*","Athena_Launch_*")
                     for p in self.tests.glob(pattern) if p.is_dir() and not p.is_symlink()],
                    key=lambda p:p.stat().st_mtime,reverse=True)[:3]
        total=0
        collected=0
        dest=self.folder/"workflow_logs"
        for run in runs:
            files=sorted([p for p in run.rglob("*") if p.is_file() and not p.is_symlink()
                          and (p.name in ("journal.json","player.log","report.txt") or
                               re.fullmatch(r"(probe|attach-error)-\d+\.txt",p.name))],
                         key=lambda p:(p.name not in ("journal.json","report.txt"),p.name!="player.log",str(p)))
            for p in files:
                if total>=MAX_TOTAL or collected>=100:
                    break
                if run.resolve() not in p.resolve().parents:
                    continue
                try:
                    s=tail(p)
                    b=s.encode("utf-8")
                    if total+len(b)>MAX_TOTAL:
                        continue
                    q=dest/run.name/p.relative_to(run)
                    q.parent.mkdir(parents=True,exist_ok=True)
                    q.write_bytes(b)
                    total+=len(b);collected+=1
                except OSError as e:
                    self.say(f"Could not copy log {p.name}: {e}")
        self.say(f"Collected {collected} bounded workflow logs (no save games or VM data).")
    def bundle(self):
        self.collect()
        out=self.folder/"Athena_Diagnostics.zip"
        with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
            for p in sorted(self.folder.rglob("*")):
                if p.is_file() and p!=out and not p.is_symlink():
                    z.write(p,p.relative_to(self.folder))
        # Confirm ZIP is readable before reporting it.
        with zipfile.ZipFile(out) as z:
            if z.testzip() is not None:
                raise Halt("Diagnostic ZIP failed CRC check")
        print(f"UPLOAD THIS REPORT: {out}",flush=True)
        return out


# Read-only Java 21 probe, compatible with the installed full JDK 25.
PROBE_SHA = '94abd1b55d3abbd9902ea3472f0e0878c7a2eb9d472919e797f59ecdb4f6f73f'
PROBE_B64 = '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'

def matching_owner(tests, pid, source):
    """Require a previous interrupted startup for this exact source and PID."""
    matches=[]
    for p in sorted(tests.glob("Athena_Live_Run_*/journal.json")):
        j=read_json(p)
        if j.get("status")!="stopped" or j.get("player_pid")!=pid:
            continue
        if j.get("apply_started_stage",0)>j.get("completed_stage",0):
            raise Halt("Prior apply may have changed the board; cannot adopt.")
        if j.get("completed_stage") != (1 if source.name==T2 else 2):
            continue
        if j.get("last_event") != ("loading source" if source.name==T2 else "reloading final save"):
            continue
        if Path(j.get("checkpoint","")).resolve()!=source:
            continue
        matches.append(p)
    if not matches:
        raise Halt("Open Player is not identified as a previous failed startup. Close only the VASSAL Player window normally, without saving, and retry this recovery.")
    # Repeated interrupted attempts may describe the same exact checkpoint and PID.
    return max(matches,key=lambda p:p.stat().st_mtime_ns)

class AttachedPlayer:
    """A prior managed Player, identified by journal, full command and checkpoint."""
    def __init__(self,pid,system): self.pid=pid;self.system=system
    def poll(self): return None if self.pid in self.system.players() else 0
    def terminate(self):
        self.system.check_command(self.pid,self.system.adopt_source)
        os.kill(self.pid,signal.SIGTERM)
    def wait(self,timeout):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            if self.poll() is not None:return 0
            time.sleep(1)
        raise subprocess.TimeoutExpired(["VASSAL Player",str(self.pid)],timeout)

# Signed, narrowly bounded optional VASSAL startup-log dialog resolver.
SESSION_LOG_SHA = "f150345940a9c8474730da41e2eaf2f4ca1ccb0ec226ea12ec6237b7b915dd15"
SESSION_LOG_B64 = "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"
SESSION_LOG_WAIT = "WAIT: Modal dialog [javax.swing.JDialog] title=; Label: New Session Beginning. Start new Logfile?; Button: Yes [enabled]; Button: No [enabled]; Button: Do not prompt again [enabled]"

FINAL_LOG_SHA = "5e1e4399ae8c7fed1c7c926602e81a65ea24ebc60040f149924377f1b2f2fb13"
FINAL_LOG_B64 = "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"

CAMPAIGN_LOG_SHA = "d48dee9dde8ba80e2978128012afbad57ff303fb4a5f2277c43051f6f23422d5"
CAMPAIGN_LOG_B64 = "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"

FRESH_SETUP_SHA = "24afe5dcb742fe8d9236ebfc3b07808b6e2c8ecc09fb50053e0e99370508b840"
FRESH_SETUP_B64 = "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"
def resolve_fresh_setup(system,process,source,turn,phase,hash_,folder):
    system.check_command(process.pid,source)
    if process.poll() is not None or system.players()!=[process.pid]:
        raise Halt("Managed Player changed; no setup action")
    if str(turn)!="1" or source.name!="Athena_Turn01_Start.vsav" or source.parent.name!="setup" or source.parent.parent.name!="BattleForMoscow_Autonomous_001":
        raise Halt("Not the isolated fresh setup")
    payload=base64.b64decode(FRESH_SETUP_B64)
    if hashlib.sha256(payload).hexdigest()!=FRESH_SETUP_SHA:raise Halt("Fresh setup agent integrity failed")
    jar=folder/"FreshSetupAgent.jar"
    with jar.open("xb") as f:f.write(payload)
    report=folder/"fresh-setup-resolution.txt"
    args=[str(system.java),"--add-modules","jdk.attach","-cp",str(system.jar),"athena.recovery.DialogProbeClient",str(process.pid),str(jar),str(report),str(source),str(turn),phase,hash_]
    result=subprocess.run(args,capture_output=True,text=True,timeout=35)
    if result.returncode or not report.is_file():raise Halt("Native isolated setup resolver failed")
    value=report.read_text().strip()
    if not value.startswith("FRESH SETUP WIZARD:"):raise Halt(redact(value))
    return value

def resolve_session_log(system,process,source,turn,phase,hash_,folder):
    # Only the exact managed Player, never a global UI action.
    system.check_command(process.pid,source)
    if process.poll() is not None or system.players()!=[process.pid]:
        raise Halt("Managed reload Player changed; no dialog action")
    final=source.name=="Athena_Final_Game.vsav"
    if final and (str(turn)!="7" or phase!="Soviet movement"
                  or hash_!="f6ea4ecdea782b94d8b09093af9dbba2107fe1b01598c76ad5eb696b02430c7d"):
        raise Halt("Unexpected final checkpoint, no dialog action")
    campaign_final=source.name=="Athena_Campaign_Final.vsav"
    if campaign_final and (str(turn)!="7" or phase!="Soviet movement" or
        tuple(source.parent.parts[-3:])!=("BattleForMoscow_Autonomous_001","turn07","apply") or
        hashlib.sha256(source.read_bytes()).hexdigest()!=hash_):
        raise Halt("Unexpected campaign final checkpoint, no dialog action")
    payload=base64.b64decode(CAMPAIGN_LOG_B64 if campaign_final else FINAL_LOG_B64 if final else SESSION_LOG_B64)
    if hashlib.sha256(payload).hexdigest()!=(CAMPAIGN_LOG_SHA if campaign_final else FINAL_LOG_SHA if final else SESSION_LOG_SHA):
        raise Halt("Native session-log resolver integrity failed")
    jar=folder/"SessionLogAgent.jar"
    with jar.open("xb") as f: f.write(payload)
    report=folder/"session-log-resolution.txt"
    args=[str(system.java),"--add-modules","jdk.attach","-cp",str(system.jar),
          "athena.recovery.DialogProbeClient",str(process.pid),str(jar),str(report),str(source),str(turn),phase,hash_]
    result=subprocess.run(args,capture_output=True,text=True,timeout=35)
    if result.returncode: raise Halt("Exact optional log prompt resolution failed: "+redact(result.stdout[-500:])+" "+redact(result.stderr[-500:]))
    value=report.read_text().strip()
    if not value.startswith(("LOG PROMPT DECLINED:","NO DIALOG:")): raise Halt(redact(value))
    return value

def create_classes(base,evidence,source,adopt_pid):
    class RecoverySystem(base.System):
        def __init__(self):
            super().__init__(base.java_home())
            self.adopt_pid=adopt_pid; self.adopt_source=source
            self.jar=evidence.folder/"DialogProbe.jar"
            blob=base64.b64decode(PROBE_B64)
            if hashlib.sha256(blob).hexdigest()!=PROBE_SHA: raise Halt("Probe integrity check failed")
            self.jar.write_bytes(blob)
        def check_command(self,pid,expected):
            out=subprocess.run([str(self.jcmd),str(pid),"VM.command_line"],capture_output=True,text=True,timeout=15,check=True).stdout
            # Require the exact canonical module and checkpoint arguments in the
            # same native command line constructed by the existing workflow.
            module=evidence.tests.parent/"Modules/BattleForMoscowGDW-1.3.0.vmod"
            wanted="java_command: VASSAL.launch.Player --load -- "+str(module)+" "+str(expected)
            if wanted not in out.splitlines():
                raise Halt("Existing Player command is not the exact managed checkpoint launch. Close the VASSAL Player normally without saving.")
        def launch(self,module,current,logfile):
            if self.adopt_pid is None:
                return super().launch(module,current,logfile)
            if current.resolve()!=self.adopt_source or self.players()!=[self.adopt_pid]:
                raise Halt("Managed Player or checkpoint changed before recovery.")
            self.check_command(self.adopt_pid,current)
            p=AttachedPlayer(self.adopt_pid,self)
            logfile.write_text("Adopted managed Player "+str(p.pid)+" from prior interrupted startup.\n")
            self.adopt_pid=None
            evidence.say("REUSING EXISTING PLAYER: "+str(p.pid)+" — no restart of Turn 1 or the Turn 2 startup.")
            return p
        def invoke(self,process,stage,source,dest,report,mode,policy):
            if stage!=2:
                return super().invoke(process,stage,source,dest,report,mode,policy)
            jar=Path(__file__).resolve().parent/"AthenaNativeNormalized.jar"
            base.need(jar.is_file() and not jar.is_symlink() and base.digest(jar)=="d022f28c0148fffe9a586af08e7d73b3012aeb098a2189d907d09f7a1abe6be6","Native normalization controller integrity check failed")
            base.need(process.poll() is None and self.players()==[process.pid],"Owned Player no longer active")
            args=[str(self.java),"--add-modules","jdk.attach","-cp",str(jar),
                  "athena.turn10native.FullTurnClient",str(process.pid),str(jar),str(report),str(source),str(dest),mode,policy]
            # Same native dry-run/apply journal gates; never retry an apply.
            try:
                subprocess.run(args,check=True)
            except subprocess.CalledProcessError:
                # A bounded native failure excerpt returns through the existing
                # compressed TRIGGERcmd feedback; no arbitrary local file reads.
                if report.is_file() and not report.is_symlink():
                    lines=tail(report).splitlines()
                    chosen=[l for l in lines if l.startswith(("EDGE ORIGIN EVIDENCE:","EDGE CORRECTION","PREFLIGHT CANDIDATE","ACTION START:","STOP:","DIAGNOSTIC"))]
                    if chosen:
                        detail="\n".join(chosen[-16:])[-2800:]
                        evidence.say("NATIVE CONTROLLER DIAGNOSTICS:\n"+detail)
                raise
        def wait_ready(self,process,source,turn,phase,hash_,folder):
            deadline=time.monotonic()+600
            n=0;last=None;modal=False;next_modal_notice=0;session_log_attempted=False;fresh_setup_attempted=False
            while time.monotonic()<deadline:
                base.need(process.poll() is None,"Player exited before checkpoint was ready")
                if self.players()!=[process.pid]:
                    time.sleep(2);continue
                n+=1
                report=folder/f"probe-{n:03d}.txt"
                args=[str(self.java),"--add-modules","jdk.attach","-cp",str(self.jar),
                      "athena.recovery.DialogProbeClient",str(process.pid),str(self.jar),str(report),str(source),str(turn),phase,hash_]
                try:
                    r=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=35)
                except subprocess.TimeoutExpired as e:
                    raise Halt("Read-only probe timed out. No apply initiated. Inspect the Player.") from e
                if r.returncode:
                    (folder/f"attach-error-{n:03d}.txt").write_text(redact(r.stdout))
                    raise Halt("Read-only attach failed: "+redact(r.stdout[-1200:]))
                value=report.read_text().strip()
                # Redact key/password-like strings in retained/displayed output.
                report.write_text(redact(value)+"\n")
                if value.startswith("READY:"):
                    evidence.say(value)
                    if modal:
                        evidence.say("Startup dialog cleared; verified the native turn, phase, and checkpoint. Do not touch the board during apply.")
                    return
                if not value.startswith("WAIT:"):raise Halt(redact(value))
                if value==SESSION_LOG_WAIT and getattr(self,"auto_session_log_prompt",False):
                    if session_log_attempted: raise Halt("Optional native start-log prompt persisted after one bounded attempt")
                    session_log_attempted=True
                    evidence.say(resolve_session_log(self,process,source,turn,phase,hash_,folder))
                    modal=True
                    time.sleep(2)
                    continue
                if (getattr(self,"auto_fresh_setup",False) and value.startswith("WAIT: Modal dialog") and
                    "Label: Choose side;" in value and
                    "Label: Join game as which side?;" in value and "Choices:  | German | Soviet |" in value):
                    if fresh_setup_attempted:raise Halt("Fresh side wizard persisted after one verified attempt")
                    fresh_setup_attempted=True
                    evidence.say(resolve_fresh_setup(self,process,source,turn,phase,hash_,folder))
                    modal=True;time.sleep(2);continue
                if value.startswith("WAIT: Modal dialog"):
                    modal=True
                    if getattr(self,"auto_fresh_setup",False):raise Halt("Unrecognized campaign startup dialog: "+redact(value))
                    if value!=last or time.monotonic()>=next_modal_notice:
                        evidence.say(redact(value))
                        evidence.say("ACTION NEEDED in VASSAL: read the startup dialog. If it is a normal startup/side-selection dialog, resolve it for the private offline game; do not move counters, advance phases, accept a save/overwrite, or dismiss an error blindly. Unknown dialog: copy the text here and leave it open.")
                        next_modal_notice=time.monotonic()+60
                elif value!=last:evidence.say(redact(value))
                last=value
                time.sleep(4)
            raise Halt("Player startup still blocked after 10 minutes; no apply initiated. Preserve the window and diagnostic report.")
    class RecoveryWorkflow(base.Workflow):
        def validate(self):
            if self.system.adopt_pid is None:
                return super().validate()
            base.need(self.tests.is_dir(),"Tests not found")
            base.need(self.module.is_file(),"Installed module not found")
            for name,h in base.JARS.items():base.need(base.digest(base.HERE/name)==h,"Controller integrity failed: "+name)
            self.system.environment()
            base.need(self.system.players()==[self.system.adopt_pid],"Unexpected Player count")
            self.system.check_command(self.system.adopt_pid,self.system.adopt_source)
    return RecoverySystem,RecoveryWorkflow

def execute(args,evidence,base,program):
    evidence.env(base)
    action,source,h,proof=select_action(evidence.tests,base,args.reload_final)
    evidence.record(status="selected",action=action,checkpoint=str(source) if source else None,checkpoint_sha256=h,proof=proof,policy=args.policy)
    evidence.say("RECOVERY DECISION: "+action)
    if action=="already_verified":
        if args.approved_remote_resume or args.inspect_only:
            # Fixed, signed single-turn continuation; no arbitrary command arguments.
            import athena_play
            return athena_play.execute(args,evidence,base,sys.modules[__name__],source,h,proof)
        evidence.say("Native Turn 3 was already reloaded and verified. No replay.");return 0
    if action=="start":
        raise Halt("No verified Turn 2 checkpoint found. This recovery never restarts Turn 1.")
    original=base.System(base.java_home())
    original.environment()
    players=original.players()
    if len(players)>1:raise Halt("Multiple VASSAL Players open. Close unrelated players normally without saving.")
    pid=players[0] if players else None
    if pid is not None:
        owner=matching_owner(evidence.tests,pid,source)
        evidence.say("Previous managed Player identified: "+str(owner))
    RecoverySystem,RecoveryWorkflow=create_classes(base,evidence,source,pid)
    system=RecoverySystem(); workflow=RecoveryWorkflow(args.root,system,args.policy)
    if pid is not None:
        system.check_command(pid,source)
        evidence.say("Only proceed if no counters, phases, or other game state were manually changed after the startup failure.")
        if not args.inspect_only:
            if args.approved_remote_resume:
                evidence.say("Explicit remote resume requested. Prior board must have remained untouched.")
            elif not sys.stdin.isatty() or input("If the board is untouched, type RESUME: ").strip()!="RESUME":
                raise Halt("Resume not authorized. No game actions.")
    if args.inspect_only:
        if pid is None:raise Halt("No Player currently open to inspect. Use normal resume to launch the verified checkpoint.")
        folder=evidence.folder/"inspect";folder.mkdir()
        system.wait_ready(AttachedPlayer(pid,system),source,"2" if source.name==T2 else "3","German reinforcements",h,folder)
        evidence.record(status="inspected");return 0
    if action=="reload_final":
        # Launch or reuse the verified final save, without any game actions.
        workflow.launch_only(source)
        if checkpoint(base,source,"FULL TURN PASSED")!=h:raise Halt("Final checkpoint changed")
        evidence.record(status="verified_reload",return_code=0)
    else:
        workflow.execute(source)
        next_action,final,sha,proof=select_action(evidence.tests,base)
        if next_action!="already_verified":raise Halt("Final checkpoint/journal could not be confirmed")
        evidence.record(status="verified_workflow",return_code=0,checkpoint=str(final),checkpoint_sha256=sha,proof=proof)
    evidence.say("MILESTONE VERIFIED: native Turn 3 checkpoint reloaded. This is not a complete game.")
    return 0

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root",type=Path,default=DEFAULT_ROOT)
    ap.add_argument("--policy",choices=("ollama","deterministic"),default="ollama")
    ap.add_argument("--inspect-only",action="store_true",help="Inspect existing Player without game actions.")
    ap.add_argument("--reload-final",action="store_true")
    ap.add_argument("--approved-remote-resume",action="store_true",help="Explicit authorization for the fixed remote resume command; board must be untouched.")
    args=ap.parse_args();args.root=args.root.expanduser().resolve()
    tests=args.root/"Tests"
    if not tests.is_dir():
        print("STOP: Tests directory not found:",tests,file=sys.stderr);return 1
    evidence=Evidence(tests);rc=1
    try:
        # Lock both prior entrypoints to prevent overlap with the existing workflow.
        with (tests/".athena_continue.lock").open("a") as continuation, (tests/".athena_live.lock").open("a") as live:
            for lock in (continuation,live):
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise Halt("Another Athena run is still active. Do not interrupt or start a second workflow.")
            base,program=load_base(args.root)
            rc=execute(args,evidence,base,program)
    except (Exception,KeyboardInterrupt) as e:
        evidence.say("STOP: "+(str(e) or type(e).__name__))
        evidence.record(status="stopped",error=str(e) or type(e).__name__)
    finally:
        try:evidence.bundle()
        except Exception as e:evidence.say("Could not bundle logs: "+str(e));rc=1
    return rc
if __name__=="__main__":sys.exit(main())
