#!/usr/bin/env python3
"""Authorized single-turn native continuation for the verified Battle for Moscow game."""
import errno
import json
import os
from pathlib import Path
import subprocess
import tempfile

SOURCE = "Athena_Turn05_Start.vsav"
TARGET = "Athena_Turn06_Start.vsav"
SOURCE_SHA = "a50a9ede99e99be83cfe26a3c129171d84f87440cc1ff1c0d54f31ba7e86693b"
MODULE_SHA = "8ed2e492953a836a7637aa6a0913fbdb664a2b664e11eb6f88228737da260e82"
JAR_SHA = "9a75f8426a06dc7cc8f6c48a55a2fa30c4621088cd5cd1ae97a397fe320c674d"
PREFIX = "Athena_Live_Run_Turn5_"
PHASE = "German reinforcements"
SUCCESS = "FULL TURN PASSED: Turn 5 -> Turn 6"

def require(condition,message):
    if not condition: raise RuntimeError(message)

def histories(tests, base, recovery):
    """Never replay an attempted apply, even if its process stopped unexpectedly."""
    rows=[]
    for path in sorted(tests.glob(PREFIX+"*/journal.json")):
        require(not path.is_symlink() and tests.resolve() in path.resolve().parents,"Unsafe Turn 5 journal")
        j=recovery.read_json(path)
        a,c=j.get("apply_started_stage",0),j.get("completed_stage",0)
        require(type(a) is int and a in (0,5) and type(c) is int and c in (0,5),
                "Invalid Turn 5 journal counters")
        require(a>=c,"Turn 5 journal inconsistent")
        require(a==c,"An earlier Turn 5 apply started but did not verify its save. No automatic replay.")
        rows.append((path,j))
    candidates=list(tests.rglob(TARGET))
    require(len(candidates)<=1,"Multiple Turn 6 checkpoints; no automatic replay")
    completed=[(p,j) for p,j in rows if j.get("completed_stage")==5]
    require(len(completed)<=1,"Multiple completed Turn 5 journals")
    if completed:
        path,j=completed[0]
        require(len(candidates)==1,"Completed Turn 5 checkpoint is missing")
        require(not candidates[0].is_symlink() and candidates[0].is_file(),"Unsafe Turn 6 checkpoint")
        dest=candidates[0].resolve()
        require(dest==Path(j.get("checkpoint","")).resolve() and dest==path.parent.resolve()/"apply"/TARGET,
                "Turn 6 journal disagrees with checkpoint")
        sha=base.validated_checkpoint(dest,SUCCESS)
        require(sha==j.get("sha256"),"Turn 6 saved hash disagrees with journal")
        return path,j,dest,sha
    require(not candidates,"Unjournaled Turn 6 checkpoint exists; inspect before any replay")
    return None

def record(path,state,**updates):
    state.update(updates)
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8") as f:
        json.dump(state,f,indent=2);f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)
    fd=os.open(path.parent,os.O_RDONLY)
    try:
        try: os.fsync(fd)
        except OSError as e:
            if e.errno not in (errno.EINVAL,errno.ENOTSUP): raise
    finally: os.close(fd)

def evidence_lines(path):
    if not path.is_file() or path.is_symlink(): return []
    markers=("NORMAL PREFLIGHT PASSED","MOVEMENT VERIFIED","PREFLIGHT CANDIDATE","FULL TURN PREFLIGHT PASSED","ACTION START:",
        "RELOCATION PASSED","REINFORCE PASSED","NATIVE RESULT","COMBAT PASSED","PHASE PASSED:",
        "OPTIONAL PASS","SAVE PROMPT DISABLED","TURN 6 WEATHER VERIFIED","SAVE PASSED","FULL TURN PASSED","STOP:")
    return [line for line in path.read_text(errors="replace").splitlines() if line.startswith(markers)]

