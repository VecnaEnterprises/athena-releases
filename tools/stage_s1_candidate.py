#!/usr/bin/env python3
"""Manually stage a hash-pinned S1 JAR separately from the production controller.
Never downloads files, runs a game, alters live JARs, or starts/stops TRIGGERcmd.
"""
import argparse, fcntl, hashlib, io, os, platform, stat, tempfile, zipfile
from contextlib import ExitStack
from pathlib import Path

ROOT=Path("/Volumes/Athena Storage/Games/VASSAL/AthenaBridge")
G2_SHA="52bf9e9b6b562ec8925179586ed8c56c525a4e4193d868fcf8f4799997de5c8b"
S1_SHA="1dd0c4e78b9b30e7d66c2c93eb66978c3769e9cfce16dde50b6de12e716f9027"
NAME="AthenaNextTurn-S1-EXPERIMENTAL.jar"
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def safe_bytes(path,sha):
    # Refuse symlinks and arbitrary large files, validate the bytes actually read.
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        info=os.fstat(f.fileno())
        need(stat.S_ISREG(info.st_mode) and 1<=info.st_size<=1024*1024,"Unsafe JAR")
        body=f.read(1024*1024+1)
    need(hashlib.sha256(body).hexdigest()==sha,"Pinned hash mismatch: "+str(path))
    return body

def lock(stack,path):
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    stack.callback(os.close,fd)
    need(stat.S_ISREG(os.fstat(fd).st_mode),"Unsafe workflow lock")
    try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError as exc:raise RuntimeError("Athena workflow is active. Do not stage during training.") from exc

def stage(root,source):
    remote=root/"Remote";tests=root/"Tests";folder=remote/"Experiments"
    need(all(p.is_dir() and not p.is_symlink() for p in (root,remote,tests)),"Unsafe or missing Athena directory")
    with ExitStack() as stack:
        # Identical lock order to the existing recovery wrapper.
        lock(stack,tests/".athena_continue.lock")
        lock(stack,tests/".athena_live.lock")
        training=root/"Training"/"BattleForMoscow"
        if training.exists():
            need(training.is_dir() and not training.is_symlink() and not training.parent.is_symlink(),"Unsafe training folder")
            lock(stack,training/".reusable-training.lock")
        safe_bytes(remote/"AthenaNextTurn.jar",G2_SHA)
        candidate=safe_bytes(source,S1_SHA)
        with zipfile.ZipFile(io.BytesIO(candidate)) as z:
            need(z.testzip() is None and "athena/campaign/SovietDefensePolicy.class" in z.namelist(),"Invalid S1 JAR")
        need(not folder.is_symlink(),"Unsafe experiment directory")
        folder.mkdir(exist_ok=True,mode=0o700)
        need(folder.is_dir() and not folder.is_symlink(),"Unsafe experiment directory")
        target=folder/NAME
        if target.exists() or target.is_symlink():
            safe_bytes(target,S1_SHA)
            return "already_staged"
        fd,tmp=tempfile.mkstemp(prefix=".s1-stage-",dir=folder)
        try:
            with os.fdopen(fd,"wb") as f:f.write(candidate);f.flush();os.fsync(f.fileno())
            # Never overwrite an existing file, even if it appears concurrently.
            os.link(tmp,target)
            safe_bytes(target,S1_SHA)
        finally:os.unlink(tmp)
        return "staged"

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--install",action="store_true",required=True)
    ap.add_argument("candidate",type=Path,help="Locally downloaded S1 JAR (pinned SHA required)")
    ns=ap.parse_args()
    need(platform.system()=="Darwin" and Path.home()==Path("/Users/athena") and os.geteuid()!=0,
         "Run only as Athena's non-root macOS account")
    print(stage(ROOT,ns.candidate.expanduser())+": "+str(ROOT/"Remote"/"Experiments"/NAME))
    print("Production JAR unchanged. No games started.")
if __name__=="__main__":main()
