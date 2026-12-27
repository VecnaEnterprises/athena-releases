#!/usr/bin/env python3
"""One-command offline campaign against the installed native VASSAL module."""
import datetime, errno, hashlib, json, os, re, secrets, subprocess, tempfile, time, zipfile
from pathlib import Path

MODULE_SHA="8ed2e492953a836a7637aa6a0913fbdb664a2b664e11eb6f88228737da260e82"
SETUP_SHA="f7514ac648ddd52b81eaa69abf1ef41a88788752db0bb89255214057ce855a86"
PRIOR_FINAL_SHA="f6ea4ecdea782b94d8b09093af9dbba2107fe1b01598c76ad5eb696b02430c7d"
JAR_SHA="97057144a38bc7e636fa930c3049155254b0ff0b5093696e6c75fcdce54e3078"
CAMPAIGN_PREFIX="BattleForMoscow_Autonomous_"
FIRST_FINAL_SHA="d92d0fdfadfd47e1ae400768e74dbf025f242afcf44ffe55f6870867082fc24f"
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def campaign_number(name):
    m=re.fullmatch(r"BattleForMoscow_Autonomous_([0-9]{3,6})",name)
    if not m:return None
    n=int(m[1])
    return n if 1<=n<=999999 and name==campaign_name(n) else None
def campaign_name(n):return CAMPAIGN_PREFIX+f"{n:03d}"
def campaign_run(source):
    found=[p for p in source.parents if campaign_number(p.name) is not None and p.parent.name=="Campaigns"]
    require(len(found)==1 and found[0].is_dir() and not found[0].is_symlink(),"Invalid campaign profile path")
    return found[0]

FINAL="Athena_Campaign_Final.vsav"
START_PHASE="German reinforcements"

