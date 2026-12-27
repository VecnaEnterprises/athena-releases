#!/usr/bin/env python3
"""Authorized single-turn native continuation for the verified Battle for Moscow game."""
import errno
import json
import os
from pathlib import Path
import subprocess
import tempfile

SOURCE = "Athena_Turn03_Start.vsav"
TARGET = "Athena_Turn04_Start.vsav"
SOURCE_SHA = "d8ec868c23f6a002b925fbae7d3b040331ae1162cad614aed45e6bd6b76890f9"
MODULE_SHA = "8ed2e492953a836a7637aa6a0913fbdb664a2b664e11eb6f88228737da260e82"
JAR_SHA = "72323fd301f44b20466a82070bd5561fc04cd6ec7d930cce65feb21653fda2e2"
PREFIX = "Athena_Live_Run_Turn3_"
PHASE = "German reinforcements"
SUCCESS = "FULL TURN PASSED: Turn 3 -> Turn 4"

def require(condition,message):
    if not condition: raise RuntimeError(message)

def histories(tests, base, recovery):
    """Never replay an attempted apply, even if its process stopped unexpectedly."""
    rows=[]
    for path in sorted(tests.glob(PREFIX+"*/journal.json")):
        require(not path.is_symlink() and tests.resolve() in path.resolve().parents,"Unsafe Turn 3 journal")
        j=recovery.read_json(path)
        a,c=j.get("apply_started_stage",0),j.get("completed_stage",0)
        require(type(a) is int and a in (0,3) and type(c) is int and c in (0,3),
                "Invalid Turn 3 journal counters")
        require(a>=c,"Turn 3 journal inconsistent")
        require(a==c,"An earlier Turn 3 apply started but did not verify its save. No automatic replay.")
        rows.append((path,j))
    candidates=list(tests.rglob(TARGET))
    require(len(candidates)<=1,"Multiple Turn 4 checkpoints; no automatic replay")
    completed=[(p,j) for p,j in rows if j.get("completed_stage")==3]
    require(len(completed)<=1,"Multiple completed Turn 3 journals")
    if completed:
        path,j=completed[0]
        require(len(candidates)==1,"Completed Turn 3 checkpoint is missing")
        require(not candidates[0].is_symlink() and candidates[0].is_file(),"Unsafe Turn 4 checkpoint")
        dest=candidates[0].resolve()
        require(dest==Path(j.get("checkpoint","")).resolve() and dest==path.parent.resolve()/"apply"/TARGET,
                "Turn 4 journal disagrees with checkpoint")
        sha=base.validated_checkpoint(dest,SUCCESS)
        require(sha==j.get("sha256"),"Turn 4 saved hash disagrees with journal")
        return path,j,dest,sha
    require(not candidates,"Unjournaled Turn 4 checkpoint exists; inspect before any replay")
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
    markers=("MUD PREFLIGHT PASSED","PREFLIGHT CANDIDATE","FULL TURN PREFLIGHT PASSED","ACTION START:",
        "RELOCATION PASSED","REINFORCE PASSED","NATIVE RESULT","COMBAT PASSED","PHASE PASSED:",
        "OPTIONAL PASS","SAVE PASSED","FULL TURN PASSED","STOP:")
    return [line for line in path.read_text(errors="replace").splitlines() if line.startswith(markers)]

