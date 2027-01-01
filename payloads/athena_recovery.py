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

CAMPAIGN_LOG_SHA = "61cc33896873208fce6863d943a912c1c51d6beb89c9f5dd89c9bd63687a4ee5"
CAMPAIGN_LOG_B64 = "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"

FRESH_SETUP_SHA = "3c3c2c2ebaae7c2cfde7af1d167e03787eaecefd24c4cba3587ca7f5657ef220"
FRESH_SETUP_B64 = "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"
def valid_campaign_run(run):
    match=re.fullmatch(r"BattleForMoscow_Autonomous_([0-9]{3,6})",run.name)
    return bool(match and int(match[1])>0 and run.name=="BattleForMoscow_Autonomous_"+f"{int(match[1]):03d}"
                and run.parent.name=="Campaigns" and run.is_dir() and not run.is_symlink())
def resolve_fresh_setup(system,process,source,turn,phase,hash_,folder):
    system.check_command(process.pid,source)
    if process.poll() is not None or system.players()!=[process.pid]:
        raise Halt("Managed Player changed; no setup action")
    if str(turn)!="1" or source.name!="Athena_Turn01_Start.vsav" or source.parent.name!="setup" or not valid_campaign_run(source.parent.parent):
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
        (tuple(source.parent.parts[-2:])!=("turn07","apply") or not valid_campaign_run(source.parent.parent.parent)) or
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
            deadline=time.monotonic()+(150 if getattr(self,"auto_fresh_setup",False) else 600)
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
            raise Halt("Player startup still blocked after bounded wait; no apply initiated. Preserve the window and diagnostic report.")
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
    if getattr(args,"training_action",None)=="start" and action!="already_verified":
        raise Halt("Training requires the original verified recovery anchor; no recovery or game launched.")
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

MAINTENANCE_ACTIONS=("startup-check","resolve-startup","ollama-health","retry-evaluation","resume-training","scheduler-status","crash-report")
MUTATING_MAINTENANCE={"resolve-startup","retry-evaluation","resume-training"}

def maintenance_receipt(result):
    import zlib
    print("ATHENA1_"+base64.urlsafe_b64encode(zlib.compress(json.dumps(result,separators=(",",":")).encode())).decode(),flush=True)

def maintenance_startup(args,evidence,base,play):
    (run,path,state),_,fresh=play.select_run(base,args.root/"Campaigns",sys.modules[__name__])
    if fresh:return {"status":"no_pending_campaign","action_taken":False}
    summary={"campaign":run.name,"completed_stage":state.get("completed_stage"),"last_event":redact(str(state.get("last_event","")))[:300],"action_taken":False}
    if state.get("apply_intent") is not None or state.get("apply_started_stage")!=state.get("completed_stage"):
        return {**summary,"status":"held_unresolved_apply"}
    c,source,sha=play.check_history(base,run,state)
    if c>=7 or state.get("player_source")!=str(source) or not isinstance(state.get("player_pid"),int):
        return {**summary,"status":"no_matching_startup_player"}
    system=play.scoped_reload_system(base,sys.modules[__name__],evidence,source)
    system.environment()
    if state["player_pid"] not in system.all_players():return {**summary,"status":"recorded_player_not_running"}
    process=system.adopt(state["player_pid"])
    folder=evidence.folder/"maintenance-startup";folder.mkdir()
    attempted=set();phase=play.START_PHASE
    for i in range(3):
        report=folder/("probe-%d.txt"%i)
        cmd=[str(system.java),"--add-modules","jdk.attach","-cp",str(system.jar),"athena.recovery.DialogProbeClient",str(process.pid),str(system.jar),str(report),str(source),str(c+1),phase,sha]
        result=subprocess.run(cmd,capture_output=True,text=True,timeout=35)
        if result.returncode or not report.is_file():raise Halt("Read-only startup probe failed")
        value=report.read_text().strip();report.write_text(redact(value)+"\n")
        if value.startswith("READY:"):return {**summary,"status":"ready","diagnostic":redact(value)[:500],"action_taken":bool(attempted)}
        known=None
        if value==SESSION_LOG_WAIT:known="optional_log"
        elif c==0 and value.startswith("WAIT: Modal dialog") and "Label: Choose side;" in value and "Label: Join game as which side?;" in value and "Choices:  | German | Soviet |" in value:known="fresh_side"
        if args.maintenance_action=="startup-check" or not known or known in attempted:
            return {**summary,"status":"known_dialog" if known else "held_unknown_or_not_ready","dialog":known,"diagnostic":redact(value)[:500],"action_taken":bool(attempted)}
        attempted.add(known)
        if known=="optional_log":resolve_session_log(system,process,source,str(c+1),phase,sha,folder)
        else:resolve_fresh_setup(system,process,source,str(c+1),phase,sha,folder)
        time.sleep(2)
    return {**summary,"status":"held_after_bounded_resolution","action_taken":bool(attempted)}

