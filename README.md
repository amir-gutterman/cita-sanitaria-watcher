# Cita Sanitaria Watcher

Watches a single patient's Medicina de Familia/Pediatría appointment on
citaprevia.sanidadmadrid.org and sends a WhatsApp message (via Twilio) if an earlier slot
becomes available. It never books or cancels anything — notify only.

## How it works

1. You book your appointment manually on the site, as usual.
2. You "arm" the watcher (see below). It then checks every 15 minutes.
3. Each check: logs in, opens "Cambiar cita" for Medicina de Familia/Pediatría, clicks
   "Búsqueda de la cita más próxima" to read the earliest slot the site offers (without
   selecting/confirming it), and compares it to your current appointment.
4. If a slot is earlier than your current appointment, sends a WhatsApp message
   (deduplicated via `state.json` so you're not notified twice for the same slot).
5. Once the site shows no confirmed appointment in that category (you changed it, it was
   cancelled, or the date passed), the watcher automatically **disarms itself** — checks
   go back to a near-zero-cost no-op until you arm it again.

## Arming the watcher

After you book an appointment:

1. Go to the repo's **Actions** tab → **Activate watcher** (left sidebar) → **Run workflow**
   button → **Run workflow**.
2. That's it — the next scheduled run (within 15 minutes) will start actively checking.

You can also manually trigger a check immediately via **Actions → Check earlier cita
slots → Run workflow**, instead of waiting for the next 15-minute tick.

## Required GitHub secrets

| Secret | Value |
|---|---|
| `CITA_CIPA` | Código de identificación personal autonómico |
| `CITA_DOB_DAY` / `CITA_DOB_MONTH` / `CITA_DOB_YEAR` | Date of birth |
| `CITA_NIE` | DNI/NIE with letter |
| `TWILIO_ACCOUNT_SID` | Twilio Account SID |
| `TWILIO_AUTH_TOKEN` | Twilio Auth Token |
| `TWILIO_WHATSAPP_FROM` | e.g. `whatsapp:+14155238886` |
| `TWILIO_WHATSAPP_TO` | e.g. `whatsapp:+34626512763` |

## Running locally

```
pip install -r requirements.txt
playwright install chromium
export CITA_CIPA=... CITA_DOB_DAY=... CITA_DOB_MONTH=... CITA_DOB_YEAR=... CITA_NIE=...
export TWILIO_ACCOUNT_SID=... TWILIO_AUTH_TOKEN=... TWILIO_WHATSAPP_FROM=... TWILIO_WHATSAPP_TO=...
python watcher.py
```

Note: locally, `watcher.py` respects the `armed` flag in `state.json` just like CI does —
set `"armed": true` in `state.json` to run a real check.

The GitHub Actions workflow (`.github/workflows/cita-watch.yml`) runs every 15 minutes but
only does real work (installs Playwright, logs in, checks slots) when armed; otherwise it
exits in a few seconds. `.github/workflows/activate.yml` is the manual "arm" trigger, and
`state.json` is committed back to the repo to persist both the armed flag and what's
already been notified.
