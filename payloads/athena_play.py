#!/usr/bin/env python3
"""One-command offline campaign against the installed native VASSAL module."""
import datetime, errno, hashlib, json, os, re, secrets, subprocess, tempfile, time, zipfile, http.client
from collections import Counter
from pathlib import Path

MODULE_SHA="8ed2e492953a836a7637aa6a0913fbdb664a2b664e11eb6f88228737da260e82"
SETUP_SHA="f7514ac648ddd52b81eaa69abf1ef41a88788752db0bb89255214057ce855a86"
PRIOR_FINAL_SHA="f6ea4ecdea782b94d8b09093af9dbba2107fe1b01598c76ad5eb696b02430c7d"
JAR_SHA="52bf9e9b6b562ec8925179586ed8c56c525a4e4193d868fcf8f4799997de5c8b"
BASELINE_NATIVE_SHA="17064149ab23d14022a0fc52ad6758e145bb68ede6d7510942122d697ba0b55a"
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
        if "city_owners" in receipt:
            require(receipt["city_owners"]==owner_dict(receipt_line(report,"CITY OWNERS SAVED: ",r"\S+")),"Historical city ownership receipt differs")
        if i<c:require(receipt.get("reload_verified") is True,"Earlier native checkpoint reload missing")
    if c and "city_owners" in state["turns"][-1]:
        require(state.get("city_owners")==state["turns"][-1]["city_owners"] and state["owner"]==state["city_owners"]["1103"],"Persistent city control differs")
    source=source_for(run,c)
    require(str(source)==state.get("checkpoint") and base.digest(source)==state.get("sha256"),"Campaign journal checkpoint differs")
    require(state.get("owner") in ("German","Soviet"),"Invalid Moscow owner")
    return c,source,state["sha256"]
def native_call(base,recovery,evidence,system,player,jar,source,folder,mode,turn,sha,inject=False):
    folder.mkdir()
    if inject:
        require(inject in ("outcome","commit","hard-player"),"Unknown bounded fault test")
        (folder/("test-battle-"+inject+"-interruption")).touch(exist_ok=False)
    require(system.players()==[player.pid] and base.digest(source)==sha and base.digest(jar)==JAR_SHA,"Native attach integrity guard failed")
    system.check_command(player.pid,source)
    report=folder/"report.txt"
    dest=folder/(targetname(turn) if mode!="verify-final" else "Verification_Only.vsav")
    args=[str(system.java),"--add-modules","jdk.attach","-cp",str(jar),"athena.campaign.FullTurnClient",
          str(player.pid),str(jar),str(report),str(source),str(dest),mode,"deterministic"]
    with (folder/"client.log").open("xb") as out:
        try:r=subprocess.run(args,stdout=out,stderr=subprocess.STDOUT,timeout=210)
        except subprocess.TimeoutExpired as exc:raise InterruptedApply("Native client timed out") from exc
    text=report.read_text(errors="strict") if report.is_file() else ""
    if mode=="apply" and not any(x.startswith("STOP:") for x in text.splitlines()):
        faults={"outcome":"INJECTED INTERRUPTION: verified native loss before individual battle commit",
                "commit":"INJECTED INTERRUPTION: verified individual battle committed"}
        if inject in faults and faults[inject] in text:
            evidence.say("FAULT TEST: "+faults[inject].split(": ",1)[1])
            raise InterruptedApply("Controlled individual battle interruption")
        if not system.players():
            # Actual process exit, not a simulated return. No further native
            # actions until the journal and any ready receipt are checked.
            evidence.say("PLAYER EXIT DETECTED: isolated PID "+str(player.pid)+"; native client exit="+str(r.returncode))
            if inject=="hard-player":
                evidence.say("FAULT TEST: private native Player terminated before combat transcript commit")
            raise InterruptedApply("Managed native Player exited unexpectedly")
        if r.returncode:raise InterruptedApply("Native client ended without a complete receipt")
    if r.returncode or any(x.startswith("STOP:") for x in text.splitlines()):
        for line in [x for x in text.splitlines() if x.startswith(("ACTION START:","PHASE PASSED:","STOP:","PREFLIGHT","WEATHER PREFLIGHT"))][-12:]:
            evidence.say(recovery.redact(line)[:350])
        evidence.say("Native controller failure: "+recovery.tail(folder/"client.log")[-600:])
        raise RuntimeError("Native "+mode+" failed; preserve board, no replay")
    expected={"dry-run":"FULL TURN PREFLIGHT PASSED:","apply":marker(turn),"verify-final":"CAMPAIGN RELOAD PASSED:"}[mode]
    require(any(x.startswith(expected) for x in text.splitlines()),"Native receipt missing")
    if mode!="apply":require(not dest.exists() and not any(x.startswith("ACTION START:") for x in text.splitlines()),"Read-only operation changed board")
    return dest,text
def wait_native_ready(base,recovery,evidence,system,player,source,run,turn,phase,sha):
    probes=Path(tempfile.mkdtemp(prefix=f"ready_t{turn}_",dir=run))
    try:system.wait_ready(player,source,str(turn),phase,sha,probes)
    except Exception as exc:
        # Native Turn 1 can begin in panzer movement under the historical setup.
        require(turn==1 and phase==START_PHASE and "Unexpected native turn/phase: 1 German panzer movement" in str(exc),str(exc))
        probes=Path(tempfile.mkdtemp(prefix="ready_t1_panzer_",dir=run))
        system.wait_ready(player,source,"1","German panzer movement",sha,probes)

def read_only_call(base,recovery,evidence,system,player,jar,source,folder,mode,turn,sha,run,phase):
    require(mode in ("dry-run","verify-final"),"Read-only modal retry cannot apply gameplay")
    try:return native_call(base,recovery,evidence,system,player,jar,source,folder,mode,turn,sha)
    except RuntimeError:
        report=folder/"report.txt"
        if not report.is_file() or report.is_symlink():raise
        lines=report.read_text(errors="strict").splitlines()
        stops=[x for x in lines if x.startswith("STOP:")]
        # This is the specific late-dialog race observed on Night 4, not
        # a generic assertion handler. Only the existing native probe may
        # identify and dismiss an exact known optional startup prompt.
        if stops!=["STOP: java.lang.IllegalStateException: A modal VASSAL dialog is open"]:raise
        if any(x.startswith(("ACTION START:","ROLL INTENT:","NATIVE RESULT:","SAVE PASSED:","PHASE CHECKPOINT:","BATTLE CHECKPOINT:")) for x in lines):raise
        dest=folder/(targetname(turn) if mode=="dry-run" else "Verification_Only.vsav")
        require(not dest.exists() and not dest.is_symlink() and base.digest(source)==sha and
            system.players()==[player.pid] and not folder.is_symlink(),"Unsafe modal retry; preserve board")
        system.check_command(player.pid,source)
        archive=folder.with_name(folder.name+"-late-modal-"+secrets.token_hex(6))
        require(not archive.exists(),"Modal evidence archive exists")
        folder.rename(archive)
        evidence.say("READ-ONLY MODAL RETRY: re-probing exact private checkpoint before "+mode+"; no gameplay or dice replay")
        wait_native_ready(base,recovery,evidence,system,player,source,run,turn,phase,sha)
        # Exactly one retry. Any unknown prompt or second failure stops.
        result=native_call(base,recovery,evidence,system,player,jar,source,folder,mode,turn,sha)
        evidence.say("READ-ONLY MODAL RECOVERY PASSED: "+mode+"; prior failed read-only receipt preserved")
        return result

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
    # Java instrumentation cannot replace already-loaded classes in an
    # adopted Player. A failed read-only preflight must not pin old native
    # code after an authenticated controller update. Retire only the private
    # instance at its verified checkpoint, before any apply intent.
    if type(prior) is int and prior in active:
        failed=run/f"turn{turn:02d}"
        report=failed/"dry-run/report.txt"
        if (state.get("completed_stage")==state.get("apply_started_stage")==turn-1
                and prior_source==str(source) and state.get("player_profile")=="isolated"
                and failed.is_dir() and not failed.is_symlink()
                and not (failed/"apply").exists() and not (failed/"dry-run").is_symlink()
                and report.is_file() and not report.is_symlink()
                and base.digest(source)==sha):
            lines=report.read_text(errors="strict").splitlines()
            if any(x.startswith("STOP:") for x in lines) and not any(x.startswith(("ACTION START:","ROLL INTENT:")) for x in lines):
                oldplayer=system.adopt(prior)
                retire_owned(system,oldplayer,source)
                record(path,state,player_pid=None,player_source=None,last_event="failed read-only preflight instance retired")
                evidence.say("Retired only isolated Player after failed read-only preflight; checkpoint unchanged; reloading native controller.")
                prior=None
                system=scoped_reload_system(base,recovery,evidence,source);system.environment()
                system.auto_session_log_prompt=True;system.auto_fresh_setup=True
                active=system.all_players()
    launch=state.get("launch_intent")
    if launch is not None:
        require(launch=={"source":str(source),"sha256":sha} and
            state.get("apply_intent") is None and base.digest(source)==sha,"Incomplete Player launch context changed")
        require(prior is None,"Ambiguous committed Player launch")
        matches=[]
        # Exact command and private home, not merely process name/PID.
        # A conflicting process with the same source is left untouched.
        for pid in active:
            try:system.check_command(pid,source)
            except Exception:continue
            # Same launch source but ownership not proven is ambiguous;
            # never start another private Player alongside it.
            system.check_private(pid,source)
            matches.append(pid)
        require(len(matches)<=1,"Multiple exact private Players after interrupted launch; no action")
        if matches:
            prior=matches[0];prior_source=str(source)
            record(path,state,player_pid=prior,player_source=prior_source,player_profile="isolated",launch_intent=None)
            evidence.say("LAUNCH RECOVERY: adopted exact isolated Player "+str(prior)+" after interrupted launch")
            active=system.all_players()
    if type(prior) is int and prior in active:
        require(prior_source==str(source),"Recorded managed Player holds a different checkpoint; no gameplay")
        player=system.adopt(prior)
    else:
        if active:evidence.say("Preserving unrelated VASSAL Players: "+",".join(map(str,active)))
        # Durable launch intent precedes spawning the process.
        record(path,state,player_pid=None,player_source=None,launch_intent={"source":str(source),"sha256":sha})
        folder=Path(tempfile.mkdtemp(prefix="launch_",dir=run));player=system.launch(module,source,folder/"player.log")
        record(path,state,player_pid=player.pid,player_source=str(source),player_profile="isolated",launch_intent=None,last_event="loading campaign checkpoint")
    wait_native_ready(base,recovery,evidence,system,player,source,run,turn,phase,sha)
    return system,player
def retire_owned(system,player,source):
    system.check_command(player.pid,source)
    system.retire(player)
    require(player.pid not in system.players(),"Managed Player did not retire")
def reload_check(base,recovery,evidence,system,player,jar,source,run,state,path,turn,sha):
    folder=Path(tempfile.mkdtemp(prefix="verify_",dir=run))/"native"
    phase="Soviet movement" if source.name==FINAL else START_PHASE
    _,text=read_only_call(base,recovery,evidence,system,player,jar,source,folder,"verify-final",turn,sha,run,phase)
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
    events=([x.split()[-1] for x in text.splitlines() if x.startswith("CITY CONTROL: 1103 ")] if "CITY OWNERS SAVED:" in text else capture_events(text))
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
    result["mechanics"]=[x for x in text.splitlines() if x.startswith(("REINFORCE POOL PASSED:","SHOCK ARMY ENTRY VERIFIED:","MOSCOW REPLACEMENT EXCEPTION VERIFIED:","RAIL PASSED:","CITY REPLACEMENT PASSED:","CITY CONTROL:","BATTLES LOCKED:","COMBAT ADVANCE PASSED:","FRIENDLY TRANSIT PASSED:","EXTENDED RETREAT PASSED:","NO LEGAL RETREAT:","NATIVE RESULT:","EXCHANGE PASSED:","WEATHER ENTRY VERIFIED:","WEATHER CHECKPOINT VERIFIED:","MOVEMENT RULE VERIFIED:","RETREAT RULE VERIFIED:","REPLACEMENT BUDGET VERIFIED:","SHOCK ELIGIBILITY VERIFIED:","COMBAT ODDS VERIFIED:","ODDS CAP SAFETY:"))]
    if "CITY OWNERS SAVED:" in text:
        cities=owner_dict(receipt_line(text,"CITY OWNERS SAVED: ",r"\S+"))
        require(cities["1103"]==owner,"Moscow ownership receipts disagree")
        state["city_owners"]=cities
        result["city_owners"]=cities
    result["loaded_source"]=state.get("player_source")
    state["phase_resume"]=None;state["phase_rollback"]=None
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

