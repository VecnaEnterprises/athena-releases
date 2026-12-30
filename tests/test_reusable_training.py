import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from contextlib import ExitStack
import athena_play as m

UTC=dt.timezone.utc
class Recovery:
    def read_json(self,p): return json.loads(p.read_text())
class Evidence:
    tests=None
    def say(self,msg): pass

class TrainingTests(unittest.TestCase):
    def args(self,root=None,**kw):
        v=dict(root=root, training_minutes=60, training_until=None,
               approved_training=True,approved_remote_resume=True,inspect_only=False,
               training_action="start")
        v.update(kw)
        return SimpleNamespace(**v)
    def test_minutes(self):
        t=dt.datetime(2026,12,30,21,tzinfo=UTC)
        self.assertEqual(m.training_window(self.args(),t),(3600,"2026-12-30T22:00:00+00:00"))
    def test_until(self):
        t=dt.datetime(2026,12,30,21,tzinfo=UTC)
        self.assertEqual(m.training_window(self.args(training_minutes=None,training_until="2026-12-30T19:00:00-08:00"),t)[0],21600)
    def test_reject_inputs(self):
        t=dt.datetime(2026,12,30,21,tzinfo=UTC)
        for kw in [{"training_minutes":True},{"training_minutes":0},{"training_minutes":1441},
                   {"training_minutes":None},{"training_until":"2026-12-30T19:00:00-08:00"},
                   {"training_minutes":None,"training_until":"2026-12-30T19:00:00"},
                   {"training_minutes":None,"training_until":"2026-12-29T19:00:00-08:00"}]:
            with self.subTest(kw=kw),self.assertRaises(RuntimeError):m.training_window(self.args(**kw),t)
    def test_reserve(self):
        self.assertTrue(m.reusable_can_start(100,600,[]))
        self.assertFalse(m.reusable_can_start(121,600,[]))
        self.assertFalse(m.reusable_can_start(100,600,[500]))
    def test_explicit_authority(self):
        with self.assertRaisesRegex(RuntimeError,"separately authorized"):
            m.execute_reusable(self.args(approved_training=False),None,None,None,None,None,None)
        with self.assertRaisesRegex(RuntimeError,"Read-only"):
            m.execute_reusable(self.args(inspect_only=True),None,None,None,None,None,None)
        with self.assertRaisesRegex(RuntimeError,"read-only"):
            m.execute(self.args(training_action="status"),None,None,None,None,None,None)
    def test_two_unique_sessions_and_stop(self):
        with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
            root=Path(d); recovery=Recovery(); evidence=Evidence()
            next_n=[115]
            def run(): return root/"Campaigns"/m.campaign_name(next_n[0])
            def select(*_):
                n=next_n[0]
                return (run(),None,None),{m.campaign_name(i):("verified","journal") for i in range(1,n)},True
            def native(*a,**k):
                # Issue a stop while a game is active; game still reaches a verified boundary.
                result=m.reusable_training_stop(root,recovery)
                self.assertEqual(result["status"],"stop_requested")
                self.assertEqual(result["current_campaign"],run().name)
                next_n[0]+=1
                return 0
            def journal(path,_):
                return None,{"status":"passed","native_controller_sha256":m.BASELINE_NATIVE_SHA if m.campaign_number(path.name)%2==0 else m.CANDIDATE_NATIVE_SHA}
            def report(*a):return {"campaign":a[-2].name,"winner":"Soviet","local_ai":"completed"}
            def row(_args,_base,_rec,_folder,receipt,_sha):
                return {"n":m.campaign_number(receipt["campaign"]),"winner":receipt["winner"],"local_ai":"completed",
                        "moscow_attacks":[0]*7,"captures":[],"german_moves":[0]*7,"german_attacks":[0]*7,"rolls":2}
            fake=MagicMock();fake.poll.return_value=None
            mocks={"verify_old_game":lambda *a:None,"select_run":select,"verify_archives":lambda *a:None,
                   "night030_inputs":lambda *a:({"baseline":root/"b","candidate":root/"c"},{"baseline":m.BASELINE_NATIVE_SHA,"candidate":m.CANDIDATE_NATIVE_SHA}),
                   "strategy_cohort":lambda *a:[],"ollama_status":lambda:{"status":"available"},
                   "execute_one":native,"journal_for":journal,"training_report":report,"night030_row":row}
            for key,fn in mocks.items(): stack.enter_context(patch.object(m,key,side_effect=fn))
            stack.enter_context(patch("shutil.disk_usage",return_value=SimpleNamespace(free=20*1024**3)))
            stack.enter_context(patch.object(m.subprocess,"Popen",return_value=fake))
            stack.enter_context(patch.object(m.time,"sleep",return_value=None))
            folder=m.training_dir(root,True); legacy=folder/m.NIGHT030_BATCH;legacy.mkdir()
            ledger=legacy/"batch.json";ledger.write_text('{"status":"completed","historical":true}')
            original=ledger.read_bytes()
            ids=[]
            for i in range(2):
                self.assertEqual(m.execute_reusable(self.args(root),evidence,None,recovery,None,None,None),0)
                status=m.reusable_training_status(root,recovery)
                self.assertEqual(status["status"],"stopped_at_boundary")
                self.assertEqual(status["completed"],1)
                cumulative=status["comparison"]["cumulative_comparable"]
                self.assertEqual(sum(x["games"] for x in cumulative.values()),i+1)
                ids.append(status["batch_id"])
                self.assertEqual(ledger.read_bytes(),original)
                self.assertEqual(m.reusable_training_stop(root,recovery)["status"],"not_running")
                # Unique batch names and markers should not stop later sessions.
                self.assertEqual(len(m.training_batch_states(folder,recovery)),i+1)
            self.assertNotEqual(ids[0],ids[1])
            self.assertEqual(next_n[0],117)
    def test_stale_batch_blocks(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m,"verify_old_game"):
            root=Path(d);folder=m.training_dir(root,True)
            p=folder/"batch-reusable-20261230T210000Z-123456abcdef";p.mkdir()
            (p/"batch.json").write_text(json.dumps({"batch_id":p.name,"schema":1,"status":"running"}))
            with self.assertRaisesRegex(RuntimeError,"still marked running"):
                m.execute_reusable(self.args(root),Evidence(),None,Recovery(),None,None,None)