def scheduler_maintenance_status():
    label="com.athena.battle-for-moscow.nightly"
    p=Path.home()/"Library/LaunchAgents"/(label+".plist")
    result=subprocess.run(["/bin/launchctl","print","gui/%d/%s"%(os.getuid(),label)],capture_output=True,text=True,timeout=10)
    folder=Path.home()/"Library/Application Support/AthenaScheduler/receipts"
    latest=None
    if folder.is_dir() and not folder.is_symlink():
        files=sorted(x for x in folder.glob("*.json") if x.is_file() and not x.is_symlink() and x.stat().st_size<=262144)
        if files:
            r=read_json(files[-1])
            latest={k:r.get(k) for k in ("night","state","window_start","deadline","attempts","return_code","finished_utc","final_status_error","error")}
    return {"installed":p.is_file() and not p.is_symlink(),"loaded":result.returncode==0,"latest_receipt":latest}

def maintenance_readonly(args,play):
    action=args.maintenance_action;recovery=sys.modules[__name__]
    if action=="ollama-health":return {"ollama":play.ollama_status(),"evaluation_queue":play.evaluation_queue_status(args.root,recovery),"evaluation_timeout_seconds":210}
    if action=="scheduler-status":return {**scheduler_maintenance_status(),"training":play.reusable_training_status(args.root,recovery)}
    if action=="crash-report":return {"reliability":play.reliability_summary(args.root),"training":play.reusable_training_status(args.root,recovery)}
    return None


