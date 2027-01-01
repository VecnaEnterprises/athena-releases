#!/usr/bin/env python3
"""Register fixed 1–24 hour Athena training presets without starting training."""
import argparse
import datetime
import json
import os
import platform
import re
import tempfile
from pathlib import Path

def require(condition,message):
    if not condition:
        raise RuntimeError(message)

def build(commands):
    require(isinstance(commands,list) and all(isinstance(x,dict) for x in commands),"Unexpected TRIGGERcmd configuration")
    names=[x.get("trigger") for x in commands]
    require(len(names)==len(set(names)),"Duplicate trigger names; no changes made")
    index=dict(zip(names,commands))
    template=index.get("Athena Train 3 Hours")
    require(isinstance(template,dict),"Existing 3-hour training command not found")
    command=template.get("command","")
    require(isinstance(command,str) and "athena_recovery.py" in command and "--training-action start" in command and "--approved-training" in command,"Existing command is not the expected fixed Athena training invocation")
    pattern=r"(--training-minutes(?:=|\s+))180(?![0-9])"
    require(len(re.findall(pattern,command))==1,"Cannot identify the three-hour duration; no changes made")
    require(str(template.get("allowParams","false")).lower()=="false","Training template permits arbitrary parameters; no changes made")
    out=list(commands);added=[]
    for hours in range(1,25):
        label=f"Athena Train {hours} Hour" + ("s" if hours!=1 else "")
        if label in index:
            continue
        fixed=re.sub(pattern,lambda m:m[1]+str(hours*60),command)
        entry={"trigger":label,"command":fixed,"ground":template.get("ground","foreground"),"voice":"","allowParams":template.get("allowParams","false")}
        # Keep the existing training command's output behavior, if defined.
        for key in ("reply","voiceReply","returnOutput"):
            if key in template:entry[key]=template[key]
        out.append(entry);added.append(label)
    return out,added

def install():
    require(platform.system()=="Darwin" and Path.home()==Path("/Users/athena"),"Run on Athena's macOS account")
    root=Path("/Volumes/Athena Storage/Games/VASSAL/AthenaBridge/Remote")
    require((root/"athena_recovery.py").is_file() and not (root/"athena_recovery.py").is_symlink(),"Athena controller missing")
    cfg=Path.home()/".TRIGGERcmdData/commands.json"
    require(cfg.is_file() and not cfg.is_symlink() and not cfg.parent.is_symlink(),"TRIGGERcmd configuration missing or unsafe")
    old=cfg.read_bytes()
    commands,added=build(json.loads(old))
    if not added:
        print("All 24 hourly training commands already registered.")
        return
    backup=cfg.with_name("commands.before-hourly-training-"+datetime.datetime.now().strftime("%Y%m%d-%H%M%S")+".json")
    fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(old);f.flush();os.fsync(f.fileno())
    fd,tmp=tempfile.mkstemp(dir=cfg.parent)
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(commands,f,indent=2);f.flush();os.fsync(f.fileno())
        require(cfg.read_bytes()==old,"Configuration changed during setup; no replacement made")
        os.replace(tmp,cfg)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    print("Backup:",backup)
    for label in added:print("Installed:",label)
    print("SETUP COMPLETE: all 24 hourly presets registered. No games started.")
    print("Do not restart TRIGGERcmd while training is active.")

if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--install",action="store_true",required=True)
    ap.parse_args()
    install()
