"""
Cita Sanitaria Madrid watcher.

Logs into citaprevia.sanidadmadrid.org for one patient, walks every professional
category that has a confirmed appointment, opens the "Cambiar cita" flow, and reads
the earliest slot the site offers via "Búsqueda de la cita más próxima". If any slot
is earlier than the patient's current appointment, emails a notification via Gmail
SMTP. Never clicks a slot button — read-only, notify-only.
"""

import json
import os
import re
import smtplib
import sys
from datetime import datetime, timezone
from email.mime.text import MIMEText
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

BASE_URL = "https://www.citaprevia.sanidadmadrid.org"
LOGIN_URL = f"{BASE_URL}/Forms/Acceso.aspx"
STATE_PATH = Path(__file__).parent / "state.json"

CATEGORIES = {
    "Medicina de Familia/Pediatría": "#ctl00_cphPrincipal_btnMedico",
}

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


def send_email(subject: str, body: str) -> None:
    gmail_address = os.environ["GMAIL_ADDRESS"]
    gmail_app_password = os.environ["GMAIL_APP_PASSWORD"]
    to_address = os.environ["NOTIFY_EMAIL_TO"]

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = gmail_address
    msg["To"] = to_address

    with smtplib.SMTP("smtp.gmail.com", 587) as server:
        server.starttls()
        server.login(gmail_address, gmail_app_password)
        server.sendmail(gmail_address, [to_address], msg.as_string())


def login(page) -> None:
    page.goto(LOGIN_URL, wait_until="networkidle")
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtTarjeta", os.environ["CITA_CIPA"])
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtDia", os.environ["CITA_DOB_DAY"])
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtMes", os.environ["CITA_DOB_MONTH"])
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtAnyo", os.environ["CITA_DOB_YEAR"])
    page.fill("#ctl00_cphPrincipal_ctrlAcceso_txtDocumento", os.environ["CITA_NIE"])
    with page.expect_navigation():
        page.click("#ctl00_cphPrincipal_ctrlAcceso_btnEntrar_btnBoton")
    page.wait_for_load_state("networkidle")
    if "ProfesionalesCita" not in page.url:
        body_text = page.locator("body").inner_text()
        print(f"DEBUG login failure body text:\n{body_text}", file=sys.stderr)
        raise RuntimeError(f"Login did not reach Profesionales page, landed on {page.url}")


def click_and_wait(page, selector_or_locator) -> None:
    """Click a button/link that triggers a full ASP.NET postback navigation (URL changes)."""
    locator = (
        page.locator(selector_or_locator)
        if isinstance(selector_or_locator, str)
        else selector_or_locator
    )
    with page.expect_navigation():
        locator.first.click()
    page.wait_for_load_state("networkidle")


def click_ajax(page, selector_or_locator) -> None:
    """Click a button/link handled by an ASP.NET UpdatePanel (no URL change)."""
    locator = (
        page.locator(selector_or_locator)
        if isinstance(selector_or_locator, str)
        else selector_or_locator
    )
    locator.first.click()
    page.wait_for_timeout(500)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)


