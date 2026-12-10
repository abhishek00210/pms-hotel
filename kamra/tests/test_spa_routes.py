import re
from pathlib import Path

from frappe.tests import UnitTestCase

from kamra import hooks

ROOT = Path(__file__).resolve().parents[2]


class TestSpaRoutes(UnitTestCase):
	"""The app is served from the site root: every top-level React route needs
	a Frappe route rule (or a refresh 404s) and a service-worker entry."""

	def test_every_app_route_is_served(self):
		app = (ROOT / "frontend/src/App.tsx").read_text()
		segs = set(re.findall(r'path="([^"/:*]+)', app))
		self.assertEqual(segs, set(hooks.SPA_ROUTES))

	def test_service_worker_knows_the_routes(self):
		sw = (ROOT / "kamra/www/nexus-sw.min.js").read_text()
		block = sw[sw.index("SPA_ROUTES = new Set(["):sw.index("])")]
		self.assertEqual(set(re.findall(r'"([^"]+)"', block)), set(hooks.SPA_ROUTES))

	def test_old_kamra_links_redirect(self):
		sources = [r["source"] for r in hooks.website_redirects]
		self.assertIn(r"/kamra/(.*)", sources)