def invoke(base,recovery,evidence,system,player,jar,source,folder,mode):
    folder.mkdir()
    report=folder/"report.txt"
    dest=folder/TARGET
    require(system.players()==[player.pid],"Player changed before native controller invocation")
    system.check_command(player.pid,source)
    require(base.digest(jar)==JAR_SHA,"Native Turn 5 controller integrity failed")
    args=[str(system.java),"--add-modules","jdk.attach","-cp",str(jar),
        "athena.turn5native.FullTurnClient",str(player.pid),str(jar),str(report),
        str(source),str(dest),mode,"deterministic"]
    with (folder/"client.log").open("xb") as out:
        r=subprocess.run(args,stdout=out,stderr=subprocess.STDOUT)
    for line in evidence_lines(report)[-22:]: evidence.say(recovery.redact(line)[:350])
    if r.returncode:
        evidence.say("CLIENT FAILURE: "+recovery.tail(folder/"client.log")[-1000:])
        raise RuntimeError("Native "+mode+" did not verify. No automatic retry.")
    text=report.read_text()
    marker="FULL TURN PREFLIGHT PASSED" if mode=="dry-run" else SUCCESS
    require(any(x.startswith(marker) for x in text.splitlines()) and not any(x.startswith("STOP:") for x in text.splitlines()),
        "Native "+mode+" receipt not verified")
    if mode=="apply":
        require("TURN 6 WEATHER VERIFIED:" in text and "SAVE PROMPT DISABLED:" in text,"Required weather or automatic-save evidence missing")
    if mode=="dry-run":
        require(not dest.exists(),"Dry run unexpectedly wrote a checkpoint")
        require("NORMAL PREFLIGHT PASSED:" in text,"Normal-weather validation missing")
        require(not any(x.startswith("ACTION START:") for x in text.splitlines()),"Unexpected action during dry-run")
    return dest

def scoped_reload_system(base,recovery,evidence,dest):
    """Only track the new checkpoint Player. Never terminate/attach to other games."""
    RecoverySystem,_=recovery.create_classes(base,evidence,dest,None)
    class ScopedSystem(RecoverySystem):
        def __init__(self):
            super().__init__()
            self.owned_pid=None
        def all_players(self):
            return super().players()
        def players(self):
            if self.owned_pid is None: return []
            return [pid for pid in self.all_players() if pid==self.owned_pid]
        def launch(self,module,current,logfile):
            require(self.owned_pid is None,"A managed reload Player is already recorded")
            proc=super().launch(module,current,logfile)
            self.owned_pid=proc.pid
            return proc
        def adopt(self,pid):
            require(self.owned_pid is None and pid in self.all_players(),"Recorded reload Player not available")
            self.check_command(pid,dest)
            self.owned_pid=pid
            return recovery.AttachedPlayer(pid,self)
    return ScopedSystem()

def reload_saved(args,evidence,base,recovery,source,path,state,dest,newsha):
    """Finish verification of an already saved turn. Cannot replay gameplay."""
    module=args.root/"Modules/BattleForMoscowGDW-1.3.0.vmod"
    require(module.is_file() and not module.is_symlink() and base.digest(module)==MODULE_SHA,
            "Installed module differs from the rules-verified module")
    require(state.get("source_sha256")==SOURCE_SHA and Path(state.get("source","")).resolve()==source.resolve(),
            "Turn 6 save journal source differs")
    require(base.validated_checkpoint(dest,SUCCESS)==newsha and base.digest(source)==SOURCE_SHA,
            "Checkpoint hash changed before reload")
    require(state.get("last_event") in ("native Turn 6 save verified","reloading Turn 6 save"),
            "Unexpected saved journal state; no replay")
    system=scoped_reload_system(base,recovery,evidence,dest);system.environment()
    # Approved checkpoint reload only. Athena Inspect remains read-only.
    system.auto_session_log_prompt=bool(args.approved_remote_resume and not args.inspect_only)
    prior=state.get("player_pid")
    require(type(prior) is int and prior>1,"Invalid previous managed Player ID")
    others=system.all_players()
    if prior in others:
        require(state.get("last_event")=="reloading Turn 6 save",
                "Previous source Player remains present; will not terminate it or replay")
        player=system.adopt(prior)
        others=[x for x in others if x!=prior]
    else:
        require(not args.inspect_only and args.approved_remote_resume,
                "Reload needs an approved remote resume; inspection does not launch")
        player=None
    if others:
        evidence.say("Preserving unrelated or unmanaged VASSAL Player(s): "+", ".join(map(str,others)))
    folder=Path(tempfile.mkdtemp(prefix="reload_turn6_",dir=path.parent))
    probes=folder/"readiness";probes.mkdir()
    try:
        if player is None:
            player=system.launch(module,dest,folder/"player.log")
            record(path,state,status="running",player_pid=player.pid,last_event="reloading Turn 6 save")
        else:
            evidence.say("Adopting recorded Turn 6 reload Player "+str(player.pid))
            record(path,state,status="running",last_event="reloading Turn 6 save")
        system.wait_ready(player,dest,"6",PHASE,newsha,probes)
        system.check_command(player.pid,dest)
        require(base.validated_checkpoint(dest,SUCCESS)==newsha and base.digest(source)==SOURCE_SHA,
                "Checkpoint changed during reload")
        state.pop("error",None)
        record(path,state,status="passed",last_event="native Turn 6 reload verified")
        evidence.record(status="verified_turn6",checkpoint=str(dest),checkpoint_sha256=newsha,proof=str(path))
        evidence.say("TURN 5 VERIFIED: native Turn 6 checkpoint reloaded: "+str(dest)+" SHA-256 "+newsha)
        evidence.say("No prior turn was replayed; no unrelated Player was changed.")
        return 0
    except BaseException as e:
        record(path,state,status="stopped",error=str(e) or type(e).__name__)
        raise

