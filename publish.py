#!/usr/bin/env python3
"""Build a signed Athena update without executing any payload code."""
import base64, hashlib, io, json, os, re, subprocess, sys, tempfile, zipfile
from pathlib import Path

ALLOWED = {
    "Remote/athena_recovery.py",
    "Remote/AthenaNativeNormalized.jar",
    "Remote/athena_play.py",
    "Remote/AthenaNextTurn.jar",
}
SHA = re.compile(r"[0-9a-f]{64}\Z")
MAX_PACKAGE = 32 * 1024 * 1024
MAX_MEMBER = 24 * 1024 * 1024

def digest(data): return hashlib.sha256(data).hexdigest()
def canonical_json(value): return (json.dumps(value,sort_keys=True,indent=2)+"\n").encode()
def fail_if(condition,message):
    if condition: raise ValueError(message)

def build(repo,private_key,out):
    request=repo/"release-request.json"
    fail_if(request.is_symlink() or request.stat().st_size>20000,"Invalid release request")
    obj=json.loads(request.read_text())
    fail_if(set(obj)!={"release","files"},"Unexpected release request keys")
    fail_if(not isinstance(obj["release"],str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}",obj["release"]),"Invalid release identifier")
    fail_if(not isinstance(obj["files"],list) or not 1<=len(obj["files"])<=len(ALLOWED),"Invalid files list")
    files=[]; payload={}; seen=set()
    for item in obj["files"]:
        fail_if(set(item)!={"path","before","sha256","encoding"},"Unexpected file metadata")
        target=item["path"]; before=item["before"]; expected=item["sha256"]
        fail_if(target not in ALLOWED or target in seen,"Unauthorized or duplicate target")
        seen.add(target)
        fail_if(before is not None and (not isinstance(before,str) or not SHA.fullmatch(before)),"Invalid expected installed hash")
        fail_if(not isinstance(expected,str) or not SHA.fullmatch(expected),"Invalid payload hash")
        encoding=item["encoding"]; fail_if(encoding not in ("raw","base64"),"Invalid payload encoding")
        directory=repo/"payloads"
        name=Path(target).name + (".b64" if encoding=="base64" else "")
        path=directory/name
        fail_if(directory.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_size>MAX_PACKAGE*2,"Invalid payload file")
        body=path.read_bytes()
        if encoding=="base64": body=base64.b64decode(b"".join(body.split()),validate=True)
        fail_if(len(body)>MAX_MEMBER or digest(body)!=expected,"Payload size or checksum mismatch")
        if target.endswith(".py"): compile(body,target,"exec")
        else:
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                fail_if(z.testzip() is not None or not any(n.endswith(".class") for n in z.namelist()),"Invalid JAR")
        files.append({"path":target,"before":before,"sha256":expected});payload[target]=body
    fail_if(sum(len(b) for b in payload.values())>MAX_PACKAGE-40000,"Package exceeds client size limit")
    manifest=canonical_json({"format":1,"game":"battle-for-moscow","release":obj["release"],"files":files})
    with tempfile.TemporaryDirectory() as t:
        m=Path(t)/"manifest";s=Path(t)/"signature"
        m.write_bytes(manifest)
        subprocess.run(["openssl","dgst","-sha256","-sign",str(private_key),"-out",str(s),str(m)],check=True,timeout=30)
        with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json",manifest);z.writestr("manifest.sig",s.read_bytes())
            for target,body in payload.items():z.writestr("payload/"+target,body)
    fail_if(out.stat().st_size>MAX_PACKAGE,"Compressed package exceeds limit")
    print("Signed release:",obj["release"],"SHA-256:",digest(out.read_bytes()))
    return obj["release"]

if __name__=="__main__":
    key=os.environ.get("ATHENA_RELEASE_SIGNING_KEY","")
    if not key.startswith("-----BEGIN PRIVATE KEY-----") and not key.startswith("-----BEGIN RSA PRIVATE KEY-----"):
        sys.exit("STOP: signing key secret missing or invalid")
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as t:
        f=Path(t)/"key.pem";f.write_text(key.rstrip()+"\n")
        build(Path.cwd(),f,Path("update.zip"))