# Each phase snapshot is saved by VASSAL, fsynced, and paired with a durable
# native receipt. A roll-intent record is durable BEFORE invoking the die.
PHASES=("German reinforcements","German panzer movement","German combat","German movement",
        "Soviet reinforcements","Soviet rail movement","Soviet combat","Soviet movement")
CITIES={"204","307","509","601","603","803","805","809","1103","1107","1405"}
HEX64=r"[0-9a-f]{64}"
PHASE_RE=re.compile(r"PHASE CHECKPOINT: ([1-7]) ("+HEX64+r") ("+HEX64+r") (\d+(?:,\d+){5}) (\S+)")
ROLL_MARKERS=("ROLL INTENT:","ACTION START: Resolve selected combat","NATIVE RESULT:","COMBAT PASSED:")
BATTLE_RE=re.compile(r"BATTLE CHECKPOINT: ([26]) ([1-9][0-9]?) (R|D) ("+HEX64+r") ("+HEX64+r") (\d+(?:,\d+){5}) (\S+) (AL|DR|DRL|DE|EX|NE) ([0-6]) (\S+)")
def battle_info(m):
    require(m is not None and m.re is BATTLE_RE,"Invalid battle receipt")
    plan=m[10];require(len(plan)<=4096,"Oversize battle plan")
    seen=set();battles=plan.split(";")
    require(1<=len(battles)<=19 and int(m[2])<=len(battles),"Invalid battle ordinal")
    for row in battles:
        parts=row.split(":")
        require(len(parts)==3 and re.fullmatch("[0-6]",parts[2]),"Invalid battle plan row")
        ids=[parts[0]]+parts[1].split("+")
        require(2<=len(ids)<=7 and all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}",x) for x in ids),"Invalid battle IDs")
        require(len(set(ids))==len(ids) and not seen.intersection(ids),"Duplicate participants in locked plan")
        seen.update(ids)
    require(len(seen)<=39 and (m[9]!="0" or m[8]=="NE"),"Invalid no-roll result or participant count")
    return {"ordinal":int(m[2]),"kind":m[3],"result":m[8],"die":int(m[9]),"plan":plan}
def receipt_info(m):
    if m.re is PHASE_RE:
        return int(m[1]),m[2],m[3],m[4],m[5],None
    b=battle_info(m)
    return int(m[1]),m[4],m[5],m[6],m[7],b
def receipt_save(stage,turn,m):
    index,sha,board,stats,owners,b=receipt_info(m)
    folder=f"snapshot{index:02d}" if b is None else f"battle{index:02d}-{b['ordinal']:02d}-{b['kind']}"
    return stage/"apply"/folder/startname(turn)
def receipt_counts(s):
    result=tuple(map(int,s.split(",")))
    require(len(result)==6 and all(0<=x<10000 for x in result),"Invalid checkpoint counters")
    return result
def battle_context(prefix):
    if not prefix:return ""
    m=BATTLE_RE.fullmatch(prefix.splitlines()[-1])
    if m is None:return ""
    b=battle_info(m)
    return f"{b['ordinal']} {b['kind']} {b['result']} {b['die']} {b['plan']}\n"

def owner_dict(s):
    require(isinstance(s,str),"Invalid city receipt")
    fields=s.split(",")
    require(all(re.fullmatch(r"\d{3,4}=(German|Soviet)",x) for x in fields),"Bad city receipt")
    d=dict(x.split("=") for x in fields)
    require(len(fields)==len(CITIES) and set(d)==CITIES,"Incomplete city ownership")
    return d
def owners_text(d):
    if not d:return "-"
    require(set(d)==CITIES and set(d.values())<={"German","Soviet"},"Invalid city journal")
    return ",".join(k+"="+d[k] for k in sorted(d))
def atomic_text(path,text):
    require(not path.is_symlink(),"Unsafe text path")
    tmp=path.with_name(path.name+".pending")
    require(not tmp.is_symlink(),"Unsafe temp path")
    with tmp.open("w",encoding="utf-8") as f:
        f.write(text);f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)
    fd=os.open(path.parent,os.O_RDONLY)
    try:
        try:os.fsync(fd)
        except OSError as e:
            if e.errno not in (errno.EINVAL,errno.ENOTSUP):raise
    finally:os.close(fd)
def resume_details(base,run,state,turn,original,sha):
    r=state.get("phase_resume")
    if r is None:
        return original,sha,0,state.get("board_sha256") or "-","0,0,0,0,0,0",owners_text(state.get("city_owners")),""
    require(isinstance(r,dict) and r.get("turn")==turn,"Invalid phase resume journal")
    index=r.get("index");archive=r.get("archive")
    require(type(index) is int and 1<=index<=7 and isinstance(archive,str) and re.fullmatch(f"turn{turn:02d}-phase-[0-9a-f]{{16}}",archive),"Unsafe phase source")
    folder=run/archive
    require(folder.is_dir() and not folder.is_symlink(),"Phase archive missing")
    prefix=folder/"resume-prefix.txt"
    require(sha_file(base,prefix)==r.get("prefix_sha256"),"Phase prefix changed")
    text=prefix.read_text()
    require(text.endswith("\n") and bool(text.splitlines()),"Truncated checkpoint prefix")
    last=text.splitlines()[-1]
    m=PHASE_RE.fullmatch(last) or BATTLE_RE.fullmatch(last)
    require(m is not None,"Missing committed checkpoint receipt")
    idx,h,b,stats,owners,cursor=receipt_info(m)
    require(idx==index and h==r.get("sha256") and b==r.get("board_sha256") and cursor==r.get("battle"),"Checkpoint receipt mismatch")
    loaded=receipt_save(folder,turn,m)
    require(not loaded.parent.is_symlink() and not loaded.parent.parent.is_symlink(),"Unsafe snapshot parent")
    verify_zip(base,loaded,h);owner_dict(owners);receipt_counts(stats)
    return loaded,h,index,b,stats,owners,text
def merge_prefix(base,stage,prefix):
    report=stage/"apply/report.txt"
    text=report.read_text()
    if not prefix:return text
    if text.startswith(prefix):return text
    require(text.startswith("ATHENA CAMPAIGN apply "),"Unexpected resume report")
    raw=stage/"apply/report-native.txt"
    if not raw.exists():atomic_text(raw,text)
    else:require(raw.read_text()==text,"Raw resume report changed")
    atomic_text(report,prefix+text)
    return prefix+text
def recover_ready_receipt(base,stage,turn,text):
    """Recover a single atomic ready record at the end of the raw transcript.
    Do not rewrite the interrupted report. Archive the exact recovered prefix
    and let the existing receipt parser verify all counters and sequence.
    A missing/partial ZIP or merely a logged die remains a safe stop.
    """
    folder=stage/"apply"
    if not folder.is_dir():return text
    ready=sorted(folder.glob("battle??-??-?/receipt.ready"))
    require(len(ready)<=76,"Too many combat recovery receipts")
    missing=[]
    existing=set(text.splitlines() if text.endswith("\n") else text.splitlines()[:-1])
    for f in ready:
        require(f.is_file() and not f.is_symlink() and not f.parent.is_symlink(),"Unsafe combat recovery receipt")
        data=f.read_text(encoding="utf-8")
        v=data.splitlines()
        require(len(v)==2 and data.endswith("\n") and re.fullmatch("REPORT SHA-256: "+HEX64,v[0]),"Invalid combat recovery receipt")
        m=BATTLE_RE.fullmatch(v[1])
        require(m is not None and receipt_save(stage,turn,m).parent==f.parent,"Recovery receipt in wrong folder")
        if v[1] not in existing:missing.append((v,m))
    if not missing:return text
    require(len(missing)==1,"Multiple missing combat receipts")
    v,m=missing[0]
    # A power loss can leave the ordinary append truncated. Only trim an
    # exact partial prefix of the missing line, never unrelated actions.
    head,tail=text,""
    if not text.endswith("\n"):
        i=text.rfind("\n")+1;head,tail=text[:i],text[i:]
    require(v[1].startswith(tail) and hashlib.sha256(head.encode("utf-8")).hexdigest()==v[0].split()[-1],
        "Recovery receipt does not bind exact native transcript tail")
    verify_zip(base,receipt_save(stage,turn,m),m[4])
    return head+"RECOVERED DURABLE RECEIPT: "+m[1]+" "+m[2]+" "+m[3]+"\n"+v[1]+"\n"

def phase_decision(base,run,state):
    c,origin,sha=check_history(base,run,state,allow_pending=True);turn=c+1
    require(turn<=7 and state.get("apply_started_stage")==turn,"Invalid pending turn")
    loaded,loaded_sha,index,board,stats,owners,prefix=resume_details(base,run,state,turn,origin,sha)
    intent=state.get("apply_intent")
    require(isinstance(intent,dict) and intent.get("version")==2 and intent.get("turn")==turn and
        intent.get("source")==str(origin) and intent.get("source_sha256")==sha and intent.get("loaded")==str(loaded) and
        intent.get("loaded_sha256")==loaded_sha and intent.get("pid")==state.get("player_pid") and type(intent.get("pid")) is int and intent["pid"]>0 and
        state.get("player_source")==str(loaded) and state.get("player_profile")=="isolated" and
        intent.get("native_sha256")==JAR_SHA and intent.get("controller_sha256")==base.digest(Path(__file__).resolve()),"Phase transaction ownership/version not proved")
    stage=run/f"turn{turn:02d}";plan=state.get("phase_rollback")
    if plan is not None:
        require(isinstance(plan,dict) and re.fullmatch(f"turn{turn:02d}-phase-[0-9a-f]{{16}}",str(plan.get("archive"))),"Unsafe phase archive")
        archive=run/plan["archive"]
        require(stage.exists()!=archive.exists(),"Ambiguous phase archive")
        if archive.exists():stage=archive
    require(stage.is_dir() and not stage.is_symlink() and not (stage/"dry-run").is_symlink() and not (stage/"apply").is_symlink(),"Phase stage missing or unsafe")
    require(sha_file(base,stage/"dry-run/report.txt")==intent.get("preflight_sha256") and sha_file(base,stage/"phase-context.txt")==intent.get("context_sha256"),"Phase preflight/context changed")
    report=stage/"apply/report.txt";dest=stage/"apply"/targetname(turn)
    require(not report.is_symlink() and not dest.is_symlink(),"Unsafe interrupted save")
    text=report.read_text() if report.exists() else ""
    if prefix and text.startswith(prefix):text=text[len(prefix):]
    require(not text or text.startswith("ATHENA CAMPAIGN apply "),"Unexpected native phase report")
    # Native assertions always win over secondary recovery evidence.
    require(not any(x.startswith("STOP:") for x in text.splitlines()),"Native rule assertion failed; preserve for diagnosis")
    text=recover_ready_receipt(base,stage,turn,text)
    lines=text.splitlines(keepends=True)
    if any(x.startswith(marker(turn)+"; ") for x in lines):
        require(plan is None,"Complete save after rollback planned")
        return "salvage",stage,origin,sha,loaded,turn,None,prefix
    require(not dest.exists() and not any(x.startswith("SAVE PASSED:") for x in lines),"Uncommitted final save; preserve for diagnosis")
    # Verify each contiguous native phase and individual battle commit.
    # A rolled cursor is a *pre-outcome* board with the actual Result marker;
    # a done cursor is a clean board after all losses/retreat/advance. The
    # prefix is cut exactly at the selected receipt, not an uncommitted action.
    prior=index;last=None;cut=0;counter=receipt_counts(stats)
    cursor=None
    if prefix:
        existing=BATTLE_RE.fullmatch(prefix.splitlines()[-1])
        if existing:cursor=battle_info(existing)
    for i,line in enumerate(lines):
        if not line.startswith(("PHASE CHECKPOINT:","BATTLE CHECKPOINT:")):continue
        m=PHASE_RE.fullmatch(line.rstrip("\n")) or BATTLE_RE.fullmatch(line.rstrip("\n"))
        require(m and line.endswith("\n"),"Truncated checkpoint receipt")
        idx,h,b,newstats,owned,current=receipt_info(m)
        save=receipt_save(stage,turn,m)
        require(not save.parent.is_symlink() and not save.parent.parent.is_symlink(),"Unsafe checkpoint path")
        verify_zip(base,save,h);owner_dict(owned)
        nc=receipt_counts(newstats)
        require(all(y>=x for x,y in zip(counter,nc)),"Checkpoint counters regressed")
        segment=lines[cut:i]
        if current is None:
            require(idx==prior+1 or (turn==1 and prior==0 and idx==2),"Invalid phase sequence")
            if cursor is not None:
                require(cursor["kind"]=="D" and cursor["ordinal"]==len(cursor["plan"].split(";")),"Phase advanced before all locked battles committed")
                require(not any(x.startswith(ROLL_MARKERS) for x in segment),"Unexpected combat after last battle commit")
            prior=idx;cursor=None
        else:
            require(idx==prior and idx in (2,6),"Battle checkpoint outside current phase")
            if cursor is not None:require(current["plan"]==cursor["plan"],"Locked plan changed")
            expected=cursor["ordinal"]+(1 if cursor["kind"]=="D" else 0) if cursor else 1
            require(current["ordinal"]==expected,"Battle checkpoint sequence changed")
            rolls=[x for x in segment if x.startswith("ROLL INTENT:")]
            results=[x.rstrip("\n") for x in segment if x.startswith("NATIVE RESULT:")]
            completions=[x for x in segment if x.startswith("COMBAT PASSED:")]
            if current["kind"]=="R":
                require(cursor is None or cursor["kind"]=="D","Second roll for uncommitted battle")
                die=current["die"]
                require(not completions and len(rolls)==int(die>0) and results==([f'NATIVE RESULT: {current["result"]} die={die}'] if die else []),"Roll receipt does not match native result")
                want=list(counter);want[3]+=int(die>0)
                require(nc==tuple(want),"Rolled checkpoint counts changed unexpectedly")
            else:
                require(cursor is not None and cursor["kind"]=="R" and
                    all(current[k]==cursor[k] for k in ("ordinal","result","die","plan")),"Battle result changed before completion")
                require(not rolls and not results and len(completions)==1,"Unexpected roll or missing combat completion")
                require(nc[0]==counter[0] and nc[1]==counter[1] and nc[2]==counter[2]+1 and nc[3]==counter[3] and nc[5]==counter[5],"Battle completion counts differ")
            cursor=current
        counter=nc;last=m;cut=i+1
    suffix=lines[cut:]
    # A committed rolled checkpoint permits replay only of outcome mutations
    # on that exact restored board. A subsequent unknown roll *never* permits
    # restart, even if a previous battle had been fully committed.
    forbidden=ROLL_MARKERS[:3] if cursor is not None and cursor["kind"]=="R" else ROLL_MARKERS
    require(not any(x.startswith(forbidden) for x in suffix),"Uncommitted die outcome: no automatic reroll")
    if last:
        checkpoint_prefix=prefix+"".join(lines[:cut])
        return "resume",stage,origin,sha,loaded,turn,(last,checkpoint_prefix),prefix
    return "retry",stage,origin,sha,loaded,turn,None,prefix
