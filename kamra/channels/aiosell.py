"""AioSell adapter - https://apidocs.aiosell.com/

Indian channel manager (+ revenue management) popular with budget and
mid-market properties. This adapter is transport only: it speaks AioSell's
`/api/v2/cm` wire format on both sides and hands Kamra's normalized shapes to
kamra.channel_manager, where every consequence (booking creation, availability,
pricing, the credit-note cancellation policy, the audit log) lives.

Wire format is fixed by aiosell-api-context.md:
  - Base URL   https://live.aiosell.com/api/v2/cm
  - Auth       HTTP Basic (username + password issued at partner onboarding)
  - Rate push  POST /update-rates/{pms}   {hotelCode, updates:[{startDate,
               endDate, rates:[{roomCode, rateplanCode, rate}]}]}
  - Inv push   POST /update/{pms}         {hotelCode, updates:[{startDate,
               endDate, rooms:[{roomCode, available}]}]}
  - Mapping    GET  /property_details/{hotelCode}?partnerId={pms}
  - Restrict   POST /update-rates/{pms}   {hotelCode, toChannels, updates:[{
               startDate, endDate, rates:[{roomCode, rateplanCode,
               restrictions}]}]} - every restriction key sent, unset = null
  - No-show    POST /marknoshow/{pms}     {hotelCode, bookingId, channel}
               channel is "booking.com" or "gommt" only
  - Fetch      POST /data/{pms}           {type:"reservation", hotelCode,
               startDate, endDate} - the backup for a missed webhook
  - Webhook    Aiosell POSTs book/modify/cancel to a URL WE host; we validate
               the inbound Basic-auth header, resolve the property by hotelCode.

Credentials and the {pms} slug are issued only after partner onboarding. Until
then the connection holds the `<USERNAME>` / `<PASSWORD>` / `<PMS_SLUG>`
placeholders and push_ari reports the connection as pending rather than
pretending to sync. Never hard-code or guess real values.
"""

from __future__ import annotations

import base64
import hmac
import json

import frappe
from frappe.utils import add_days, get_datetime, getdate, nowdate

DEFAULT_BASE = "https://live.aiosell.com/api/v2/cm"
# unresolved placeholders - a connection still carrying these is not live
PLACEHOLDERS = {"", None, "<USERNAME>", "<PASSWORD>", "<PMS_SLUG>"}

# Every restriction key AioSell knows. All are sent on every block: a key we
# don't set goes as null, never omitted (AioSell's own rule).
RESTRICTION_KEYS = ("stopSell", "minimumStay", "maximumStay", "closeOnArrival",
                    "closeOnDeparture", "minimumStayArrival", "maximumStayArrival",
                    "exactStayArrival", "minimumAdvanceReservation",
                    "maximumAdvanceReservation")

# Kamra's channel name (channel_manager.canonical_channel) -> the only channel
# keys AioSell's Mark No Show accepts.
NO_SHOW_CHANNELS = {"Booking.com": "booking.com", "MakeMyTrip": "gommt",
                    "Goibibo": "gommt"}

# property_details changes rarely; it gives the toChannels list for
# restriction pushes. Cached so the hourly push costs no extra call.
CHANNELS_CACHE_SECONDS = 6 * 3600


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------

def _creds(conn):
	"""(username, password, pms_slug, hotel_code) for a connection, or a
	reason string if any is still a placeholder."""
	user = conn.api_username
	pwd = conn.get_password("api_key", raise_exception=False)
	pms = conn.pms_slug
	hotel = conn.external_property_id
	missing = [n for n, v in (("username", user), ("password", pwd),
	                          ("pms slug", pms), ("hotelCode", hotel))
	           if v in PLACEHOLDERS]
	if missing:
		return None, ("AioSell partner credentials pending - set the "
		              f"{', '.join(missing)} on this connection once AioSell "
		              "onboards you as a PMS partner.")
	return (user, pwd, pms, hotel), None


def _base(conn) -> str:
	return (conn.endpoint or DEFAULT_BASE).rstrip("/")


