#!/usr/bin/env python3
"""Install seven fixed Athena maintenance commands; no scheduled/game action."""
import argparse, datetime, hashlib, json, os, platform, shlex, sys, tempfile
from pathlib import Path

ROOT=Path("/Volumes/Athena Storage/Games/VASSAL/AthenaBridge/Remote")
EXPECTED={"athena_play.py":"597c6633fe76a4a168276039d40692ac7cc43d1966ab65cf4e8e99a7fa9f627e",
          "athena_recovery.py":"bcd5545e3f506c2558ee81348aa8b2cbb8222a90eea9316e1271fc0dd1e4ca98"}
COMMANDS=[
 ("Athena Startup Check","startup-check",False),
 ("Athena Resolve Startup","resolve-startup",True),
 ("Athena Ollama Health","ollama-health",False),
 ("Athena Retry Evaluation","retry-evaluation",True),
 ("Athena Resume Training","resume-training",True),
 ("Athena Scheduler Status","scheduler-status",False),
 ("Athena Crash Report","crash-report",False),
]
def need(condition,message):
    if not condition:raise RuntimeError(message)
def install():
    need(platform.system()=="Darwin" and Path.home()==Path("/Users/athena"),"Run on Athena's macOS account")
    for name,sha in EXPECTED.items():
        p=ROOT/name
        need(p.is_file() and not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==sha,"Signed maintenance release not yet installed: "+name)
    cfg=Path.home()/".TRIGGERcmdData/commands.json"
    need(cfg.is_file() and not cfg.is_symlink() and not cfg.parent.is_symlink(),"TRIGGERcmd configuration missing/unsafe")
    old=cfg.read_bytes()
    commands=json.loads(old)
    need(isinstance(commands,list) and all(isinstance(x,dict) for x in commands),"Unexpected command configuration")
    index={x.get("trigger"):x for x in commands}
    need(len(index)==len(commands),"Duplicate existing command names")
    template=index.get("Athena Inspect")
    need(isinstance(template,dict) and template.get("ground") in ("foreground","background"),"Existing Athena Inspect feedback template unavailable")
    added=[]
    for label,action,approved in COMMANDS:
        fixed=[sys.executable,str(ROOT/"athena_recovery.py"),"--maintenance-action",action]
        if approved:fixed.append("--approved-maintenance")
        command=" ".join(shlex.quote(x) for x in fixed)
        entry={"trigger":label,"command":command,"ground":"foreground","voice":"","allowParams":"false","reply":"{{result}}"}
        if isinstance(template.get("allowParams"),bool):entry["allowParams"]=False
        if "returnOutput" in template:entry["returnOutput"]=template["returnOutput"]
        if "voiceReply" in template:entry["voiceReply"]=""
        if label in index:
            need(index[label]==entry,"Existing command differs; no changes: "+label)
            continue
        commands.append(entry);added.append(label)
    if not added:print("All seven commands already registered.");return
    need(cfg.read_bytes()==old,"Configuration changed during setup")
    backup=cfg.with_name("commands.before-maintenance-"+datetime.datetime.now().strftime("%Y%m%d-%H%M%S")+".json")
    fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as f:f.write(old);f.flush();os.fsync(f.fileno())
    fd,tmp=tempfile.mkstemp(dir=cfg.parent)
    try:
        with os.fdopen(fd,"w") as f:json.dump(commands,f,indent=2);f.flush();os.fsync(f.fileno())
        need(cfg.read_bytes()==old,"Configuration changed before replacement")
        os.replace(tmp,cfg)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    print("Backup:",backup)
    for name in added:print("Installed:",name)
    print("SETUP COMPLETE. No games started. Do not restart TRIGGERcmd while training is active.")
if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--install",action="store_true",required=True)
    ap.parse_args()
    install()
