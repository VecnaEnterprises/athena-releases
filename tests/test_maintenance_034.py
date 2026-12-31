import json, hashlib, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import athena_play as p
import athena_recovery as r

class MaintenanceTests(unittest.TestCase):
    def test_timeout_is_deferred(self):
        with patch.object(p,"local_ollama_json",side_effect=TimeoutError) as api:
            result=p.evaluate_with_ollama({},{"status":"available"})
        self.assertEqual(result["status"],"failed")
        self.assertEqual(api.call_args.kwargs["timeout"],210)
    def test_invalid_format_queued(self):
        with patch.object(p,"local_ollama_json",return_value={"done":True,"response":"not JSON"}):
            self.assertEqual(p.evaluate_with_ollama({},{"status":"available"})["status"],"failed")
    def test_queue_preserves_report_and_validates_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=p.training_dir(root,True);name=p.campaign_name(126)
            facts={"campaign":name,"winner":"Soviet","verified_turns":7,"final_sha256":"final"}
            report=folder/(name+".json");report.write_text(json.dumps({"facts":facts,"local_ai":{"status":"failed"}}))
            original=report.read_bytes();sha=hashlib.sha256(original).hexdigest()
            batch=folder/"batch-reusable-20261231T120000Z-123456789abc";batch.mkdir()
            (batch/"batch.json").write_text(json.dumps({"schema":p.TRAINING_SCHEMA,"batch_id":batch.name,"status":"stopped_at_boundary","completed":[{"campaign":name,"winner":"Soviet","final_sha256":"final","report_sha256":sha,"local_ai":"failed"}]}))
            self.assertEqual(p.evaluation_queue_status(root,r)["pending"],1)
            retry=folder/"EvaluationRetries";retry.mkdir()
            sides={s:{"success":"fact","weakness":"unknown","hypothesis":"test"} for s in ("German","Soviet")}
            sidecar=retry/(name+".json")
            record={"campaign":name,"report_sha256":sha,"final_sha256":"final","local_ai":{"status":"completed","bilateral":sides}}
            sidecar.write_text(json.dumps(record))
            self.assertEqual(p.evaluation_queue_status(root,r),{"pending":0,"recovered":1,"oldest_pending":None})
            self.assertEqual(original,report.read_bytes())
            record["report_sha256"]="wrong";sidecar.write_text(json.dumps(record))
            with self.assertRaises(RuntimeError):p.evaluation_queue_status(root,r)
    def test_fixed_authorization(self):
        for action in r.MAINTENANCE_ACTIONS:
            args=["--maintenance-action",action]+(["--approved-maintenance"] if action in r.MUTATING_MAINTENANCE else [])
            self.assertEqual(r.parse_request(args).maintenance_action,action)
        with self.assertRaises(SystemExit):r.parse_request(["--maintenance-action","resolve-startup"])
        with self.assertRaises(SystemExit):r.parse_request(["--maintenance-action","ollama-health","--approved-maintenance"])
        with self.assertRaises(SystemExit):r.parse_request(["--maintenance-action","resume-training","--approved-maintenance","--training-minutes","60"])
if __name__=="__main__":unittest.main()
