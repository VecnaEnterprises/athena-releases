"""Offline S1 controller tests. No actual game engine launched or game assets used."""
import fcntl
import hashlib
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import athena_play as m
import athena_recovery as w

class Recovery:
    def read_json(self,p):return json.loads(p.read_text())
class Evidence:
    tests=None
    def __init__(self):self.messages=[]
    def say(self,msg):self.messages.append(msg)

def row(n,winner="Soviet"):
    return {"n":n,"winner":winner,"local_ai":"completed","moscow_attacks":[0]*7,
            "captures":[{"side":"German","turn":5},{"side":"Soviet","turn":7}],
            "german_moves":[1]*7,"german_attacks":[1]*7,"rolls":4,
            "soviet_planned_attacks":3,"soviet_planned_low_odds":1,"elapsed_seconds":600}

def args(root,profile=m.SOVIET_PROFILE,**kw):
    settings=dict(root=root,training_action="start",training_profile=profile,
        approved_training=True,approved_remote_resume=True,inspect_only=False,
        training_minutes=240,training_until=None)
    settings.update(kw);return SimpleNamespace(**settings)

class PureTests(unittest.TestCase):
    def test_parser(self):
        a=w.parse_request(["--training-action","start","--approved-training","--training-minutes","240","--training-profile","soviet-s1"])
        self.assertEqual(a.training_profile,m.SOVIET_PROFILE)
        self.assertTrue(a.approved_remote_resume)
        default=w.parse_request(["--training-action","start","--approved-training","--training-minutes","60"])
        self.assertIsNone(default.training_profile)
        status=w.parse_request(["--training-action","status","--training-profile","soviet-s1"])
        self.assertTrue(status.inspect_only)
        self.assertFalse(status.approved_training)
        self.assertEqual(status.training_profile,m.SOVIET_PROFILE)
        for v in (["--training-profile","soviet-s1"],
                  ["--training-action","stop","--approved-training","--training-profile","soviet-s1"],
                  ["--maintenance-action","scheduler-status","--training-profile","soviet-s1"],
                  ["--training-action","start","--training-profile","soviet-s1","--training-minutes","60"],
                  ["--training-action","start","--approved-training","--training-profile","unknown","--training-minutes","60"]):
            with self.subTest(v=v),redirect_stderr(StringIO()),self.assertRaises(SystemExit):w.parse_request(v)
    def test_hashes_and_paths(self):
        self.assertEqual(m.profile_hashes(m.SOVIET_PROFILE)["baseline"],m.CANDIDATE_NATIVE_SHA)
        self.assertNotEqual(m.profile_hashes(m.SOVIET_PROFILE)["candidate"],m.CANDIDATE_NATIVE_SHA)
        self.assertEqual(m.profile_hashes(m.STANDARD_PROFILE)["baseline"],m.BASELINE_NATIVE_SHA)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);remote=root/"Remote";remote.mkdir()
            s0=remote/"AthenaNextTurn.jar";s0.write_bytes(b"synthetic S0")
            ex=remote/"Experiments";ex.mkdir()
            s1=ex/"AthenaNextTurn-S1-EXPERIMENTAL.jar"
            digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
            base=SimpleNamespace(digest=digest)
            with patch.object(m,"CANDIDATE_NATIVE_SHA",digest(s0)),patch.object(m,"S1_NATIVE_SHA",hashlib.sha256(b"synthetic S1").hexdigest()):
                with self.assertRaisesRegex(RuntimeError,"missing or changed"):m.training_inputs(root,base,m.SOVIET_PROFILE)
                s1.write_bytes(b"changed")
                with self.assertRaisesRegex(RuntimeError,"missing or changed"):m.training_inputs(root,base,m.SOVIET_PROFILE)
                s1.write_bytes(b"synthetic S1");paths,h=m.training_inputs(root,base,m.SOVIET_PROFILE)
                self.assertEqual(paths,{"baseline":s0,"candidate":s1})
                self.assertEqual(h["candidate"],digest(s1))
                s1.unlink();s1.symlink_to(s0)
                with self.assertRaisesRegex(RuntimeError,"Unsafe"):m.training_inputs(root,base,m.SOVIET_PROFILE)
    def test_balanced_policy_and_cap(self):
        empty={"baseline":[],"candidate":[]}
        self.assertEqual(m.trial_policy(m.SOVIET_PROFILE,115,empty,empty),"baseline")
        self.assertEqual(m.trial_policy(m.SOVIET_PROFILE,116,{"baseline":[row(115)],"candidate":[]},empty),"candidate")
        self.assertEqual(m.trial_policy(m.SOVIET_PROFILE,121,{"baseline":[row(115)],"candidate":[row(116)]},empty),"baseline")
        full={k:[row(i) for i in range(20)] for k in empty}
        with self.assertRaisesRegex(RuntimeError,"complete"):m.trial_policy(m.SOVIET_PROFILE,200,full,empty)
        self.assertEqual(m.trial_policy(m.STANDARD_PROFILE,115,empty,empty),"candidate")
    def test_wilson_and_new_metrics(self):
        p={"baseline":[row(100,"German")],"candidate":[row(101,"Soviet")]}
        o=m.training_progress(p,{"baseline":[],"candidate":[]},m.SOVIET_PROFILE)["soviet_trial"]
        self.assertEqual(o["soviet_win_rate_delta"],1)
        self.assertTrue(o["smoke_pair_complete"])
        self.assertFalse(o["target_reached"])
        a=o["cohorts"]["baseline"]
        self.assertEqual(a["soviet_win_rate"],0)
        self.assertGreater(a["wilson_95"][1],0)
        self.assertEqual(a["planned_soviet_low_odds"],1)
        self.assertEqual(a["games_with_soviet_recapture"],1)
        self.assertEqual(a["mean_campaign_seconds"],600)
    def test_profile_guard(self):
        self.assertEqual(m.ledger_profile({}),m.STANDARD_PROFILE)
        for record in [{"training_profile":"unknown"},{"training_profile":m.SOVIET_PROFILE},
                       {"training_profile":m.SOVIET_PROFILE,"strategy_hashes":m.profile_hashes(m.STANDARD_PROFILE)}]:
            with self.assertRaises(RuntimeError):m.ledger_profile(record)