def _post(conn, path: str, payload, user: str, pwd: str):
	"""POST JSON with Basic auth. Returns (ok, body). ok is true only when
	both the HTTP status and AioSell's own `success` flag are good."""
	import requests
	from requests.auth import HTTPBasicAuth

	res = requests.post(f"{_base(conn)}/{path}", json=payload,
	                    auth=HTTPBasicAuth(user, pwd),
	                    headers={"Content-Type": "application/json"},
	                    timeout=20)
	try:
		body = res.json()
	except Exception:
		body = {"raw": res.text[:300]}
	ok = (200 <= res.status_code < 300) and bool(
		body.get("success") or body.get("status"))
	return ok, body


def _runs(days: list[dict]):
	"""Collapse a consecutive per-day series into inclusive [start, end] runs
	of equal value - AioSell pushes are upserts over a date range, so this
	turns 90 daily values into a handful of range blocks."""
	runs = []
	for d in days:
		if runs and runs[-1][2] == d["value"]:
			runs[-1][1] = d["date"]
		else:
			runs.append([d["date"], d["date"], d["value"]])
	return runs


# ---------------------------------------------------------------------------
# Push: Kamra -> AioSell
# ---------------------------------------------------------------------------

def build_push_bodies(hotel_code: str, snapshot) -> tuple[list, list]:
	"""The exact (inventory, rates) update blocks we POST to /update and
	/update-rates for `snapshot`. Split out from push_ari so it can be
	previewed without credentials - handy for showing what a sync sends."""
	inv_updates, rate_updates = [], []
	for rt in snapshot:
		room_code = rt["external_room_id"]
		rate_code = rt.get("external_rate_id")
		# availability -> /update
		for start, end, avail in _runs(
				[{"date": d["date"], "value": int(d["available"])}
				 for d in rt["days"]]):
			inv_updates.append({"startDate": start, "endDate": end,
			                    "rooms": [{"roomCode": room_code,
			                               "available": avail}]})
		# rates -> /update-rates (needs a rate plan; skip rows without one)
		if rate_code:
			for start, end, rate in _runs(
					[{"date": d["date"], "value": round(float(d["rate"]), 2)}
					 for d in rt["days"]]):
				rate_updates.append({"startDate": start, "endDate": end,
				                     "rates": [{"roomCode": room_code,
				                                "rateplanCode": rate_code,
				                                "rate": rate}]})
	return inv_updates, rate_updates


def restrictions_for_day(day: dict) -> dict:
	"""Kamra's strictest rules for one day (pricing.day_restrictions) as
	AioSell's restriction object. Kamra's min / max nights read the arrival
	date, so they go out as the *Arrival fields; what Kamra doesn't model is
	null."""
	r = dict.fromkeys(RESTRICTION_KEYS)
	r.update(stopSell=bool(day.get("stop_sell")),
	         closeOnArrival=bool(day.get("closed_to_arrival")),
	         closeOnDeparture=bool(day.get("closed_to_departure")),
	         minimumStayArrival=int(day.get("min_nights") or 0) or None,
	         maximumStayArrival=int(day.get("max_nights") or 0) or None)
	return r


def build_restriction_updates(plans: list[dict]) -> list[dict]:
	"""Update blocks for /update-rates from
	[{room_code, rate_code, days: [{date, restrictions}]}], equal
	consecutive days collapsed into one range."""
	updates = []
	for p in plans:
		for start, end, restr in _runs([{"date": d["date"], "value": d["restrictions"]}
		                                for d in p["days"]]):
			updates.append({"startDate": start, "endDate": end,
			                "rates": [{"roomCode": p["room_code"],
			                           "rateplanCode": p["rate_code"],
			                           "restrictions": restr}]})
	return updates


def _sent_key(conn) -> str:
	return f"aiosell_restrictions_sent:{conn.name}"