def verified_turn5(base,recovery,tests,anchor,sha):
    require(anchor.name=="Athena_Turn03_Start.vsav" and anchor.is_file() and not anchor.is_symlink()
            and tests.resolve() in anchor.resolve().parents,"Invalid previous Turn 3 anchor")
    require(sha=="d8ec868c23f6a002b925fbae7d3b040331ae1162cad614aed45e6bd6b76890f9" and base.digest(anchor)==sha,
            "Previous Turn 3 anchor hash changed")
    lineage=((4,"59139c717813ea77e18a0b08dc20dd9e58bba9bff121c58894622827b2fdfd51"),(5,SOURCE_SHA))
    previous=anchor.resolve()
    for turn,expected in lineage:
        filename=f"Athena_Turn{turn:02d}_Start.vsav"
        journals=list(tests.glob(f"Athena_Live_Run_Turn{turn-1}_*/journal.json"))
        candidates=list(tests.rglob(filename))
        require(len(journals)==1 and len(candidates)==1,f"Exactly one verified Turn {turn} lineage required")
        proof=journals[0];source=candidates[0]
        require(not proof.is_symlink() and not source.is_symlink() and source.is_file()
                and tests.resolve() in source.resolve().parents and source.resolve()==proof.parent.resolve()/"apply"/filename,
                f"Unsafe verified Turn {turn} lineage")
        owner=recovery.read_json(proof)
        require(owner.get("status")=="passed" and owner.get("stage")==turn-1
                and owner.get("apply_started_stage")==turn-1 and owner.get("completed_stage")==turn-1
                and owner.get("last_event")==f"native Turn {turn} reload verified",
                f"Completed native Turn {turn} reload required")
        require(owner.get("source_sha256")==sha and Path(owner.get("source","")).resolve()==previous,
                f"Turn {turn} source lineage changed")
        require(Path(owner.get("checkpoint","")).resolve()==source.resolve() and owner.get("sha256")==expected
                and base.validated_checkpoint(source,f"FULL TURN PASSED: Turn {turn-1} -> Turn {turn}")==expected,
                f"Verified Turn {turn} save digest changed")
        previous=source.resolve();sha=expected
    return previous,owner

