"""Offline regression/fault tests; no native VASSAL module or Mac required."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from contextlib import ExitStack
import athena_play as p


class ReadOnlyRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.run=self.root/"Campaigns"/p.campaign_name(125)
        self.run.mkdir(parents=True)
        self.source=p.source_for(self.run,2)
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(b"fixture")
        self.base=MagicMock()
        self.base.digest.side_effect=lambda path:p.JAR_SHA if path.name=="native.jar" else "hash"
        self.system=MagicMock()
        self.system.players.return_value=[]
        self.system.all_players.return_value=[]
        self.player=SimpleNamespace(pid=55)
        self.evidence=MagicMock()
        self.recovery=MagicMock()
        self.path=self.run/"journal.json"
        self.state={"status":"stopped","completed_stage":2,"apply_started_stage":2,
                    "player_pid":55,"player_source":str(self.source),"player_profile":"isolated",
                    "native_controller_sha256":p.JAR_SHA,"controller_sha256":"hash"}
        p.reliability_begin(self.run)
        self.exc=p.ReadOnlyPlayerExit("dry-run",3,55,self.source,"hash")

    def test_exit_before_dry_run_attach(self):
        with self.assertRaises(p.ReadOnlyPlayerExit):
            p.native_call(self.base,self.recovery,self.evidence,self.system,self.player,
                          self.root/"native.jar",self.source,self.run/"dry","dry-run",3,"hash")
        self.assertEqual(p.reliability_read(self.run)["events"][-1]["kind"],"unexpected_player_exit")
        self.system.check_command.assert_not_called()

    def test_exit_before_apply_routes_to_existing_transaction_guard(self):
        with self.assertRaises(p.InterruptedApply):
            p.native_call(self.base,self.recovery,self.evidence,self.system,self.player,
                          self.root/"native.jar",self.source,self.run/"apply","apply",3,"hash")
        self.system.check_command.assert_not_called()

    def test_exit_during_final_reload_and_no_unsafe_receipt(self):
        self.system.players.side_effect=[[55],[]]
        with patch.object(p.subprocess,"run",return_value=SimpleNamespace(returncode=1)):
            with self.assertRaises(p.ReadOnlyPlayerExit):
                p.native_call(self.base,self.recovery,self.evidence,self.system,self.player,
                              self.root/"native.jar",self.source,self.run/"verify","verify-final",3,"hash")
        self.assertEqual(p.reliability_read(self.run)["events"][-1]["mode"],"verify-final")

    def test_native_rule_assertion_blocks_recovery_even_if_player_exits(self):
        self.system.players.side_effect=[[55],[]]
        def native(args,**kwargs):
            Path(args[8]).write_text("STOP: rule assertion\n")
            return SimpleNamespace(returncode=1)
        with patch.object(p.subprocess,"run",side_effect=native):
            with self.assertRaisesRegex(RuntimeError,"unsafe or contradictory") as err:
                p.native_call(self.base,self.recovery,self.evidence,self.system,self.player,
                              self.root/"native.jar",self.source,self.run/"dry","dry-run",3,"hash")
        self.assertNotIsInstance(err.exception,p.ReadOnlyPlayerExit)

    def test_unsafe_read_only_receipt_and_live_pid_are_held(self):
        f=self.run/"dry";f.mkdir()
        (f/"report.txt").write_text("ACTION START: unexpected\n")
        with self.assertRaisesRegex(RuntimeError,"unsafe or contradictory"):
            p.readonly_exit_or_hold(self.base,self.system,self.player,self.source,"hash",f,"dry-run",3)
        (f/"report.txt").unlink()
        self.system.all_players.return_value=[55]
        with self.assertRaisesRegex(RuntimeError,"not proved"):
            p.readonly_exit_or_hold(self.base,self.system,self.player,self.source,"hash",f,"dry-run",3)

    def recover(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(p,"select_run",return_value=((self.run,self.path,self.state),{},False)))
            stack.enter_context(patch.object(p,"check_history",return_value=(2,self.source,"hash")))
            stack.enter_context(patch.object(p,"resume_details",return_value=(self.source,"hash",0)))
            stack.enter_context(patch.object(p,"scoped_reload_system",return_value=self.system))
            p.recover_readonly_exit(self.base,self.recovery,self.evidence,self.root,self.run,self.exc,1)

    def test_recovery_credits_only_verified_final_and_preserves_checkpoint(self):
        p.reliability_event(self.run,"unexpected_player_exit",3,"dry-run",55)
        self.recover()
        self.assertEqual(json.loads(self.path.read_text())["read_only_exit_retries"],1)
        self.assertEqual(self.source.read_bytes(),b"fixture")
        self.assertEqual(p.reliability_summary(self.root)["verified_recovered_exits"],0)
        p.reliability_finish(self.run,"passed",100)
        self.assertEqual(p.reliability_summary(self.root)["verified_recovered_exits"],1)

    def test_unknown_apply_and_mismatched_hash_are_held(self):
        p.reliability_event(self.run,"unexpected_player_exit",3,"dry-run",55)
        for update in ({"apply_intent":{"turn":3}},{"controller_sha256":"different"},
                       {"player_pid":56},{"read_only_exit_retries":2}):
            with self.subTest(update=update),patch.dict(self.state,update):
                with self.assertRaises(RuntimeError):self.recover()
        self.assertFalse(self.path.exists())

    def test_duplicate_exact_player_holds(self):
        self.system.all_players.return_value=[99]
        p.reliability_event(self.run,"unexpected_player_exit",3,"dry-run",55)
        with self.assertRaisesRegex(RuntimeError,"Another Player holds"):self.recover()
        self.assertFalse(self.path.exists())

    def test_missing_or_wrong_evidence_holds(self):
        with self.assertRaisesRegex(RuntimeError,"Missing process loss"):self.recover()
        p.reliability_event(self.run,"native_client_failure",3,"dry-run",55)
        with self.assertRaisesRegex(RuntimeError,"Latest process loss"):self.recover()
        self.assertFalse(self.path.exists())

    def execute(self,may_retry):
        return p.execute_with_readonly_recovery(SimpleNamespace(root=self.root),self.evidence,
                self.base,self.recovery,None,None,None,self.run,self.root/"native.jar",may_retry)

    def test_same_campaign_and_policy_retry(self):
        with patch.object(p,"execute_one",side_effect=[self.exc,0]) as native, \
             patch.object(p,"recover_readonly_exit") as recover:
            self.assertEqual(self.execute(lambda:True),0)
        self.assertEqual(native.call_count,2)
        self.assertEqual(native.call_args_list[0],native.call_args_list[1])
        self.assertEqual(recover.call_args.args[4],self.run)

    def test_retry_cap_stop_and_unknown_failure(self):
        for failure,permit,calls,retries in ((self.exc,True,3,2),(self.exc,False,1,0),
                                              (RuntimeError("unknown rule"),True,1,0)):
            with self.subTest(failure=failure,permit=permit), \
                 patch.object(p,"execute_one",side_effect=failure) as native, \
                 patch.object(p,"recover_readonly_exit") as recover:
                with self.assertRaises(type(failure)):self.execute(lambda:permit)
                self.assertEqual(native.call_count,calls)
                self.assertEqual(recover.call_count,retries)

    def test_recovery_elapsed_counts_all_attempts(self):
        p.reliability_finish(self.run,"stopped",80)
        p.reliability_finish(self.run,"stopped",50)
        p.reliability_finish(self.run,"passed",70)
        self.assertEqual(p.reliability_read(self.run)["elapsed_seconds"],200)

if __name__=="__main__":
    unittest.main()