def restriction_plans(conn, snapshot) -> list[dict]:
	"""Per mapped rate plan, the day-by-day restrictions over the snapshot's
	dates. Empty when the property never made a Rate Restriction: then the
	rules a hotel keeps in AioSell itself are left alone (as for Channex).
	Once we have sent some, deleting the last rule still sends a push that
	opens the dates again."""
	from kamra.channel_manager import _mappings
	from kamra.pricing import day_restrictions, restriction_rules

	if not snapshot or not snapshot[0]["days"]:
		return []
	if not frappe.db.exists("Rate Restriction", {"property": conn.property}) \
			and not frappe.db.get_global(_sent_key(conn)):
		return []
	dates = [d["date"] for d in snapshot[0]["days"]]
	plans = []
	for m in _mappings(conn.name):
		if not m.external_rate_id:
			continue
		rules = restriction_rules(conn.property, m.room_type, m.rate_plan,
		                          dates[0], dates[-1])
		plans.append({"room_code": m.external_room_id,
		              "rate_code": m.external_rate_id,
		              "days": [{"date": d, "restrictions":
		                        restrictions_for_day(day_restrictions(rules, d))}
		                       for d in dates]})
	return plans


def channels_from_details(details: dict, operation: str = "rates") -> list[str]:
	"""The OTA keys this hotel is connected to in AioSell, for toChannels."""
	seen = []
	for c in details.get("connected_channels") or []:
		key = c.get("partner_id")
		if c.get("operation") == operation and key and key not in seen:
			seen.append(key)
	return seen


def connected_channels(conn, operation: str = "rates") -> list[str]:
	key = f"kamra:aiosell_channels:{conn.name}:{operation}"
	channels = frappe.cache.get_value(key)
	if not channels:
		channels = channels_from_details(fetch_property_details(conn), operation)
		if channels:  # an empty list is asked again: the first OTA may be new
			frappe.cache.set_value(key, channels, expires_in_sec=CHANNELS_CACHE_SECONDS)
	return channels


def _push_restrictions(conn, updates: list[dict], creds) -> tuple[bool, str]:
	user, pwd, pms, hotel = creds
	try:
		channels = connected_channels(conn, "rates")
	except Exception as exc:
		return False, f"not sent, channel list failed ({type(exc).__name__})"
	if not channels:
		return True, "not sent, no OTA connected in AioSell"
	ok, body = _post(conn, f"update-rates/{pms}",
	                 {"hotelCode": hotel, "toChannels": channels,
	                  "updates": updates}, user, pwd)
	if not ok:
		return False, str(body.get("message") or body)[:120]
	has_rules = frappe.db.exists("Rate Restriction", {"property": conn.property})
	frappe.db.set_global(_sent_key(conn), "1" if has_rules else None)
	return True, "ok"


def push_ari(conn, snapshot) -> tuple[bool, str]:
	"""Push availability (/update) and rates (/update-rates) for the mapped
	room types. `snapshot` is kamra.channel_manager.ari_snapshot's shape, with
	the Villa lockout already applied to the `available` numbers."""
	creds, reason = _creds(conn)
	if not creds:
		return False, reason
	user, pwd, pms, hotel = creds

	inv_updates, rate_updates = build_push_bodies(hotel, snapshot)

	results, ok_all = [], True
	if inv_updates:
		ok, body = _post(conn, f"update/{pms}",
		                 {"hotelCode": hotel, "updates": inv_updates}, user, pwd)
		ok_all = ok_all and ok
		results.append("inv " + ("ok" if ok else str(body.get("message") or body)[:120]))
	if rate_updates:
		ok, body = _post(conn, f"update-rates/{pms}",
		                 {"hotelCode": hotel, "updates": rate_updates}, user, pwd)
		ok_all = ok_all and ok
		results.append("rates " + ("ok" if ok else str(body.get("message") or body)[:120]))
	if not results:
		return False, "No room mappings to push."
	restr_updates = build_restriction_updates(restriction_plans(conn, snapshot))
	if restr_updates:
		ok, note = _push_restrictions(conn, restr_updates, creds)
		ok_all = ok_all and ok
		results.append("restrictions " + note)
	detail = (f"{len(inv_updates)} inv + {len(rate_updates)} rate + "
	          f"{len(restr_updates)} restriction blocks; "
	          + "; ".join(results))
	return ok_all, detail[:280]