def recover_phase(base,recovery,evidence,run,path,state):
    # Stop only the exact owned Player before reading its final receipt.
    _,_,_,_,loaded,_,_,_=phase_decision(base,run,state)
    system=scoped_reload_system(base,recovery,evidence,loaded);system.environment()
    if state["player_pid"] in system.all_players():
        player=system.adopt(state["player_pid"]);retire_owned(system,player,loaded)
    kind,stage,origin,sha,loaded,turn,last,prefix=phase_decision(base,run,state)
    if kind=="salvage":
        text=merge_prefix(base,stage,prefix)
        dest=stage/"apply"/targetname(turn);h=base.validated_checkpoint(dest,marker(turn))
        process_result(turn,text,h,state)
        state["recovery_events"]=state.get("recovery_events",[])+[{"turn":turn,"kind":"salvaged_complete_save","utc":now()}]
        commit_turn(base,path,state,turn,origin,sha,dest,text,h)
        record(path,state,phase_resume=None,phase_rollback=None,player_pid=None,player_source=None)
        evidence.say("RECOVERY PASSED: adopted completed turn save; no dice replayed.");return
    plan=state.get("phase_rollback");counts=state.get("phase_retry_counts",{})
    require(isinstance(counts,dict),"Invalid recovery counter")
    if plan is None:
        require(counts.get(str(turn),0)<2,"Two recovery attempts per turn; retry limit reached")
        archive=f"turn{turn:02d}-phase-"+secrets.token_hex(8)
        newresume=state.get("phase_resume")
        if last:
            m,complete=last
            prefix_file=stage/"resume-prefix.txt";atomic_text(prefix_file,complete)
            idx,h,b,st,owned,cursor=receipt_info(m)
            newresume={"turn":turn,"index":idx,"archive":archive,"sha256":h,"board_sha256":b,"prefix_sha256":base.digest(prefix_file)}
            if cursor is not None:newresume["battle"]=cursor
        plan={"archive":archive,"resume":newresume}
        record(path,state,phase_rollback=plan,last_event="phase recovery archive planned")
    archive=run/plan["archive"]
    if stage!=archive:
        require(not archive.exists(),"Archive already exists");stage.rename(archive)
        fd=os.open(run,os.O_RDONLY)
        try:
            try:os.fsync(fd)
            except OSError as e:
                if e.errno not in (errno.EINVAL,errno.ENOTSUP):raise
        finally:os.close(fd)
    counts=dict(counts);counts[str(turn)]=counts.get(str(turn),0)+1
    pr=plan["resume"]
    record(path,state,apply_started_stage=turn-1,apply_intent=None,phase_resume=pr,phase_rollback=None,player_pid=None,player_source=None,
        phase_retry_counts=counts,recovery_events=state.get("recovery_events",[])+[{"turn":turn,"kind":("resumed_verified_battle_result" if pr["battle"]["kind"]=="R" else "resumed_committed_battle") if pr and pr.get("battle") else ("resumed_verified_phase" if pr else "rolled_back_before_roll"),"phase":PHASES[pr["index"]] if pr else PHASES[0],"archive":archive.name,"utc":now(),**({"battle":pr["battle"]["ordinal"],"result":pr["battle"]["result"],"die":pr["battle"]["die"],
            "recovered_ready_receipt":("RECOVERED DURABLE RECEIPT: "+str(pr["index"])+" "+str(pr["battle"]["ordinal"])+" "+pr["battle"]["kind"]) in (run/pr["archive"]/"resume-prefix.txt").read_text().splitlines()} if pr and pr.get("battle") else {})}],
        last_event="interrupted phase archived; verified source ready")
    # Revalidate the just-archived recovery lineage before allowing a new Player.
    resume_details(base,run,state,turn,origin,sha)
    evidence.say("RECOVERY PASSED: Turn "+str(turn)+" resuming "+(PHASES[pr["index"]] if pr else PHASES[0])+
        (f"; battle {pr['battle']['ordinal']} saved {pr['battle']['kind']} result={pr['battle']['result']} die={pr['battle']['die']}" if pr and pr.get("battle") else "")+"; no completed combat replayed.")


# The first bounded Turn 2 attempt verified its save but missed the fault
# due to a fixture filename mismatch. Preserve that save. Test only Turn 3.
NIGHT2_TURN=3
def night2_scope(run,state):
    return run.name==campaign_name(6) and state.get("night1_test_passed") is True and state.get("night2_test_passed") is not True

def night2_pause(base,recovery,evidence,args,run,path,state,jar,parent,archives):
    """After one bounded test turn, reload and pause without playing further."""
    t=NIGHT2_TURN
    require(state["completed_stage"]==state["apply_started_stage"]==t,"Night 2 pause has no committed test turn")
    target=source_for(run,t);sha=state["sha256"]
    system,player=start_or_adopt(base,recovery,evidence,args,run,path,state,target,t+1,sha,START_PHASE)
    reload_check(base,recovery,evidence,system,player,jar,target,run,state,path,t+1,sha)
    verify_archives(base,parent,recovery,archives)
    retire_owned(system,player,target)
    events=[e for e in state.get("recovery_events",[]) if e.get("turn")==t]
    report=(target.parent/"report.txt").read_text()
    rolls=sum(l.startswith("NATIVE RESULT:") for l in report.splitlines())
    reuse=sum(l.startswith("BATTLE RESULT REUSED:") for l in report.splitlines())
    recorded=state["turns"][-1]["stats"]
    prior=state.get("night2_controller_exit") or {}
    test_pass=(any(e.get("kind")=="resumed_verified_battle_result" and e.get("recovered_ready_receipt") is True for e in events)
        and any(e.get("kind")=="salvaged_complete_save" for e in events)
        and prior.get("pid")!=os.getpid() and prior.get("sha256")==sha and reuse==1
        and rolls==int(re.search(r"native rolls=(\d+)",recorded)[1]))
    record(path,state,status="paused",player_pid=None,player_source=None,night2_test_passed=test_pass,
        last_event="Night 2 targeted restart test saved and reload verified; paused at Turn "+str(t+1))
    evidence.say("NIGHT 2 LIVE TEST: "+("PASSED" if test_pass else "INCOMPLETE")+"; "+recorded)
    evidence.say("RESTART PROOF: previous controller PID="+str(prior.get("pid"))+" current PID="+str(os.getpid())+"; recovered native results="+str(reuse)+"; unique native dice records="+str(rolls))
    evidence.say("RECOVERY RECEIPTS: "+json.dumps(events,sort_keys=True))
    evidence.say("NEXT START CHECKPOINT: "+str(target)+" SHA-256 "+sha+"; prior verified campaigns unchanged="+str(len(archives)))
    evidence.say("BOUNDED TEST: paused safely at start of Turn "+str(t+1)+"; no full-campaign test.")
    return 0 if test_pass else 1

NIGHT3_TURN=4
def night3_scope(run,state):
    return run.name==campaign_name(6) and state.get("night2_test_passed") is True and state.get("night3_test_passed") is not True
def night3_pause(base,recovery,evidence,args,run,path,state,jar,parent,archives):
    t=NIGHT3_TURN
    require(state["completed_stage"]==state["apply_started_stage"]==t,"Night 3 pause has no committed test turn")
    target=source_for(run,t);sha=state["sha256"]
    system,player=start_or_adopt(base,recovery,evidence,args,run,path,state,target,t+1,sha,START_PHASE)
    reload_check(base,recovery,evidence,system,player,jar,target,run,state,path,t+1,sha)
    verify_archives(base,parent,recovery,archives)
    retire_owned(system,player,target)
    report=(target.parent/"report.txt").read_text().splitlines()
    stats=state["turns"][-1]["stats"]
    checks={
        "mud_entry_and_clear_next_turn": "WEATHER ENTRY VERIFIED: Turn 4 mud=true" in report and "WEATHER CHECKPOINT VERIFIED: Turn 5 mud=false" in report,
        "shock_entered_half_strength":any(x.startswith("SHOCK ARMY ENTRY VERIFIED: Turn 4; half strength") for x in report),
        "replacement_budgets":sum(x.startswith("REPLACEMENT BUDGET VERIFIED:") for x in report)==2,
        "all_movement_routes_verified":sum(x.startswith("MOVEMENT RULE VERIFIED:") for x in report)==int(re.search(r"moves=(\d+)",stats)[1]),
        "all_combat_odds_verified":sum(x.startswith("COMBAT ODDS VERIFIED:") for x in report)==int(re.search(r"combats=(\d+)",stats)[1]),
    }
    categories=("RAIL PASSED:","FRIENDLY TRANSIT PASSED:","EXTENDED RETREAT PASSED:","NO LEGAL RETREAT:","MOSCOW REPLACEMENT EXCEPTION VERIFIED:","CITY REPLACEMENT PASSED:","CITY CONTROL:","EXCHANGE PASSED:","ODDS CAP SAFETY:","RETREAT RULE VERIFIED:","COMBAT ODDS VERIFIED:","SHOCK ELIGIBILITY VERIFIED:","REPLACEMENT BUDGET VERIFIED:")
    counts={k:sum(x.startswith(k) for x in report) for k in categories}
    test_pass=all(checks.values())
    record(path,state,status="paused",player_pid=None,player_source=None,night3_test_passed=test_pass,
        night3_live_checks=checks,night3_live_counts=counts,last_event="Night 3 bounded mechanics test saved and reload verified; paused at Turn 5")
    evidence.say("NIGHT 3 LIVE TEST: "+("PASSED" if test_pass else "INCOMPLETE")+"; "+stats)
    evidence.say("RULE CHECKS: "+json.dumps(checks,sort_keys=True))
    evidence.say("LIVE MECHANICS: "+json.dumps(counts,sort_keys=True))
    for k in ("SHOCK ARMY ENTRY VERIFIED:","SHOCK ELIGIBILITY VERIFIED:","WEATHER ENTRY VERIFIED:","WEATHER CHECKPOINT VERIFIED:","REPLACEMENT BUDGET VERIFIED:","RAIL PASSED:","COMBAT ODDS VERIFIED:","ODDS CAP SAFETY:"):
        found=[x for x in report if x.startswith(k)]
        if found:evidence.say("NATIVE EVIDENCE: "+found[0])
    evidence.say("NEXT START CHECKPOINT: "+str(target)+" SHA-256 "+sha+"; prior verified campaigns unchanged="+str(len(archives)))
    evidence.say("BOUNDED TEST: paused safely at start of Turn 5; no full-campaign test.")
    return 0 if test_pass else 1

