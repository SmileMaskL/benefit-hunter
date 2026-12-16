"""Offline-only cases for the existing one-per-day notice claim."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_discord_recovery as base


class OwnerRecovery(unittest.TestCase):
    # Share the existing simulated GitHub/Discord fixtures without running
    # inherited test cases a second time.
    setUp = base.Recovery.setUp
    tearDown = base.Recovery.tearDown
    mock = base.Recovery.mock
    github = base.Recovery.github
    attempt = base.Recovery.attempt

    def owner_recovery(self):
        self.env.update(
            GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_ACTOR="SmileMaskL",
            GITHUB_TRIGGERING_ACTOR="SmileMaskL", RECOVERY_DAY=base.DAY,
            GITHUB_RUN_ID="123", GITHUB_SHA=base.PARENT, VERIFIED_MAIN=base.EDITION,
        )
        self.origin.update(
            event="workflow_dispatch", actor={"login":"SmileMaskL"},
            triggering_actor={"login":"SmileMaskL"},
            display_title="Benefit Hunter recovery " + base.DAY,
        )
        self.head = base.EDITION

    def later_schedule(self):
        self.env.update(GITHUB_EVENT_NAME="schedule", RECOVERY_DAY="",
                        GITHUB_RUN_ID="234", GITHUB_SHA=base.CURRENT,
                        VERIFIED_MAIN=base.CURRENT)
        self.head = base.CURRENT

    def test_owner_then_schedule_share_one_claim(self):
        self.owner_recovery()
        self.assertEqual(self.attempt(), "accepted")
        self.later_schedule()
        self.assertEqual(self.attempt(), "duplicate")
        self.assertEqual(self.claims, [{"ref":base.REF, "sha":base.EDITION}])
        self.post.assert_called_once()

    def test_schedule_can_finish_verified_owner_recovery(self):
        self.owner_recovery()
        self.assertEqual(self.attempt(PUBLIC_OK="false"), "withheld")
        self.gh.assert_not_called()
        self.later_schedule()
        self.assertEqual(self.attempt(), "accepted")
        self.assertEqual(self.attempt(), "duplicate")
        self.post.assert_called_once()

    def test_invalid_caller_stops_before_contact(self):
        self.owner_recovery()
        for key, bad in (
            ("RECOVERY_DAY", ""), ("RECOVERY_DAY", "2026-12-15"),
            ("GITHUB_ACTOR", "other"), ("GITHUB_TRIGGERING_ACTOR", "other"),
            ("GITHUB_RUN_ATTEMPT", "2"), ("GITHUB_RUN_ID", "124"),
            ("GITHUB_SHA", base.CURRENT), ("VERIFIED_MAIN", base.CURRENT),
            ("GITHUB_EVENT_NAME", "repository_dispatch"), ("FORCE", "true"),
            ("ARCHIVE_ADDED_ONCE", "false"), ("GITHUB_REF", "refs/heads/topic"),
            ("BENEFIT_DISCORD_ENABLED", "false"), ("PUBLIC_REPO", "false"),
        ):
            with self.subTest(key=key, value=bad):
                self.assertIn(self.attempt(**{key:bad}), ("disabled", "withheld"))
        self.gh.assert_not_called()
        self.post.assert_not_called()

    def test_owner_cannot_adopt_schedule_or_mismatched_run(self):
        self.owner_recovery()
        for key, bad in (
            ("event", "schedule"), ("run_attempt", 2), ("head_sha", base.CURRENT),
            ("head_branch", "other"), ("created_at", "2026-12-14T18:50:00Z"),
            ("id", 234), ("path", ".github/workflows/other.yml"),
        ):
            with self.subTest(key=key), patch.dict(self.origin, {key:bad}):
                self.assertEqual(self.attempt(), "withheld")
        self.assertFalse(self.claims)
        self.post.assert_not_called()

    def test_neither_caller_accepts_an_ordinary_or_foreign_dispatch(self):
        self.owner_recovery()
        for scheduled in (False, True):
            if scheduled:
                self.later_schedule()
            for key, bad in (
                ("actor", {"login":"other"}), ("triggering_actor", None),
                ("triggering_actor", {"login":"other"}), ("actor", {}),
                ("display_title", "Benefit Hunter recovery 2026-12-15"),
                ("display_title", "Benefit Hunter recovery " + base.DAY + " "),
                ("display_title", "Daily digest"), ("event", "push"),
            ):
                with self.subTest(key=key, scheduled=scheduled), patch.dict(self.origin, {key:bad}):
                    self.assertEqual(self.attempt(), "withheld")
        self.assertFalse(self.claims)
        self.post.assert_not_called()

    def test_owner_timeout_cannot_be_replayed_by_schedule(self):
        self.owner_recovery()
        self.post.side_effect = TimeoutError()
        self.assertEqual(self.attempt(), "uncertain")
        self.later_schedule()
        self.assertEqual(self.attempt(), "duplicate")
        self.post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
