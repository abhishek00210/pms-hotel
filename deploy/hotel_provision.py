"""Create, delete or list hotel sites (one Frappe site + database per hotel).

Runs INSIDE the backend container, started by deploy/hotel.sh:

    docker exec -i -w /home/frappe/frappe-bench/sites -e NEXUS_* \
        kamra-backend-1 ../env/bin/python - < hotel_provision.py

Everything comes in through NEXUS_* environment variables, so no password
ever appears on a command line or in bench.log.
"""

import json
import os
import sys
from datetime import date, timedelta

import frappe

ACTION = os.environ["NEXUS_ACTION"]
APPS = ["payments", "kamra"]
OWNER_ROLES = ["System Manager", "Hotel Admin"]


def out(**data):
	print("NEXUS_RESULT " + json.dumps(data))


def create():
	from frappe.installer import _new_site, update_site_config

	site = os.environ["NEXUS_SITE"]
	if os.path.exists(site):
		out(ok=False, error=f"site {site} already exists")
		sys.exit(2)

	# Same as `bench new-site`: init in new-site mode before creating it.
	frappe.init(site, new_site=True)
	_new_site(
		None,
		site,
		db_root_password=os.environ["NEXUS_DB_ROOT_PASSWORD"],
		admin_password=os.environ["NEXUS_ADMIN_PASSWORD"],
		install_apps=APPS,
		mariadb_user_host_login_scope="%",
	)
	frappe.destroy()

	frappe.init(site)
	frappe.connect()

	# Home page, host name, scheduler: the same wiring as a fresh install.
	os.environ["KAMRA_SITE_URL"] = "https://" + site
	os.environ.pop("KAMRA_ADMIN_EMAIL", None)
	from kamra.scripts import first_boot

	first_boot.execute()

	email = os.environ["NEXUS_OWNER_EMAIL"].strip().lower()
	first, _, last = os.environ["NEXUS_OWNER_NAME"].strip().partition(" ")
	user = frappe.get_doc({
		"doctype": "User",
		"email": email,
		"first_name": first or email,
		"last_name": last,
		"user_type": "System User",
		"send_welcome_email": 0,
		"roles": [{"role": r} for r in OWNER_ROLES if frappe.db.exists("Role", r)],
	})
	user.flags.ignore_password_policy = True
	user.insert(ignore_permissions=True)

	pw_hash = os.environ.get("NEXUS_OWNER_PASSWORD_HASH", "")
	if pw_hash:
		# Signup service: the owner's password was hashed at signup (same
		# pbkdf2-sha256 format the PMS uses) and is never seen in plain text.
		if not pw_hash.startswith("$pbkdf2-sha256$"):
			out(ok=False, error="unsupported password hash")
			sys.exit(2)
		frappe.db.sql(
			"""insert into `__Auth` (doctype, name, fieldname, password, encrypted)
			values ('User', %s, 'password', %s, 0)
			on duplicate key update password = values(password), encrypted = 0""",
			(email, pw_hash),
		)
	else:
		from frappe.utils.password import update_password

		update_password(email, os.environ["NEXUS_OWNER_PASSWORD"])

	trial_days = int(os.environ.get("NEXUS_TRIAL_DAYS") or 14)
	trial_ends = (date.today() + timedelta(days=trial_days)).isoformat()
	for key, value in {
		"nexus_hotel_name": os.environ["NEXUS_HOTEL_NAME"].strip(),
		"nexus_owner_email": email,
		"nexus_plan": "trial",
		"nexus_status": "trial",
		"nexus_trial_ends": trial_ends,
		"nexus_created": date.today().isoformat(),
	}.items():
		update_site_config(key, value)

	frappe.db.commit()
	out(ok=True, site=site, owner=email, roles=[r.role for r in user.roles], trial_ends=trial_ends)


def delete():
	from frappe.commands.site import _drop_site

	site = os.environ["NEXUS_SITE"]
	if not os.path.exists(os.path.join(site, "site_config.json")):
		out(ok=False, error=f"site {site} not found")
		sys.exit(2)
	# Takes a full backup first (no_backup=False), then moves the site folder
	# (backup included) to sites/.archived and drops its database. That folder
	# is on the sites volume, so it survives container restarts.
	_drop_site(
		site,
		db_root_password=os.environ["NEXUS_DB_ROOT_PASSWORD"],
		archived_sites_path=os.path.abspath(".archived"),
		force=False,
		no_backup=False,
	)
	out(ok=True, site=site, deleted=True)


def list_sites():
	rows = []
	for name in sorted(os.listdir(".")):
		cfg_path = os.path.join(name, "site_config.json")
		if not os.path.isfile(cfg_path):
			continue
		with open(cfg_path) as f:
			cfg = json.load(f)
		rows.append({
			"site": name,
			"hotel": cfg.get("nexus_hotel_name", ""),
			"owner": cfg.get("nexus_owner_email", ""),
			"status": cfg.get("nexus_status", ""),
			"trial_ends": cfg.get("nexus_trial_ends", ""),
		})
	out(ok=True, sites=rows)


{"create": create, "delete": delete, "list": list_sites}[ACTION]()
