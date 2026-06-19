# Cita Sanitaria Watcher

Checks citaprevia.sanidadmadrid.org every 2 hours for a single patient and sends a WhatsApp
message (via Twilio) if an earlier appointment slot becomes available for any of their
confirmed appointments. It never books or cancels anything — notify only.

## How it works

1. Logs in with CIPA + date of birth + DNI/NIE.
2. For each professional category (Medicina de Familia/Pediatría, Enfermería, Trabajo
   social, Odontología), checks for a confirmed appointment.
3. Opens "Cambiar cita" and clicks "Búsqueda de la cita más próxima" to read the earliest
   slot the site offers, without selecting/confirming it.
4. If that slot is earlier than the current appointment, sends a WhatsApp notification
   (deduplicated via `state.json` so you're not notified twice for the same slot).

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

The GitHub Actions workflow (`.github/workflows/check.yml`) runs this on a cron schedule
and commits `state.json` back to the repo to remember what's already been notified.