NIGHT4_TURN=5
def night4_scope(run,state):
    return run.name==campaign_name(6) and state.get("night3_test_passed") is True

def night4_pause(base,recovery,evidence,args,run,path,state,jar,parent,archives):
    t=NIGHT4_TURN
    require(state["completed_stage"]==state["apply_started_stage"]==t,"Night 4 pause has no committed test turn")
    target=source_for(run,t);sha=state["sha256"]
    system,player=start_or_adopt(base,recovery,evidence,args,run,path,state,target,t+1,sha,START_PHASE)
    reload_check(base,recovery,evidence,system,player,jar,target,run,state,path,t+1,sha)
    verify_archives(base,parent,recovery,archives)
    retire_owned(system,player,target)
    report=(target.parent/"report.txt").read_text().splitlines()
    stats=state["turns"][-1]["stats"]
    count=lambda k:sum(x.startswith(k) for x in report)
    total=lambda k:int(re.search(k+r"=(\d+)",stats)[1])
    checks={
        "German_movement_policy":all(count("STRATEGY MOVEMENT: "+phase+";")==1 for phase in (PHASES[1],PHASES[3])),
        "Soviet_movement_policy":all(count("STRATEGY MOVEMENT: "+phase+";")==1 for phase in (PHASES[5],PHASES[7])),
        "both_combat_plans":all(count("STRATEGY COMBAT: "+phase+";")==1 for phase in (PHASES[2],PHASES[6])),
        "strategic_moves_and_legal_routes":count("STRATEGY MOVE:")==count("MOVEMENT RULE VERIFIED:")==total("moves"),
        "strategic_replacements_and_budgets":count("STRATEGY REPLACEMENT:")==total("reinforcements") and count("REPLACEMENT BUDGET VERIFIED:")==2,
        "ranked_attacks_and_native_odds":count("STRATEGY ATTACK:")==count("COMBAT ODDS VERIFIED:")==total("combats"),
        "garrison_hold_checks":count("STRATEGY HOLD VERIFIED:")==4,
    }
    test_pass=all(checks.values())
    counts={k:count(k) for k in ("STRATEGY MOVEMENT:","STRATEGY MOVE:","STRATEGY HOLD VERIFIED:","STRATEGY COMBAT:","STRATEGY ATTACK:","STRATEGY REPLACEMENT:","CITY CONTROL:","COMBAT ODDS VERIFIED:")}
    record(path,state,status="paused",player_pid=None,player_source=None,night4_test_passed=test_pass,
        night4_live_checks=checks,night4_live_counts=counts,last_event="Night 4 bounded strategy test saved and reload verified; paused at Turn 6")
    evidence.say("NIGHT 4 LIVE TEST: "+("PASSED" if test_pass else "INCOMPLETE")+"; "+stats)
    evidence.say("STRATEGY CHECKS: "+json.dumps(checks,sort_keys=True))
    evidence.say("LIVE POLICY COUNTS: "+json.dumps(counts,sort_keys=True))
    for line in report:
        if line.startswith(("STRATEGY MOVEMENT:","STRATEGY COMBAT:","STRATEGY HOLD VERIFIED:","STRATEGY ATTACK:")):
            evidence.say("NATIVE EVIDENCE: "+line)
    evidence.say("NEXT START CHECKPOINT: "+str(target)+" SHA-256 "+sha+"; prior verified campaigns unchanged="+str(len(archives)))
    evidence.say("BOUNDED TEST: paused safely at start of Turn 6; no full-campaign test.")
    return 0 if test_pass else 1

def execute_one(args,evidence,base,recovery,anchor,anchor_sha,proof):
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
    # Night 5 lifts the temporary stop only for the completed Night 4
    # checkpoint. Thereafter each authorized invocation selects one new
    # campaign, never modifies a passed campaign, and completes at most one.
    if run.name==campaign_name(6):
        require(not new_game and state.get("night4_test_passed") is True and state["completed_stage"]>=NIGHT4_TURN,
            "Night 5 requires the verified Night 4 checkpoint before continuing Campaign006")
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
            recover_phase(base,recovery,evidence,run,path,state)
        c,source,sha=check_history(base,run,state)
        require(state.get("status")!="passed","Completed campaigns are immutable; select a new campaign")
        # A prior controller could stop after a save, before retiring its exact
        # managed source process. Retire only if its completed save is verified.
        if c and state.get("player_source") not in (None,str(source)):
            prior=state["player_pid"];oldsource=Path(state["turns"][-1].get("loaded_source") or str(source_for(run,c-1)))
            require(state["player_source"]==str(oldsource) and oldsource.is_relative_to(run),"Managed prior source inconsistent")
            oldsystem=scoped_reload_system(base,recovery,evidence,oldsource);oldsystem.environment()
            if prior in oldsystem.all_players():
                oldplayer=oldsystem.adopt(prior);retire_owned(oldsystem,oldplayer,oldsource)
            record(path,state,player_pid=None,player_source=None,last_event="previous saved Player retired")
        if night2_scope(run,state) and state["completed_stage"]==NIGHT2_TURN:
            return night2_pause(base,recovery,evidence,args,run,path,state,jar,parent,archives)
        if night3_scope(run,state) and state["completed_stage"]==NIGHT3_TURN:
            return night3_pause(base,recovery,evidence,args,run,path,state,jar,parent,archives)
        while state["completed_stage"]<7:
            turn=state["completed_stage"]+1
            source=source_for(run,turn-1);sha=state["sha256"]
            record(path,state,stage=turn,status="running",last_event="native Turn "+str(turn)+" preflight")
            loaded,h,index,board,stats,owners,prefix=resume_details(base,run,state,turn,source,sha)
            system,player=start_or_adopt(base,recovery,evidence,args,run,path,state,loaded,turn,h,PHASES[index])
            if turn>1 and index==0:reload_check(base,recovery,evidence,system,player,jar,source,run,state,path,turn,sha)
            stage=run/f"turn{turn:02d}"
            if stage.exists():
                require(not (stage/"apply").exists() and not stage.is_symlink(),"Unexpected existing apply folder")
                stage.rename(run/(stage.name+"-preflight-"+next(tempfile._get_candidate_names())))
            stage.mkdir()
            atomic_text(stage/"phase-context.txt",f"{index}\n{board}\n{stats}\n{owners}\n"+battle_context(prefix))
            read_only_call(base,recovery,evidence,system,player,jar,loaded,stage/"dry-run","dry-run",turn,h,run,PHASES[index])
            intent={"version":2,"turn":turn,"source":str(source),"source_sha256":sha,"loaded":str(loaded),"loaded_sha256":h,
                "pid":player.pid,"controller_sha256":controller_sha,"native_sha256":JAR_SHA,
                "preflight_sha256":sha_file(base,stage/"dry-run/report.txt"),"context_sha256":sha_file(base,stage/"phase-context.txt")}
            record(path,state,apply_started_stage=turn,apply_intent=intent,last_event="native phase-checkpointed Turn "+str(turn)+" apply started")
            inject=False
            if run.name==campaign_name(6) and turn==1:
                retry=state.get("phase_retry_counts",{}).get("1",0)
                inject={0:"outcome",1:"commit"}.get(retry,False)
            if night2_scope(run,state) and turn==NIGHT2_TURN and state.get("phase_retry_counts",{}).get(str(turn),0)==0:
                inject="hard-player"
            try:
                dest,text=native_call(base,recovery,evidence,system,player,jar,loaded,stage/"apply","apply",turn,h,inject=inject)
            except InterruptedApply:
                recover_phase(base,recovery,evidence,run,path,state)
                continue
            text=merge_prefix(base,stage,prefix)
            newsha=base.validated_checkpoint(dest,marker(turn))
            if night2_scope(run,state) and turn==NIGHT2_TURN and not state.get("night2_controller_exit"):
                # A genuine controller-process exit after the native save,
                # but before advancing the journal. A new authorized remote
                # invocation must salvage and independently reload this save.
                # No other process is terminated here.
                process_result(turn,text,newsha,state)
                event=any(e.get("turn")==turn and e.get("recovered_ready_receipt") is True for e in state.get("recovery_events",[]))
                if event:
                    record(path,state,night2_controller_exit={"pid":os.getpid(),"sha256":newsha,"utc":now()},
                        last_event="Night 2 controlled controller exit after verified native save before journal commit")
                    evidence.say("FAULT TEST: controller exiting before Turn "+str(turn)+" journal commit; native saved hash="+newsha)
                    os._exit(75)
            result=commit_turn(base,path,state,turn,source,sha,dest,text,newsha)
            owner=state["owner"]
            evidence.say("TURN "+str(turn)+" SAVED: "+result["stats"]+"; Moscow owner="+owner)
            retire_owned(system,player,loaded)
            record(path,state,player_pid=None,player_source=None,last_event="native saved Player retired")
            # Night 1's deliberate fault exercise is bounded to ONE turn on
            # the new private campaign. Existing final games are immutable;
            # the new campaign can be resumed normally next session.
            if run.name==campaign_name(6) and turn==1:
                target=source_for(run,1)
                system,player=start_or_adopt(base,recovery,evidence,args,run,path,state,target,2,newsha,START_PHASE)
                reload_check(base,recovery,evidence,system,player,jar,target,run,state,path,2,newsha)
                verify_archives(base,parent,recovery,archives)
                retire_owned(system,player,target)
                events=state.get("recovery_events",[])
                kinds={x["kind"] for x in events}
                receipts=[x for x in text.splitlines() if BATTLE_RE.fullmatch(x)]
                native_rolls=sum(x.startswith("NATIVE RESULT:") for x in text.splitlines())
                reuse=[x for x in text.splitlines() if x.startswith("BATTLE RESULT REUSED:")]
                recorded=state["turns"][-1]["stats"]
                test_pass={"resumed_verified_battle_result","resumed_committed_battle"}<=kinds and len(reuse)==1 and native_rolls==int(re.search(r"native rolls=(\d+)",recorded)[1])
                record(path,state,status="paused",player_pid=None,player_source=None,night1_test_passed=test_pass,
                    last_event="Night 1 targeted combat test saved and reload verified; paused at Turn 2")
                evidence.say("NIGHT 1 LIVE TEST: "+("PASSED" if test_pass else "INCOMPLETE")+"; "+recorded)
                evidence.say("INDIVIDUAL BATTLE RECEIPTS: "+str(len(receipts))+"; unique native roll records="+str(native_rolls)+"; reused result receipts="+str(len(reuse)))
                evidence.say("RECOVERY RECEIPTS: "+json.dumps(events,sort_keys=True))
                evidence.say("NEXT START CHECKPOINT: "+str(target)+" SHA-256 "+newsha+"; prior verified campaigns unchanged="+str(len(archives)))
                evidence.say("BOUNDED TEST: paused safely at start of Turn 2; no full-campaign test.")
                return 0 if test_pass else 1
            if night2_scope(run,state) and turn==NIGHT2_TURN:
                return night2_pause(base,recovery,evidence,args,run,path,state,jar,parent,archives)
            if night3_scope(run,state) and turn==NIGHT3_TURN:
                return night3_pause(base,recovery,evidence,args,run,path,state,jar,parent,archives)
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
            mechanics=row.get("mechanics",[])
            for category in ("RAIL PASSED:","CITY REPLACEMENT PASSED:","CITY CONTROL:","BATTLES LOCKED:","COMBAT ADVANCE PASSED:","FRIENDLY TRANSIT PASSED:","EXTENDED RETREAT PASSED:","NO LEGAL RETREAT:","NATIVE RESULT:","EXCHANGE PASSED:","SHOCK ARMY ENTRY VERIFIED:","MOSCOW REPLACEMENT EXCEPTION VERIFIED:"):
                found=[x for x in mechanics if x.startswith(category)]
                if found:evidence.say("TURN "+str(row["turn"])+" "+category+" count="+str(len(found))+" example="+found[0][:180])
        evidence.say("FINAL CITY OWNERS: "+owners_text(state.get("city_owners")))
        all_mechanics=[m for row in state["turns"] for m in row.get("mechanics",[])]
        categories=("RAIL PASSED:","CITY REPLACEMENT PASSED:","CITY CONTROL:","COMBAT ADVANCE PASSED:","FRIENDLY TRANSIT PASSED:","EXTENDED RETREAT PASSED:","NO LEGAL RETREAT:","EXCHANGE PASSED:","MOSCOW REPLACEMENT EXCEPTION VERIFIED:")
        totals={k:sum(m.startswith(k) for m in all_mechanics) for k in categories}
        totals["mud rail"]=sum(m.startswith("RAIL PASSED:") and "mud=true" in m for m in all_mechanics)
        totals["multiple battle phases"]=sum(m.startswith("BATTLES LOCKED:") and int(re.search(r"count=(\d+)",m)[1])>1 for m in all_mechanics)
        totals["native outcomes"]=sorted({m.split()[2] for m in all_mechanics if m.startswith("NATIVE RESULT:")})
        evidence.say("MECHANICS TOTALS: "+json.dumps(totals,sort_keys=True))
        evidence.say("RECOVERY RECEIPT: "+json.dumps(state.get("recovery_events",[]),sort_keys=True))
        evidence.say("FINAL GAME: "+str(source)+" SHA-256 "+sha+"; original game preserved; no prior turn replayed.")
        return 0
    except BaseException as exc:
        record(path,state,status="stopped",error=str(exc) or type(exc).__name__)
        evidence.say("CAMPAIGN JOURNAL: "+str(path)+"; started="+str(state.get("apply_started_stage"))+" completed="+str(state.get("completed_stage")))
        raise

