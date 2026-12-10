<p align="center">
  <img src="branding/nexus-mark-256.png" width="96" alt="PMS Nexus" />
</p>

<h1 align="center">PMS Nexus</h1>

<p align="center">
  <b>Hotel operations, simply connected.</b><br/>
  Reservations, front desk, guest billing, housekeeping and daily hotel operations in one workspace.<br/>
  A product of <a href="https://aunexus.in">AU Nexus</a>.
</p>

---

## What it is

PMS Nexus is a hotel property management system:

- **Front desk:** Today board, tape chart, calendar, check-in/out, walk-ins, groups
- **Billing:** folios, GST invoices, night audit, city ledger, receivables and payables
- **Direct booking:** commission-free guest booking page at `/book`, self check-in
- **Housekeeping:** room board and a phone app at `/kamra/hk`
- **Restaurant POS, banquets, laundry**, and channel manager connections (Channex, STAAH, AioSell)
- **Nexus AI:** an AI assistant and MCP tools for staff

Staff app: `/kamra` · Guest booking: `/book`

## Based on Kamra PMS

PMS Nexus is based on [Kamra PMS](https://github.com/Kamra-PMS/kamra-pms), which is licensed under the
Apache License 2.0 (see [`license.txt`](license.txt) and [`NOTICE`](NOTICE)). Kamra's name and mark are
covered by [`TRADEMARK.md`](TRADEMARK.md). PMS Nexus is not made, endorsed or supported by the Kamra project.

The upstream README is kept in [`docs/upstream/`](docs/upstream/README-kamra.md).

## Tech stack

| Part | Tech |
|---|---|
| Backend | Python, [Frappe](https://frappe.io) v16 (app name `kamra`) |
| Staff app and booking page | React 19, Tailwind CSS 4, Vite (`frontend/`) |
| Database | MariaDB |
| Cache / queue | Redis (Valkey) |

## Build the frontend

```bash
cd frontend
npm ci
npm run build        # writes to kamra/public/frontend
npm run i18n:check   # translation checks
```

## Deploy on a VPS

Minimum 2 vCPU, 4 GB RAM, 40 GB disk. See [`deploy/README.md`](deploy/README.md). The installer builds from
**this** repository, so you must say where it is (it refuses to fall back to Kamra's code or image):

```bash
KAMRA_GIT_URL=https://github.com/<you>/pms-nexus KAMRA_BRANCH=main bash deploy/install.sh
```

## Settings for PMS Nexus (site config)

PMS Nexus does not contact Kamra's servers. These optional keys turn features on with AU Nexus endpoints:

| Key | What it does | Default |
|---|---|---|
| `nexus_update_repo` (or env `NEXUS_UPDATE_REPO`) | GitHub repo (`owner/name`) checked for new releases on System Health | Off |
| `nexus_sales_email` | Inbox that receives hosting / implementation enquiries | Off (enquiries are only stored) |
| `kamra_telemetry_url` | Your own usage-heartbeat collector | Off (nothing is sent) |
| Nexus Connect hub URL (Settings, IT only) | Hub for paid ID / tax-ID checks | Empty (Nexus Verify off) |

## Branding

Colours, logo and name live in a few places. See [`branding/README.md`](branding/README.md) for the palette.

| What | Where |
|---|---|
| Brand colours (light, dark, print) | `frontend/src/index.css` (`--color-brand-*`) |
| Logo and icons | `frontend/public/`, `kamra/public/` (`nexus-*`) |
| App title | `frontend/index.html`, `frontend/public/manifest.webmanifest`, `kamra/hooks.py` |

## Updating from Kamra

```bash
git fetch upstream
git merge upstream/main
# re-check: no new "Kamra" text in frontend/src and translations, then rebuild
```

## License

Apache License 2.0. See [`license.txt`](license.txt) and [`NOTICE`](NOTICE).
