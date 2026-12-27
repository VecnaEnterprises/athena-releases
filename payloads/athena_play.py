#!/usr/bin/env python3
"""Authorized single-turn native continuation for the verified Battle for Moscow game."""
import errno
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile

SOURCE = "Athena_Turn07_Start.vsav"
TARGET = "Athena_Final_Game.vsav"
SOURCE_SHA = "91ba494b71dbde5064e082c996155996ec7f66925645ef28381a191cc960e247"
MODULE_SHA = "8ed2e492953a836a7637aa6a0913fbdb664a2b664e11eb6f88228737da260e82"
JAR_SHA = "40e08399530b7d718211d29560c6ef398a6631cdf149af1299a5de2023251cfc"
PREFIX = "Athena_Live_Run_Turn7_"
PHASE = "German reinforcements"
SUCCESS = "FULL TURN PASSED: Turn 7 -> GAME COMPLETE"

def require(condition,message):
    if not condition: raise RuntimeError(message)

def histories(tests, base, recovery):
    """Never replay an attempted apply, even if its process stopped unexpectedly."""
    rows=[]
    for path in sorted(tests.glob(PREFIX+"*/journal.json")):
        require(not path.is_symlink() and tests.resolve() in path.resolve().parents,"Unsafe Turn 7 journal")
        j=recovery.read_json(path)
        a,c=j.get("apply_started_stage",0),j.get("completed_stage",0)
        require(type(a) is int and a in (0,7) and type(c) is int and c in (0,7),
                "Invalid Turn 7 journal counters")
        require(a>=c,"Turn 7 journal inconsistent")
        require(a==c,"An earlier Turn 7 apply started but did not verify its save. No automatic replay.")
        rows.append((path,j))
    candidates=list(tests.rglob(TARGET))
    require(len(candidates)<=1,"Multiple final game checkpoints; no automatic replay")
    completed=[(p,j) for p,j in rows if j.get("completed_stage")==7]
    require(len(completed)<=1,"Multiple completed Turn 7 journals")
    if completed:
        path,j=completed[0]
        require(len(candidates)==1,"Completed Turn 7 checkpoint is missing")
        require(not candidates[0].is_symlink() and candidates[0].is_file(),"Unsafe final game checkpoint")
        dest=candidates[0].resolve()
        require(dest==Path(j.get("checkpoint","")).resolve() and dest==path.parent.resolve()/"apply"/TARGET,
                "final game journal disagrees with checkpoint")
        sha=base.validated_checkpoint(dest,SUCCESS)
        require(sha==j.get("sha256"),"final game saved hash disagrees with journal")
        return path,j,dest,sha
    require(not candidates,"Unjournaled final game checkpoint exists; inspect before any replay")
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
        "OPTIONAL PASS","MOSCOW START","MOSCOW SAVED","FINAL SAVED","SAVE PROMPT DISABLED","FINAL PHASE VERIFIED","SAVE PASSED","FULL TURN PASSED","STOP:")
    return [line for line in path.read_text(errors="replace").splitlines() if line.startswith(markers)]