# G2 trial only: 10 fresh games, IDs 022-031. Subsequent fresh campaigns
# require explicit review and promotion or rollback; pending recovery resumes
# only the existing trial game, with the exact same policy and driver.
TRIAL_FIRST=22
TRIAL_LAST=31

def training_limit(run,fresh,archives):
    n=campaign_number(run.name)
    require(n is not None and TRIAL_FIRST<=n<=TRIAL_LAST,"G2 candidate trial complete or outside its authorized range; review before playing")
    require(set(archives)=={campaign_name(i) for i in range(1,n)},"G2 trial requires intact contiguous prior archives")
    return TRIAL_LAST-n+1 if fresh else 1
TRAINING_MODEL = "llama3.2:3b"
TRAINING_SCHEMA = 1

def training_dir(root, create=False):
    folder=root
    for part in ("Training","BattleForMoscow"):
        folder=folder/part
        require(not folder.is_symlink(),"Unsafe training directory")
        if create:folder.mkdir(mode=0o700,exist_ok=True)
        require(not folder.exists() or folder.is_dir(),"Invalid training directory")
    return folder

def local_ollama_json(method,path,payload=None,timeout=5):
    # Direct loopback connection: no proxy, redirects, external endpoints,
    # credentials, shell commands, or model downloads.
    conn=http.client.HTTPConnection("127.0.0.1",11434,timeout=timeout)
    try:
        body=json.dumps(payload).encode("utf-8") if payload is not None else None
        conn.request(method,path,body=body,headers={"Content-Type":"application/json"} if body else {})
        response=conn.getresponse()
        require(response.status==200,"Local Ollama HTTP "+str(response.status))
        data=response.read(262145)
        require(len(data)<=262144,"Local Ollama response exceeds limit")
        value=json.loads(data)
        require(isinstance(value,dict),"Invalid local Ollama response")
        return value
    finally:conn.close()

def ollama_status():
    try:
        models=local_ollama_json("GET","/api/tags").get("models",[])
        available=any(isinstance(x,dict) and x.get("name")==TRAINING_MODEL for x in models)
        return {"model":TRAINING_MODEL,"status":"available" if available else "model_not_installed"}
    except Exception as exc:
        return {"model":TRAINING_MODEL,"status":"unavailable","reason":type(exc).__name__}

def evaluate_with_ollama(facts,availability):
    if availability["status"]!="available":return dict(availability)
    task=("You are reviewing a completed historical tabletop strategy game, Battle for Moscow. "
          "Use ONLY the supplied verified game statistics, not external rules or assumed unit positions. "
          "In 100 words or fewer name one recorded success, one weakness, and one alternative strategy "
          "to test. Explicitly mark hypotheses and don't infer luck or causation from raw dice alone. "
          "Do not return commands, code, instructions to change files, or claim training has happened.")
    try:
        result=local_ollama_json("POST","/api/generate",{
            "model":TRAINING_MODEL,"system":task,
            "prompt":json.dumps(facts,sort_keys=True,separators=(",",":")),
            "stream":False,"options":{"temperature":0.2,"num_predict":200,"num_ctx":4096},
            "keep_alive":0},timeout=120)
        response=result.get("response")
        require(result.get("done") is True and isinstance(response,str) and response.strip(),
                "Incomplete local AI evaluation")
        return {"status":"completed","model":TRAINING_MODEL,"advisory":response.strip()[:2400],
                "evaluation_tokens":result.get("eval_count")}
    except Exception as exc:
        return {"status":"failed","model":TRAINING_MODEL,"reason":type(exc).__name__}

def training_facts(base,run,state):
    # Read only verified native receipts. Never change the journal or saves.
    sha=validate_archive(base,run,state)
    rows=[]; totals=Counter(); outcomes=Counter(); dice=Counter(); selected=Counter(); odds=Counter()
    for turn,j in enumerate(state["turns"],1):
        dest=source_for(run,turn)
        rp=dest.parent/"report.txt"
        require(rp.is_file() and not rp.is_symlink() and rp.stat().st_size<=4*1024*1024,"Unsafe native report for evaluation")
        text=rp.read_text(encoding="utf-8")
        stats=receipt_line(text,marker(turn)+"; ",r"moves=\d+ reinforcements=\d+ combats=\d+ native rolls=\d+ loss actions=\d+ hex steps=\d+")
        require(j["stats"]==stats,"Archived turn stats differ from native report")
        vals={k.replace(" ","_"):int(v) for k,v in re.findall(r"(moves|reinforcements|combats|native rolls|loss actions|hex steps)=(\d+)",stats)}
        totals.update(vals)
        turn_outcomes=Counter();turn_dice=Counter();turn_attacks=Counter();turn_odds=Counter()
        for line in text.splitlines():
            m=re.fullmatch(r"NATIVE RESULT: (\w+) die=([1-6])",line)
            if m:turn_outcomes[m[1]]+=1;turn_dice[m[2]]+=1
            m=re.fullmatch(r"STRATEGY ATTACK: (German|Soviet) combat target=\d+ odds=(\d+) score=-?\d+ attackers=\d+",line)
            if m:turn_attacks[m[1]]+=1;turn_odds[m[2]]+=1
        outcomes.update(turn_outcomes);dice.update(turn_dice);selected.update(turn_attacks);odds.update(turn_odds)
        owners=j.get("city_owners",{})
        rows.append({"turn":turn,"moscow_owner":j["owner"],"counts":vals,"roll_outcomes":dict(sorted(turn_outcomes.items())),
                     "observed_roll_receipts":sum(turn_dice.values()),"planned_attacks":dict(turn_attacks),
                     "german_controlled_cities":sum(x=="German" for x in owners.values()) if owners else None,
                     "soviet_controlled_cities":sum(x=="Soviet" for x in owners.values()) if owners else None,
                     "native_reload_verified":True})
    captures=[{"turn":x["turn"],"side":x["side"]} for x in state.get("captures",[])]
    owner=state["owner"]
    findings=["Final verified Moscow owner: "+owner+".",
              ("German forces achieved the final Moscow objective." if owner=="German" else "German forces did not hold Moscow at the final checkpoint."),
              "Native dice receipts are observed outcomes, not a luck-versus-strategy causal analysis."]
    hypotheses=(["Test whether earlier supported advances and concentrating on the Moscow objective improve German results.",
                 "Compare defensive ring and garrison retention against a baseline using repeated games."]
                if owner=="Soviet" else ["Test whether a stronger Soviet defensive ring or earlier concentration near Moscow improves results."])
    return {"campaign":run.name,"game":"Battle for Moscow","winner":owner,"verified_turns":7,
            "final_sha256":sha,"turns":rows,"totals":dict(totals),"native_result_histogram":dict(sorted(outcomes.items())),
            "observed_die_histogram":dict(sorted(dice.items())),"observed_roll_receipts":sum(dice.values()),
            "planned_attack_counts":dict(selected),"planned_attack_odds_histogram":dict(odds),
            "moscow_control_events":captures,"final_city_owners":state.get("city_owners",{}),
            "attempt_count":state.get("attempt_count"),"elapsed_seconds":state.get("elapsed_seconds"),
            "recovery_events":len(state.get("recovery_events",[])),
            "controller_sha256":state.get("controller_sha256"),"native_controller_sha256":state.get("native_controller_sha256"),
            "findings":findings,"hypotheses_to_test":hypotheses,
            "limits":"Planned-attack receipts are not necessarily executed attacks. No counterfactual or luck-adjusted strength estimate."}

def training_report(base,recovery,evidence,folder,run,availability):
    path,state=journal_for(run,recovery)
    facts=training_facts(base,run,state)
    journal_hash=base.digest(path)
    target=folder/(run.name+".json")
    require(not target.is_symlink(),"Unsafe training report path")
    if target.exists():
        old=recovery.read_json(target)
        require(old.get("schema")==TRAINING_SCHEMA and old.get("journal_sha256")==journal_hash and
                old.get("facts")==facts,"Existing after-action report conflicts with verified archive")
        report=old
    else:
        # Only summarize bounded verified facts; the advisory has no authority
        # to execute actions, select rules, or change strategies/controller code.
        compact={k:v for k,v in facts.items() if k not in ("final_sha256","controller_sha256","native_controller_sha256")}
        model=evaluate_with_ollama(compact,availability)
        require(base.digest(path)==journal_hash and validate_archive(base,run,state)==facts["final_sha256"],
                "Archive changed during evaluation")
        report={"schema":TRAINING_SCHEMA,"created_utc":now(),"journal_sha256":journal_hash,"facts":facts,"local_ai":model}
        record(target,report)
    evidence.say("AFTER-ACTION VERIFIED: "+run.name+"; winner="+facts["winner"]+"; turns=7; native rolls="+
                 str(facts["totals"]["native_rolls"])+"; observed dice receipts="+str(facts["observed_roll_receipts"])+
                 "; Ollama="+report["local_ai"]["status"]+"; report SHA-256="+base.digest(target))
    return {"campaign":run.name,"winner":facts["winner"],"verified_turns":7,"final_sha256":facts["final_sha256"],
            "report_sha256":base.digest(target),"local_ai":report["local_ai"]["status"],
            "native_rolls":facts["totals"]["native_rolls"],"elapsed_seconds":facts["elapsed_seconds"]}

