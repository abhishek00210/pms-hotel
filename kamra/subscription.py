"""PMS Nexus Cloud: trial and subscription state of this hotel.

Hosted hotels carry their plan in site_config.json, written by the hosting
side (hotel_provision.py at signup, later billing):

    nexus_status       trial | active | past_due | read_only | cancelled
    nexus_trial_ends   YYYY-MM-DD, last day of the trial
    nexus_paid_until   YYYY-MM-DD, last paid day (active plans)
    nexus_max_rooms    room limit of the plan (0 = no limit)
    nexus_features     "all", "none" or a comma list of FEATURES the plan has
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
		s["locked"] = locked_features()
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
	# the room count is signed too: a plan smaller than the hotel isn't sold
	rooms = frappe.db.count("Room")
	sig = hmac.new(key.encode(), f"billing:{site}:{exp}:{rooms}".encode(), hashlib.sha256).hexdigest()
	base = frappe.conf.get("nexus_billing_base") or "https://pms.aunexus.in/billing"
	return f"{base}?{urlencode({'site': site, 'exp': exp, 'rooms': rooms, 'sig': sig})}"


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


# --- plan features ------------------------------------------------------------
# Only what a plan can leave out. Front desk, billing, night audit,
# housekeeping, the booking page, the channel manager, daily prices and the
# standard reports are in every plan.

FEATURES = {
	"pos": "Restaurant POS",
	"seasonal_pricing": "Seasonal pricing",
	"laundry": "Laundry",
	"tickets": "Service tickets",
	"ai": "AI assistant",
	"banquets": "Banquets and events",
	"kitchen_stock": "Kitchen stock",
	"finance": "Advanced finance",
	"report_builder": "Report builder",
}

# kamra module -> the feature its guarded endpoints belong to
MODULE_FEATURE = {
	"pos": "pos", "pos_interface": "pos", "pos_refunds": "pos",
	"menu_import": "pos", "menu_modifiers": "pos",
	"laundry": "laundry", "tickets": "tickets", "assistant": "ai",
	"banquet": "banquets", "banquet_ops": "banquets",
	"inventory": "kitchen_stock", "payables": "finance", "books": "finance",
}
# single endpoints of a module that is otherwise in every plan
ENDPOINT_FEATURE = {
	"custom_reports.save_custom_report": "report_builder",
	"custom_reports.run_custom_report": "report_builder",
}
# Work that was open when the plan changed can still be finished (the
# checkout dialog settles these), and shared screens can still read.
ALWAYS_OPEN = {
	"pos.outlets", "pos.bill_data", "pos.deliver_order", "pos.pay_order",
	"laundry.return_items", "laundry.deliver_laundry", "laundry.laundry_status",
	"inventory.ingredients", "inventory.menu_recipe", "inventory.recipe_overview",
	"inventory.untrack_item_stock", "inventory.cancel_stock_entry",
}
# New records through Frappe's own document API (Desk, /api/resource)
DOCTYPE_FEATURE = {
	"POS Order": "pos", "POS Outlet": "pos", "Menu Item": "pos",
	"Season": "seasonal_pricing", "Rate Restriction": "seasonal_pricing",
	"Laundry Order": "laundry", "Service Ticket": "tickets",
	"Venue": "banquets", "Venue Booking": "banquets", "Banquet Menu": "banquets",
	"Ingredient": "kitchen_stock",
}


def locked_features() -> list[str]:
	"""Features this hotel's plan leaves out. None for a trial, or a site
	that isn't hosted or has no feature list."""
	raw = str(frappe.conf.get("nexus_features") or "").strip()
	if not frappe.conf.get("nexus_status") or raw in ("", "all"):
		return []
	has = {f.strip() for f in raw.split(",")}
	return [f for f in FEATURES if f not in has]


def require_feature(feature: str | None) -> None:
	# scheduled jobs and the console have no request: never limited
	if not feature or not getattr(frappe.local, "request", None):
		return
	if feature in locked_features():
		frappe.throw(
			_("{0} is not in your plan. Upgrade in Plans & Billing to use it. Your data is safe.").format(
				_(FEATURES[feature])),
			frappe.PermissionError, title=_("Not in your plan"))


def check_endpoint(fn) -> None:
	"""Called by every kamra.authz guard, so the desk, REST, the assistant
	and MCP all meet the same lock."""
	module = fn.__module__
	if not module.startswith("kamra."):
		return
	module = module[6:]
	name = f"{module}.{fn.__name__}"
	if name not in ALWAYS_OPEN:
		require_feature(ENDPOINT_FEATURE.get(name) or MODULE_FEATURE.get(module))


def check_doctype(doc, method=None) -> None:
	"""before_insert / on_update of DOCTYPE_FEATURE: the document API can't
	go around a lock. Kamra's own code (a daily price is stored as a Season)
	is not stopped here."""
	from kamra.authz import generic_edit
	if generic_edit():
		require_feature(DOCTYPE_FEATURE.get(doc.doctype))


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
