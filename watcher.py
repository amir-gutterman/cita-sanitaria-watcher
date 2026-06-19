"""
Cita Sanitaria Madrid watcher.

Logs into citaprevia.sanidadmadrid.org for one patient, walks every professional
category that has a confirmed appointment, opens the "Cambiar cita" flow, and reads
the earliest slot the site offers via "Búsqueda de la cita más próxima". If that
slot is earlier than the patient's current appointment, sends a WhatsApp notification
via Twilio. Never clicks a slot button — read-only, notify-only.
"""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

BASE_URL = "https://www.citaprevia.sanidadmadrid.org"
LOGIN_URL = f"{BASE_URL}/Forms/Acceso.aspx"
STATE_PATH = Path(__file__).parent / "state.json"

CATEGORIES = [
    "Medicina de Familia/Pediatría",
    "Enfermería",
    "Trabajo social",
    "Odontología",
]

MONTHS_ES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "octubre": 10, "noviembre": 11,
    "diciembre": 12,
}

DATE_RE = re.compile(
    r"(\d{1,2})\s+de\s+([a-záéíóúñ]+)\s+de\s+(\d{4}).{0,15}?(\d{1,2}):(\d{2})",
    re.IGNORECASE,
)


def parse_spanish_datetime(text: str) -> datetime | None:
    m = DATE_RE.search(text)
    if not m:
        return None
    day, month_name, year, hour, minute = m.groups()
    month = MONTHS_ES.get(month_name.lower())
    if not month:
        return None
    return datetime(int(year), month, int(day), int(hour), int(minute))


def load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def send_whatsapp(body: str) -> None:
    sid = os.environ["TWILIO_ACCOUNT_SID"]
    token = os.environ["TWILIO_AUTH_TOKEN"]
    from_number = os.environ["TWILIO_WHATSAPP_FROM"]
    to_number = os.environ["TWILIO_WHATSAPP_TO"]
    resp = requests.post(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        auth=(sid, token),
        data={"From": from_number, "To": to_number, "Body": body},
        timeout=30,
    )
    if resp.status_code >= 300:
        raise RuntimeError(f"Twilio send failed ({resp.status_code}): {resp.text}")


def login(page) -> None:
    page.goto(LOGIN_URL, wait_until="networkidle")
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtTarjeta", os.environ["CITA_CIPA"])
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtDia", os.environ["CITA_DOB_DAY"])
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtMes", os.environ["CITA_DOB_MONTH"])
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtAnyo", os.environ["CITA_DOB_YEAR"])
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtDocumento", os.environ["CITA_NIE"])
    page.click("#ctl00_lnkAcceso")
    page.wait_for_load_state("load")
    page.wait_for_timeout(2000)
    if "ProfesionalesCita" not in page.url:
        body_text = page.locator("body").inner_text()
        print(f"DEBUG login failure body text:\n{body_text}", file=sys.stderr)
        raise RuntimeError(f"Login did not reach Profesionales page, landed on {page.url}")


def check_category(page, category: str) -> dict | None:
    """Returns a dict describing an earlier-slot finding, or None."""
    page.goto(f"{BASE_URL}/Forms/ProfesionalesCita.aspx", wait_until="networkidle")
    link = page.get_by_text(category, exact=False).first
    if link.count() == 0:
        return None
    link.click()
    page.wait_for_load_state("networkidle")

    if "ConsultaCita" not in page.url:
        # No confirmed appointment in this category (site redirected to booking flow).
        return None

    body_text = page.locator("body").inner_text()
    if "Tiene cita" not in body_text:
        return None

    current_dt = parse_spanish_datetime(body_text)
    if current_dt is None:
        print(f"[{category}] Could not parse current appointment date, skipping.", file=sys.stderr)
        return None

    is_telefonica = "consulta telefónica" in body_text.lower()

    cambiar_anular_btn = page.get_by_role("link", name=re.compile("Cambiar.*Anular", re.IGNORECASE))
    if cambiar_anular_btn.count() == 0:
        cambiar_anular_btn = page.locator("text=Cambiar / Anular cita")
    cambiar_anular_btn.first.click()
    page.wait_for_load_state("networkidle")

    page.get_by_role("button", name=re.compile("^Cambiar$")).first.click()
    page.wait_for_load_state("networkidle")

    agenda_radio = page.locator("input[type=radio][id*=rdbAgenda]").first
    if agenda_radio.count() and not agenda_radio.is_checked():
        agenda_radio.check()
        page.wait_for_load_state("networkidle")

    modality_link_name = "Telefónica" if is_telefonica else "Presencial"
    modality_link = page.get_by_role("link", name=modality_link_name)
    if modality_link.count():
        modality_link.first.click()
        page.wait_for_load_state("networkidle")

    try:
        page.get_by_role("button", name=re.compile("próxima", re.IGNORECASE)).first.click(timeout=10_000)
        page.wait_for_load_state("networkidle")
    except PWTimeout:
        print(f"[{category}] 'Búsqueda de la cita más próxima' button not found, skipping.", file=sys.stderr)
        return None

    slot_buttons = page.get_by_role("button", name=re.compile(r"\d{1,2}:\d{2}$"))
    count = slot_buttons.count()
    earliest = None
    for i in range(count):
        text = slot_buttons.nth(i).inner_text()
        dt = parse_spanish_datetime(text)
        if dt and (earliest is None or dt < earliest):
            earliest = dt

    if earliest is None:
        return None

    if earliest < current_dt:
        return {
            "category": category,
            "current": current_dt,
            "earliest_available": earliest,
        }
    return None


def main() -> int:
    state = load_state()
    findings = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(
            locale="es-ES",
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        page = context.new_page()
        login(page)

        for category in CATEGORIES:
            try:
                result = check_category(page, category)
            except Exception as exc:  # noqa: BLE001 - keep going across categories
                print(f"[{category}] error: {exc}", file=sys.stderr)
                continue
            if result:
                findings.append(result)

        browser.close()

    for f in findings:
        key = f["category"]
        last_notified = state.get(key, {}).get("earliest_available")
        new_earliest_iso = f["earliest_available"].isoformat()
        if last_notified == new_earliest_iso:
            continue  # already notified about this exact slot

        body = (
            f"Cita Sanitaria Madrid: hueco mas pronto encontrado para "
            f"{f['category']}.\n"
            f"Cita actual: {f['current'].strftime('%d/%m/%Y %H:%M')}\n"
            f"Hueco disponible: {f['earliest_available'].strftime('%d/%m/%Y %H:%M')}\n"
            f"Entra en citaprevia.sanidadmadrid.org para cambiarla manualmente."
        )
        send_whatsapp(body)
        state[key] = {
            "earliest_available": new_earliest_iso,
            "current": f["current"].isoformat(),
            "notified_at": datetime.utcnow().isoformat(),
        }

    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
