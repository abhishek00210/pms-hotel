"""AioSell beyond rates and bookings: restrictions, no-shows and the fetch that
catches a lost webhook. Real reservations, no network."""

from unittest.mock import patch

import frappe
from frappe.utils import add_days, now_datetime, nowdate

from kamra import channel_manager as cm
from kamra.channels import aiosell
from kamra.tests.test_channel_manager_bookings import ChannelManagerBookingTestCase


class TestAioSellSync(ChannelManagerBookingTestCase):
	def setUp(self):
		super().setUp()
		self.conn.update({"api_username": "u", "api_key": "p", "pms_slug": "test-pms"})
		self.conn.save(ignore_permissions=True)
		mapping = frappe.db.get_value("Channel Room Mapping", {"connection": self.conn.name})
		frappe.db.set_value("Channel Room Mapping", mapping, "external_rate_id", "std-d-ep")

	def fetched(self, **kw):
		booked = str(add_days(now_datetime(), 1))[:19]
		return {**self.payload(), "bookedOn": booked, **kw}

	def reconcile(self, *payloads):
		with patch.object(aiosell, "fetch_reservations", return_value=list(payloads)), \
		     patch.object(frappe.db, "commit", return_value=None):
			return aiosell.reconcile(self.conn.name)

	def restriction(self):
		return frappe.get_doc({"doctype": "Rate Restriction", "property": self.property,
			"restriction_name": "Festival", "start_date": nowdate(),
			"end_date": add_days(nowdate(), 1), "min_nights": 2, "stop_sell": 1,
		}).insert(ignore_permissions=True)

	def push(self):
		sent = []
		def post(conn, path, payload, user, pwd):
			sent.append((path, payload))
			return True, {"success": True}
		with patch.object(aiosell, "_post", side_effect=post), \
		     patch.object(aiosell, "connected_channels", return_value=["agoda"]):
			ok, _ = aiosell.push_ari(self.conn, cm.ari_snapshot(self.property, self.conn.name, 5))
		self.assertTrue(ok)
		return [p for _, p in sent if "toChannels" in p]

	def test_lost_booking_is_saved_once(self):
		payload = self.fetched()
		self.assertEqual(self.reconcile(payload)["applied"], [self.ref])
		self.assertEqual(self.received().status, "Confirmed")
		self.assertEqual(self.reconcile(payload)["applied"], [])
		self.assertEqual(frappe.db.count("Reservation", {"property": self.property, "ota_ref": self.ref}), 1)

	def test_booking_made_before_connecting_is_not_imported(self):
		self.assertEqual(self.reconcile(self.fetched(bookedOn="2020-01-01 10:00:00"))["applied"], [])
		self.assertFalse(frappe.db.exists("Reservation", {"property": self.property, "ota_ref": self.ref}))

	def test_lost_cancel_is_applied(self):
		self.deliver(self.payload())
		self.reconcile(self.fetched(action="cancel"))
		self.assertEqual(self.received().status, "Cancelled")

	def test_staff_change_survives_and_the_desk_is_told_once(self):
		self.deliver(self.payload())
		doc = self.received()
		later = str(add_days(nowdate(), 2))
		payload = self.fetched(action="modify", checkout=later)
		for _ in range(2):
			self.assertEqual(self.reconcile(payload)["flagged"], [self.ref])
		doc.reload()
		self.assertEqual(str(doc.check_out_date), str(add_days(nowdate(), 1)))
		self.assertEqual(frappe.db.count("Kamra Notification", {
			"property": self.property, "subject": ("like", f"%{self.ref} differs%")}), 1)

	def test_unmapped_room_is_reported_not_called_saved(self):
		payload = self.fetched()
		payload["rooms"][0]["roomCode"] = "unknown"
		out = self.reconcile(payload)
		self.assertEqual((out["applied"], out["failed"]), ([], [self.ref]))

	def test_restrictions_go_out_and_are_cleared_after_the_last_is_deleted(self):
		self.assertEqual(self.push(), [])
		rule = self.restriction()
		first = self.push()[0]
		self.assertEqual(first["toChannels"], ["agoda"])
		sent = first["updates"][0]["rates"][0]
		self.assertEqual((sent["roomCode"], sent["rateplanCode"]), ("std", "std-d-ep"))
		self.assertIs(sent["restrictions"]["stopSell"], True)
		self.assertEqual(sent["restrictions"]["minimumStayArrival"], 2)
		rule.delete(ignore_permissions=True)
		cleared = self.push()[0]["updates"]
		self.assertEqual(len(cleared), 1)
		self.assertIs(cleared[0]["rates"][0]["restrictions"]["stopSell"], False)
		self.assertEqual(self.push(), [])

	def test_no_show_is_sent_for_the_whole_booking_only(self):
		room = frappe.get_doc({"doctype": "Room", "property": self.property,
			"room_type": self.room_type, "room_number": "102"})
		room.insert(ignore_permissions=True)
		self.deliver(self.payload(rooms=2))
		a, b = self.received(f"{self.ref}-0"), self.received(f"{self.ref}-1")
		with patch.object(aiosell, "_post", return_value=(True, {"message": "ok"})) as post:
			frappe.db.set_value("Reservation", a.name, "status", "No Show")
			cm.send_no_show(self.conn.name, a.name)
			post.assert_not_called()
			frappe.db.set_value("Reservation", b.name, "status", "No Show")
			cm.send_no_show(self.conn.name, b.name)
		self.assertEqual(post.call_args.args[1:3], ("marknoshow/test-pms", {
			"hotelCode": "demo", "bookingId": self.ref, "channel": "booking.com"}))

	def test_a_failed_report_never_raises(self):
		self.deliver(self.payload())
		res = self.received()
		frappe.db.set_value("Reservation", res.name, "status", "No Show")
		with patch.object(aiosell, "_post", side_effect=ConnectionError):
			cm.send_no_show(self.conn.name, res.name)