def invoke(base,recovery,evidence,system,player,jar,source,folder,mode):
    folder.mkdir()
    report=folder/"report.txt"
    dest=folder/TARGET
    require(system.players()==[player.pid],"Player changed before native controller invocation")
    system.check_command(player.pid,source)
    require(base.digest(jar)==JAR_SHA,"Native Turn 3 controller integrity failed")
    args=[str(system.java),"--add-modules","jdk.attach","-cp",str(jar),
        "athena.turn3native.FullTurnClient",str(player.pid),str(jar),str(report),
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
    if mode=="dry-run":
        require(not dest.exists(),"Dry run unexpectedly wrote a checkpoint")
        require("MUD PREFLIGHT PASSED:" in text,"Mud validation missing")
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
            "Turn 4 save journal source differs")
    require(base.validated_checkpoint(dest,SUCCESS)==newsha and base.digest(source)==SOURCE_SHA,
            "Checkpoint hash changed before reload")
    require(state.get("last_event") in ("native Turn 4 save verified","reloading Turn 4 save"),
            "Unexpected saved journal state; no replay")
    system=scoped_reload_system(base,recovery,evidence,dest);system.environment()
    # Approved checkpoint reload only. Athena Inspect remains read-only.
    system.auto_session_log_prompt=bool(args.approved_remote_resume and not args.inspect_only)
    prior=state.get("player_pid")
    require(type(prior) is int and prior>1,"Invalid previous managed Player ID")
    others=system.all_players()
    if prior in others:
        require(state.get("last_event")=="reloading Turn 4 save",
                "Previous source Player remains present; will not terminate it or replay")
        player=system.adopt(prior)
        others=[x for x in others if x!=prior]
    else:
        require(not args.inspect_only and args.approved_remote_resume,
                "Reload needs an approved remote resume; inspection does not launch")
        player=None
    if others:
        evidence.say("Preserving unrelated or unmanaged VASSAL Player(s): "+", ".join(map(str,others)))
    folder=Path(tempfile.mkdtemp(prefix="reload_turn4_",dir=path.parent))
    probes=folder/"readiness";probes.mkdir()
    try:
        if player is None:
            player=system.launch(module,dest,folder/"player.log")
            record(path,state,status="running",player_pid=player.pid,last_event="reloading Turn 4 save")
        else:
            evidence.say("Adopting recorded Turn 4 reload Player "+str(player.pid))
            record(path,state,status="running",last_event="reloading Turn 4 save")
        system.wait_ready(player,dest,"4",PHASE,newsha,probes)
        system.check_command(player.pid,dest)
        require(base.validated_checkpoint(dest,SUCCESS)==newsha and base.digest(source)==SOURCE_SHA,
                "Checkpoint changed during reload")
        state.pop("error",None)
        record(path,state,status="passed",last_event="native Turn 4 reload verified")
        evidence.record(status="verified_turn4",checkpoint=str(dest),checkpoint_sha256=newsha,proof=str(path))
        evidence.say("TURN 3 VERIFIED: native Turn 4 checkpoint reloaded: "+str(dest)+" SHA-256 "+newsha)
        evidence.say("No prior turn was replayed; no unrelated Player was changed.")
        return 0
    except BaseException as e:
        record(path,state,status="stopped",error=str(e) or type(e).__name__)
        raise