def invoke(base,recovery,evidence,system,player,jar,source,folder,mode):
    folder.mkdir()
    report=folder/"report.txt"
    dest=folder/TARGET
    require(system.players()==[player.pid],"Player changed before native controller invocation")
    system.check_command(player.pid,source)
    require(base.digest(jar)==JAR_SHA,"Native Turn 7 controller integrity failed")
    args=[str(system.java),"--add-modules","jdk.attach","-cp",str(jar),
        "athena.turn7native.FullTurnClient",str(player.pid),str(jar),str(report),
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
        require("FINAL PHASE VERIFIED:" in text and "SAVE PROMPT DISABLED:" in text,"Required terminal-phase or automatic-save evidence missing")
    if mode=="dry-run":
        require(not dest.exists(),"Dry run unexpectedly wrote a checkpoint")
        require("NORMAL PREFLIGHT PASSED:" in text,"Normal-weather validation missing")
        require(not any(x.startswith("ACTION START:") for x in text.splitlines()),"Unexpected action during dry-run")
    return dest

def receipt_line(text, prefix, pattern):
    matches=[line[len(prefix):] for line in text.splitlines() if line.startswith(prefix)]
    require(len(matches)==1 and re.fullmatch(pattern,matches[0]) is not None,
            "Missing or ambiguous final receipt: "+prefix)
    return matches[0]

def capture_events(text):
    """Native successful moves only; no candidate, preflight or intended move counts."""
    events=[];retreat_city=False;pending_city=False
    for line in text.splitlines():
        if line.startswith("RETREAT ROUTE:"):
            require(not retreat_city,"Unpaired Moscow retreat")
            retreat_city=bool(re.search(r"(?<![0-9])1103(?![0-9])",line.split(":",1)[1]))
        if line.startswith("ACTION START:") and re.search(r"(?: -> | to )1103(?:$|[ ;])",line):
            pending_city=True
        match=re.match(r"^(RELOCATION PASSED|MOVE PASSED): (.+?) -> (?:hex )?([0-9]+)(?:;.*)?$",line)
        if match:
            name,target=match[2],match[3]
            if target=="1103" or retreat_city:
                side=re.search(r"\b(German|Soviet)\b",name)
                require(side is not None,"Moscow arrival has unknown faction")
                events.append(side[1])
            retreat_city=False
            if target=="1103":pending_city=False
    require(not retreat_city and not pending_city,"Unverified Moscow movement in native report")
    return events

def history_audit(tests,base,source):
    owner="Soviet";events=[];stats=[]
    for turn in range(1,7):
        paths=list(tests.rglob(f"Athena_Turn{turn+1:02d}_Start.vsav"))
        require(len(paths)==1 and paths[0].is_file() and not paths[0].is_symlink()
                and tests.resolve() in paths[0].resolve().parents,
                "Missing unique verified checkpoint for final history: Turn "+str(turn))
        path=paths[0]
        marker="TURN RUN PASSED" if turn==1 else "FULL TURN PASSED"
        require(base.validated_checkpoint(path,marker)==base.digest(path),"Invalid historical checkpoint")
        if turn==1:
            require(base.digest(path)=="7fc9db11d44250dd8e633645dbedf42260b2ea50a5465fe38f6125fcdfae50e5",
                    "Initial prepared Turn 2 checkpoint differs")
        if turn==6:require(path.resolve()==source.resolve() and base.digest(path)==SOURCE_SHA,"Final source differs from history")
        report=path.parent/"report.txt"
        require(report.is_file() and not report.is_symlink() and report.stat().st_size<=4*1024*1024,"Unsafe historical native report")
        text=report.read_text(errors="strict")
        for side in capture_events(text):
            owner=side;events.append({"turn":turn,"side":side})
        lines=[x for x in text.splitlines() if x.startswith(marker)]
        require(len(lines)==1,"Ambiguous historical completion receipt")
        stats.append("Turn "+str(turn)+": "+lines[0][:250])
    return {"owner":owner,"captures":events,"recaps":stats,
            "initial_owner_basis":"Scenario begins under Soviet control; authenticated automated history starts at prepared Turn 1 combat checkpoint."}

def final_result(text,history):
    start=receipt_line(text,"MOSCOW START OCCUPANT: ",r"German|Soviet|none")
    end=receipt_line(text,"MOSCOW SAVED OCCUPANT: ",r"German|Soviet|none")
    board_sha=receipt_line(text,"FINAL SAVED BOARD SHA-256: ",r"[0-9a-f]{64}")
    owner=start if start!="none" else history["owner"]
    events=capture_events(text)
    if events:owner=events[-1]
    if end!="none":owner=end
    basis="final native occupant" if end!="none" else ("Turn 7 last verified occupation" if events or start!="none" else "last recorded historical occupation / scenario starting control")
    require(owner in ("German","Soviet"),"Winner cannot be established")
    return {"winner":owner,"basis":basis,"start":start,"occupant":end,"board_sha256":board_sha,
            "capture_events_turn7":events,"prior_capture_events":history["captures"]}

def verify_final_reload(base,recovery,evidence,system,player,jar,dest,newsha,folder,outcome):
    require(base.digest(jar)==JAR_SHA and base.digest(dest)==newsha,"Final reload integrity guard failed")
    require(system.players()==[player.pid],"Final reload Player changed")
    system.check_command(player.pid,dest)
    folder.mkdir()
    report=folder/"report.txt"
    args=[str(system.java),"--add-modules","jdk.attach","-cp",str(jar),
          "athena.turn7native.FullTurnClient",str(player.pid),str(jar),str(report),str(dest),str(folder/TARGET),"verify-final","deterministic"]
    with (folder/"client.log").open("xb") as out:
        r=subprocess.run(args,stdout=out,stderr=subprocess.STDOUT)
    text=report.read_text()
    for line in text.splitlines():
        if line.startswith(("MOSCOW RELOAD","FINAL RELOAD","STOP:")):evidence.say(recovery.redact(line)[:350])
    require(r.returncode==0 and "FINAL RELOAD PASSED:" in text and not any(x.startswith("STOP:") for x in text.splitlines()),
            "Independent final native reload did not verify")
    require(receipt_line(text,"FINAL RELOAD BOARD SHA-256: ",r"[0-9a-f]{64}")==outcome["board_sha256"],
            "Reloaded military-unit state differs from final saved board")
    require(receipt_line(text,"MOSCOW RELOAD OCCUPANT: ",r"German|Soviet|none")==outcome["occupant"],
            "Moscow occupant changed after reload")
    require(not (folder/TARGET).exists(),"Read-only verification unexpectedly wrote a save")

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
            "final game save journal source differs")
    require(base.validated_checkpoint(dest,SUCCESS)==newsha and base.digest(source)==SOURCE_SHA,
            "Checkpoint hash changed before reload")
    require(state.get("last_event") in ("native final game save verified","reloading final game save"),
            "Unexpected saved journal state; no replay")
    system=scoped_reload_system(base,recovery,evidence,dest);system.environment()
    # Approved checkpoint reload only. Athena Inspect remains read-only.
    system.auto_session_log_prompt=bool(args.approved_remote_resume and not args.inspect_only)
    prior=state.get("player_pid")
    require(type(prior) is int and prior>1,"Invalid previous managed Player ID")
    others=system.all_players()
    if prior in others:
        require(state.get("last_event")=="reloading final game save",
                "Previous source Player remains present; will not terminate it or replay")
        player=system.adopt(prior)
        others=[x for x in others if x!=prior]
    else:
        require(not args.inspect_only and args.approved_remote_resume,
                "Reload needs an approved remote resume; inspection does not launch")
        player=None
    if others:
        evidence.say("Preserving unrelated or unmanaged VASSAL Player(s): "+", ".join(map(str,others)))
    folder=Path(tempfile.mkdtemp(prefix="reload_final_game_",dir=path.parent))
    probes=folder/"readiness";probes.mkdir()
    try:
        if player is None:
            player=system.launch(module,dest,folder/"player.log")
            record(path,state,status="running",player_pid=player.pid,last_event="reloading final game save")
        else:
            evidence.say("Adopting recorded final game reload Player "+str(player.pid))
            record(path,state,status="running",last_event="reloading final game save")
        system.wait_ready(player,dest,"7","Soviet movement",newsha,probes)
        outcome=state.get("outcome")
        require(isinstance(outcome,dict),"Verified final outcome receipt missing")
        require(outcome==final_result((dest.parent/"report.txt").read_text(),state["history"]),
                "Final outcome no longer matches native receipt")
        jar=Path(__file__).resolve().parent/"AthenaNextTurn.jar"
        verify_final_reload(base,recovery,evidence,system,player,jar,dest,newsha,folder/"final-board",outcome)

        system.check_command(player.pid,dest)
        require(base.validated_checkpoint(dest,SUCCESS)==newsha and base.digest(source)==SOURCE_SHA,
                "Checkpoint changed during reload")
        state.pop("error",None)
        record(path,state,status="passed",last_event="native final game reload verified")
        evidence.record(status="verified_final_game",checkpoint=str(dest),checkpoint_sha256=newsha,proof=str(path),outcome=outcome)
        evidence.say("WINNER VERIFIED: "+outcome["winner"]+"; basis="+outcome["basis"]+"; Moscow occupant="+outcome["occupant"]+"; prior capture events="+str(outcome["prior_capture_events"])+"; final-turn captures="+str(outcome["capture_events_turn7"]))
        evidence.say("TURN 7 VERIFIED: native final game checkpoint reloaded: "+str(dest)+" SHA-256 "+newsha)
        evidence.say("No prior turn was replayed; no unrelated Player was changed.")
        return 0
    except BaseException as e:
        record(path,state,status="stopped",error=str(e) or type(e).__name__)
        raise

