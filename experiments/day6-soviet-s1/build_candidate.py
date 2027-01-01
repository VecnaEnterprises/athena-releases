#!/usr/bin/env python3
"""Build S1 from a verified existing G2 JAR and user-authored Java source.
Run from checkpoint directory: python3 build_candidate.py ORIGINAL_SOURCE ORIGINAL_JAR
No publishing, installation, or live gameplay.
"""
from pathlib import Path
import sys, zipfile, hashlib, tempfile, subprocess
BASE_SHA = '52bf9e9b6b562ec8925179586ed8c56c525a4e4193d868fcf8f4799997de5c8b'
ROOT = Path(__file__).resolve().parent
PACKAGE = 'athena/campaign/'
CLASSES = [PACKAGE+'HardenedCampaignAgent$Game.class', PACKAGE+'SovietDefensePolicy.class']
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def run(*args, **kw): subprocess.run(args, check=True, **kw)
def main():
    if len(sys.argv)!=3:
        raise SystemExit(__doc__)
    src, base = map(lambda p:Path(p).resolve(),sys.argv[1:])
    if sha(base)!=BASE_SHA: raise SystemExit('Unexpected G2 JAR hash; refusing build')
    with tempfile.TemporaryDirectory() as t:
        t=Path(t); source=t/'src'/PACKAGE; source.mkdir(parents=True)
        baseline=source/'HardenedCampaignAgent.java'; baseline.write_bytes(src.read_bytes())
        run('java','-m','jdk.compiler/com.sun.tools.javac.Main','-cp',str(base),'-d',str(t/'base'),str(baseline))
        with zipfile.ZipFile(base) as z:
            assert (t/'base'/CLASSES[0]).read_bytes()==z.read(CLASSES[0]), 'Baseline source mismatch'
        run('patch','--batch','--forward','-p1','-i',str(ROOT/'S1-agent.patch'),cwd=t)
        policy=ROOT/'SovietDefensePolicy.java'
        run('java','-m','jdk.compiler/com.sun.tools.javac.Main','-cp',str(base),'-d',str(t/'compiled'),str(baseline),str(policy),str(ROOT/'SovietDefensePolicyTest.java'))
        run('java','-cp',str(t/'compiled')+':'+str(base),'athena.campaign.SovietDefensePolicyTest')
        out=ROOT/'AthenaNextTurn-S1-EXPERIMENTAL.jar'
        with zipfile.ZipFile(base) as z,zipfile.ZipFile(out,'w') as w:
            assert not any(n.upper().endswith(('.SF','.RSA','.DSA','.EC')) for n in z.namelist()), 'Unexpected JAR signatures'
            for info in z.infolist():
                blob=(t/'compiled'/info.filename).read_bytes() if info.filename==CLASSES[0] else z.read(info.filename)
                w.writestr(info,blob)
            # Fixed timestamp for reproducible experimental build.
            w.writestr(zipfile.ZipInfo(CLASSES[1],(2027,1,1,0,0,0)),(t/'compiled'/CLASSES[1]).read_bytes(),compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(base) as z,zipfile.ZipFile(out) as w:
            assert w.testzip() is None
            assert set(w.namelist())==set(z.namelist())|{CLASSES[1]}
            changed=[n for n in z.namelist() if z.read(n)!=w.read(n)]
            assert changed==[CLASSES[0]],changed
            assert w.read('META-INF/MANIFEST.MF')==z.read('META-INF/MANIFEST.MF')
        run('java','-Xverify:all','-cp',str(out)+':'+str(t/'compiled'),'athena.campaign.SovietDefensePolicyTest')
        run('java','-Xverify:all','-cp',str(out),str(ROOT/'AthenaS1Linkage.java'))
        print('Verified original JAR SHA-256:',sha(base))
        print('Only existing class replaced:',CLASSES[0])
        print('New class:',CLASSES[1])
        print('Experimental JAR SHA-256:',sha(out))
        print('All other original JAR entries and manifest identical.')
if __name__=='__main__': main()
