"""PMS Nexus Cloud: trial and subscription state of this hotel.

Hosted hotels carry their plan in site_config.json, written by the hosting
side (hotel_provision.py at signup, later billing):

    nexus_status       trial | active | past_due | read_only | cancelled
    nexus_trial_ends   YYYY-MM-DD, last day of the trial
    nexus_paid_until   YYYY-MM-DD, last paid day (active plans)
    nexus_max_rooms    room limit of the plan (0 = no limit)
    nexus_billing_key  secret shared with the hosting side, signs billing links

A site without `nexus_status` (self-hosted, the demo, development) is never
limited. When the trial or paid period is over, every request runs in
Frappe's own read-only mode: the database refuses writes, reads work, and
nothing is deleted. Signing in and out and resetting a password still work.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import cint, date_diff, getdate, nowdate

LIMITED = {"read_only", "cancelled"}
GRACE_DAYS = 3  # paid plans: days after paid_until before read-only

# Requests that must work in read-only mode (they write session rows).
ALWAYS_ALLOWED = {
	"/login",
	"/api/method/login",
	"/api/method/logout",
	"/api/method/kamra.api.whoami",
	"/api/method/kamra.api.csrf_token",
	"/api/method/kamra.subscription.status",
	"/api/method/kamra.subscription.billing_link",
	"/api/method/frappe.core.doctype.user.user.reset_password",
	"/api/method/frappe.core.doctype.user.user.update_password",
}


def _date(key: str):
	value = frappe.conf.get(key)
	try:
		return getdate(value) if value else None
	except Exception:
		return None


def state() -> dict:
	"""This hotel's plan state. Reads only site config: no database query."""
	status = frappe.conf.get("nexus_status")
	if not status:
		return {"hosted": False, "read_only": False}
	today = getdate(nowdate())
	out = {
		"hosted": True,
		"status": status,
		"plan": frappe.conf.get("nexus_plan") or status,
		"read_only": status in LIMITED,
		"days_left": None,
		"trial_ends": frappe.conf.get("nexus_trial_ends"),
		"paid_until": frappe.conf.get("nexus_paid_until"),
	}
	if status == "trial":
		ends = _date("nexus_trial_ends")
		if ends:
			out["days_left"] = max(date_diff(ends, today) + 1, 0)  # the last day counts
			out["read_only"] = today > ends
		if out["read_only"]:
			out["status"] = "trial_ended"
	elif status in ("active", "past_due"):
		until = _date("nexus_paid_until")
		if until:
			out["days_left"] = max(date_diff(until, today) + 1, 0)
			out["read_only"] = date_diff(today, until) > GRACE_DAYS
		if out["read_only"]:
			out["status"] = "expired"
	return out


BILLING_ROLES = {"System Manager", "Hotel Admin", "Administrator"}


@frappe.whitelist()
def status() -> dict:
	"""For the banner in the app."""
	s = state()
	if s.get("hosted"):
		s["can_manage"] = bool(BILLING_ROLES & set(frappe.get_roles()))
		s["max_rooms"] = cint(frappe.conf.get("nexus_max_rooms"))
		s["choose_plan_url"] = "https://aunexus.in/contact/"
	return s


@frappe.whitelist()
def billing_link() -> str:
	"""A short-lived signed link to this hotel's Plans & Billing page."""
	key = frappe.conf.get("nexus_billing_key")
	if not key:
		frappe.throw(_("Online billing isn't set up for this hotel yet."))
	if not BILLING_ROLES & set(frappe.get_roles()):
		frappe.throw(_("Only the hotel's admin can manage the plan."), frappe.PermissionError)
	site = frappe.local.site
	exp = int(time.time()) + 3600
	sig = hmac.new(key.encode(), f"billing:{site}:{exp}".encode(), hashlib.sha256).hexdigest()
	base = frappe.conf.get("nexus_billing_base") or "https://pms.aunexus.in/billing"
	return f"{base}?{urlencode({'site': site, 'exp': exp, 'sig': sig})}"


def check_room_limit(doc, method=None) -> None:
	"""Room before_insert: the plan's room limit (hosted hotels only)."""
	limit = cint(frappe.conf.get("nexus_max_rooms"))
	if not frappe.conf.get("nexus_status") or limit <= 0:
		return
	if frappe.db.count("Room") >= limit:
		frappe.throw(
			_("Your plan allows up to {0} rooms. Upgrade your plan to add more (banner at the top, or Plans & Billing).").format(limit),
			title=_("Room limit reached"),
		)


def enforce_read_only() -> None:
	"""before_request: put the request in read-only mode when the plan has run out."""
	request = getattr(frappe.local, "request", None)
	if request is None or not frappe.conf.get("nexus_status"):
		return
	if request.path in ALWAYS_ALLOWED or not state()["read_only"]:
		return
	# Frappe's maintenance read-only mode (frappe.app.setup_read_only_mode):
	# the flag tells Frappe not to write session updates, and the open
	# transaction becomes READ ONLY, so the database itself refuses writes.
	frappe.flags.read_only = True
	frappe.local.flags.nexus_read_only = True
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- keep the session refresh done before this hook
	frappe.db.begin(read_only=True)