def fetch_property_details(conn) -> dict:
	"""GET /property_details - the hotel_id, room_id and rateplan_id codes to
	map Kamra's room types onto. Call this first, once per property."""
	import requests
	from requests.auth import HTTPBasicAuth

	creds, reason = _creds(conn)
	if not creds:
		frappe.throw(reason)
	user, pwd, pms, hotel = creds
	res = requests.get(f"{_base(conn)}/property_details/{hotel}",
	                   params={"partnerId": pms},
	                   auth=HTTPBasicAuth(user, pwd), timeout=20)
	res.raise_for_status()
	return res.json()


# ---------------------------------------------------------------------------
# Webhook: AioSell -> Kamra
# ---------------------------------------------------------------------------

def parse_webhook(conn, payload) -> list[dict]:
	"""AioSell reservation webhook -> Kamra's normalized events.

	book/modify carry the full booking state (rooms[]); cancel carries only
	bookingId. One event per room line; ota_ref is the bookingId for a
	single-room booking, "bookingId-<n>" for each line of a multi-room one, so
	each line is its own idempotent reservation and cancel can still reach the
	whole set via booking_id."""
	action = (payload.get("action") or "book").lower()
	event = "cancel" if "cancel" in action else (
		"modify" if "modif" in action else "book")
	booking_id = str(payload.get("bookingId") or "")
	channel = payload.get("channel") or "OTA"

	if event == "cancel":
		return [{"event": "cancel", "booking_id": booking_id,
		         "ota_ref": booking_id, "channel": channel}]

	guest = payload.get("guest") or {}
	gname = " ".join(p for p in (guest.get("firstName"),
	                             guest.get("lastName")) if p).strip()
	amount = payload.get("amount") or {}
	rooms = payload.get("rooms") or []
	multi = len(rooms) > 1

	out = []
	for i, room in enumerate(rooms):
		occ = room.get("occupancy") or {}
		prices = room.get("prices") or []
		# single-room: use the booking's tax-inclusive total; multi-room: best
		# per-room signal is the sum of its nightly sell rates.
		if multi:
			total = sum(float(p.get("sellRate") or 0) for p in prices)
		else:
			total = float(amount.get("amountAfterTax") or 0)
		out.append({
			"event": event,
			"booking_id": booking_id,
			"ota_ref": f"{booking_id}-{i}" if multi else booking_id,
			"channel": channel,
			"room_type_external_id": str(room.get("roomCode") or ""),
			"external_rate_id": room.get("rateplanCode"),
			"check_in": payload.get("checkin"),
			"check_out": payload.get("checkout"),
			"adults": int(occ.get("adults") or 2),
			"children": int(occ.get("children") or 0),
			"guest_name": room.get("guestName") or gname or "OTA Guest",
			"phone": guest.get("phone") or "",
			"email": guest.get("email") or "",
			"total": total,
			# the channel's own price per night - the reservation locks
			# these (scaled to the total) as its confirmed nightly rates
			"nightly": [{"date": p.get("date"), "amount": float(p.get("sellRate") or 0)}
			            for p in prices if p.get("date")],
			"currency": amount.get("currency") or frappe.db.get_value("Property", conn.property, "currency"),
			"notes": payload.get("specialRequests") or "",
		})
	return out


def _connection_for(hotel_code: str):
	name = frappe.db.get_value(
		"Channel Manager Connection",
		{"provider": "AioSell", "external_property_id": hotel_code, "active": 1},
		"name")
	return frappe.get_doc("Channel Manager Connection", name) if name else None


WEBHOOK_PATH = "/api/method/kamra.channels.aiosell.reservation_webhook"