def strategy_cohort(args,base,recovery,first,last,native_sha,complete_required):
    folder=training_dir(args.root)
    receipts={}
    for d in sorted(folder.iterdir()):
        path=d/"batch.json"
        if d.is_dir() and not d.is_symlink() and d.name.startswith("batch-") and path.is_file() and not path.is_symlink():
            batch=recovery.read_json(path)
            for receipt in batch.get("completed",[]):
                n=campaign_number(receipt["campaign"])
                if n is not None and first<=n<=last:
                    require(n not in receipts,"Duplicate cohort receipt")
                    receipts[n]=receipt
    if complete_required:require(set(receipts)==set(range(first,last+1)),"Baseline cohort incomplete")
    require(sorted(receipts)==list(range(first,first+len(receipts))),"Cohort receipts have gaps")
    rows=[]
    for n,receipt in sorted(receipts.items()):
        name=receipt["campaign"];run=args.root/"Campaigns"/name
        path,state=journal_for(run,recovery);target=folder/(name+".json")
        require(target.is_file() and not target.is_symlink() and base.digest(target)==receipt["report_sha256"],"Baseline report integrity differs")
        report=recovery.read_json(target)
        f=training_facts(base,run,state)
        require(report["facts"]==f and report["journal_sha256"]==base.digest(path) and f["final_sha256"]==receipt["final_sha256"] and
                f["native_controller_sha256"]==native_sha and (not complete_required or report["local_ai"]["status"]=="completed") and f["winner"]==receipt["winner"],
                "Baseline verified evidence differs")
        german_moves=[];german_attacks=[];objective=[];german_passes=[];german_objective_odds=[]
        for i in range(1,8):
            txt=(source_for(run,i).parent/"report.txt").read_text(encoding="utf-8")
            german_moves.append(sum(1 for line in txt.splitlines() if line.startswith("STRATEGY MOVE: German ")))
            attacks=re.findall(r"^STRATEGY ATTACK: German combat target=(\d+) odds=(\d+) score=-?\d+ attackers=\d+$",txt,re.M)
            german_attacks.append(len(attacks))
            objective.append(sum(h=="1103" for h,o in attacks))
            german_objective_odds.extend(int(o) for h,o in attacks if h=="1103")
            german_passes.append(sum(1 for line in txt.splitlines() if line.startswith("OPTIONAL PASS: no beneficial legal movement in German ")))
        rows.append({"n":campaign_number(name),"winner":f["winner"],"moscow_control":"".join("G" if t["moscow_owner"]=="German" else "S" for t in f["turns"]),
                     "cities":[t["german_controlled_cities"] for t in f["turns"]],"german_moves":german_moves,"german_attacks":german_attacks,
                     "moscow_attacks":objective,"moscow_attack_odds":german_objective_odds,"german_movement_passes":german_passes,
                     "rolls":f["totals"]["native_rolls"],"captures":f["moscow_control_events"],"local_ai":report["local_ai"]["status"]})
    return rows


def strategy_metrics(rows):
    first=[next((i for i,count in enumerate(r["moscow_attacks"],1) if count),None) for r in rows]
    captures=[next((c["turn"] for c in r["captures"] if c["side"]=="German"),None) for r in rows]
    return {"games":len(rows),"german_wins":sum(r["winner"]=="German" for r in rows),
            "games_with_objective_attack":sum(x is not None for x in first),
            "games_with_objective_attack_by_turn_5":sum(x is not None and x<=5 for x in first),
            "first_attack_turns":first,"first_german_capture_turns":captures,
            "german_moves_by_turn":[sum(r["german_moves"][i] for r in rows) for i in range(7)],
            "german_attacks_by_turn":[sum(r["german_attacks"][i] for r in rows) for i in range(7)],
            "objective_attacks_by_turn":[sum(r["moscow_attacks"][i] for r in rows) for i in range(7)],
            "native_rolls":sum(r["rolls"] for r in rows),
            "local_ai_completed":sum(r["local_ai"]=="completed" for r in rows)}

def strategy_comparison(args,evidence,base,recovery):
    baseline=strategy_cohort(args,base,recovery,12,21,BASELINE_NATIVE_SHA,True)
    candidate=strategy_cohort(args,base,recovery,TRIAL_FIRST,TRIAL_LAST,JAR_SHA,False)
    result={"baseline":strategy_metrics(baseline),"candidate":strategy_metrics(candidate),
            "trial_status":"complete_pending_review" if len(candidate)==10 else "incomplete",
            "policy":"G2 supported objective tempo; Soviet policy unchanged",
            "limits":"Independent native dice; small unpaired samples; descriptive comparison only. Not automatically promoted."}
    evidence.say("STRATEGY TRIAL COMPARISON: "+json.dumps(result,separators=(",",":")))
    return result

def training_inspection(args,evidence,base,recovery):
    folder=training_dir(args.root)
    if not folder.exists():
        evidence.say("TRAINING STATUS: no reports yet")
    else:
        reports=[];batches=[]
        for p in sorted(folder.iterdir()):
            require(not p.is_symlink(),"Unsafe training artifact")
            if p.suffix==".json" and campaign_number(p.stem) is not None:
                report=recovery.read_json(p);f=report["facts"]
                require(f["campaign"]==p.stem and report["schema"]==TRAINING_SCHEMA,"Invalid training report")
                reports.append({"campaign":p.stem,"winner":f["winner"],"turns":f["verified_turns"],"native_rolls":f["totals"]["native_rolls"],"local_ai":report["local_ai"]["status"],"sha256":base.digest(p)})
            if p.is_dir() and p.name.startswith("batch-"):
                j=p/"batch.json"
                if j.is_file() and not j.is_symlink():batches.append(recovery.read_json(j))
        evidence.say("TRAINING STATUS: "+json.dumps({"reports":len(reports),"wins":dict(Counter(r["winner"] for r in reports)),
                     "local_ai_completed":sum(r["local_ai"]=="completed" for r in reports),"recent_reports":reports[-2:],
                     "last_batch":batches[-1] if batches else None},sort_keys=True))
    evidence.say("LOCAL OLLAMA STATUS: "+json.dumps(ollama_status(),sort_keys=True))

def execute_trial028(args,evidence,base,recovery,anchor,anchor_sha,proof):
    if args.inspect_only:
        status=execute_one(args,evidence,base,recovery,anchor,anchor_sha,proof)
        if status==0:
            training_inspection(args,evidence,base,recovery)
            strategy_comparison(args,evidence,base,recovery)
        return status
    require(args.approved_remote_resume,"Training requires explicit authorized resume")
    root=args.root;parent=root/"Campaigns"
    # Check the exact prior verification before writing reports or playing.
    verify_old_game(base,evidence.tests)
    (run,path,state),archives,fresh=select_run(base,parent,recovery)
    limit=training_limit(run,fresh,archives)
    if not fresh:require(state.get("native_controller_sha256")==JAR_SHA and state.get("controller_sha256")==base.digest(Path(__file__).resolve()),"Pending trial game uses different policy or driver")
    strategy_cohort(args,base,recovery,12,21,BASELINE_NATIVE_SHA,True)
    folder=training_dir(root,True)
    availability=ollama_status()
    evidence.say("LOCAL OLLAMA STATUS: "+json.dumps(availability,sort_keys=True))
    # Preserve old single-campaign recovery semantics; never chain a fresh game
    # to a resumed/paused campaign in the same invocation.
    require(availability["status"]=="available","G2 trial requires available local evaluator")
    batch=Path(tempfile.mkdtemp(prefix="batch-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-",dir=folder))
    ledger=batch/"batch.json"
    batch_state={"schema":TRAINING_SCHEMA,"batch_id":batch.name,"created_utc":now(),"limit":limit,"status":"running","completed":[],"prior_verified":len(archives)}
    record(ledger,batch_state)
    evidence.say("TRAINING BATCH START: "+batch.name+"; max games="+str(limit))
    try:
        # Backfill prior verified campaigns with missing reports, but do not
        # spend local model time on old campaigns on the first live batch.
        for name in archives:
            training_report(base,recovery,evidence,folder,parent/name,{"status":"historical_facts_only","model":TRAINING_MODEL})
        for index in range(limit):
            stop=folder/"STOP_AFTER_GAME"
            require(not stop.is_symlink(),"Unsafe training stop marker")
            if stop.exists():
                record(ledger,batch_state,status="stopped_at_boundary")
                evidence.say("TRAINING STOPPED: requested at safe campaign boundary")
                break
            (expected,_,_),previous,is_fresh=select_run(base,parent,recovery)
            if index>0:require(is_fresh,"Pending game found; no next training game")
            require(expected.name==campaign_name(campaign_number(run.name)+index) and campaign_number(expected.name)<=TRIAL_LAST,"G2 campaign sequence changed")
            require(expected==run if index==0 else True,"Campaign selection changed")
            record(ledger,batch_state,current_campaign=expected.name)
            rc=execute_one(args,evidence,base,recovery,anchor,anchor_sha,proof)
            if rc!=0:
                record(ledger,batch_state,status="stopped",return_code=rc)
                return rc
            jp,finished=journal_for(expected,recovery)
            if finished.get("status")!="passed":
                record(ledger,batch_state,status="paused")
                evidence.say("TRAINING PAUSED: existing incomplete campaign; no additional game")
                return 0
            verify_archives(base,parent,recovery,previous)
            receipt=training_report(base,recovery,evidence,folder,expected,availability)
            require(receipt["campaign"] not in {r["campaign"] for r in batch_state["completed"]},"Duplicate training result")
            batch_state["completed"].append(receipt)
            record(ledger,batch_state,current_campaign=None)
            evidence.say("TRAINING PROGRESS: "+str(index+1)+"/"+str(limit)+"; "+expected.name+"; winner="+receipt["winner"])
        if batch_state["status"]=="running":record(ledger,batch_state,status="completed",completed_utc=now())
        evidence.record(training_batch=batch.name,training_status=batch_state["status"],training_completed=batch_state["completed"])
        evidence.say("TRAINING BATCH RECEIPT: "+json.dumps(batch_state,sort_keys=True))
        evidence.say("TRAINING REPORT DIRECTORY: "+str(folder))
        strategy_comparison(args,evidence,base,recovery)
        return 0
    except BaseException as exc:
        record(ledger,batch_state,status="stopped",error=type(exc).__name__)
        evidence.say("TRAINING BATCH STOPPED: "+batch.name+"; completed="+str(len(batch_state["completed"])))
        raise


