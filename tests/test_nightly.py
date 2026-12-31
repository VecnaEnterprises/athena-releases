import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import athena_nightly as m

def local(y,mo,d,h,mi=0):
    return dt.datetime(y,mo,d,h,mi,tzinfo=m.PACIFIC)

class Tests(unittest.TestCase):
    def test_window(self):
        self.assertIsNone(m.window(local(2026,12,31,21,59)))
        self.assertIsNone(m.window(local(2027,1,1,7)))
        a=m.window(local(2026,12,31,22))
        self.assertEqual(a,m.window(local(2027,1,1,6)))
        self.assertEqual(a[0],"2026-12-31")
        self.assertEqual(a[2].isoformat(),"2027-01-01T07:00:00-08:00")
    def test_dst(self):
        a=m.window(local(2027,3,13,22))
        self.assertEqual((a[2].astimezone(dt.timezone.utc)-a[1].astimezone(dt.timezone.utc)).total_seconds(),8*3600)
        a=m.window(local(2027,11,6,22))
        self.assertEqual((a[2].astimezone(dt.timezone.utc)-a[1].astimezone(dt.timezone.utc)).total_seconds(),10*3600)
    def test_choose(self):
        _,start,_=m.window(local(2026,12,31,22))
        self.assertEqual(m.choose_action({"status":"not_started"},start),"start")
        prior={"status":"running","created_utc":"2026-12-31T20:00:00-08:00"}
        self.assertEqual(m.choose_action(prior,start),"defer_running_batch")
        current={"status":"stopped","created_utc":"2026-12-31T22:05:00-08:00"}
        self.assertEqual(m.choose_action(current,start),"existing_nightly_batch")
    def test_plist(self):
        p=m.plist_config(Path("/tmp/local.py"),"/usr/bin/python3")
        self.assertEqual(p["StartCalendarInterval"],{"Hour":22,"Minute":0})
        self.assertEqual(p["ProgramArguments"][-1],"--run")
        self.assertEqual(p["StartInterval"],300)
        self.assertNotIn("KeepAlive",p)
    def test_single_batch_and_deadline(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"root";(root/"Remote").mkdir(parents=True);(root/"Tests").mkdir()
            (root/"Remote"/"athena_recovery.py").touch()
            base=Path(d)/"state"
            current=local(2026,12,31,22,5)
            fake_status={"status":"not_started"}
            final={"status":"completed","created_utc":"2026-12-31T22:05:00-08:00"}
            with patch.multiple(m,ROOT=root,BASE=base),patch.object(m,"controller_status",side_effect=[fake_status,final]),patch.object(m.subprocess,"run",return_value=SimpleNamespace(returncode=0)) as child:
                self.assertEqual(m.run_schedule(current),0)
                self.assertEqual(m.run_schedule(current),0)
                self.assertEqual(child.call_count,1)
                self.assertIn("2027-01-01T07:00:00-08:00",child.call_args.args[0])
                state=json.loads((base/"receipts"/"2026-12-31.json").read_text())
                self.assertEqual(state["state"],"controller_exited")
                self.assertEqual(state["final_status"],final)
    def test_retry_only_unchanged_preflight(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"root";(root/"Remote").mkdir(parents=True);(root/"Tests").mkdir();(root/"Remote"/"athena_recovery.py").touch()
            base=Path(d)/"state";current=local(2026,12,31,22,5)
            with patch.multiple(m,ROOT=root,BASE=base),patch.object(m,"controller_status",return_value={"status":"not_started"}),patch.object(m.subprocess,"run",return_value=SimpleNamespace(returncode=1)) as child:
                for _ in range(4):m.run_schedule(current)
                self.assertEqual(child.call_count,3)
                state=json.loads((base/"receipts"/"2026-12-31.json").read_text())
                self.assertEqual(state["attempts"],3)
                self.assertEqual(state["state"],"controller_exited")
    def test_daytime_no_start(self):
        with patch.object(m,"controller_status",side_effect=AssertionError):
            self.assertEqual(m.run_schedule(local(2026,12,31,12)),0)
            self.assertEqual(m.run_schedule(local(2027,1,1,6,50)),0)

if __name__=="__main__":unittest.main()