def preserve_webhook_auth():
	"""`before_request` hook (runs BEFORE Frappe's own auth check).

	Frappe reserves the `Authorization: Basic` header for its own api-key login
	and rejects anything that isn't a valid Frappe key - before allow_guest
	endpoints run. AioSell authenticates its webhook with Basic auth (the
	partner username/password we set), which is NOT a Frappe api key, so Frappe
	would 401 the call before our webhook ever sees it.

	For our webhook path only, stash the header and strip it from the request so
	Frappe treats the call as guest; reservation_webhook then validates the
	stashed credentials itself against the Channel Manager Connection."""
	req = getattr(frappe.local, "request", None)
	if not req or getattr(req, "path", None) != WEBHOOK_PATH:
		return
	auth = req.headers.get("Authorization")
	if auth and auth.startswith("Basic "):
		frappe.local.flags.aiosell_webhook_auth = auth
		# request.headers is read-only; drop it from the WSGI environ so
		# frappe.get_request_header("Authorization") returns None downstream.
		req.environ.pop("HTTP_AUTHORIZATION", None)


def _auth_ok(conn) -> bool:
	"""Constant-time-validate the inbound Basic-auth header against the
	connection's stored credentials. Reads the header preserved by
	preserve_webhook_auth (Frappe strips it during its own auth), falling back
	to the live header for direct calls / tests."""
	header = getattr(frappe.local.flags, "aiosell_webhook_auth", None) \
		or (frappe.get_request_header("Authorization") if frappe.request else None)
	if not header or not header.startswith("Basic "):
		return False
	try:
		user, _, pwd = base64.b64decode(header[6:]).decode("utf-8").partition(":")
	except Exception:
		return False
	exp_user = conn.api_username or ""
	exp_pwd = conn.get_password("api_key", raise_exception=False) or ""
	if not exp_user or not exp_pwd:
		return False  # unconfigured connection: never accept empty creds
	return (hmac.compare_digest(user, exp_user)
	        and hmac.compare_digest(pwd, exp_pwd))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def reservation_webhook(**kwargs):
	"""The single URL we host and hand to AioSell at onboarding:
	/api/method/kamra.channels.aiosell.reservation_webhook

	One endpoint for book / modify / cancel, differentiated by `action` and
	routed to a property by `hotelCode`. Validates Basic auth, answers
	instantly, and does the real work off the request path so AioSell never
	times out and retries."""
	try:
		payload = json.loads(frappe.request.data or b"{}") \
			if frappe.request and frappe.request.data else dict(kwargs)
	except Exception:
		payload = dict(kwargs)

	conn = _connection_for(payload.get("hotelCode"))
	if not conn or not _auth_ok(conn):
		# same answer for unknown hotel and bad credentials - don't leak which
		frappe.throw("Unauthorized", frappe.AuthenticationError)

	# the guest card (AES-encrypted by AioSell) is never needed here: drop it
	# before the payload reaches the job queue or any log
	payload.pop("creditCard", None)
	frappe.logger("aiosell", allow_site=True).info({
		"connection": conn.name, "action": payload.get("action"),
		"bookingId": payload.get("bookingId"), "hotelCode": payload.get("hotelCode"),
	})
	frappe.enqueue("kamra.channel_manager.process_webhook_events",
	               queue="short", enqueue_after_commit=True,
	               connection=conn.name, payload=payload)
	return {"success": True, "message": "Reservation received"}


# ---------------------------------------------------------------------------
# No-show: Kamra -> AioSell (Booking.com and Goibibo / MakeMyTrip only)
# ---------------------------------------------------------------------------

def base_booking_id(ota_ref: str, known_refs: set) -> str:
	"""AioSell's bookingId for a stored ota_ref. A multi-room booking's lines
	are "<bookingId>-0", "-1", ... (parse_webhook). An OTA's own id may end in
	digits too ("NH-1002"), so the suffix goes only when line 0 and at least
	one more line are there."""
	head, _sep, tail = (ota_ref or "").rpartition("-")
	if not head or not tail.isdigit():
		return ota_ref
	if {f"{head}-0", f"{head}-1", ota_ref} <= known_refs:
		return head
	return ota_ref


