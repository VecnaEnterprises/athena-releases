import datetime, fcntl, hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import athena_play as m

class Recovery:
    def read_json(self,path):return json.loads(path.read_text())

class Day4Tests(unittest.TestCase):
    def test_identity_and_format(self):
        sides={s:{"success":"Observed fact","weakness":"Insufficient evidence","hypothesis":"Test in simulation"} for s in ("German","Soviet")}
        response=json.dumps(sides)
        with patch.object(m,"local_ollama_json",return_value={"done":True,"response":response,"eval_count":10}) as api:
            result=m.evaluate_with_ollama({"winner":"Soviet"},{"status":"available"})
        self.assertEqual(result["bilateral"],sides)
        self.assertEqual(result["identity"],"Athena")
        self.assertIn("You are Athena",api.call_args.args[2]["system"])
        self.assertIsNone(m.bilateral_advisory('{"German":{}}'))
        with patch.object(m,"local_ollama_json",return_value={"done":True,"response":"Unstructured review"}):
            result=m.evaluate_with_ollama({},{"status":"available"})
        self.assertEqual(result["analysis_format"],"raw_unverified_format")
        self.assertEqual(result["advisory"],"Unstructured review")
    def test_side_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"BattleForMoscow_Autonomous_125";root.mkdir()
            facts={"winner":"Soviet","turns":[{"german_controlled_cities":2,"soviet_controlled_cities":3}]}
            report=m.source_for(root,1).parent/"report.txt";report.parent.mkdir(parents=True)
            report.write_text("STRATEGY MOVE: German X\nSTRATEGY MOVE: Soviet Y\nSTRATEGY ATTACK: Soviet combat target=1103 odds=3 score=4 attackers=2\n")
            side=m.bilateral_evidence(root,facts)
            self.assertEqual(side["German"]["moves_by_turn"],[1])
            self.assertEqual(side["Soviet"]["objective_attacks_by_turn"],[1])
            self.assertTrue(side["Soviet"]["winner"])
    def test_summary_and_lock(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=m.training_dir(root,True);rec=Recovery()
            self.assertEqual(m.reusable_remote_summary(root,rec),{"status":"not_started"})
            name=m.campaign_name(125)
            report={"facts":{"campaign":name,"winner":"Soviet","verified_turns":7,"final_sha256":"native","recovery_events":0},
                    "local_ai":{"status":"completed","advisory":"Actual archived text"}}
            path=folder/(name+".json");path.write_text(json.dumps(report))
            b=folder/"batch-reusable-20261230T210000Z-123456abcdef";b.mkdir()
            state={"schema":1,"batch_id":b.name,"created_utc":"2026-12-30T21:00:00+00:00","status":"running","deadline_utc":"2026-12-30T22:00:00+00:00","current_campaign":m.campaign_name(126),
               "completed":[{"campaign":name,"winner":"Soviet","final_sha256":"native","report_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"local_ai":"completed"}]}
            (b/"batch.json").write_text(json.dumps(state))
            initial=(b/"batch.json").read_bytes()
            lock=folder/".reusable-training.lock"
            with lock.open("w") as f:
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
                summary=m.reusable_remote_summary(root,rec)
                self.assertTrue(summary["workflow_lock_active"])
            self.assertEqual(summary["recent_advisories"][0]["saved_advisory"],"Actual archived text")
            self.assertEqual(summary["wins"],{"Soviet":1})
            self.assertEqual((b/"batch.json").read_bytes(),initial)
            path.write_text("changed")
            with self.assertRaisesRegex(RuntimeError,"checksum changed"):m.reusable_remote_summary(root,rec)
    def test_no_invented_advisory(self):
        with patch.object(m,"local_ollama_json",side_effect=TimeoutError):
            result=m.evaluate_with_ollama({},{"status":"available"})
        self.assertEqual(result["status"],"failed")
        self.assertNotIn("bilateral",result)

if __name__=="__main__":unittest.main()