def execute(args,evidence,base,recovery,anchor,anchor_sha,proof):
    tests=evidence.tests
    require(bool(proof),"Previous native Turn 3 reload receipt required")
    source,owner=verified_turn5(base,recovery,tests,anchor,anchor_sha)
    sha=SOURCE_SHA
    existing=histories(tests,base,recovery)
    if existing:
        path,state,dest,newsha=existing
        if state.get("status")=="passed" and state.get("last_event")=="native Turn 6 reload verified":
            evidence.say("TURN 5 ALREADY COMPLETE: verified Turn 6 checkpoint "+str(dest)+" SHA-256 "+newsha+"; no replay.")
            evidence.record(status="verified_turn6",checkpoint=str(dest),checkpoint_sha256=newsha)
            return 0
        evidence.say("TURN 5 SAVED: "+str(dest)+" SHA-256 "+newsha)
        return reload_saved(args,evidence,base,recovery,source,path,state,dest,newsha)
    module=args.root/"Modules/BattleForMoscowGDW-1.3.0.vmod"
    require(module.is_file() and not module.is_symlink() and base.digest(module)==MODULE_SHA,"Installed module differs from the rules-verified module")
    jar=Path(__file__).resolve().parent/"AthenaNextTurn.jar"
    require(jar.is_file() and not jar.is_symlink() and base.digest(jar)==JAR_SHA,"Native Turn 5 controller integrity failed")
    system=scoped_reload_system(base,recovery,evidence,source);system.environment()
    system.auto_session_log_prompt=bool(args.approved_remote_resume and not args.inspect_only)
    prior=owner.get("player_pid")
    require(type(prior) is int and prior>1,"Invalid verified Turn 5 Player ID")
    players=system.all_players()
    # Adopt only a prior journal's exact managed source instance; do not
    # attach to or close another game. Interrupted preflight has no apply.
    owned=[prior] if prior in players else []
    for path in tests.glob(PREFIX+"*/journal.json"):
        j=recovery.read_json(path)
        pid=j.get("player_pid")
        if (j.get("apply_started_stage")==0 and j.get("completed_stage")==0 and type(pid) is int and pid in players
                and j.get("source_sha256")==SOURCE_SHA and Path(j.get("source","")).resolve()==source.resolve()):
            if pid not in owned:owned.append(pid)
    require(len(owned)<=1,"Multiple recorded source Players; no gameplay")
    if owned:
        player=system.adopt(owned[0])
    else:
        require(not args.inspect_only,"No managed Player open; inspection cannot launch one")
        player=None
    others=[pid for pid in players if pid not in owned]
    if others:evidence.say("Preserving unrelated or unmanaged VASSAL Player(s): "+", ".join(map(str,others)))
    if args.inspect_only:
        folder=evidence.folder/"turn5-inspect";folder.mkdir()
        system.wait_ready(player,source,"5",PHASE,sha,folder)
        invoke(base,recovery,evidence,system,player,jar,source,evidence.folder/"dry-run","dry-run")
        evidence.record(status="turn5_native_preflight",checkpoint=str(source),checkpoint_sha256=sha)
        return 0
    require(args.approved_remote_resume,"Explicit authorized remote continuation required")
    run=Path(tempfile.mkdtemp(prefix=PREFIX,dir=tests))
    path=run/"journal.json"
    state={"status":"running","stage":5,"completed_stage":0,"apply_started_stage":0,
           "source":str(source),"source_sha256":sha,"policy":"deterministic-normal", "checkpoint":str(source),"sha256":sha}
    record(path,state,last_event="checking native Turn 5")
    try:
        if player is None:
            player=system.launch(module,source,run/"player.log")
        else:
            evidence.say("ADOPTING VERIFIED TURN 5 PLAYER: "+str(player.pid))
        record(path,state,player_pid=player.pid,last_event="loading verified Turn 5")
        probes=run/"readiness";probes.mkdir()
        system.wait_ready(player,source,"5",PHASE,sha,probes)
        invoke(base,recovery,evidence,system,player,jar,source,run/"dry-run","dry-run")
        require(base.digest(source)==SOURCE_SHA,"Source changed before apply")
        record(path,state,last_event="native dry run verified")
        record(path,state,apply_started_stage=5,last_event="Turn 5 apply started")
        dest=invoke(base,recovery,evidence,system,player,jar,source,run/"apply","apply")
        newsha=base.validated_checkpoint(dest,SUCCESS)
        require(base.digest(source)==SOURCE_SHA,"Source changed during apply")
        record(path,state,completed_stage=5,checkpoint=str(dest),sha256=newsha,last_event="native Turn 6 save verified")
        evidence.say("TURN 5 COMPLETED: native Turn 6 save SHA-256 "+newsha)
        try:
            system.check_command(player.pid,source)
            system.retire(player)
        except Exception as e:
            # The legacy retire method reports unrelated Players after it
            # safely stops the owned source process. Don't close those games.
            require(str(e)=="A VASSAL Player remains open; stop before loading another checkpoint"
                and player.pid not in system.players(),"Managed Player retirement did not verify")
        return reload_saved(args,evidence,base,recovery,source,path,state,dest,newsha)
    except BaseException as e:
        record(path,state,status="stopped",error=str(e) or type(e).__name__)
        evidence.say("TURN 5 JOURNAL: "+str(path)+"; apply_started="+str(state["apply_started_stage"])+" completed="+str(state["completed_stage"]))
        raise
