import json, unittest
from unittest.mock import patch,MagicMock
from pathlib import Path
import athena_play as p

class ReportingTests(unittest.TestCase):
    def test_bounded_remote_keeps_decision_fields(self):
        sample={"batch_id":"batch-reusable-20261231T181820Z-123456789abc","status":"completed","completed":49,"wins":{"German":26,"Soviet":23},"local_evaluations":49,"stop_reason":"deadline reserve","current_campaign":None,"workflow_lock_active":False,"evaluation_queue":{"pending":1,"recovered":1},
        "policies":{"session":{"baseline":{"games":24,"german_wins":7},"candidate":{"games":25,"german_wins":19}}},
        "reliability_session":{"monitored_campaigns":49,"unexpected_player_exits":0,"event_counts":{"native_client_failure":9},"full_scope_terminal_coverage":True,"recent_events":[{"detail":"x"*2000} for _ in range(4)]},
        "reliability_cumulative":{"monitored_campaigns":51,"unexpected_player_exits":0,"recent_events":[{"detail":"x"*2000} for _ in range(4)]},
        "recent_advisories":[{"campaign":"175","sides":{s:{k:"long"*50 for k in ("success","weakness","hypothesis")} for s in ("German","Soviet")}} for _ in range(2)]}
        result=p.bounded_remote_summary(sample)
        self.assertLessEqual(len(json.dumps(result,separators=(",",":"),ensure_ascii=True).encode()),4300)
        self.assertEqual(result["completed"],49)
        self.assertEqual(result["wins"],{"German":26,"Soviet":23})
        self.assertEqual(result["reliability_session"]["unexpected_player_exits"],0)
        self.assertEqual(result["reliability_session"]["event_counts"],{"native_client_failure":9})
        self.assertEqual(result["status"],"completed")
        self.assertEqual(len(sample["reliability_session"]["recent_events"]),4)
    def test_short_report_unchanged(self):
        self.assertEqual(p.bounded_remote_summary({"status":"not_started"}),{"status":"not_started"})
    def test_prompt_not_conflate_loss_with_success(self):
        with patch.object(p,"local_ollama_json",return_value={"done":True,"response":'{}'}) as api:
            p.evaluate_with_ollama({},{"status":"available"})
        self.assertIn("A loss is never a success",api.call_args.args[2]["system"])
if __name__=="__main__":unittest.main()
