import json, hashlib, tempfile, unittest, subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
import athena_play as m

class Recovery:
    def read_json(self,p):return json.loads(p.read_text())

class Day5Tests(unittest.TestCase):
    def test_reliability_scope_and_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); parent=root/"Campaigns";parent.mkdir()
            prev=parent/m.campaign_name(124);prev.mkdir()
            run=parent/m.campaign_name(125);run.mkdir()
            m.reliability_begin(run)
            m.reliability_event(run,"unexpected_player_exit",3,"apply",45)
            m.reliability_recovered(run,3)
            m.reliability_event(run,"planned_fault",4,"apply",46)
            m.reliability_event(run,"native_timeout",6,"apply",47)
            active=m.reliability_summary(root,{run.name})
            self.assertIsNone(active["monitored_crash_affected_fraction"])
            m.reliability_finish(run,"passed",360)
            result=m.reliability_summary(root,{run.name})
            self.assertEqual(result["unexpected_player_exits"],1)
            self.assertEqual(result["verified_recovered_exits"],1)
            self.assertEqual(result["event_counts"]["planned_fault"],1)
            self.assertEqual(result["monitored_crash_affected_fraction"],1)
            self.assertEqual(result["monitored_exits_per_campaign_wall_hour"],10)
            all_result=m.reliability_summary(root)
            self.assertEqual(all_result["unmonitored_campaigns"],1)
            self.assertFalse(all_result["full_scope_terminal_coverage"])
            self.assertEqual(all_result["monitored_campaigns"],1)
    def test_native_exit_classified_and_normal_call_not_counted(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run=root/"Campaigns"/m.campaign_name(125);run.mkdir(parents=True)
            src=run/"start.vsav";src.touch()
            m.reliability_begin(run)
            base=MagicMock();base.digest.side_effect=lambda p:m.JAR_SHA if p.name=="native.jar" else "sha"
            sys=MagicMock();sys.java="java";player=SimpleNamespace(pid=55)
            e=MagicMock()
            sys.players.side_effect=[[55],[]]
            with patch.object(m.subprocess,"run",return_value=SimpleNamespace(returncode=1)):
                with self.assertRaises(m.InterruptedApply):
                    m.native_call(base,Recovery(),e,sys,player,root/"native.jar",src,run/"apply","apply",1,"sha")
            sys.players.side_effect=[[55],[]]
            with patch.object(m.subprocess,"run",return_value=SimpleNamespace(returncode=1)):
                with self.assertRaises(m.InterruptedApply):
                    m.native_call(base,Recovery(),e,sys,player,root/"native.jar",src,run/"fault","apply",1,"sha",inject="hard-player")
            sys.players.side_effect=[[55],[55]]
            def native(args,**_):
                Path(args[8]).write_text("FULL TURN PREFLIGHT PASSED: OK\n")
                return SimpleNamespace(returncode=0)
            with patch.object(m.subprocess,"run",side_effect=native):
                m.native_call(base,Recovery(),e,sys,player,root/"native.jar",src,run/"dry","dry-run",1,"sha")
            self.assertEqual([x["kind"] for x in m.reliability_read(run)["events"]],["unexpected_player_exit","planned_fault"])
    def test_named_model_and_fallback(self):
        with patch.object(m,"local_ollama_json",return_value={"models":[{"name":"athena:latest"},{"name":"llama3.2:3b"}]}):
            self.assertEqual(m.ollama_status()["model"],"athena:latest")
        with patch.object(m,"local_ollama_json",return_value={"models":[{"name":"llama3.2:3b"}]}):
            self.assertEqual(m.ollama_status()["model"],"llama3.2:3b")
        with patch.object(m,"local_ollama_json",return_value={"done":True,"response":"{}"}) as api:
            r=m.evaluate_with_ollama({},{"status":"available","model":"athena:latest"})
            self.assertEqual(r["model"],"athena:latest")
            self.assertEqual(api.call_args.args[2]["format"],"json")
    def test_persistent_review_context_checksums(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);name=m.campaign_name(125)
            sides={s:{"success":"a","weakness":"b","hypothesis":"test "+s} for s in ("German","Soviet")}
            p=folder/(name+".json");p.write_text(json.dumps({"facts":{"campaign":name,"winner":"Soviet","verified_turns":7,"final_sha256":"final"},
                "local_ai":{"status":"completed","bilateral":sides}}))
            receipt={"campaign":name,"winner":"Soviet","final_sha256":"final","report_sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
            b=folder/"batch-reusable-20261230T210000Z-123456abcdef";b.mkdir()
            (b/"batch.json").write_text(json.dumps({"schema":1,"batch_id":b.name,"status":"completed","completed":[receipt]}))
            ctx=m.prior_review_context(folder,Recovery(),m.campaign_name(126))
            self.assertEqual(ctx[0]["hypotheses_only"]["Soviet"],"test Soviet")
            self.assertEqual(m.prior_review_context(folder,Recovery(),name),[])
            p.write_text("{}")
            with self.assertRaisesRegex(RuntimeError,"checksum changed"):m.prior_review_context(folder,Recovery(),m.campaign_name(126))
    def test_repeatable_empirical_shadow(self):
        prior={"baseline":[{"winner":"Soviet"}]*5,"candidate":[{"winner":"German"}]*5}
        rows={"baseline":[],"candidate":[]}
        r=m.empirical_monte_carlo(prior,rows,64)
        self.assertEqual(r,m.empirical_monte_carlo(prior,rows,64))
        self.assertEqual(r["german_candidate_minus_baseline_interval"],[1.0,1.0])
        self.assertEqual(r["soviet_baseline_interval"],[1.0,1.0])
        self.assertEqual(r["status"],"shadow_only")
if __name__=="__main__":unittest.main()