def check_category(page, category: str, button_selector: str) -> dict:
    """Returns {"appointment_exists": bool, "finding": dict|None}."""
    page.goto(f"{BASE_URL}/Forms/ProfesionalesCita.aspx", wait_until="networkidle")
    click_and_wait(page, button_selector)
    print(f"[{category}] after click, url={page.url}", file=sys.stderr)

    no_appointment = {"appointment_exists": False, "finding": None}

    if "ConsultaCita" not in page.url:
        print(f"[{category}] no confirmed appointment (redirected away from ConsultaCita).", file=sys.stderr)
        return no_appointment

    body_text = page.locator("body").inner_text()
    if "Tiene cita" not in body_text:
        print(f"[{category}] 'Tiene cita' not present in body text.", file=sys.stderr)
        return no_appointment

    current_dt = parse_spanish_datetime(body_text)
    if current_dt is None:
        print(f"[{category}] Could not parse current appointment date, skipping.", file=sys.stderr)
        return {"appointment_exists": True, "finding": None}
    print(f"[{category}] current appointment parsed as {current_dt}", file=sys.stderr)

    is_telefonica = "consulta telefónica" in body_text.lower()

    click_and_wait(page, "#ctl00_cphPrincipal_btnCambiarAnularCita")

    click_ajax(page, page.locator("input[type=submit][value=Cambiar]"))

    agenda_radio = page.locator("input[type=radio][id*=rdbAgenda]").first
    if agenda_radio.count() and not agenda_radio.is_checked():
        agenda_radio.check()
        page.wait_for_load_state("networkidle")

    modality_link_name = "Telefónica" if is_telefonica else "Presencial"
    modality_link = page.get_by_role("link", name=modality_link_name)
    if modality_link.count():
        click_ajax(page, modality_link)

    try:
        proxima_btn = page.locator("#ctl00_cphPrincipal_btnBuscarSelecTipoCita_btnBoton")
        proxima_btn.wait_for(state="visible", timeout=10_000)
        click_ajax(page, proxima_btn)
    except PWTimeout:
        print(f"[{category}] 'Buscar' (próxima cita) button not found, skipping.", file=sys.stderr)
        return {"appointment_exists": True, "finding": None}

    slot_buttons = page.get_by_role("button", name=re.compile(r"\d{1,2}:\d{2}$"))
    count = slot_buttons.count()
    print(f"[{category}] found {count} slot buttons.", file=sys.stderr)
    slots = []
    for i in range(count):
        text = slot_buttons.nth(i).get_attribute("value") or slot_buttons.nth(i).inner_text()
        dt = parse_spanish_datetime(text)
        print(f"[{category}] slot text={text!r} parsed={dt}", file=sys.stderr)
        if dt:
            slots.append(dt)

    if not slots:
        print(f"[{category}] no parseable slots found.", file=sys.stderr)
        return {"appointment_exists": True, "finding": None}

    earlier_slots = sorted(dt for dt in slots if dt < current_dt)
    print(f"[{category}] earlier_slots={earlier_slots} current={current_dt}", file=sys.stderr)
    finding = None
    if earlier_slots:
        finding = {
            "category": category,
            "current": current_dt,
            "earlier_slots": earlier_slots,
        }
    return {"appointment_exists": True, "finding": finding}


def main() -> int:
    state = load_state()

    if not state.get("armed"):
        print("Watcher is not armed (no active appointment to monitor). Exiting.", file=sys.stderr)
        return 0

    findings = []
    any_appointment_exists = False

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

        for category, button_selector in CATEGORIES.items():
            try:
                result = check_category(page, category, button_selector)
            except Exception as exc:  # noqa: BLE001 - keep going across categories
                print(f"[{category}] error: {exc}", file=sys.stderr)
                continue
            if result["appointment_exists"]:
                any_appointment_exists = True
            if result["finding"]:
                findings.append(result["finding"])

        browser.close()

    if not any_appointment_exists:
        print("No appointment found in any watched category. Disarming watcher.", file=sys.stderr)
        state["armed"] = False
        save_state(state)
        return 0

    for f in findings:
        key = f["category"]
        new_slots_iso = [dt.isoformat() for dt in f["earlier_slots"]]
        last_notified_slots = state.get(key, {}).get("earlier_slots", [])
        if new_slots_iso == last_notified_slots:
            continue  # exact same set of options already notified

        slots_text = "\n".join(
            f"- {dt.strftime('%d/%m/%Y %H:%M')}" for dt in f["earlier_slots"]
        )
        body = (
            f"Hueco(s) mas pronto(s) encontrado(s) para {f['category']}.\n"
            f"Cita actual: {f['current'].strftime('%d/%m/%Y %H:%M')}\n"
            f"Opciones disponibles:\n{slots_text}\n\n"
            f"Entra en la app para cambiarla manualmente: "
            f"https://play.google.com/store/apps/details?id=org.madrid.citasanitaria"
        )
        send_email("Cita Sanitaria Madrid: hueco mas pronto disponible", body)
        state[key] = {
            "earlier_slots": new_slots_iso,
            "current": f["current"].isoformat(),
            "notified_at": datetime.now(timezone.utc).isoformat(),
        }

    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