# Night 3: isolated simulation benchmark, never native gameplay.
SIM_FIXTURE_SHA='5f4a41d5dd532d7d4796d43371b2ee0c3204ea6747e073a3eca95f6298b1fb53'
SIM_FIXTURE_B64=(
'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'
'rSrg2oU8YmZd/FMDP8SfkVY2aKNWzqiA/m5D0NGE2Y7/yMBf4C9Z1FzP+ZpO078N5dKeWRpor0Qyrup6Bd7AjzX8tYGf4G/YkMxD'
'jTyRd1fl3CuqF8a4EMeCvzNwCH9Pf68uyFhbMm06bMKmSv0b+EcD/4R/9gyQyMWt+RiYdTMfu58azBSt9FP8q4Z/M/DvqhUIzwVh'
'XrKdjlTW8lo1Hf/J7BBT1fm/DfwMb6p+KZNKUtXrCqn6hrl7yoXeMvC250JDdiphOTpOkfag58EXNjYl6v0PxkpaxJAiKfZA2WW4'
'08Lm48wnU6CnCKDCKJJSQ8pEo1lHzX1Wu52mgXYn3RGu2PalXXrn+MIF/f/FTkHhivEjeoeEDKmg0lA+lEwnOpNO1p3dN05ZXxfO'
'iYt9vdcPsnClGKAMXKkyZImE2dv7WWeAaSSvTPfOb4FfsUjLUsEqP4N12s52Oxu399/cmnPttD1q57I3NzZuZN6UswxZLiuUy1lu'
'LiPYNK+pCqaW2UTPVrU756QbL+JILucYcq7qdDQ1qifNlCK42pCYnMdskkmZFPy+09XkBXg4M7OeeVYn/xdw6mhv3d7b2rW1J9bf'
'uqtjS6xtR2vfllj/ttb6pks3NisRLjRkrayjzrzW1uuxfgkiZ+R6uqxn59O5s7s7NrCzryfWy1a3Y0uzLrXT3uUE2HWpJy9Dyi11'
'aRDEVJ6uD4DsnBu3R636pGqRnZznprpcRP/t6rmmo32AAnb1DHT09e3sHeja0UMKFzM9pU3VNsdUk6ISxqWGbJTL2AmrJsxkK6CK'
'xnx9E+cE4Qy7youTWIIBMKjSpRUbMtntxkaT2Swl1KWFWa9PqfNKQzYL59SSlKkCq/9/q80CCVKXVnLUY8dUM2YlGpRgMW8ojVkH'
'LCee5BitWGk3ZIt0UNBs2sxkR2yys/OXYqcA7XkiZSsN2edxE9vb1Rtjj8tpqke6DLlGrvUKUco2OSkuL1zZd+myXdVwMpH2WN9h'
'SK9cx1gLGmVVPebnZqZy+jma5zsNPWY06c7ymZ0cf9paBwa6O2J9Hf07uwf4tdN3yt0km/aVq8se8txvjlEuf76JpW2XyxxVrMsN'
'POzzt/eb2cAcMXd/koOv3Ei3YoJNjiUTHENjPjMxnxlX3b6ZfPZ7Ei/gVyb9aosucRXJtnoZxaux/Y6dHg4wNvh86cLQLXVHkg4x'
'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'
'ieRPJBLMhP43wWr6XAlVsAo20jhOo9fDGrgDLoczsBa+CNXwc6jBV0EtmW0dPgg+/BH48XewjvJuvbIJ1is6NCinYYMyARuVb8Mm'
'5cew2VYOW2wtsNXWC9tst8J22xuh0fZVaLI9CTvsCDvtq2CXfS9cYe+B3fYgNNvfDVfa74IWGZpvB88U/J5/Xp+MvVRF7JF/p1Rl'
'vhwcAHgW6lQ8TJWFzFHNy3fjP8E1RTTPKQ4mxzhAAyofLoL/Gf4BM608thufYUR78CLUP82/2D61G5+Gl8jnM/AOCUPDrLhP3ZBV'
'ma0GJVlM1pIFsznADffllCq7CGDxcwHYSQDU2lkA2y2AhZRV/sLpvmIc/+m4y9LufTlFbb2UogOU+buR0FC/aKHZZaFZQufGSNzz'
'a1OB1F4MV20Kl1fiok7UwhWyqth9dTLS/6t2ukPK+nJdnYz8XMiljwm+ehKfscF5BS13OFXk3Gp5rgrKv6BVnryimPRWF5BeNQFU'
'pkldb5G6OEWqI5vUXOi1BL0yDd1pQfuLMjo/w9+9Rdi5PCXGOsnMKmV1mpkk9tLaOqs+yyOnggrbKolvjXI5PSPUtXTR2lqlWqmT'
'I7+yjv5PrjUom6zR5vRoW3rUlB7tUprl6EqlRdlnrbUp7daoIz3qpFEv/zCd2pFhuKgco17mNvioci0sVuYr1yk3ULV4iubH6XkH'
'PTVa76N9QacLD9Nch8XYQ/v66XkcJ5QBep6m5yAVxY/R06D5X3FAudFZopxQhhQTvP8GUEsDBBQAAAAIANIenl0wYDla5gIAAFUG'
'AAArAAAAYXRoZW5hL2NhbXBhaWduL01vbnRlQ2FybG9UZXN0JFNhbXBsZS5jbGFzc41VW1PTUBD+TmmbUoO9QKUgF0XQNihFvBtE'
'pQXpTMELDA/6dNqeaQNtUpMU9T85o8zYcYYHf4A/ynGTFCjTDNOHkz3ZfOfbb8/utn//nfwB8BpvoghgSEJQRghhhvgBP+K5Btdr'
'uQ+iYphVhvCqpmv2GsNQJrs/jAiGJURlXIHMsMDtutB5rsKbLa7V9Ny2odsiz82GsScse36X/A1BHFWtRu8MydJ5gF3b1PSa6lBe'
'lRFDnCFUNfkXi4EVHW9SxijGGCSLpOhVx19w/NdkjDv+SJN/3TBNw0xSLhMyJnGdnLbhETOomdJA+tRsvyqHclrGDGaJss6tet6o'
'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'
'SR5omGCvyFcsVMzVNrumrmwq9p7V4qfqvATlzc9kB38+6exjAsy9wqmOeMwvdf4V/xoqjaOHaeOrRrU8Cc5vdf4d/x7OEU62DsRT'
'Q9bJ1k4X/5FpweZYJBwc8g6O+nJkyCsiAAS8y/3LXfxnJIgtZjASlpZMqZNzJsMbCiMB+is2KpSl0PhvEwr7LUY0FBtw87P8DwkG'
'/5RCdZNA/b/43xo/r/MLUvGNv3kZSlqHbK6oEY11hwdMGfuizi/xy1gApExZPmhHrhaQev1ul0J9OTNXr8cGU0AAJLrPKZuu7MoB'
'DBqMh6yK3O5rkuux1yhNVy45d3dt7drd2NUcCAi5G+Q06Lz08a3WH7cqUjM1VayrWaokd4JmSdhu3a3YjB45E/K1VLUI6Wxdlak5'
'aB4wDsihawvaNVWeJ2ubeP9W2WWdUYkA50j5/Ddn41NPmXLj4VZz1XzoTC2YdMiTQwCw2OZSKLmqNieQfoaAa1FsHth542Fr/+Qo'
'IpI7SevNXBqp8xHFVSVTQ5458yV7+TInmecCXV2ofNBMKtbYYwGembl1muObdky1rhbLmIKolNYROcZTqKtKMjqqGcP7GgCmqkWF'
'rFBKbZ5e0ldX9wJNVJ2uVqiL5EQrZSRSU5L/nGeSS9XrapVaDTvKKJJpzRmq0bw3l6NpaAkp5ddVg7pYjhMNKb62n/Vkk+aaGvzH'
'QC3Q2eBWl6hLNbVOV42qCQXMtMSwWTOEz7ozoSQmzFMaWVdzvLJqQNS0Xlcb1EY5nTXlXNLl2xTAn6pNNuIb7hKCy3TVplAPOpOW'
'yTNd4stjb5sCUxeW12UaCuAgnfAZ9rvUa1DrdMBsEmY8gV0KhlHIeC0+mDN7Jyv0XbrqVuL5cNPWRCKGwM4tzksP9rR/89lPvOhS'
'O5hqUL9gRDJjQRLEgSlJca9sMJKmVAzxVc7KCvhfapeurlBXQo8xOQEvGz0e3owF5Y6HC9RutUdThq56VHACQraJkwo6bens7B4t'
'7cd1NbgUuo+0d3Z0t3qbG7e0dXqbWjuaN7Y3brnM7w0ljP3JtYtCCPZxOUcK7R5tSZrBWDSE16UX9WbodsfNxO5MM1qX9Xqhht3A'
'8N29iczhydBuU7SCzpW93uBoJrE7m9/tHptyRa9XNnpt3bK6+uV1dWsy2gZFv1G3sn7touSiqCi8T1f9VnZn8Ueepa7S1V4Fw9f2'
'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'
'BQzO0+q9mqoFFZUwmN2EsNOY7z/j2jSN7i1isxXEDVnihR7xLBB3NvoKg20x6RaQNk5CWjY16WaQNmnNHmmdt2fVNKrVILtvLEEx'
'm8q0hY6dL9Ja8LyYKrSN6FusLdGWO2/naxdqK72+Nu1i72119m2t97ZOW49/W8GjF8Vuq7ZN206na2drl2k76XTqR3sXnrfy88gW'
'DSRvu7Q9aD+G5+VoP4F5V9DpPA2UV+K5Hv1X4WmhfTX47AVdb4WhhTVL66fg/wBQSwMEFAAAAAgA0R6eXeuJ/CvUAAAAQAEAADQA'
'AABhdGhlbmEvY2FtcGFpZ24vVW5jb21tb25NZWNoYW5pY3NUZXN0JFRocm93aW5nLmNsYXNzjU+7TsNAEJxNgs+YAEHpqEGCJv4G'
'hECkgBQE+uO0si+y9yLfBfg2inwAH4XYIBGaFGyxM6PZ5+fXxxrAFU4MeoSJTTWLLZ1tl9ZXUj6JC20b5J5dbcW7OOeYzuZ1F968'
'VAYDwmhhX23ZWKnK2cuCXSL0u5Vovrh8JhQ3746XyQeJBvuE8V/51tGqx7DqHN/6hgmnO7dONo2E/EH5XYjJ4Ihw/q+DCcOpCHfX'
'jY2Row75/SAD9FBsgvSXPWSqjaqBYq5OobyHAwx/8BDHioV6pHyU5d9QSwMEFAAAAAgA0R6eXSjCtgpUHQAA9UUAACsAAABhdGhl'
'bmEvY2FtcGFpZ24vVW5jb21tb25NZWNoYW5pY3NUZXN0LmNsYXNzzVsJfBTl2X+edzeZyWaAsOHIgNpFooaQEJBDTTwIECQ2AUoQ'
'BBXd7E6Slc3uugcQe9hDa61t7V3BetSjWGsPBZcQWm2rPWztZW9ta+/T2tO22irf/5mZvZJNCH7t7/t+YXfnfed9n/t8Z/jySyMP'
'EVG7x+cjRR6NvAZVUCVTzRXBXcGWaDDW37Kh9worlGaqPDsSi6TPZfI0LNhSRTpVaeQzqJoMplOC6QErFmwJBQcTwUh/rOXCWCg+'
'OBiPdVuhgWAsEkpttlKA4Y3E5OfUrgJ4mUlmBq1YuqUzfxlMR+KxtiqaKkimMZ0wGn5HuN9aHUxZAraappNfo1qDZgjpiyZFS/3m'
'gWR8dyTWD36SmZhGs5heUaCqMxq1+oPRHlBidewJWQkhSKM6prrCovZUykrKjY5kMp70Q5BzDJpLJzDNHgzutFbHY6FgemskPYCr'
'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'
'1PJWuVOYqKmqqZIlMxrNGXkqZpuzxVdmO74CaMXOUudZYc40zTrbhO6g08yZM80cNLMuf+36xjUmrP1bpeBN03T1M0euHjDn4G+W'
'I8osb/tinuNLwfERvmxbCQPBLIey3HeI++VWLQ/gKstXFOQUE/2Y/uuPcGKbDbZou6OfikOcrOVMlnfnKZlrzs2RMMyv3kvzMC7d'
'JjeuLnKHN9poDvI1RZ52HeYWDvP1tXxjlt9Vy+/LqewDUFkhLN9Ljfg+CWHzFQjN82g5nUyraD7toHpK0in0Dcw+TaexogaeRgt4'
'JTVyNy3k65BibqJm3k+L+DvUwi/QEhWg09UZtFRtp2UqQ8uRpFaoI3SWeopa1W+oTT1HZyOan+OpofM8C2ml5zJq99xAqzwP0WrP'
'92iN53nq8LbQ+d6ttM4bpE7v++kC7730Su8IdXkfoW47XfyV6o5ShnwaJex/8zRqtiP/AfviMY0eR+h+gbYfpQGaMsEquVbv0nhY'
'I2Sblfxv6sC9lfyi/A8nubWSX6IhdxUdXcl1smYXJlYiF72N5kwStj3pAHFB2StLdtkUt7xIS3OYlwkuy770ryzJ+nLK5iSkigdQ'
'LKB48C5vrKzlvXZGquWbnZRk+6G3uchWbxFn8xZN3JbPSlouKzUdpDdm+UPNdv0wwneNLR9aK00g2w+7B6osf6SW7xPbqzjIH9fv'
'zNve/Zhr1F4uUTn0B8qhL6ZYMzWXYlNzfUeXZOemKeSHYT64l+rMqiwf2kc1Mr5aL7jIp4R0rZT0h+w5UwfRkmCy/Jlh/lyWv1jw'
'6a9ghdAgKRHxyH/jYf6qh7bK2m9gnOVv7aNVTY2mzyGyGhmq2qFOYFaPCWTD/O0sf68A/6mco/7Ijq21/PSxpPhTEZq3MP65jCsK'
'41+Or3o9R6MrP6MkfyA9V5uGyNgm8te2YswpI/z70arhZ5BM3bXm1Cw/K19/seNyQd5/F9likTl1hP8pieVfSCymUSDVVdw0W0rO'
'17Qsv4hQn8+zrTVH+JltyNQ1CJ5e7yHFyKwCc/qIQqlXqyoAU8SnUBJsbKpVVSjx8FONIs9hucbRC5KtyzMSnTlF8M6QKVs7akpO'
'O0hmfrNW2LLxzjBnStAWvGCyIs+bmia8YaWsGFHThZIZwl2R2NWsvNhdGmZJnLdpmC1XSHPiVapO8KsTFGCcZKcdIJ5tk2ivKiWw'
'MBXIW5Q6udKWTJ05CxvrRtQpQs+pOck0lGSAO6gB3xsRTF5FrbQJVz0o3jfTG+hCeh9toa/TVnqGLkIG2MZ1tJ3Ppot5I13CSbqU'
'r6Ud/B66jG+ly/kJ6uWnKMR/o7BaTpbqoj51MfWr62hA3UcR9WnaqZ6lKLqgQc90innmUNzTQAlPJ13p2UFJz1so5bmZ0p5HKeN5'
'mnZ559Bu70La411GQ3bkf4SmHUVlr5XGXTu4or0iCdd35wOvHTcDEs13aPSwHbRfoIqj9ARNK7u/KGI/nAvUfRo/I3CP0pM067h2'
'2TOPyEVhwSMCqiiSV6n3qPe63eHzmNPw+5pa1ej5tGoaVou6FlYOq9MPqzMUdS+sVW321foj6pxtjZ7TD6nzpN8wvbVqZVatyqq1'
'Tdh2wbDqusj0ZtXG/WQinDtXBkJ2hVmZVReaFQ8316ptWHnxsLp0a1PziAoSDStrq2dY7bwfHWQTUv8Fqoe6YAqb8esYyBy0Q0Sv'
'pgAapsvptRSl19Fuuhozr7cV0yYd3AVUoan35aSU0NQ56NFUz1GYVeWoG5i27+nPA0FeIDU+OflyBVLvNrRG48JhFZevFI/uzl5X'
'snev2ufunY85abWrGyG3ahTAz24d3ZvvLtl6s/qgu3UxqJV+sc7eKn7X1JwLM+XgpErg3FKWBH66LAmDJVtvPR7qIyVbb1O3u93u'
'IDaK0NYtzKpdSFyNSEV7qW1hLhB776JF9sA+HcjPhq89rK7y0Ih6HYK6ulrRXjeo3ZcPEQ7e/txRxL9o7UoG6g+pO1zU80nZS6ob'
'UWojAQHzfaOo7seGO9VdYzYcpEtr1ZtQoo7esBUb7j6eDT3Y8GG13xVkwN2gN/qvz6prx0ixrUSK96iP5Pc5UtQbF9ZUouEava+5'
'ZN+96qP5AyHlHgghizWWEcAM8ipHpB9TH3dA0HT1CVy9m2rUz7H2k+q35FEPqAMqa48P2d+H7dkj6lP4yPhhd/xZfJz1j2K9c/XF'
'/NWX1VfddV931x1RT+SvvpO/+r579ZT6IT7O3qfVz9SfQNcVNIWmo+T8c6VOB9Rf1N+oDhn/OdTxOsLZc+rvGP9R9al/YM271D/V'
'C1THw/j9F+aPYse/qU69iHVHMZ+g52DWdfyM+ouHqc6jVJ/HW6l7KjyaB2Xs/wBQSwECFAMUAAAACADSHp5dTuJdFUkAAABIAAAA'
'FAAAAAAAAAAAAAAAgAEAAAAATUVUQS1JTkYvTUFOSUZFU1QuTUZQSwECFAMUAAAACADRHp5d+BZycdQBAAAHAwAAJwAAAAAAAAAA'
'AAAApIF7AAAAVkFTU0FML2J1aWxkL0dhbWVNb2R1bGUkTW9ja1ByZWZzLmNsYXNzUEsBAhQDFAAAAAgA0R6eXZASi05JGQAAujIA'
'AB0AAAAAAAAAAAAAAKSBlAIAAFZBU1NBTC9idWlsZC9HYW1lTW9kdWxlLmNsYXNzUEsBAhQDFAAAAAgA0R6eXQfS8gX7AgAA9wYA'
'ACkAAAAAAAAAAAAAAKSBGBwAAFZBU1NBTC9idWlsZC9tb2R1bGUvR2FtZVN0YXRlJFNhdmVkLmNsYXNzUEsBAhQDFAAAAAgA0R6e'
'XXXm+37cCQAAjBMAACMAAAAAAAAAAAAAAKSBWh8AAFZBU1NBTC9idWlsZC9tb2R1bGUvR2FtZVN0YXRlLmNsYXNzUEsBAhQDFAAA'
'AAgA0h6eXa/EzwGaAwAAKQcAACoAAAAAAAAAAAAAAKSBdykAAFZBU1NBTC9idWlsZC9tb2R1bGUvR2xvYmFsS2V5Q29tbWFuZC5j'
'bGFzc1BLAQIUAxQAAAAIANEenl0AVcHUTwQAAOEHAAAdAAAAAAAAAAAAAACkgVktAABWQVNTQUwvYnVpbGQvbW9kdWxlL01hcC5j'
'bGFzc1BLAQIUAxQAAAAIANIenl00GLhSEAMAAD8GAAArAAAAAAAAAAAAAACkgeMxAABWQVNTQUwvYnVpbGQvbW9kdWxlL011bHRp'
'QWN0aW9uQnV0dG9uLmNsYXNzUEsBAhQDFAAAAAgA0R6eXZUZBWJfBwAAKA8AACoAAAAAAAAAAAAAAKSBPDUAAFZBU1NBTC9idWls'
'ZC9tb2R1bGUvdHVybi9UdXJuVHJhY2tlci5jbGFzc1BLAQIUAxQAAAAIANEenl0PsUWApwAAAMsAAAAcAAAAAAAAAAAAAACkgeM8'
'AABWQVNTQUwvY29tbWFuZC9Db21tYW5kLmNsYXNzUEsBAhQDFAAAAAgA0R6eXcfdU9TFBQAAtAsAAB8AAAAAAAAAAAAAAKSBxD0A'
'AFZBU1NBTC9jb3VudGVycy9HYW1lUGllY2UuY2xhc3NQSwECFAMUAAAACADSHp5d/OT3kfMCAACVBQAAHwAAAAAAAAAAAAAApIHG'
'QwAAVkFTU0FML2NvdW50ZXJzL0tleUJ1ZmZlci5jbGFzc1BLAQIUAxQAAAAIANEenl0HhpGs7QAAAEABAAAbAAAAAAAAAAAAAACk'
'gfZGAABWQVNTQUwvY291bnRlcnMvU3RhY2suY2xhc3NQSwECFAMUAAAACADRHp5d8MpW270CAAA7BgAAMAAAAAAAAAAAAAAApIEc'
'SAAAYXRoZW5hL2NhbXBhaWduL0JhdHRsZVJlY292ZXJ5VGVzdCRBdHRlbXB0LmNsYXNzUEsBAhQDFAAAAAgA0R6eXfbCGuD/EAAA'
'ECUAACgAAAAAAAAAAAAAAKSBJ0sAAGF0aGVuYS9jYW1wYWlnbi9CYXR0bGVSZWNvdmVyeVRlc3QuY2xhc3NQSwECFAMUAAAACADR'
'Hp5d4T4fUxQWAACVMwAAIgAAAAAAAAAAAAAApIFsXAAAYXRoZW5hL2NhbXBhaWduL0VkZ2VDYXNlVGVzdC5jbGFzc1BLAQIUAxQA'
'AAAIANIenl0wYDla5gIAAFUGAAArAAAAAAAAAAAAAACkgcByAABhdGhlbmEvY2FtcGFpZ24vTW9udGVDYXJsb1Rlc3QkU2FtcGxl'
'LmNsYXNzUEsBAhQDFAAAAAgA0h6eXcD2YS1hHQAAODwAACQAAAAAAAAAAAAAAKSB73UAAGF0aGVuYS9jYW1wYWlnbi9Nb250ZUNh'
'cmxvVGVzdC5jbGFzc1BLAQIUAxQAAAAIANIenl0qV17QUAwAAAYcAAAhAAAAAAAAAAAAAACkgZKTAABhdGhlbmEvY2FtcGFpZ24v'
'T3V0Y29tZVRlc3QuY2xhc3NQSwECFAMUAAAACADRHp5dJPTcNDQXAAAQNgAAIgAAAAAAAAAAAAAApIEhoAAAYXRoZW5hL2NhbXBh'
'aWduL1N0cmF0ZWd5VGVzdC5jbGFzc1BLAQIUAxQAAAAIANEenl3rifwr1AAAAEABAAA0AAAAAAAAAAAAAACkgZW3AABhdGhlbmEv'
'Y2FtcGFpZ24vVW5jb21tb25NZWNoYW5pY3NUZXN0JFRocm93aW5nLmNsYXNzUEsBAhQDFAAAAAgA0R6eXSjCtgpUHQAA9UUAACsA'
'AAAAAAAAAAAAAKSBu7gAAGF0aGVuYS9jYW1wYWlnbi9VbmNvbW1vbk1lY2hhbmljc1Rlc3QuY2xhc3NQSwUGAAAAABYAFgAUBwAA'
'WNYAAAAA'
)

