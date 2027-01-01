import fcntl, hashlib, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
import stage_s1_candidate as s

class StageTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name);(self.root/"Remote").mkdir();(self.root/"Tests").mkdir()
        self.base=self.root/"Remote"/"AthenaNextTurn.jar";self.base.write_bytes(b"baseline")
        self.source=self.root/"source.jar"
        with zipfile.ZipFile(self.source,"w") as z:z.writestr("athena/campaign/SovietDefensePolicy.class",b"synthetic")
        self.digest=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
        a=patch.object(s,"G2_SHA",self.digest(self.base));a.start();self.addCleanup(a.stop)
        b=patch.object(s,"S1_SHA",self.digest(self.source));b.start();self.addCleanup(b.stop)
        self.target=self.root/"Remote"/"Experiments"/s.NAME
    def test_stage_exact_and_idempotent(self):
        self.assertEqual(s.stage(self.root,self.source),"staged")
        self.assertEqual(self.target.read_bytes(),self.source.read_bytes())
        self.assertEqual(s.stage(self.root,self.source),"already_staged")
        self.assertEqual(self.base.read_bytes(),b"baseline")
    def test_busy_workflow_held(self):
        with (self.root/"Tests"/".athena_live.lock").open("w") as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError,"active"):s.stage(self.root,self.source)
        self.assertFalse(self.target.exists())
    def test_bad_hash_held(self):
        self.source.write_bytes(b"changed")
        with self.assertRaisesRegex(RuntimeError,"hash mismatch"):s.stage(self.root,self.source)
        self.assertFalse(self.target.exists())
    def test_no_overwrite_conflict(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"existing conflict")
        with self.assertRaisesRegex(RuntimeError,"hash mismatch"):s.stage(self.root,self.source)
        self.assertEqual(self.target.read_bytes(),b"existing conflict")
    def test_no_symlink_target(self):
        self.target.parent.mkdir()
        self.target.symlink_to(self.source)
        with self.assertRaises(OSError):s.stage(self.root,self.source)
        self.assertTrue(self.target.is_symlink())
if __name__=="__main__":unittest.main()