def no_show_body(hotel_code: str, booking_id: str, channel: str | None) -> dict | None:
	"""The Mark No Show body, or None when AioSell can't take this channel."""
	key = NO_SHOW_CHANNELS.get(channel or "")
	if not key or not booking_id:
		return None
	return {"hotelCode": hotel_code, "bookingId": booking_id, "channel": key}


def mark_no_show(conn, res) -> tuple[bool, str]:
	"""Tell the OTA (through AioSell) that this guest never came, so the
	hotel isn't charged commission on the stay."""
	creds, reason = _creds(conn)
	if not creds:
		return False, reason
	user, pwd, pms, hotel = creds
	from kamra.channel_manager import _reservations_for_booking
	lines = _reservations_for_booking(conn.property, res.ota_ref.rpartition("-")[0])
	booking_id = base_booking_id(res.ota_ref, {r.ota_ref for r in lines})
	if booking_id != res.ota_ref and any(
			r.status not in ("No Show", "Cancelled") for r in lines):
		# the OTA takes one mark for the whole booking
		return False, "Other rooms of this booking are still expected or in house."
	body = no_show_body(hotel, booking_id, res.channel)
	if not body:
		return False, (f"AioSell marks no-shows only for Booking.com, Goibibo and "
		               f"MakeMyTrip, not {res.channel or 'this booking'}.")
	ok, out = _post(conn, f"marknoshow/{pms}", body, user, pwd)
	return ok, str(out.get("message") or out)[:200]


# ---------------------------------------------------------------------------
# Missed bookings: Fetch Reservations, the backup for a lost webhook
# ---------------------------------------------------------------------------
# AioSell retries a failed webhook 3 times, 15 s apart, then gives up. Every
# 15 minutes we read the hotel's reservations and save what we never got.
# The docs don't say whether startDate/endDate filter by booking date or by
# stay date, so the window covers both: two days back to a year ahead.

FETCH_DAYS_BACK = 2
FETCH_DAYS_AHEAD = 365


def fetch_reservations(conn, start, end) -> list[dict]:
	creds, reason = _creds(conn)
	if not creds:
		raise frappe.ValidationError(reason)
	user, pwd, pms, hotel = creds
	import requests
	from requests.auth import HTTPBasicAuth
	res = requests.post(f"{_base(conn)}/data/{pms}",
	                    json={"type": "reservation", "hotelCode": hotel,
	                          "startDate": str(start), "endDate": str(end)},
	                    auth=HTTPBasicAuth(user, pwd),
	                    headers={"Content-Type": "application/json"}, timeout=30)
	res.raise_for_status()
	body = res.json()
	if isinstance(body, dict):  # an error shape: {"success": false, "message": ...}
		raise frappe.ValidationError(str(body.get("message") or body)[:200])
	return [r for r in body if isinstance(r, dict) and r.get("hotelCode") == hotel]


def reconcile_step(events: list[dict], lines: list, connected_on) -> str | None:
	"""What a fetched booking needs here: "save", "cancel", "flag" or None.
	`lines`: this booking's reservations in Kamra; events carry `room_type`.

	Only a booking we have nothing of is saved, and only when it was made
	after the hotel connected: older ones were keyed in by hand. A modify that
	disagrees with us is flagged, not applied - we can't tell a lost webhook
	from a change staff made on purpose."""
	live = [r for r in lines if r.status in ("Confirmed", "Requested")]
	first = events[0]
	if first["event"] == "cancel":
		return "cancel" if live else None
	if not lines:
		booked_on = first.get("booked_on")
		if not booked_on or get_datetime(booked_on) < get_datetime(connected_on):
			return None
		return "save" if getdate(first["check_out"]) > getdate() else None
	if first["event"] != "modify" or not live:
		return None

	def stay(check_in, check_out, room_type):
		return (str(getdate(check_in)), str(getdate(check_out)), room_type or "")
	theirs = sorted(stay(e["check_in"], e["check_out"], e.get("room_type")) for e in events)
	ours = sorted(stay(r.check_in_date, r.check_out_date, r.room_type)
	              for r in lines if r.status != "Cancelled")
	return "flag" if theirs != ours else None