class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.recovery=Recovery();self.evidence=Evidence()
        self.n=115; self.assignments=[];self.hashes={};self.pending=None;self.fail_candidate=False;self.stop_next=False
        self.folder=m.training_dir(self.root,True)
        def select(*_):
            name=m.campaign_name(self.n);run=self.root/"Campaigns"/name
            previous={m.campaign_name(i):("verified","journal") for i in range(1,self.n)}
            return (run,None,self.pending),previous,self.pending is None
        def inputs(root,base,profile):
            h=m.profile_hashes(profile)
            return {k:root/(profile+"-"+k) for k in h},h
        def native(*a,jar_override=None,**kw):
            name=m.campaign_name(self.n);self.assignments.append((self.n,m.JAR_SHA,jar_override.name))
            if self.fail_candidate and m.JAR_SHA==m.S1_NATIVE_SHA:
                self.fail_candidate=False
                self.pending={"native_controller_sha256":m.JAR_SHA,"apply_intent":None,
                              "apply_started_stage":0,"completed_stage":0}
                return 1
            self.hashes[name]=m.JAR_SHA
            self.pending=None
            if self.stop_next:
                self.stop_next=False
                m.reusable_training_stop(self.root,self.recovery)
            self.n+=1
            return 0
        def report(*a):
            name=a[-2].name
            return {"campaign":name,"winner":"Soviet" if self.hashes[name]==m.S1_NATIVE_SHA else "German","local_ai":"completed"}
        def archive_row(_args,_base,_rec,_folder,receipt,h):
            self.assertEqual(self.hashes[receipt["campaign"]],h)
            return row(m.campaign_number(receipt["campaign"]),receipt["winner"])
        mocks={"verify_old_game":lambda *a:None,"select_run":select,"verify_archives":lambda *a:None,
               "training_inputs":inputs,"strategy_cohort":lambda *a:[],"ollama_status":lambda:{"status":"available"},
               "execute_one":native,"journal_for":lambda run,_:(None,{"status":"passed","native_controller_sha256":self.hashes[run.name]}),
               "training_report":report,"night030_row":archive_row,"retry_deferred_evaluation":lambda *a:{"status":"nothing_pending"}}
        for k,f in mocks.items():self.stack.enter_context(patch.object(m,k,side_effect=f))
        self.stack.enter_context(patch("shutil.disk_usage",return_value=SimpleNamespace(free=20*1024**3)))
        fake=MagicMock();fake.poll.return_value=None
        self.stack.enter_context(patch.object(m.subprocess,"Popen",return_value=fake))
        self.stack.enter_context(patch.object(m.time,"sleep",return_value=None))
    def run_trial(self,profile=m.SOVIET_PROFILE,**kw):
        return m.execute_reusable(args(self.root,profile,**kw),self.evidence,None,self.recovery,None,None,None)
    def status(self):return m.reusable_training_status(self.root,self.recovery)
    def test_smoke_then_full_target_with_intervening_standard_batch(self):
        self.assertEqual(self.run_trial(),0)
        s=self.status()
        self.assertEqual(s["training_profile"],m.SOVIET_PROFILE)
        self.assertEqual(s["completed"],2)
        self.assertIn("smoke pair complete",s["stop_reason"])
        self.assertEqual([x[1] for x in self.assignments],[m.CANDIDATE_NATIVE_SHA,m.S1_NATIVE_SHA])
        self.assertEqual(m.JAR_SHA,m.CANDIDATE_NATIVE_SHA)
        self.stop_next=True
        self.assertEqual(self.run_trial(m.STANDARD_PROFILE),0)
        normal=self.status()
        self.assertEqual(normal["training_profile"],m.STANDARD_PROFILE)
        self.assertEqual(normal["comparison"]["cumulative_comparable"]["candidate"]["games"],1)
        self.assertEqual(normal["comparison"]["cumulative_comparable"]["baseline"]["games"],0)
        scoped=m.reusable_training_status(self.root,self.recovery,m.SOVIET_PROFILE)
        self.assertEqual(scoped["completed"],2)
        self.assertEqual(scoped["training_profile"],m.SOVIET_PROFILE)
        self.assertFalse(scoped["other_profile_running"])
        self.assertEqual(self.run_trial(),0)
        s=self.status();trial=s["comparison"]["soviet_trial"]
        self.assertEqual(s["completed"],38)
        self.assertTrue(trial["target_reached"])
        self.assertEqual(trial["cohorts"]["baseline"]["games"],20)
        self.assertEqual(trial["cohorts"]["candidate"]["games"],20)
        self.assertEqual(trial["cohorts"]["candidate"]["soviet_win_rate"],1)
        # Explicitly exercise transport size and retention of the trial summary.
        self.assertLess(len(json.dumps(s,separators=(",",":")).encode()),6144)
        compact={"soviet_trial":trial,"training_profile":m.SOVIET_PROFILE,
                 "recent_advisories":[{"saved_advisory":"x"*6000}],
                 "reliability_cumulative":{"recent_events":[{"detail":"e"*1000}]*4}}
        bounded=m.bounded_remote_summary(compact)
        self.assertEqual(bounded["soviet_trial"],trial)
        self.assertLessEqual(len(json.dumps(bounded,separators=(",",":")).encode()),4300)
        self.assertEqual(m.JAR_SHA,m.CANDIDATE_NATIVE_SHA)
        with self.assertRaisesRegex(RuntimeError,"complete"):self.run_trial()
        self.assertEqual(len(self.assignments),41)
    def test_failed_native_candidate_is_held_and_resume_preserves_hash(self):
        self.fail_candidate=True
        self.assertEqual(self.run_trial(),1)
        s=self.status()
        self.assertEqual(s["status"],"stopped")
        self.assertEqual(s["completed"],1)
        self.assertEqual(s["current_policy"],"candidate")
        self.assertEqual(m.JAR_SHA,m.CANDIDATE_NATIVE_SHA)
        with self.assertRaisesRegex(RuntimeError,"unresolved campaign"):self.run_trial(m.STANDARD_PROFILE)
        self.assertEqual(self.run_trial(None,maintenance_action="resume-training"),0)
        s=self.status()
        self.assertEqual(s["training_profile"],m.SOVIET_PROFILE)
        self.assertEqual(s["completed"],1)
        self.assertTrue(s["comparison"]["soviet_trial"]["smoke_pair_complete"])
        self.assertEqual([x[1] for x in self.assignments],[m.CANDIDATE_NATIVE_SHA,m.S1_NATIVE_SHA,m.S1_NATIVE_SHA])
        self.assertEqual(m.JAR_SHA,m.CANDIDATE_NATIVE_SHA)
    def test_running_lock_prevents_overlap(self):
        lock=self.folder/".reusable-training.lock"
        with lock.open("w") as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError,"already running"):self.run_trial()
        self.assertEqual(self.assignments,[])
    def test_duplicate_mixed_profile_receipt_rejected(self):
        self.run_trial()
        histories=m.training_batch_states(self.folder,self.recovery)
        dt=histories[0][1]["completed"][0]
        fake={"training_profile":m.STANDARD_PROFILE,"completed":[dt]}
        with self.assertRaisesRegex(RuntimeError,"Duplicate"):
            m.reusable_prior_rows(args(self.root),None,self.recovery,self.folder,self.folder/"missing",
                                  histories+[(None,fake)],m.SOVIET_PROFILE)
    def test_completed_but_unreceipted_trial_holds_future_games(self):
        self.run_trial()
        p,st=m.training_batch_states(self.folder,self.recovery)[0]
        rec=st["completed"].pop()
        st.update(status="stopped",current_campaign=rec["campaign"],current_policy=rec["policy"])
        (p/"batch.json").write_text(json.dumps(st))
        for profile in (m.SOVIET_PROFILE,m.STANDARD_PROFILE):
            with self.assertRaisesRegex(RuntimeError,"finished without a verified trial receipt"):self.run_trial(profile)
        self.assertEqual(len(self.assignments),2)
    def test_tampered_s1_receipt_stops_before_native(self):
        self.run_trial()
        p,st=m.training_batch_states(self.folder,self.recovery)[0]
        st["completed"][1]["native_controller_sha256"]=m.CANDIDATE_NATIVE_SHA
        (p/"batch.json").write_text(json.dumps(st))
        with self.assertRaisesRegex(RuntimeError,"assignment hash mismatch|pinned native"):self.run_trial()
        self.assertEqual(len(self.assignments),2)

if __name__=="__main__":unittest.main()