class WrapperTests(unittest.TestCase):
    def test_start_authorized_only_on_dedicated_route(self):
        import athena_recovery as w
        a=w.parse_request(["--training-action","start","--approved-training","--training-minutes","60"])
        self.assertTrue(a.approved_remote_resume)
        self.assertTrue(a.approved_training)
        self.assertEqual(a.training_minutes,60)
    def test_legacy_unchanged_and_stop_status_separate(self):
        import athena_recovery as w
        a=w.parse_request(["--approved-remote-resume"])
        self.assertIsNone(a.training_action)
        self.assertFalse(a.approved_training)
        self.assertTrue(w.parse_request(["--training-action","status"]).inspect_only)
        self.assertTrue(w.parse_request(["--training-action","stop","--approved-training"]).approved_training)
    def test_reject_mixed_and_out_of_range(self):
        import athena_recovery as w
        from contextlib import redirect_stderr
        from io import StringIO
        cases=[["--training-action","start","--training-minutes","60"],
               ["--training-action","start","--approved-training","--training-minutes","2000"],
               ["--training-action","start","--approved-training","--training-minutes","60","--approved-remote-resume"],
               ["--training-action","stop"],
               ["--training-action","status","--training-minutes","30"],
               ["--approved-training"],
               ["--training-action","start","--approved-training","--training-minutes","60","--root","/tmp"]]
        for argv in cases:
            with self.subTest(argv=argv),redirect_stderr(StringIO()),self.assertRaises(SystemExit):
                w.parse_request(argv)

if __name__=="__main__":unittest.main()