def require(condition,message):
    if not condition: raise RuntimeError(message)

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
            run=campaign_run(current)
            home=run/"private-home"
            require(not home.is_symlink(),"Unsafe private profile")
            home.mkdir(mode=0o700,exist_ok=True)
            require(home.is_dir(),"Campaign profile is not a directory")
            # VASSAL 3.8.4 StandardConfig + Prefs.sanitize use this private
            # Java Properties path. Do not read/change the Mac user's profile.
            prefs=home/"Library/Application Support/VASSAL/prefs"
            prefs.mkdir(parents=True,mode=0o700,exist_ok=True)
            require(prefs.resolve().is_relative_to(home.resolve()),"Unsafe preferences path")
            moduleprefs=prefs/"Battle_20_for_20_Moscow_20__2D__20_GDW"
            require(not moduleprefs.is_symlink(),"Unsafe isolated identity preference")
            if not moduleprefs.exists():
                fd=os.open(moduleprefs,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,"w",encoding="ascii") as f:
                    f.write("RealName=Athena Campaign\nSecretName="+secrets.token_urlsafe(24)+"\n")
                    f.flush();os.fsync(f.fileno())
            args=[str(self.java),"-Xms512M","-Xmx1024M","-XX:+EnableDynamicAgentLoading",
                  f"-Duser.home={home}",f"-Duser.dir={self.app}","-cp","Contents/Resources/Java/Vengine.jar",
                  "VASSAL.launch.Player","--load","--",str(module),str(current)]
            with logfile.open("xb") as f:
                proc=subprocess.Popen(args,cwd=self.app,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
            self.owned_pid=proc.pid
            return proc
        def check_private(self,pid,source):
            self.check_command(pid,source)
            output=subprocess.run([str(self.jcmd),str(pid),"VM.system_properties"],capture_output=True,text=True,timeout=15,check=True).stdout
            home=[x.split("=",1)[1] for x in output.splitlines() if x.startswith("user.home=")]
            expected=str(campaign_run(source)/"private-home")
            require(len(home)==1 and home[0] in (expected,expected.replace(" ","\\ ")),"Player is not the isolated campaign instance")
        def adopt(self,pid):
            require(self.owned_pid is None and pid in self.all_players(),"Recorded reload Player not available")
            self.check_private(pid,dest)
            self.owned_pid=pid
            return recovery.AttachedPlayer(pid,self)
    return ScopedSystem()

def marker(turn):
    return "FULL TURN PASSED: Turn "+str(turn)+" -> "+("GAME COMPLETE" if turn==7 else "Turn "+str(turn+1))
def startname(turn):return f"Athena_Turn{turn:02d}_Start.vsav"
def targetname(turn):return FINAL if turn==7 else startname(turn+1)
def source_for(run,completed):
    return run/"setup"/startname(1) if completed==0 else run/f"turn{completed:02d}"/"apply"/targetname(completed)
def verify_zip(base,path,sha):
    require(path.is_file() and not path.is_symlink(),"Missing or unsafe checkpoint")
    require(base.save_check(path,sha)==sha,"Checkpoint integrity failed")
def verify_old_game(base,tests):
    old=tests/"Athena_Live_Run_Turn7_q84leq9r"
    final=old/"apply"/"Athena_Final_Game.vsav"
    proof=old/"journal.json"
    require(final.is_file() and not final.is_symlink() and proof.is_file() and not proof.is_symlink(),"Previous completed game must remain intact")
    j=json.loads(proof.read_text())
    require(j.get("status")=="passed" and j.get("completed_stage")==7 and j.get("last_event")=="native final game reload verified","Previous final game not verified")
    require(base.validated_checkpoint(final,marker(7))==PRIOR_FINAL_SHA and j.get("sha256")==PRIOR_FINAL_SHA,"Previous final game hash changed")
    return final
def create_new(base,module,run):
    require(not run.exists(),"Campaign directory already exists")
    run.mkdir(mode=0o700)
    setup=run/"setup";setup.mkdir()
    source=setup/startname(1)
    with zipfile.ZipFile(module) as z:
        info=z.getinfo("Example.vsav")
        require(info.file_size<=1024*1024,"Invalid historical scenario size")
        content=z.read(info)
    require(hashlib.sha256(content).hexdigest()==SETUP_SHA,"Historical setup does not match verified module")
    with source.open("xb") as f:f.write(content);f.flush();os.fsync(f.fileno())
    verify_zip(base,source,SETUP_SHA)
    path=run/"journal.json"
    state={"run_id":run.name,"created_utc":now(),"attempt_count":0,"status":"running","completed_stage":0,"apply_started_stage":0,"checkpoint":str(source),
           "sha256":SETUP_SHA,"board_sha256":None,"owner":"Soviet","captures":[],"turns":[],"player_pid":None,
           "player_source":None,"last_event":"fresh embedded historical setup verified"}
    record(path,state)
    return path,state
def list_runs(parent):
    if not parent.exists():return []
    require(parent.is_dir() and not parent.is_symlink(),"Unsafe campaign directory")
    result=[]
    for path in parent.iterdir():
        if not path.name.startswith(CAMPAIGN_PREFIX):continue
        n=campaign_number(path.name)
        require(n is not None and path.is_dir() and not path.is_symlink(),"Unexpected campaign namespace entry: "+path.name)
        result.append((n,path))
    return sorted(result)
def journal_for(run,recovery):
    path=run/"journal.json"
    require(path.is_file() and not path.is_symlink(),"Campaign journal missing or unsafe: "+run.name)
    state=recovery.read_json(path)
    require(isinstance(state,dict) and state.get("run_id",run.name)==run.name,"Campaign journal ID mismatch")
    return path,state
def validate_archive(base,run,state):
    c,source,sha=check_history(base,run,state)
    require(c==7 and state.get("status")=="passed" and all(x.get("reload_verified") is True for x in state["turns"]),"Prior campaign not fully verified: "+run.name)
    require(state.get("last_event")=="complete autonomous campaign native final reload verified","Prior final verification receipt missing")
    if run.name==campaign_name(1):require(sha==FIRST_FINAL_SHA,"Original autonomous campaign final hash changed")
    return sha
def select_run(base,parent,recovery):
    runs=list_runs(parent)
    archives={}
    pending=None
    for n,run in runs:
        path,state=journal_for(run,recovery)
        if state.get("status")=="passed":
            require(pending is None,"An earlier campaign is unfinished; no new game")
            sha=validate_archive(base,run,state)
            archives[run.name]=(sha,base.digest(path))
        else:
            require(pending is None and n==runs[-1][0],"More than one unresolved campaign; no new game")
            check_history(base,run,state,allow_pending=state.get("apply_intent") is not None)
            pending=(run,path,state)
    if pending:return pending,archives,False
    n=(runs[-1][0]+1) if runs else 1
    require(n<=999999,"Campaign ID limit reached")
    return (parent/campaign_name(n),None,None),archives,True
def verify_archives(base,parent,recovery,archives):
    for name,(sha,jhash) in archives.items():
        run=parent/name;path,state=journal_for(run,recovery)
        require(validate_archive(base,run,state)==sha and base.digest(path)==jhash,"Archived campaign changed: "+name)
def check_history(base,run,state,allow_pending=False):
    c=state.get("completed_stage");a=state.get("apply_started_stage")
    require(type(c) is int and type(a) is int and 0<=c<=7 and c<=a<=7,"Campaign journal counters invalid")
    require(a==c or (allow_pending and a==c+1),"An earlier native apply may have changed the board. No automatic replay.")
    require(len(state.get("turns",[]))==c,"Native turn receipts missing")
    verify_zip(base,source_for(run,0),SETUP_SHA)
    for i,receipt in enumerate(state["turns"],1):
        dest=source_for(run,i)
        require(receipt.get("turn")==i and receipt.get("sha256")==base.validated_checkpoint(dest,marker(i)),"Campaign historical save differs")
        report=(dest.parent/"report.txt").read_text()
        require(receipt["board_sha256"]==receipt_line(report,"CAMPAIGN SAVED BOARD SHA-256: ",r"[0-9a-f]{64}"),"Native history board receipt differs")
        if i<c:require(receipt.get("reload_verified") is True,"Earlier native checkpoint reload missing")
    source=source_for(run,c)
    require(str(source)==state.get("checkpoint") and base.digest(source)==state.get("sha256"),"Campaign journal checkpoint differs")
    require(state.get("owner") in ("German","Soviet"),"Invalid Moscow owner")
    return c,source,state["sha256"]
def native_call(base,recovery,evidence,system,player,jar,source,folder,mode,turn,sha,inject=False):
    folder.mkdir()
    if inject: (folder/"test-pre-roll-interruption").touch(exist_ok=False)
    require(system.players()==[player.pid] and base.digest(source)==sha and base.digest(jar)==JAR_SHA,"Native attach integrity guard failed")
    system.check_command(player.pid,source)
    report=folder/"report.txt"
    dest=folder/(targetname(turn) if mode!="verify-final" else "Verification_Only.vsav")
    args=[str(system.java),"--add-modules","jdk.attach","-cp",str(jar),"athena.campaign.FullTurnClient",
          str(player.pid),str(jar),str(report),str(source),str(dest),mode,"deterministic"]
    with (folder/"client.log").open("xb") as out:
        try:r=subprocess.run(args,stdout=out,stderr=subprocess.STDOUT,timeout=120)
        except subprocess.TimeoutExpired as exc:raise InterruptedApply("Native client timed out") from exc
    text=report.read_text(errors="strict") if report.is_file() else ""
    if mode=="apply" and r.returncode and not any(x.startswith("STOP:") for x in text.splitlines()):
        if inject and "INJECTED INTERRUPTION: after verified native movement, before combat roll" in text:
            evidence.say("FAULT TEST: native movement completed; simulated controller interruption before roll.")
            raise InterruptedApply("Controlled mid-turn controller interruption")
        if player.poll() is not None:raise InterruptedApply("Dedicated Player exited during native apply")
    if r.returncode or any(x.startswith("STOP:") for x in text.splitlines()):
        for line in [x for x in text.splitlines() if x.startswith(("ACTION START:","PHASE PASSED:","STOP:","PREFLIGHT","WEATHER PREFLIGHT"))][-12:]:
            evidence.say(recovery.redact(line)[:350])
        evidence.say("Native controller failure: "+recovery.tail(folder/"client.log")[-600:])
        raise RuntimeError("Native "+mode+" failed; preserve board, no replay")
    expected={"dry-run":"FULL TURN PREFLIGHT PASSED:","apply":marker(turn),"verify-final":"CAMPAIGN RELOAD PASSED:"}[mode]
    require(any(x.startswith(expected) for x in text.splitlines()),"Native receipt missing")
    if mode!="apply":require(not dest.exists() and not any(x.startswith("ACTION START:") for x in text.splitlines()),"Read-only operation changed board")
    return dest,text
def start_or_adopt(base,recovery,evidence,args,run,path,state,source,turn,sha,phase):
    module=args.root/"Modules/BattleForMoscowGDW-1.3.0.vmod"
    system=scoped_reload_system(base,recovery,evidence,source);system.environment()
    system.auto_session_log_prompt=bool(args.approved_remote_resume and not args.inspect_only)
    system.auto_fresh_setup=bool(args.approved_remote_resume and not args.inspect_only)
    prior=state.get("player_pid");prior_source=state.get("player_source")
    active=system.all_players()
    if type(prior) is int and prior in active and state.get("player_profile")!="isolated":
        require(turn==1 and state["completed_stage"]==state["apply_started_stage"]==0 and
                prior_source==str(source) and base.digest(source)==SETUP_SHA,
                "Cannot retire a nonisolated campaign Player after gameplay")
        system.check_command(prior,source)
        system.owned_pid=prior
        oldplayer=recovery.AttachedPlayer(prior,system)
        retire_owned(system,oldplayer,source)
        evidence.say("Retired only the blocked fresh setup Player; no gameplay had started.")
        record(path,state,player_pid=None,player_source=None)
        prior=None
        system=scoped_reload_system(base,recovery,evidence,source);system.environment()
        system.auto_session_log_prompt=True;system.auto_fresh_setup=True
        active=system.all_players()
    if type(prior) is int and prior in active:
        require(prior_source==str(source),"Recorded managed Player holds a different checkpoint; no gameplay")
        player=system.adopt(prior)
    else:
        if active:evidence.say("Preserving unrelated VASSAL Players: "+",".join(map(str,active)))
        folder=Path(tempfile.mkdtemp(prefix="launch_",dir=run));player=system.launch(module,source,folder/"player.log")
        record(path,state,player_pid=player.pid,player_source=str(source),player_profile="isolated",last_event="loading campaign checkpoint")
    probes=Path(tempfile.mkdtemp(prefix=f"ready_t{turn}_",dir=run))
    try:system.wait_ready(player,source,str(turn),phase,sha,probes)
    except Exception as exc:
        # Scenario may use either native legal starting tracker label; never
        # ignore other exceptions or change a phase during this read-only check.
        require(turn==1 and phase==START_PHASE and "Unexpected native turn/phase: 1 German panzer movement" in str(exc),str(exc))
        probes=Path(tempfile.mkdtemp(prefix="ready_t1_panzer_",dir=run))
        system.wait_ready(player,source,"1","German panzer movement",sha,probes)
    return system,player
def retire_owned(system,player,source):
    system.check_command(player.pid,source)
    system.retire(player)
    require(player.pid not in system.players(),"Managed Player did not retire")
def reload_check(base,recovery,evidence,system,player,jar,source,run,state,path,turn,sha):
    folder=Path(tempfile.mkdtemp(prefix="verify_",dir=run))/"native"
    _,text=native_call(base,recovery,evidence,system,player,jar,source,folder,"verify-final",turn,sha)
    board=receipt_line(text,"CAMPAIGN RELOAD BOARD SHA-256: ",r"[0-9a-f]{64}")
    actual=receipt_line(text,"MOSCOW RELOAD OCCUPANT: ",r"German|Soviet|none")
    last=state["turns"][-1]
    require(board==last["board_sha256"] and actual==last["occupant"],"Reloaded military state or city occupant differs")
    last["reload_verified"]=True
    record(path,state,last_event="native checkpoint reload verified")
    evidence.say("CHECKPOINT RELOAD VERIFIED: "+source.name+"; "+sha)
    return text
def process_result(turn,text,sha,state):
    start=receipt_line(text,"MOSCOW START OCCUPANT: ",r"German|Soviet|none")
    end=receipt_line(text,"MOSCOW SAVED OCCUPANT: ",r"German|Soviet|none")
    board=receipt_line(text,"CAMPAIGN SAVED BOARD SHA-256: ",r"[0-9a-f]{64}")
    events=capture_events(text)
    owner=start if start!="none" else state["owner"]
    if events:owner=events[-1]
    if end!="none":owner=end
    captures=state["captures"]+[{"turn":turn,"side":x} for x in events]
    stats=receipt_line(text,marker(turn)+"; ",r"moves=\d+ reinforcements=\d+ combats=\d+ native rolls=\d+ loss actions=\d+ hex steps=\d+")
    return owner,captures,{"turn":turn,"sha256":sha,"board_sha256":board,"occupant":end,
        "owner":owner,"stats":stats,"reload_verified":False}
class InterruptedApply(RuntimeError): pass

def sha_file(base, path):
    require(path.is_file() and not path.is_symlink(),"Missing/unsafe transaction file")
    return base.digest(path)

def intent_for(base,run,state,turn,player,stage,source,sha):
    require(state["completed_stage"]==state["apply_started_stage"]==turn-1,"Invalid apply intent counters")
    require(state.get("player_pid")==player.pid and state.get("player_source")==str(source) and state.get("player_profile")=="isolated","Apply owner not isolated")
    return {"turn":turn,"source":str(source),"source_sha256":sha,"pid":player.pid,
        "profile":str(run/"private-home"),"preflight_sha256":sha_file(base,stage/"dry-run/report.txt"),
        "controller_sha256":base.digest(Path(__file__).resolve()),"native_sha256":JAR_SHA}

def interrupted_decision(base,run,state):
    c,source,sha=check_history(base,run,state,allow_pending=True);turn=c+1
    require(c<7 and state["apply_started_stage"]==turn,"Invalid pending turn")
    intent=state.get("apply_intent")
    require(isinstance(intent,dict) and intent.get("turn")==turn and intent.get("source")==str(source) and intent.get("source_sha256")==sha
        and intent.get("profile")==str(run/"private-home") and state.get("player_profile")=="isolated"
        and intent.get("pid")==state.get("player_pid") and type(intent.get("pid")) is int and intent["pid"]>0 and state.get("player_source")==str(source)
        and intent.get("controller_sha256")==base.digest(Path(__file__).resolve()) and intent.get("native_sha256")==JAR_SHA,
        "Interrupted transaction ownership/version could not be proved")
    stage=run/f"turn{turn:02d}";plan=state.get("rollback_plan")
    if plan is not None:
        require(isinstance(plan,dict) and plan.get("turn")==turn and re.fullmatch(stage.name+r"-interrupted-[0-9a-f]{16}",str(plan.get("archive",""))) is not None,"Unsafe rollback archive")
        archive=run/plan["archive"]
        require(stage.exists()!=archive.exists(),"Recovery archive/active stage ambiguous")
        if archive.exists():stage=archive
    require(stage.is_dir() and not stage.is_symlink() and not (stage/"dry-run").is_symlink()
        and sha_file(base,stage/"dry-run/report.txt")==intent.get("preflight_sha256"),"Interrupted preflight evidence changed")
    folder=stage/"apply";report=folder/"report.txt";dest=folder/targetname(turn)
    require(not folder.is_symlink() and not report.is_symlink() and not dest.is_symlink(),"Unsafe interrupted apply path")
    text=report.read_text(errors="strict") if report.is_file() else ""
    lines=text.splitlines()
    require(not any(x.startswith("STOP:") for x in lines),"Native rule check failed; preserved for inspection, not replayed")
    if any(x.startswith(marker(turn)+"; ") for x in lines):
        require(plan is None,"Completed save found after rollback was planned")
        h=base.validated_checkpoint(dest,marker(turn))
        process_result(turn,text,h,state)
        return "salvage",turn,source,sha,stage,text,h
    require(not dest.exists() and not any(x.startswith("SAVE PASSED:") for x in lines),
        "Uncommitted save without complete native proof; preserved for inspection")
    require(not any(x.startswith(("ACTION START: Resolve selected combat","NATIVE RESULT:","COMBAT PASSED:")) for x in lines),
        "Interrupted combat may have rolled a die; preserve it, no automatic reroll")
    require(not report.exists() or text.startswith("ATHENA CAMPAIGN apply "),"Unexpected interrupted native report")
    return "rollback",turn,source,sha,stage,text,None

def commit_turn(base,path,state,turn,source,sha,dest,text,newsha):
    require(base.digest(source)==sha,"Input checkpoint changed")
    owner,captures,result=process_result(turn,text,newsha,state)
    result["mechanics"]=[x for x in text.splitlines() if x.startswith(("REINFORCE POOL PASSED:","SHOCK ARMY ENTRY VERIFIED:","MOSCOW REPLACEMENT EXCEPTION VERIFIED:"))]
    state["turns"].append(result)
    record(path,state,completed_stage=turn,checkpoint=str(dest),sha256=newsha,board_sha256=result["board_sha256"],
           owner=owner,captures=captures,apply_intent=None,rollback_plan=None,last_event="native Turn "+str(turn)+" save verified")
    return result

def recover_interrupted(base,recovery,evidence,run,path,state):
    decision,turn,source,sha,stage,text,newsha=interrupted_decision(base,run,state)
    system=scoped_reload_system(base,recovery,evidence,source);system.environment()
    pid=state["player_pid"]
    if pid in system.all_players():
        player=system.adopt(pid);retire_owned(system,player,source)
    # Re-evaluate with the owned player stopped. Never replay a roll.
    decision,turn,source,sha,stage,text,newsha=interrupted_decision(base,run,state)
    if decision=="salvage":
        dest=stage/"apply"/targetname(turn)
        event={"turn":turn,"kind":"salvaged_complete_save","utc":now()}
        state["recovery_events"]=state.get("recovery_events",[])+[event]
        commit_turn(base,path,state,turn,source,sha,dest,text,newsha)
        record(path,state,player_pid=None,player_source=None)
        evidence.say("RECOVERY PASSED: adopted completed Turn "+str(turn)+" save; no actions or dice replayed. Native reload required next.")
        return
    plan=state.get("rollback_plan");counts=state.get("rollback_counts",{})
    require(isinstance(counts,dict),"Invalid retry journal")
    if plan is None:
        require(type(counts.get(str(turn),0)) is int and counts.get(str(turn),0)==0,"One automatic rollback per turn; limit reached")
        plan={"turn":turn,"archive":stage.name+"-interrupted-"+secrets.token_hex(8)}
        record(path,state,rollback_plan=plan,last_event="verified interrupted pre-roll rollback planned")
    archive=run/plan["archive"]
    if stage!=archive:
        require(not archive.exists(),"Recovery archive already exists")
        stage.rename(archive)
        fd=os.open(run,os.O_RDONLY)
        try:
            try:os.fsync(fd)
            except OSError as e:
                if e.errno not in (errno.EINVAL,errno.ENOTSUP):raise
        finally:os.close(fd)
    counts=dict(counts);counts[str(turn)]=counts.get(str(turn),0)+1
    record(path,state,apply_started_stage=turn-1,apply_intent=None,rollback_plan=None,player_pid=None,player_source=None,
        rollback_counts=counts,recovery_events=state.get("recovery_events",[])+[{"turn":turn,"kind":"rolled_back_before_combat_roll","archive":archive.name,"utc":now()}],
        last_event="interrupted pre-roll transaction preserved; checkpoint ready")
    evidence.say("RECOVERY PASSED: Turn "+str(turn)+" incomplete pre-roll attempt archived; restarting verified checkpoint.")

def execute(args,evidence,base,recovery,anchor,anchor_sha,proof):
    tests=evidence.tests
    old=verify_old_game(base,tests)
    module=args.root/"Modules/BattleForMoscowGDW-1.3.0.vmod"
    jar=Path(__file__).resolve().parent/"AthenaNextTurn.jar"
    require(module.is_file() and not module.is_symlink() and base.digest(module)==MODULE_SHA,"Installed module differs from verified native setup")
    require(jar.is_file() and not jar.is_symlink() and base.digest(jar)==JAR_SHA,"Signed native campaign controller differs")
    parent=args.root/"Campaigns"
    if args.inspect_only:
        for n,run in list_runs(parent):
            path,state=journal_for(run,recovery)
            evidence.say("CAMPAIGN STATUS: "+json.dumps({k:state.get(k) for k in
                ("run_id","status","completed_stage","apply_started_stage","owner","sha256","attempt_count","last_event")}|{"campaign":run.name},sort_keys=True))
        evidence.say("Inspection only; no campaign launched.")
        return 0
    require(args.approved_remote_resume,"Fresh campaign start requires authorized remote command")
    require(not parent.is_symlink(),"Unsafe campaign directory")
    parent.mkdir(mode=0o700,exist_ok=True)
    (run,path,state),archives,new_game=select_run(base,parent,recovery)
    started=time.monotonic()
    if new_game:
        path,state=create_new(base,module,run)
        evidence.say("FRESH GAME: "+run.name+" created from exact verified embedded historical setup.")
    evidence.campaign_run=run
    attempts=state.get("attempt_count",0)
    require(type(attempts) is int and attempts>=0,"Invalid campaign attempt count")
    controller_sha=base.digest(Path(__file__).resolve())
    record(path,state,run_id=run.name,attempt_count=attempts+1,
           controller_sha256=controller_sha,native_controller_sha256=JAR_SHA,
           first_invocation_fresh=bool(new_game) if attempts==0 else state.get("first_invocation_fresh",False),
           last_invocation_new=bool(new_game),last_invocation_utc=now())
    evidence.say("CAMPAIGN RUN: "+run.name+"; new="+str(new_game)+"; attempt="+str(attempts+1)+"; prior verified campaigns="+str(len(archives)))
    try:
        if state["apply_started_stage"]>state["completed_stage"]:
            recover_interrupted(base,recovery,evidence,run,path,state)
        c,source,sha=check_history(base,run,state)
        require(state.get("status")!="passed","Completed campaigns are immutable; select a new campaign")
        # A prior controller could stop after a save, before retiring its exact
        # managed source process. Retire only if its completed save is verified.
        if c and state.get("player_source") not in (None,str(source)):
            prior=state["player_pid"];oldsource=source_for(run,c-1)
            require(state["player_source"]==str(oldsource),"Managed prior source inconsistent")
            oldsystem=scoped_reload_system(base,recovery,evidence,oldsource);oldsystem.environment()
            if prior in oldsystem.all_players():
                oldplayer=oldsystem.adopt(prior);retire_owned(oldsystem,oldplayer,oldsource)
            record(path,state,player_pid=None,player_source=None,last_event="previous saved Player retired")
        while state["completed_stage"]<7:
            turn=state["completed_stage"]+1
            source=source_for(run,turn-1);sha=state["sha256"]
            record(path,state,stage=turn,status="running",last_event="native Turn "+str(turn)+" preflight")
            system,player=start_or_adopt(base,recovery,evidence,args,run,path,state,source,turn,sha,START_PHASE)
            if turn>1:reload_check(base,recovery,evidence,system,player,jar,source,run,state,path,turn,sha)
            stage=run/f"turn{turn:02d}"
            # A failed preflight without apply may retry only in a new folder.
            if stage.exists():
                require(not (stage/"apply").exists(),"Unexpected prior apply folder; no replay")
                require(not stage.is_symlink(),"Unsafe stage directory")
                stage.rename(run/(stage.name+"-preflight-"+next(tempfile._get_candidate_names())))
            stage.mkdir()
            native_call(base,recovery,evidence,system,player,jar,source,stage/"dry-run","dry-run",turn,sha)
            intent=intent_for(base,run,state,turn,player,stage,source,sha)
            record(path,state,apply_started_stage=turn,apply_intent=intent,last_event="native Turn "+str(turn)+" apply started")
            # One-time controlled fault tests only in newly allocated 004.
            fault_run=run.name==campaign_name(4)
            inject=fault_run and turn==1 and not state.get("rollback_counts",{}).get("1")
            try:
                dest,text=native_call(base,recovery,evidence,system,player,jar,source,stage/"apply","apply",turn,sha,inject=inject)
                if fault_run and turn==2:
                    evidence.say("FAULT TEST: interrupted journal commit after complete native Turn 2 save.")
                    raise InterruptedApply("Controlled interruption after native complete save")
            except InterruptedApply:
                recover_interrupted(base,recovery,evidence,run,path,state)
                continue
            newsha=base.validated_checkpoint(dest,marker(turn))
            result=commit_turn(base,path,state,turn,source,sha,dest,text,newsha)
            owner=state["owner"]
            evidence.say("TURN "+str(turn)+" SAVED: "+result["stats"]+"; Moscow owner="+owner)
            retire_owned(system,player,source)
            record(path,state,player_pid=None,player_source=None,last_event="native saved Player retired")
        source=source_for(run,7);sha=state["sha256"]
        system,player=start_or_adopt(base,recovery,evidence,args,run,path,state,source,7,sha,"Soviet movement")
        report=reload_check(base,recovery,evidence,system,player,jar,source,run,state,path,7,sha)
        require(base.digest(old)==PRIOR_FINAL_SHA and base.validated_checkpoint(source,marker(7))==sha,"Final or previous verified game changed")
        verify_archives(base,parent,recovery,archives)
        # New campaigns close only their own verified final Player. This keeps
        # repeated launches from consuming more memory or touching earlier games.
        retire_owned(system,player,source)
        record(path,state,status="passed",player_pid=None,player_source=None,completed_utc=now(),
               elapsed_seconds=round(time.monotonic()-started,1),prior_verified_campaigns=len(archives),
               last_event="complete autonomous campaign native final reload verified")
        evidence.record(status="verified_autonomous_campaign",checkpoint=str(source),checkpoint_sha256=sha,winner=state["owner"],proof=str(path))
        for row in state["turns"]:evidence.say("CAMPAIGN TURN "+str(row["turn"])+": "+row["stats"]+"; native reload verified="+str(row["reload_verified"]))
        for line in report.splitlines():
            if line.startswith(("MOSCOW RELOAD","CAMPAIGN RELOAD")):evidence.say(line)
        evidence.say("AUTONOMOUS CAMPAIGN VERIFIED: 7/7 turns, winner="+state["owner"]+"; Moscow captures="+str(state["captures"]))
        evidence.say("REPEATABILITY RECEIPT: "+run.name+"; fresh_first_invocation="+str(state["first_invocation_fresh"])+"; attempts="+str(state["attempt_count"])+"; elapsed_seconds="+str(state["elapsed_seconds"])+"; prior_campaigns_verified_unchanged="+str(len(archives))+"; controller_sha256="+controller_sha+"; native_controller_sha256="+JAR_SHA)
        for row in state["turns"]:
            for line in row.get("mechanics",[]): evidence.say("TURN "+str(row["turn"])+" "+line)
        evidence.say("RECOVERY RECEIPT: "+json.dumps(state.get("recovery_events",[]),sort_keys=True))
        evidence.say("FINAL GAME: "+str(source)+" SHA-256 "+sha+"; original game preserved; no prior turn replayed.")
        return 0
    except BaseException as exc:
        record(path,state,status="stopped",error=str(exc) or type(exc).__name__)
        evidence.say("CAMPAIGN JOURNAL: "+str(path)+"; started="+str(state.get("apply_started_stage"))+" completed="+str(state.get("completed_stage")))
        raise