def parse_request(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root",type=Path,default=DEFAULT_ROOT)
    ap.add_argument("--policy",choices=("ollama","deterministic"),default="ollama")
    ap.add_argument("--inspect-only",action="store_true",help="Inspect existing Player without game actions.")
    ap.add_argument("--reload-final",action="store_true")
    ap.add_argument("--approved-remote-resume",action="store_true",help="Explicit authorization for the fixed remote resume command; board must be untouched.")
    ap.add_argument("--training-action",choices=("start","status","stop"),
                    help="Dedicated local training operation; never a generic command.")
    ap.add_argument("--training-profile",choices=("soviet-s1",),
                    help="Explicit, bounded S0/S1 strategy pilot or read-only pilot status; default training unchanged.")
    ap.add_argument("--approved-training",action="store_true",
                    help="Explicit authorization for a fixed local training start/stop command.")
    window=ap.add_mutually_exclusive_group()
    window.add_argument("--training-minutes",type=int)
    window.add_argument("--training-until",help="ISO 8601 deadline with explicit UTC offset.")
    ap.add_argument("--maintenance-action",choices=MAINTENANCE_ACTIONS)
    ap.add_argument("--approved-maintenance",action="store_true")
    args=ap.parse_args(argv);args.root=args.root.expanduser().resolve()
    if args.maintenance_action:
        if args.root!=DEFAULT_ROOT.resolve() or args.training_action or args.training_profile or args.approved_training or args.training_minutes is not None or args.training_until is not None or args.reload_final or args.approved_remote_resume or args.inspect_only or args.policy!="ollama":
            ap.error("Maintenance must be a fixed standalone Athena action")
        if args.approved_maintenance!=(args.maintenance_action in MUTATING_MAINTENANCE):
            ap.error("Maintenance authorization mismatch")
        return args
    if args.approved_maintenance:ap.error("Maintenance action required")
    if args.training_action is None:
        if args.training_profile or args.approved_training or args.training_minutes is not None or args.training_until is not None:
            ap.error("Training authorization and window require an explicit training action.")
        return args
    if args.root!=DEFAULT_ROOT.resolve() or args.reload_final or args.approved_remote_resume or args.policy!="ollama":
        ap.error("Training uses only the fixed Athena root and local model; legacy recovery options cannot be combined.")
    if args.training_action=="start":
        if not args.approved_training or args.inspect_only:
            ap.error("Training start requires explicit local authorization and cannot be read-only.")
        if (args.training_minutes is None)==(args.training_until is None):
            ap.error("Specify exactly one training window.")
        import athena_play
        try:athena_play.training_window(args)
        except (RuntimeError,ValueError,OverflowError) as exc:ap.error(str(exc))
        # Native game authorization is set internally only after the separate,
        # dedicated training action has passed its own checks.
        args.approved_remote_resume=True
    elif args.training_minutes is not None or args.training_until is not None:
        ap.error("Only start accepts a time window.")
    elif args.training_action=="status":
        if args.approved_training:
            ap.error("Status is read-only and does not use start/stop authorization.")
        args.inspect_only=True
    elif args.training_profile or not args.approved_training or args.inspect_only:
        ap.error("Training stop requires explicit local authorization and targets only the active batch.")
    return args

def main():
    args=parse_request()
    tests=args.root/"Tests"
    if not tests.is_dir():
        print("STOP: Tests directory not found:",tests,file=sys.stderr);return 1
    if args.maintenance_action in ("ollama-health","scheduler-status","crash-report"):
        try:
            import athena_play
            maintenance_receipt({"ok":True,**maintenance_readonly(args,athena_play)})
            return 0
        except Exception as exc:
            maintenance_receipt({"ok":False,"error":redact(str(exc))[:400]})
            return 1
    # Status and stop only access the reusable training ledger or a single
    # batch-scoped marker. They must not wait on the long-running game locks,
    # load the native engine, touch saved games, or run a recovery action.
    if args.training_action in ("status","stop"):
        try:
            import athena_play
            if args.training_action=="status":
                result=athena_play.reusable_training_status(args.root,sys.modules[__name__],args.training_profile)
            else:
                result=athena_play.reusable_training_stop(args.root,sys.modules[__name__])
            print(json.dumps(result,separators=(",",":")))
            return 0
        except Exception as exc:
            print("STOP: "+str(exc),file=sys.stderr)
            return 1
    # The already authorized legacy read-only inspect command can also
    # report an active reusable batch without taking the native workflow locks.
    # This branch reads only the bounded training ledger; no native action.
    if args.inspect_only and args.training_action is None:
        try:
            import athena_play
            summary=athena_play.reusable_remote_summary(args.root,sys.modules[__name__])
            if summary.get("status")=="running":
                print("REUSABLE TRAINING SUMMARY: "+json.dumps(summary,separators=(",",":")))
                return 0
        except Exception as exc:
            print("STOP: training status integrity check: "+str(exc),file=sys.stderr)
            return 1
    evidence=Evidence(tests);rc=1
    try:
        # Lock both prior entrypoints to prevent overlap with the existing workflow.
        with (tests/".athena_continue.lock").open("a") as continuation, (tests/".athena_live.lock").open("a") as live:
            for lock in (continuation,live):
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise Halt("Another Athena run is still active. Do not interrupt or start a second workflow.")
            base,program=load_base(args.root)
            if args.maintenance_action:
                import athena_play
                if args.maintenance_action in ("startup-check","resolve-startup"):
                    result=maintenance_startup(args,evidence,base,athena_play);rc=0
                elif args.maintenance_action=="retry-evaluation":
                    result=athena_play.retry_deferred_evaluation(args,base,sys.modules[__name__]);rc=0
                else:
                    args.training_action="start";args.approved_training=True;args.approved_remote_resume=True;args.training_minutes=60
                    rc=execute(args,evidence,base,program)
                    result=athena_play.reusable_training_status(args.root,sys.modules[__name__])
                maintenance_receipt({"ok":rc==0,**result})
            else:rc=execute(args,evidence,base,program)
    except (Exception,KeyboardInterrupt) as e:
        if args.maintenance_action:maintenance_receipt({"ok":False,"error":redact(str(e) or type(e).__name__)[:400]})
        evidence.say("STOP: "+(str(e) or type(e).__name__))
        evidence.record(status="stopped",error=str(e) or type(e).__name__)
    finally:
        try:evidence.bundle()
        except Exception as e:evidence.say("Could not bundle logs: "+str(e));rc=1
    return rc
if __name__=="__main__":sys.exit(main())