def _tell_desk_once(conn, subject: str, reservation: str | None = None) -> None:
	"""A bell notification, once per subject: this runs every 15 minutes."""
	key = f"kamra:aiosell_told:{conn.name}:{subject}"
	if frappe.cache.get_value(key):
		return
	from kamra.notifications import record
	record(conn.property, "front-desk", subject,
	       doctype="Reservation" if reservation else None, name=reservation,
	       route=f"/reservations?open={reservation}" if reservation else None)
	frappe.cache.set_value(key, 1, expires_in_sec=7 * 86400)


def reconcile(connection: str) -> dict:
	"""Save the bookings and cancellations AioSell has and Kamra missed."""
	from kamra.channel_manager import (_apply_booking, _reservations_for_booking,
	                                   _room_type_for)

	conn = frappe.get_doc("Channel Manager Connection", connection)
	if not conn.active or conn.provider != "AioSell" or _creds(conn)[0] is None:
		return {"skipped": True}
	today = nowdate()
	fetched = fetch_reservations(conn, add_days(today, -FETCH_DAYS_BACK),
	                             add_days(today, FETCH_DAYS_AHEAD))
	out = {"fetched": len(fetched), "applied": [], "failed": [], "flagged": []}
	for payload in fetched:
		booking_id = str(payload.get("bookingId") or "")
		try:
			events = parse_webhook(conn, payload) if booking_id else []
			if not events:
				continue
			for e in events:
				e["booked_on"] = payload.get("bookedOn")
				if e["event"] != "cancel":
					e["room_type"] = _room_type_for(conn.name, e["room_type_external_id"])
			lines = [frappe.db.get_value(
				"Reservation", r.name,
				["name", "status", "ota_ref", "check_in_date", "check_out_date",
				 "room_type"], as_dict=True)
				for r in _reservations_for_booking(conn.property, booking_id)]
			step = reconcile_step(events, lines, conn.creation)
			if step == "flag":
				out["flagged"].append(booking_id)
				_tell_desk_once(
					conn, f"OTA booking {booking_id} differs in AioSell: "
					f"{events[0]['check_in']} to {events[0]['check_out']}", lines[0].name)
			elif step:
				unmapped = step == "save" and not all(e["room_type"] for e in events)
				if not unmapped and _apply_booking(conn, events):
					out["applied"].append(booking_id)
				else:
					out["failed"].append(booking_id)
					_tell_desk_once(conn, f"OTA booking {booking_id} could not be saved"
					                + (": its room is not mapped" if unmapped else ""))
		except Exception:
			frappe.db.rollback()
			out["failed"].append(booking_id)
			frappe.log_error(title=f"AioSell fetched booking failed: {booking_id}")
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- background worker saves each fetched booking on its own
	if out["applied"]:
		from kamra.savings import log_action
		log_action("channel.reservations_reconciled", "Channel Manager Connection",
		           conn.name, conn.property,
		           rationale=f"AioSell: saved {len(out['applied'])} missed booking "
		                     f"change(s): {', '.join(out['applied'][:10])}",
		           channel="API")
	return out


def reconcile_all() -> None:
	"""Cron, every 15 minutes: one fetch per live AioSell connection."""
	for name in frappe.get_all("Channel Manager Connection",
	                           filters={"provider": "AioSell", "active": 1},
	                           pluck="name"):
		frappe.enqueue("kamra.channels.aiosell.reconcile_job", queue="long",
		               connection=name, job_id=f"aiosell_reconcile::{name}",
		               deduplicate=True)


def reconcile_job(connection: str) -> None:
	try:
		reconcile(connection)
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title=f"AioSell reservation fetch failed: {connection}")
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- background worker keeps its error log