def simulation_benchmark(root,folder,java,jar):
    import base64
    module=root/"Modules/BattleForMoscowGDW-1.3.0.vmod"
    for path,expected in ((module,MODULE_SHA),(jar,JAR_SHA)):
        require(path.is_file() and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest()==expected,
                "Pinned simulation input does not match verified file")
    require(folder.is_dir() and not folder.is_symlink(),"Unsafe benchmark evidence directory")
    blob=base64.b64decode(SIM_FIXTURE_B64,validate=True)
    require(hashlib.sha256(blob).hexdigest()==SIM_FIXTURE_SHA,"Benchmark fixture signature payload hash differs")
    fixture=folder/"AthenaSimulationFixture.jar"
    with fixture.open("xb") as f:f.write(blob)
    # Explicit isolated JVM, bounded heap and runtime. NEVER attach to Player.
    # Exclude environment options that could silently instrument another process.
    env={k:v for k,v in os.environ.items() if k not in {"JAVA_TOOL_OPTIONS","_JAVA_OPTIONS","JDK_JAVA_OPTIONS","CLASSPATH"}}
    cmd=[str(java),"-Xms64m","-Xmx512m","-Djava.awt.headless=true","-javaagent:"+str(fixture),"-cp",
         os.pathsep.join((str(jar),str(fixture))),"athena.campaign.MonteCarloTest",str(module)]
    result=subprocess.run(cmd,cwd=folder,capture_output=True,text=True,timeout=180,env=env)
    (folder/"simulation-benchmark.txt").write_text(result.stdout+result.stderr)
    require(result.returncode==0,"Isolated benchmark failed; native controller unchanged")
    lines=result.stdout.splitlines()
    require(any(x.startswith("SIMULATION FIXTURES PASS: 30 odds/die controller resolutions, 1:1 policy gate, 18 seeded board transitions; replay SHA-256=5ae7a45ad85236ef39ec8fa84aeb5a319728dd0ee33de355dc99ed6940e613d0") for x in lines),"Isolated controller outcome/replay digest mismatch")
    require(any(x.startswith("MONTE CARLO BENCHMARK: draws=600000 repeated_draws=600000 ") and x.endswith("sample_sha256=b0f97591cd5e2b40844e4bace9ced0a12abcb1012066120f0f9e5443bdef8003") for x in lines),"Seeded benchmark digest mismatch")
    return lines

def execute(args,evidence,base,recovery,anchor,anchor_sha,proof):
    if args.inspect_only:
        return execute_trial028(args,evidence,base,recovery,anchor,anchor_sha,proof)
    require(args.approved_remote_resume,"Explicit authorized benchmark command required")
    verify_old_game(base,evidence.tests)
    parent=args.root/"Campaigns"
    (run,_,_),archives,fresh=select_run(base,parent,recovery)
    require(fresh and run.name==campaign_name(32) and set(archives)=={campaign_name(i) for i in range(1,32)},
            "Night 3 benchmark requires all 31 archived games; do not start/replay a campaign")
    jar=Path(__file__).resolve().parent/"AthenaNextTurn.jar"
    lines=simulation_benchmark(args.root,evidence.folder,base.java_home()/"bin/java",jar)
    verify_archives(base,parent,recovery,archives)
    require(not run.exists(),"Unexpected new campaign directory")
    for line in lines:evidence.say(line)
    evidence.say("NIGHT 3 VERIFIED: 31 prior campaigns and native policy unchanged; zero actual VASSAL games launched; benchmark only.")
    return 0
