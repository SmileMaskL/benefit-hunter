"""Offline simulations. No external connections, live credentials, or runtime state."""
from pathlib import Path
import json
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "automation"))
import discord_digest as d
import edition_guard as guard

DAY = "2026-12-16"
PARENT, EDITION, CURRENT = ("a" * 40, "b" * 40, "c" * 40)
REF = "refs/tags/benefit-notice-" + DAY


class Recovery(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        self.docs = Path(self.temp.name, "docs")
        (self.docs / "archive").mkdir(parents=True)
        (self.docs / "archive" / (DAY + ".html")).write_text("public")
        link = d.BASE + "archive/" + DAY + ".html"
        obj = dict(count=40, date=DAY, link=link, id=link, title=f"지원금헌터 {DAY} · 지원사업 공고 40건")
        (self.docs / "daily.json").write_text(json.dumps(obj))
        self.env = dict(BENEFIT_DISCORD_ENABLED="true", GITHUB_REPOSITORY=d.REPO,
                        GITHUB_ACTIONS="true", GITHUB_REF="refs/heads/main",
                        GITHUB_EVENT_NAME="schedule", GITHUB_RUN_ATTEMPT="1",
                        RUNNER_ENVIRONMENT="github-hosted", FIRST_DAY=DAY, FORCE="false",
                        ARCHIVE_ADDED_ONCE="true", PUBLIC_REPO="true", PUBLIC_OK="true",
                        PRODUCER_RUN="123", PRODUCER_PARENT=PARENT, EDITION_SHA=EDITION,
                        VERIFIED_MAIN=CURRENT, NOTICE_TOKEN="mock-only")
        self.env[d.SECRET_NAME] = "https://discord.com/api/" + "webhooks/" + "1"*18 + "/" + "x"*55
        self.repo = dict(full_name=d.REPO, private=False, visibility="public",
                         archived=False, disabled=False, default_branch="main")
        self.origin = dict(id=123, head_branch="main", event="schedule", head_sha=PARENT,
                           head_repository=self.repo, repository=self.repo, run_attempt=1,
                           path=".github/workflows/daily-digest.yml", created_at="2026-12-15T18:50:00Z")
        self.claims = []
        self.conflict = False
        self.head = CURRENT
        self.gh = self.mock("_github", side_effect=self.github)
        self.target = self.mock("_target_matches", return_value=True)
        self.post = self.mock("_post", return_value=True)
        self.clock = self.mock("kst_day", return_value=DAY)
        self.net = self.mock("HTTPSConnection", side_effect=AssertionError("offline only"))

    def mock(self, attr, **settings):
        m = patch.object(d, attr, **settings)
        self.addCleanup(m.stop)
        return m.start()

    def tearDown(self):
        self.net.assert_not_called()

    def github(self, token, path, create=None):
        if path == "/git/ref/" + REF[5:]:
            return (200 if self.claims else 404), {}
        if path == "":
            return 200, self.repo
        if path == "/actions/runs/123":
            return 200, self.origin
        if path == "/git/ref/heads/main":
            return 200, {"ref":"refs/heads/main", "object":{"sha":self.head}}
        if path != "/git/refs" or create != {"ref":REF, "sha":EDITION}:
            raise AssertionError("unexpected request")
        self.claims.append(create)
        return (422 if self.conflict else 201), {"ref":REF,"object":{"sha":EDITION,"type":"commit"}}

    def attempt(self, **changes):
        with tempfile.TemporaryDirectory(dir=self.temp.name) as runner:
            return d.run({**self.env, "RUNNER_TEMP": runner, **changes}, self.docs)

    def test_late_public_verification_only_one_notice_across_runners(self):
        self.assertEqual(self.attempt(PUBLIC_OK="false"), "withheld")
        self.gh.assert_not_called()
        self.assertEqual(self.attempt(), "accepted")
        self.assertEqual(self.attempt(), "duplicate")
        self.assertEqual(len(self.claims), 1)
        self.post.assert_called_once()
        msg = json.loads(self.post.call_args.args[2])
        self.assertEqual(msg["allowed_mentions"], {"parse":[]})
        self.assertEqual(msg["content"].count("https://"), 1)

    def test_uncertain_post_never_replayed(self):
        self.post.side_effect = TimeoutError()
        self.assertEqual(self.attempt(), "uncertain")
        self.assertEqual(self.attempt(), "duplicate")
        self.post.assert_called_once()

    def test_wrong_target_then_recovered_before_post(self):
        self.target.return_value = False
        self.assertEqual(self.attempt(), "withheld")
        self.assertFalse(self.claims)
        self.target.return_value = True
        self.assertEqual(self.attempt(), "accepted")

    def test_never_on_manual_force_disabled_old_or_rerun(self):
        for key, value in (("GITHUB_EVENT_NAME","workflow_dispatch"), ("GITHUB_RUN_ATTEMPT","2"),
                           ("BENEFIT_DISCORD_ENABLED","false"), ("FORCE","true"), ("PUBLIC_REPO","false"),
                           ("ARCHIVE_ADDED_ONCE","false"), ("FIRST_DAY","2026-12-15"), ("NOTICE_TOKEN",""),
                           ("PRODUCER_RUN",""), ("GITHUB_REF","refs/heads/dev"), (d.SECRET_NAME,"")):
            self.assertIn(self.attempt(**{key:value}), ("disabled","withheld"))
        self.gh.assert_not_called()
        self.post.assert_not_called()

    def test_foreign_changed_or_non_automatic_origin(self):
        for key, value in (("event","workflow_dispatch"), ("run_attempt",2), ("head_sha",CURRENT),
                           ("head_branch","other"), ("created_at","2026-12-14T18:50:00Z"),
                           ("path",".github/workflows/other.yml"), ("repository",{})):
            with patch.dict(self.origin, {key:value}):
                self.assertEqual(self.attempt(), "withheld")
        with patch.dict(self.repo, {"private":True}):
            self.assertEqual(self.attempt(), "withheld")
        self.head = PARENT
        self.assertEqual(self.attempt(), "withheld")
        self.assertFalse(self.claims)
        self.post.assert_not_called()

    def test_conflicting_create_or_api_failure_no_post(self):
        self.conflict = True
        self.assertEqual(self.attempt(), "withheld")
        self.gh.side_effect = TimeoutError()
        self.assertEqual(self.attempt(), "withheld")
        self.post.assert_not_called()

    def test_schedule_and_guard_consistency(self):
        yml = (ROOT / ".github/workflows/daily-digest.yml").read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r'- cron: "([^"]+)"', yml)), set(guard.SLOTS))
        self.assertEqual(len(guard.SLOTS),5)
        now = guard.datetime(2026,12,16,13,11,tzinfo=guard.KST)
        for exists, mode in ((True, "inspect"),(False,"build")):
            self.assertEqual(guard.choose(now,"11 4 * * 1-5",exists)[0], mode)
        verify = yml.split("  verify-only:")[1].split("  build-and-publish:")[0]
        self.assertNotIn("NOTICE_TOKEN", verify)
        self.assertNotIn("contents: write", verify)
        self.assertIn("run_name='preflight'", verify)
        self.assertEqual(yml.count("run: python3 -I -S -B automation/discord_digest.py"), 1)
        self.assertIn('if [ "$first" = true ] && [ "$OPT_IN" = true ]', yml)


if __name__ == "__main__":
    unittest.main()