def execute(args,evidence,base,recovery,source,sha,proof):
    tests=evidence.tests
    require(source.name==SOURCE and source.is_file() and not source.is_symlink() and tests.resolve() in source.resolve().parents,
        "Invalid Turn 3 source path")
    require(sha==SOURCE_SHA and base.digest(source)==SOURCE_SHA,"Wrong Turn 3 source SHA-256")
    existing=histories(tests,base,recovery)
    if existing:
        path,state,dest,newsha=existing
        if state.get("status")=="passed" and state.get("last_event")=="native Turn 4 reload verified":
            evidence.say("TURN 3 ALREADY COMPLETE: verified Turn 4 checkpoint "+str(dest)+" SHA-256 "+newsha+"; no replay.")
            evidence.record(status="verified_turn4",checkpoint=str(dest),checkpoint_sha256=newsha)
            return 0
        evidence.say("TURN 3 SAVED: "+str(dest)+" SHA-256 "+newsha)
        return reload_saved(args,evidence,base,recovery,source,path,state,dest,newsha)
    require(bool(proof),"Previous native Turn 3 reload receipt required")
    module=args.root/"Modules/BattleForMoscowGDW-1.3.0.vmod"
    require(module.is_file() and not module.is_symlink() and base.digest(module)==MODULE_SHA,"Installed module differs from the rules-verified module")
    jar=Path(__file__).resolve().parent/"AthenaNextTurn.jar"
    require(jar.is_file() and not jar.is_symlink() and base.digest(jar)==JAR_SHA,"Native Turn 3 controller integrity failed")
    RecoverySystem,_=recovery.create_classes(base,evidence,source,None)
    system=RecoverySystem();system.environment()
    players=system.players()
    require(len(players)<=1,"Multiple VASSAL Players are open; no gameplay")
    if players:
        owner=recovery.read_json(Path(proof))
        require(owner.get("status")=="passed" and owner.get("last_event")=="native Turn 3 reload verified" and
            owner.get("player_pid")==players[0] and Path(owner.get("checkpoint","")).resolve()==source.resolve() and
            owner.get("sha256")==SOURCE_SHA,"Open Player does not match verified owned Turn 3 reload")
        system.check_command(players[0],source)
        player=recovery.AttachedPlayer(players[0],system)
    else:
        require(not args.inspect_only,"No Player open; inspection cannot launch one")
        player=None
    if args.inspect_only:
        folder=evidence.folder/"turn3-inspect";folder.mkdir()
        system.wait_ready(player,source,"3",PHASE,sha,folder)
        invoke(base,recovery,evidence,system,player,jar,source,evidence.folder/"dry-run","dry-run")
        evidence.record(status="turn3_native_preflight",checkpoint=str(source),checkpoint_sha256=sha)
        return 0
    require(args.approved_remote_resume,"Explicit authorized remote continuation required")
    run=Path(tempfile.mkdtemp(prefix=PREFIX,dir=tests))
    path=run/"journal.json"
    state={"status":"running","stage":3,"completed_stage":0,"apply_started_stage":0,
           "source":str(source),"source_sha256":sha,"policy":"deterministic-mud", "checkpoint":str(source),"sha256":sha}
    record(path,state,last_event="checking native Turn 3")
    try:
        if player is None:
            player=system.launch(module,source,run/"player.log")
        else:
            evidence.say("ADOPTING VERIFIED TURN 3 PLAYER: "+str(player.pid))
        record(path,state,player_pid=player.pid,last_event="loading verified Turn 3")
        probes=run/"readiness";probes.mkdir()
        system.wait_ready(player,source,"3",PHASE,sha,probes)
        invoke(base,recovery,evidence,system,player,jar,source,run/"dry-run","dry-run")
        require(base.digest(source)==SOURCE_SHA,"Source changed before apply")
        record(path,state,last_event="native dry run verified")
        record(path,state,apply_started_stage=3,last_event="Turn 3 apply started")
        dest=invoke(base,recovery,evidence,system,player,jar,source,run/"apply","apply")
        newsha=base.validated_checkpoint(dest,SUCCESS)
        require(base.digest(source)==SOURCE_SHA,"Source changed during apply")
        record(path,state,completed_stage=3,checkpoint=str(dest),sha256=newsha,last_event="native Turn 4 save verified")
        evidence.say("TURN 3 COMPLETED: native Turn 4 save SHA-256 "+newsha)
        try:
            system.retire(player)
        except Exception as e:
            # The legacy retire method reports unrelated Players after it
            # safely stops the owned source process. Don't close those games.
            require(str(e)=="A VASSAL Player remains open; stop before loading another checkpoint"
                and player.pid not in system.players(),"Managed Player retirement did not verify")
        return reload_saved(args,evidence,base,recovery,source,path,state,dest,newsha)
    except BaseException as e:
        record(path,state,status="stopped",error=str(e) or type(e).__name__)
        evidence.say("TURN 3 JOURNAL: "+str(path)+"; apply_started="+str(state["apply_started_stage"])+" completed="+str(state["completed_stage"]))
        raise
