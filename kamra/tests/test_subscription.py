from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from kamra import subscription

TODAY = "2026-12-12"


def plan(**conf):
	"""state() with these site-config keys, on a fixed day."""
	with patch.dict(frappe.conf, conf, clear=False), patch.object(subscription, "nowdate", return_value=TODAY):
		for key in ("nexus_status", "nexus_trial_ends", "nexus_paid_until"):
			if key not in conf:
				frappe.conf.pop(key, None)
		return subscription.state()


class TestSubscriptionState(UnitTestCase):
	"""Hosted hotels go read-only after the trial / paid period; nothing else does."""

	def test_self_hosted_is_never_limited(self):
		self.assertEqual(plan(), {"hosted": False, "read_only": False})

	def test_trial_counts_the_last_day(self):
		s = plan(nexus_status="trial", nexus_trial_ends="2026-12-25")
		self.assertFalse(s["read_only"])
		self.assertEqual(s["days_left"], 14)
		self.assertEqual(plan(nexus_status="trial", nexus_trial_ends=TODAY)["days_left"], 1)
		self.assertFalse(plan(nexus_status="trial", nexus_trial_ends=TODAY)["read_only"])

	def test_trial_ended_is_read_only(self):
		s = plan(nexus_status="trial", nexus_trial_ends="2026-12-11")
		self.assertTrue(s["read_only"])
		self.assertEqual(s["status"], "trial_ended")
		self.assertEqual(s["days_left"], 0)

	def test_paid_plan_has_grace_days(self):
		self.assertFalse(plan(nexus_status="active", nexus_paid_until="2026-12-09")["read_only"])
		s = plan(nexus_status="active", nexus_paid_until="2026-12-08")
		self.assertTrue(s["read_only"])
		self.assertEqual(s["status"], "expired")

	def test_manual_read_only_and_cancelled(self):
		self.assertTrue(plan(nexus_status="read_only")["read_only"])
		self.assertTrue(plan(nexus_status="cancelled")["read_only"])

	def test_bad_date_does_not_lock_the_hotel(self):
		self.assertFalse(plan(nexus_status="trial", nexus_trial_ends="not-a-date")["read_only"])


class TestBillingLink(UnitTestCase):
	def test_link_is_signed_for_this_site(self):
		import hashlib, hmac
		from urllib.parse import parse_qs, urlsplit
		with patch.dict(frappe.conf, {"nexus_billing_key": "k" * 64}), \
				patch.object(frappe, "get_roles", return_value=["Hotel Admin"]):
			url = subscription.billing_link()
		q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
		self.assertEqual(q["site"], frappe.local.site)
		want = hmac.new(b"k" * 64, f"billing:{q['site']}:{q['exp']}".encode(), hashlib.sha256).hexdigest()
		self.assertEqual(q["sig"], want)

	def test_staff_cannot_open_billing(self):
		with patch.dict(frappe.conf, {"nexus_billing_key": "k"}), \
				patch.object(frappe, "get_roles", return_value=["Front Desk"]):
			self.assertRaises(frappe.PermissionError, subscription.billing_link)

	def test_room_limit(self):
		with patch.dict(frappe.conf, {"nexus_status": "active", "nexus_max_rooms": 2}), \
				patch.object(frappe.db, "count", return_value=2):
			self.assertRaises(frappe.ValidationError, subscription.check_room_limit, None)
		with patch.dict(frappe.conf, {"nexus_status": "active", "nexus_max_rooms": 0}), \
				patch.object(frappe.db, "count", return_value=500):
			subscription.check_room_limit(None)  # 0 = unlimited