def verified_turn7(base,recovery,tests,anchor,sha):
    require(anchor.name=="Athena_Turn03_Start.vsav" and anchor.is_file() and not anchor.is_symlink()
            and tests.resolve() in anchor.resolve().parents,"Invalid previous Turn 3 anchor")
    require(sha=="d8ec868c23f6a002b925fbae7d3b040331ae1162cad614aed45e6bd6b76890f9" and base.digest(anchor)==sha,
            "Previous Turn 3 anchor hash changed")
    lineage=((4,"59139c717813ea77e18a0b08dc20dd9e58bba9bff121c58894622827b2fdfd51"),(5,"a50a9ede99e99be83cfe26a3c129171d84f87440cc1ff1c0d54f31ba7e86693b"),(6,"0bf7aa9a31f280e928fb31a1f99914b17dc628c3c0466c33e49895ad256e82c0"),(7,SOURCE_SHA))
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
    source,owner=verified_turn7(base,recovery,tests,anchor,anchor_sha)
    sha=SOURCE_SHA
    existing=histories(tests,base,recovery)
    if existing:
        path,state,dest,newsha=existing
        if state.get("status")=="passed" and state.get("last_event")=="native final game reload verified":
            evidence.say("TURN 7 ALREADY COMPLETE: verified final game checkpoint "+str(dest)+" SHA-256 "+newsha+"; no replay.")
            evidence.say("WINNER VERIFIED: "+state["outcome"]["winner"]+"; "+state["outcome"]["basis"])
            evidence.record(status="verified_final_game",checkpoint=str(dest),checkpoint_sha256=newsha)
            return 0
        evidence.say("TURN 7 SAVED: "+str(dest)+" SHA-256 "+newsha)
        return reload_saved(args,evidence,base,recovery,source,path,state,dest,newsha)
    history=history_audit(tests,base,source)
    evidence.say("MOSCOW HISTORY: "+history["initial_owner_basis"]+" Last recorded owner="+history["owner"]+"; occupation events="+str(history["captures"]))
    for recap in history["recaps"]:evidence.say(recap)
    module=args.root/"Modules/BattleForMoscowGDW-1.3.0.vmod"
    require(module.is_file() and not module.is_symlink() and base.digest(module)==MODULE_SHA,"Installed module differs from the rules-verified module")
    jar=Path(__file__).resolve().parent/"AthenaNextTurn.jar"
    require(jar.is_file() and not jar.is_symlink() and base.digest(jar)==JAR_SHA,"Native Turn 7 controller integrity failed")
    system=scoped_reload_system(base,recovery,evidence,source);system.environment()
    system.auto_session_log_prompt=bool(args.approved_remote_resume and not args.inspect_only)
    prior=owner.get("player_pid")
    require(type(prior) is int and prior>1,"Invalid verified Turn 7 Player ID")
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
        folder=evidence.folder/"turn7-inspect";folder.mkdir()
        system.wait_ready(player,source,"7",PHASE,sha,folder)
        invoke(base,recovery,evidence,system,player,jar,source,evidence.folder/"dry-run","dry-run")
        evidence.record(status="turn7_native_preflight",checkpoint=str(source),checkpoint_sha256=sha)
        return 0
    require(args.approved_remote_resume,"Explicit authorized remote continuation required")
    run=Path(tempfile.mkdtemp(prefix=PREFIX,dir=tests))
    path=run/"journal.json"
    state={"status":"running","stage":7,"completed_stage":0,"apply_started_stage":0,
           "source":str(source),"source_sha256":sha,"policy":"deterministic-normal", "checkpoint":str(source),"sha256":sha}
    record(path,state,last_event="checking native Turn 7")
    try:
        if player is None:
            player=system.launch(module,source,run/"player.log")
        else:
            evidence.say("ADOPTING VERIFIED TURN 7 PLAYER: "+str(player.pid))
        record(path,state,player_pid=player.pid,last_event="loading verified Turn 7")
        probes=run/"readiness";probes.mkdir()
        system.wait_ready(player,source,"7",PHASE,sha,probes)
        invoke(base,recovery,evidence,system,player,jar,source,run/"dry-run","dry-run")
        require(base.digest(source)==SOURCE_SHA,"Source changed before apply")
        record(path,state,last_event="native dry run verified")
        record(path,state,apply_started_stage=7,last_event="Turn 7 apply started")
        dest=invoke(base,recovery,evidence,system,player,jar,source,run/"apply","apply")
        newsha=base.validated_checkpoint(dest,SUCCESS)
        require(base.digest(source)==SOURCE_SHA,"Source changed during apply")
        record(path,state,completed_stage=7,checkpoint=str(dest),sha256=newsha,last_event="native final game save verified")
        outcome=final_result((dest.parent/"report.txt").read_text(),history)
        record(path,state,outcome=outcome,history=history)
        evidence.say("MOSCOW FINAL OUTCOME: "+outcome["winner"]+"; "+outcome["basis"])
        evidence.say("TURN 7 COMPLETED: native final game save SHA-256 "+newsha)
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
        evidence.say("TURN 7 JOURNAL: "+str(path)+"; apply_started="+str(state["apply_started_stage"])+" completed="+str(state["completed_stage"]))
        raise
