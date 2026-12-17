"""No live requests, publishing or notifications."""
from datetime import date, datetime
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "automation"))
import daily_status as status
import discord_digest as discord
import edition_guard as guard

DAY = date(2026, 12, 17)
SCHEDULE = {
    "GITHUB_EVENT_NAME":"schedule", "GITHUB_RUN_ATTEMPT":"1",
    "GITHUB_REPOSITORY":"SmileMaskL/benefit-hunter", "GITHUB_REF":"refs/heads/main",
}


class Guard(unittest.TestCase):
    def decide(self, hour, minute, day=17, exists=False, **override):
        moment = datetime(2026, 12, day, hour, minute, tzinfo=guard.KST)
        with patch.dict(os.environ, {**SCHEDULE, **override}, clear=True):
            return guard.choose(moment, "23 7 * * 1-5", exists)[0]

    def test_delayed_slot_only_when_today_is_missing(self):
        self.assertEqual(self.decide(2,59), "defer")
        self.assertEqual(self.decide(3,0), "build")
        self.assertEqual(self.decide(3,8), "build")
        self.assertEqual(self.decide(3,8,exists=True), "defer")
        self.assertEqual(self.decide(16,23,exists=True), "inspect")
        self.assertEqual(self.decide(23,44), "build")
        self.assertEqual(self.decide(23,45), "defer")

    def test_not_weekends_forks_or_retry(self):
        self.assertEqual(self.decide(3,8,day=19), "defer")
        self.assertEqual(self.decide(3,8,day=20), "defer")
        for key in SCHEDULE:
            with self.subTest(key=key):
                self.assertEqual(self.decide(3,8,**{key:"other"}), "defer")
        self.assertEqual(self.decide(17,0,GITHUB_RUN_ATTEMPT="2"), "defer")


class Receipt(unittest.TestCase):
    def test_step_emits_only_fixed_status_and_calls_run_once(self):
        for result in ["accepted","uncertain","duplicate","withheld","disabled"]:
            with self.subTest(result=result), TemporaryDirectory(dir=ROOT/"tests") as d:
                out = Path(d)/"out"
                with patch.dict(os.environ, {"GITHUB_OUTPUT":str(out)}, clear=True), \
                     patch.object(discord, "run", return_value=result) as call, \
                     patch("sys.stdout", new=io.StringIO()):
                    code = discord.main()
                call.assert_called_once()
                self.assertEqual(code, int(result in ("uncertain","withheld")))
                self.assertEqual(out.read_text(encoding="utf-8"), "notice_result="+result+"\n")

    def test_reporting_error_cannot_trigger_another_send(self):
        with patch.dict(os.environ, {"GITHUB_OUTPUT":str(ROOT/"tests")}, clear=True), \
             patch.object(discord, "run", return_value="accepted") as call, \
             patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(discord.main(), 1)
            call.assert_called_once()

    def test_workflow_has_matching_labels_and_one_sender(self):
        workflow = (ROOT/".github/workflows/daily-digest.yml").read_text("utf-8")
        for label in status.OUTCOMES:
            self.assertEqual(workflow.count("name: "+label), 1)
        self.assertEqual(workflow.count("run: python3 -I -S -B automation/discord_digest.py"),1)
        self.assertEqual(workflow.count("- cron:"), 5)
        self.assertEqual(workflow.count("runs-on: ubuntu-latest"), 4)

    def test_no_receipt_is_not_success(self):
        for tag, codes, expected in [
            (False, [], "pending"), (True, [], "uncertain"),
            (True, ["duplicate"], "uncertain"), (False, ["accepted"], "unknown"),
            (True, ["accepted","duplicate"], "accepted"),
            (True, ["accepted","unknown"], "uncertain"),
            (True, ["accepted","accepted"], "duplicate"),
            (False, ["withheld"], "withheld"),
        ]:
            actions = dict(claim=tag, runs=[dict(outcome=x) for x in codes])
            self.assertEqual(status.outcome(actions),expected)
        self.assertEqual(status.outcome(None),"unknown")

    def test_api_observer_kst_and_skipped_markers(self):
        def read(path):
            if path.startswith("/git/"):
                return [dict(ref="refs/tags/benefit-notice-2026-12-17")]
            if path.startswith(status.WORKFLOW):
                return {"workflow_runs":[dict(id=n,run_number=n,created_at=stamp,
                    event="schedule",status="completed",conclusion="success",run_attempt=1)
                    for n,stamp in [(2,"2026-12-16T18:08:01Z"),(1,"2026-12-16T14:59:59Z")]]}
            self.assertIn("/2/jobs",path)
            return {"total_count":1,"jobs":[dict(name="discord-public-digest",conclusion="success",
                    steps=[dict(name=k,conclusion="success" if v=="accepted" else "skipped")
                           for k,v in status.OUTCOMES.items()])]}
        result=status.read_actions(read,DAY)
        self.assertEqual(len(result["runs"]),1)
        self.assertEqual(result["runs"][0]["time"],"03:08")
        self.assertEqual(status.outcome(result),"accepted")

    def test_check_published_fixture_does_not_call_any_api(self):
        import json
        docs=ROOT/"docs"
        issue=json.loads((docs/"daily.json").read_text("utf-8-sig"))
        latest=date.fromisoformat(issue["date"])
        with patch.object(status.edition,"_fetch",
                          side_effect=lambda op,name,url,nonce: (docs/name).read_bytes()):
            result=status.read_site(None,latest)
        self.assertTrue(result["current"])
        self.assertEqual(result["count"],issue["count"])


if __name__ == "__main__":
    unittest.main()
