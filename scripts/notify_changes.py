#!/usr/bin/env python3
"""
Buscaopos Daily Email Digest, Health Monitor & Telegram Alerter
---------------------------------------------------------------
Envía:
1. Correo electrónico diario en HTML con:
   - Alerta roja de salud si falló Gemini o algún portal devolvió error (p. ej. 403).
   - Procesos selectivos modificados hoy (con último trámite, siguiente paso,
     enlace directo a la web del proceso y al último documento publicado).
   - Novedades detectadas hoy en BOP/BOC y portales.
   - Resumen compacto del resto de procesos activos con enlace directo y días.
2. Aviso instantáneo por Telegram (si TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID están
   configurados) cuando hay procesos modificados, novedades o fallos de salud.

Comportamiento con 2 ejecuciones diarias (11:00 y 17:30 UTC):
- En la pasada de las 11:00 ("0 11 * * *"): envía correo + Telegram al instante
  si hay modificaciones/novedades o error de IA; si no hay cambios, espera al parte
  diario completo de las 17:30.
- En la pasada de las 17:30 ("30 17 * * *") o ejecución manual: envía SIEMPRE el
  parte diario completo por correo (+ Telegram si hay novedades o fallos).
"""

import argparse
import html as html_lib
import json
import os
import re
import smtplib
import urllib.request
from datetime import date, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DASHBOARD_FILE = ROOT_DIR / "data" / "dashboard.json"


def esc(val: Any) -> str:
    return html_lib.escape(str(val or ""), quote=True)


def extract_last_date(p: dict[str, Any]) -> str:
    doc_fecha = str(p.get("ultimo_documento_fecha") or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", doc_fecha):
        return doc_fecha
    candidates: list[str] = []
    for item in p.get("historial") or []:
        m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", str(item))
        if m:
            candidates.append(m.group(1))
    if candidates:
        candidates.sort()
        return candidates[-1]
    rev = str(p.get("ultima_revision") or "").strip()
    return rev if re.match(r"^\d{4}-\d{2}-\d{2}$", rev) else ""


def days_since(date_str: str, ref_date_str: str) -> int | None:
    if not date_str or not ref_date_str:
        return None
    try:
        d1 = date.fromisoformat(date_str)
        d2 = date.fromisoformat(ref_date_str)
        return max(0, (d2 - d1).days)
    except ValueError:
        return None


STATE_FILE = ROOT_DIR / "data" / "scrape_state.json"
EXAM_REMINDER_MILESTONES = (15, 7, 3)


def build_gcal_url(p: dict[str, Any]) -> str:
    from urllib.parse import urlencode
    from datetime import timedelta

    f_ex = str(p.get("fecha_examen") or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", f_ex):
        return ""
    d_ex = date.fromisoformat(f_ex)
    hora = str(p.get("hora_llamamiento") or "").strip()
    title = f"📝 EXAMEN: {p.get('titulo', '')}" + (f" ({hora})" if hora else "")
    details = (
        f"Organismo: {p.get('organismo', '')}\n"
        f"Último trámite: {p.get('ultimo_tramite', '')}\n"
        f"Web: {p.get('url_portal', '')}\n"
        f"Documento: {p.get('ultimo_documento_url', '')}"
    )
    dates = f"{d_ex.strftime('%Y%m%d')}/{(d_ex + timedelta(days=1)).strftime('%Y%m%d')}"
    return "https://calendar.google.com/calendar/render?" + urlencode(
        {"action": "TEMPLATE", "text": title, "dates": dates, "details": details}
    )


def detect_exam_alerts(
    procesos: list[dict[str, Any]], today_str: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Devuelve (recordatorios_hoy_15_y_7_dias, proximos_examenes_futuros)."""
    try:
        today_dt = date.fromisoformat(today_str)
    except ValueError:
        today_dt = date.today()

    sent_keys: set[str] = set()
    if STATE_FILE.exists():
        try:
            st_data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            sent_keys = set(st_data.get("exam_reminders_sent") or [])
        except Exception:
            sent_keys = set()

    reminders_due: list[dict[str, Any]] = []
    upcoming: list[dict[str, Any]] = []

    for p in procesos:
        f_ex = str(p.get("fecha_examen") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", f_ex):
            continue
        try:
            d_ex = date.fromisoformat(f_ex)
        except ValueError:
            continue
        days_left = (d_ex - today_dt).days
        if days_left < 0:
            continue
        entry = {
            "proceso": p,
            "fecha_examen": f_ex,
            "hora_llamamiento": str(p.get("hora_llamamiento") or "").strip(),
            "days_left": days_left,
            "gcal_url": build_gcal_url(p),
        }
        upcoming.append(entry)
        for milestone in EXAM_REMINDER_MILESTONES:
            key = f"{p.get('id')}:{f_ex}:{milestone}d"
            # Trigger on exact day (or 1 day window if a run was missed) and only once per milestone
            if (milestone - 1) <= days_left <= milestone and key not in sent_keys:
                reminders_due.append({**entry, "milestone": milestone, "key": key})

    upcoming.sort(key=lambda x: x["days_left"])
    return reminders_due, upcoming


def mark_exam_reminders_sent(keys: list[str]) -> None:
    if not keys or not STATE_FILE.exists():
        return
    try:
        st_data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        existing = list(st_data.get("exam_reminders_sent") or [])
        for k in keys:
            if k not in existing:
                existing.append(k)
        st_data["exam_reminders_sent"] = existing[-200:]
        STATE_FILE.write_text(json.dumps(st_data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        print(f"[WARN] No se pudo guardar exam_reminders_sent: {exc}")


def analyze_state(data: dict[str, Any]) -> dict[str, Any]:
    today_str = data.get("fecha_legible") or datetime.utcnow().strftime("%Y-%m-%d")
    procesos: list[dict[str, Any]] = data.get("procesos", [])
    novedades_all: list[dict[str, Any]] = data.get("novedades", [])
    fuentes: list[dict[str, Any]] = data.get("fuentes", [])
    salud: dict[str, Any] = data.get("salud") or {}

    novedades_hoy = [n for n in novedades_all if n.get("fecha") == today_str]
    proc_by_id = {p["id"]: p for p in procesos if p.get("id")}
    modified_ids: set[str] = set()

    for p in procesos:
        if str(p.get("ultima_revision") or "") == today_str:
            modified_ids.add(p["id"])
    for n in novedades_hoy:
        fid = n.get("ficha_id")
        if fid and fid in proc_by_id:
            modified_ids.add(fid)

    procesos_modificados = [p for p in procesos if p["id"] in modified_ids]
    otros_procesos = [p for p in procesos if p["id"] not in modified_ids]

    ia_estado = salud.get("ia_estado") or ("ok" if data.get("ia_activa") else "disabled")
    fuentes_error = salud.get("fuentes_error")
    if fuentes_error is None:
        fuentes_error = [
            {
                "nombre": f.get("nombre", ""),
                "url": f.get("url", ""),
                "ficha": f.get("ficha", "—"),
                "http_status": f.get("http_status", 0),
            }
            for f in fuentes
            if f.get("estado_rastreo") != "ok"
        ]

    exam_reminders_due, upcoming_exams = detect_exam_alerts(procesos, today_str)

    return {
        "today_str": today_str,
        "procesos": procesos,
        "proc_by_id": proc_by_id,
        "novedades_hoy": novedades_hoy,
        "procesos_modificados": procesos_modificados,
        "otros_procesos": otros_procesos,
        "ia_estado": ia_estado,
        "ia_error": ia_estado == "error",
        "fuentes_error": fuentes_error,
        "exam_reminders_due": exam_reminders_due,
        "upcoming_exams": upcoming_exams,
    }


def build_email(data: dict[str, Any], dashboard_url: str) -> tuple[str, str, dict[str, Any]]:
    st = analyze_state(data)
    today_str = st["today_str"]
    procesos = st["procesos"]
    proc_by_id = st["proc_by_id"]
    novedades_hoy = st["novedades_hoy"]
    procesos_modificados = st["procesos_modificados"]
    otros_procesos = st["otros_procesos"]
    ia_error = st["ia_error"]
    fuentes_error = st["fuentes_error"]
    exam_reminders_due = st["exam_reminders_due"]
    upcoming_exams = st["upcoming_exams"]

    total_alertas = len(procesos_modificados) + len(novedades_hoy) + len(exam_reminders_due)
    if exam_reminders_due:
        first_rem = exam_reminders_due[0]
        subject = f"📅 RECORDATORIO EXAMEN ({first_rem['milestone']} días) · {first_rem['proceso'].get('titulo','')} ({today_str})"
    elif ia_error:
        subject = f"🚨 Buscaopos · ERROR DE IA + Parte diario ({today_str})"
    elif procesos_modificados:
        subject = f"🔔 Buscaopos · {len(procesos_modificados)} proceso(s) con cambios hoy ({today_str})"
    elif novedades_hoy:
        subject = f"🔔 Buscaopos · {len(novedades_hoy)} novedad(es) detectada(s) hoy ({today_str})"
    elif fuentes_error:
        subject = f"⚠️ Buscaopos · Parte diario ({len(fuentes_error)} portal(es) con error) ({today_str})"
    else:
        subject = f"✅ Buscaopos · Parte diario sin novedades ({today_str})"

    # Health alert banner (shown whenever IA failed or any portal returned an error)
    health_section = ""
    if ia_error or fuentes_error:
        health_parts = []
        if ia_error:
            health_parts.append(
                "<p style='margin:0 0 8px;color:#991b1b;font-weight:700;'>"
                "❌ El análisis con IA (Gemini) ha fallado en esta ejecución. Los hashes se han preservado para reintentar automáticamente, pero revisa tus procesos prioritarios."
                "</p>"
            )
        if fuentes_error:
            err_items = "".join(
                f"<li style='margin-bottom:4px;'>"
                f"<strong>{esc(fe.get('nombre',''))}</strong> "
                f"(HTTP {esc(fe.get('http_status', 0))}) — "
                f"<a href='{esc(fe.get('url','#'))}' style='color:#991b1b;font-weight:700;'>Revisar web manualmente →</a>"
                f"</li>"
                for fe in fuentes_error
            )
            health_parts.append(
                f"<p style='margin:0 0 6px;color:#7f1d1d;font-size:13px;'>"
                f"<strong>⚠️ {len(fuentes_error)} portal(es) no accesibles automáticamente</strong> "
                f"(se siguen vigilando en paralelo vía BOP/BOC; conviene echarles un vistazo en 1 clic):</p>"
                f"<ul style='margin:0;padding-left:18px;font-size:13px;color:#7f1d1d;'>{err_items}</ul>"
            )
        health_section = (
            "<div style='border:2px solid #dc2626;background:#fef2f2;border-radius:8px;padding:12px 16px;margin-bottom:16px;'>"
            "<h3 style='margin:0 0 8px;color:#991b1b;font-size:15px;'>🚨 Alerta de salud del rastreo</h3>"
            + "".join(health_parts)
            + "</div>"
        )

    # Section 1: Modified processes cards
    if procesos_modificados:
        mod_cards = []
        for p in procesos_modificados:
            tramite = p.get("ultimo_tramite") or p.get("estado") or "Actualización detectada"
            siguiente = p.get("siguiente_paso") or "Esperar próxima resolución oficial"
            portal_url = p.get("url_portal") or dashboard_url
            doc_url = p.get("ultimo_documento_url") or ""
            doc_title = p.get("ultimo_documento_titulo") or "Ver último documento"
            last_dt = extract_last_date(p)
            d_cnt = days_since(last_dt, today_str)
            age_badge = ""
            if d_cnt is not None:
                if d_cnt < 15:
                    age_badge = (
                        f"<span style='display:inline-block;padding:2px 8px;border-radius:999px;"
                        f"background:#fff000;color:#090d16;font-weight:700;font-size:12px;'>"
                        f"⚡ Hace {d_cnt} día(s)</span>"
                    )
                else:
                    age_badge = (
                        f"<span style='display:inline-block;padding:2px 8px;border-radius:999px;"
                        f"background:#e2e8f0;color:#334155;font-weight:600;font-size:12px;'>"
                        f"⏱️ Hace {d_cnt} días</span>"
                    )
            doc_btn = (
                f"<a href='{esc(doc_url)}' style='display:inline-block;padding:7px 12px;"
                f"background:#0f172a;color:#ffffff;text-decoration:none;border-radius:6px;"
                f"font-size:13px;font-weight:600;margin-right:8px;' title='{esc(doc_title)}'>"
                f"📎 Último documento</a>"
                if doc_url
                else ""
            )
            mod_cards.append(
                f"""
                <div style="border:1px solid #cbd5e1;border-left:4px solid #2563eb;border-radius:8px;padding:14px 16px;margin-bottom:12px;background:#f8fafc;">
                  <div style="margin-bottom:6px;">
                    <span style="display:inline-block;padding:2px 8px;border-radius:999px;background:#dbeafe;color:#1d4ed8;font-weight:700;font-size:12px;margin-right:6px;">{esc(p.get('grupo',''))} · {esc(p.get('administracion',''))}</span>
                    {age_badge}
                  </div>
                  <h4 style="margin:4px 0 2px;font-size:16px;color:#0f172a;">{esc(p.get('titulo',''))}</h4>
                  <p style="margin:0 0 8px;font-size:13px;color:#475569;">{esc(p.get('organismo',''))}</p>
                  <p style="margin:0 0 4px;font-size:14px;color:#0f172a;"><strong>📌 Último trámite:</strong> {esc(tramite)}</p>
                  <p style="margin:0 0 6px;font-size:13px;color:#334155;"><strong>↪ Siguiente paso:</strong> {esc(siguiente)}</p>
                  <p style="margin:0 0 10px;font-size:13px;color:#475569;">{esc(p.get('situacion_actual',''))}</p>
                  <div>
                    <a href="{esc(portal_url)}" style="display:inline-block;padding:7px 12px;background:#2563eb;color:#ffffff;text-decoration:none;border-radius:6px;font-size:13px;font-weight:600;margin-right:8px;">🔗 Web del proceso</a>
                    {doc_btn}
                  </div>
                </div>
                """
            )
        mod_section = (
            "<h3 style='color:#0f172a;border-bottom:2px solid #e2e8f0;padding-bottom:6px;'>"
            f"🚨 Procesos modificados hoy ({len(procesos_modificados)})</h3>"
            + "".join(mod_cards)
        )
    else:
        mod_section = (
            "<div style='border:1px solid #cbd5e1;border-radius:8px;padding:12px 14px;background:#f8fafc;margin-bottom:16px;'>"
            "<strong>✅ Sin modificaciones en tus fichas hoy.</strong> "
            f"Se han comprobado {data.get('resumen', {}).get('fuentes_ok', 0)}/{data.get('resumen', {}).get('total_fuentes', 0)} fuentes correctamente."
            "</div>"
        )

    # Section 2: Novedades today
    nov_section = ""
    if novedades_hoy:
        nov_items = []
        for n in novedades_hoy:
            fid = n.get("ficha_id")
            linked_proc = proc_by_id.get(fid) if fid else None
            portal_link = (
                f" · <a href='{esc(linked_proc['url_portal'])}' style='color:#2563eb;font-weight:600;'>Web del proceso</a>"
                if linked_proc and linked_proc.get("url_portal")
                else ""
            )
            nov_items.append(
                f"<li style='margin-bottom:8px;'>"
                f"<strong>{esc(n.get('fuente',''))}</strong>: "
                f"<a href='{esc(n.get('url','#'))}' style='color:#1d4ed8;font-weight:600;'>{esc(n.get('titulo',''))}</a>"
                f"{portal_link}<br>"
                f"<span style='font-size:13px;color:#475569;'>{esc(n.get('resumen',''))}</span>"
                f"</li>"
            )
        nov_section = (
            "<h3 style='color:#0f172a;border-bottom:2px solid #e2e8f0;padding-bottom:6px;'>"
            f"📄 Novedades analizadas hoy ({len(novedades_hoy)})</h3>"
            f"<ul style='padding-left:18px;'>{''.join(nov_items)}</ul>"
        )

    # Section 3: Compact overview of remaining active processes
    error_urls = {fe.get("url", "").rstrip("/") for fe in fuentes_error}
    rows_html = []
    for p in otros_procesos:
        tramite = p.get("ultimo_tramite") or p.get("estado") or "—"
        siguiente = p.get("siguiente_paso") or "—"
        portal_url = p.get("url_portal") or dashboard_url
        portal_err_tag = (
            "<br><span style='display:inline-block;margin-top:3px;padding:1px 6px;border-radius:4px;background:#fee2e2;color:#991b1b;font-size:11px;font-weight:700;'>⚠️ Portal con error · Revisar</span>"
            if portal_url.rstrip("/") in error_urls
            else ""
        )
        last_dt = extract_last_date(p)
        d_cnt = days_since(last_dt, today_str)
        if d_cnt is None:
            age_txt = "Sin fecha"
            age_style = "color:#64748b;"
        elif d_cnt < 15:
            age_txt = f"⚡ {d_cnt}d"
            age_style = "background:#fff000;color:#090d16;font-weight:700;padding:2px 6px;border-radius:4px;"
        else:
            age_txt = f"{d_cnt}d"
            age_style = "color:#475569;"
        rows_html.append(
            f"<tr>"
            f"<td style='padding:8px;border:1px solid #e2e8f0;vertical-align:top;'>"
            f"<a href='{esc(portal_url)}' style='color:#1d4ed8;font-weight:600;text-decoration:none;'>{esc(p.get('titulo',''))}</a><br>"
            f"<span style='font-size:12px;color:#64748b;'>{esc(p.get('organismo',''))} · {esc(p.get('grupo',''))}</span>"
            f"{portal_err_tag}"
            f"</td>"
            f"<td style='padding:8px;border:1px solid #e2e8f0;vertical-align:top;font-size:13px;'>"
            f"<strong>{esc(tramite)}</strong><br>"
            f"<span style='color:#64748b;'>↪ {esc(siguiente)}</span>"
            f"</td>"
            f"<td style='padding:8px;border:1px solid #e2e8f0;vertical-align:top;text-align:center;white-space:nowrap;font-size:12px;'>"
            f"<span style='{age_style}'>{esc(age_txt)}</span>"
            f"</td>"
            f"</tr>"
        )

    overview_section = (
        "<h3 style='color:#0f172a;border-bottom:2px solid #e2e8f0;padding-bottom:6px;margin-top:22px;'>"
        f"🏛️ Resto de procesos activos ({len(otros_procesos)})</h3>"
        "<table style='border-collapse:collapse;width:100%;font-size:13px;'>"
        "<thead><tr style='background:#f1f5f9;'>"
        "<th style='padding:8px;border:1px solid #e2e8f0;text-align:left;'>Proceso (enlace directo)</th>"
        "<th style='padding:8px;border:1px solid #e2e8f0;text-align:left;'>Último trámite y siguiente paso</th>"
        "<th style='padding:8px;border:1px solid #e2e8f0;text-align:center;'>Hace</th>"
        "</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        "</table>"
        if rows_html
        else ""
    )

    # Exam reminders (15 and 7 days before) + upcoming exams section
    exam_section = ""
    if exam_reminders_due or upcoming_exams:
        rem_html = ""
        if exam_reminders_due:
            rem_cards = "".join(
                f"<div style='border:2px solid #eab308;background:#fefce8;border-radius:8px;padding:12px 14px;margin-bottom:10px;'>"
                f"<strong style='color:#854d0e;font-size:15px;'>⏰ ¡FALTAN {r['days_left']} DÍA(S) (aviso {r['milestone']}d)! — {esc(r['proceso'].get('titulo',''))}</strong><br>"
                f"<span style='font-size:13px;color:#713f12;'>Fecha de examen: <strong>{esc(r['fecha_examen'])}</strong>"
                f"{' · Llamamiento: <strong>' + esc(r['hora_llamamiento']) + '</strong>' if r['hora_llamamiento'] else ''}</span><br>"
                f"<div style='margin-top:8px;'>"
                f"<a href='{esc(r['proceso'].get('url_portal', dashboard_url))}' style='display:inline-block;padding:5px 10px;background:#2563eb;color:#fff;text-decoration:none;border-radius:5px;font-size:12px;font-weight:600;margin-right:6px;'>🔗 Web del proceso</a>"
                f"<a href='{esc(r['gcal_url'])}' style='display:inline-block;padding:5px 10px;background:#16a34a;color:#fff;text-decoration:none;border-radius:5px;font-size:12px;font-weight:600;'>📅 Agendar en Google Calendar</a>"
                f"</div></div>"
                for r in exam_reminders_due
            )
            rem_html = rem_cards
        up_html = ""
        if upcoming_exams:
            up_items = "".join(
                f"<li style='margin-bottom:6px;'>"
                f"<strong>{esc(u['fecha_examen'])}</strong>"
                f"{' (' + esc(u['hora_llamamiento']) + ')' if u['hora_llamamiento'] else ''} "
                f"— <strong>{esc(u['proceso'].get('titulo',''))}</strong> "
                f"(faltan <strong>{u['days_left']} días</strong>) · "
                f"<a href='{esc(u['gcal_url'])}' style='color:#16a34a;font-weight:600;'>📅 Google Calendar</a>"
                f"</li>"
                for u in upcoming_exams
            )
            up_html = (
                "<p style='margin:6px 0 4px;font-size:13px;color:#334155;'><strong>📅 Próximos exámenes convocados:</strong></p>"
                f"<ul style='margin:0 0 12px;padding-left:18px;font-size:13px;'>{up_items}</ul>"
            )
        exam_section = rem_html + up_html

    resumen = data.get("resumen", {})
    ics_url = dashboard_url.rstrip("/") + "/data/examenes.ics"
    html = f"""
    <html>
      <body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#1e293b;max-width:780px;margin:0 auto;padding:16px;">
        <div style="background:#0f172a;color:#f8fafc;padding:16px 20px;border-radius:10px;margin-bottom:18px;">
          <h2 style="margin:0 0 4px;font-size:20px;">⚖️ Buscaopos · Parte Diario ({esc(today_str)})</h2>
          <p style="margin:0;font-size:13px;color:#cbd5e1;">
            {resumen.get('total_procesos', len(procesos))} procesos activos ·
            {resumen.get('fuentes_ok', 0)}/{resumen.get('total_fuentes', 0)} fuentes OK ·
            {total_alertas} novedad(es)/cambio(s) hoy
          </p>
          <p style="margin:10px 0 0;">
            <a href="{esc(dashboard_url)}" style="display:inline-block;padding:7px 14px;background:#60a5fa;color:#0b1120;text-decoration:none;border-radius:6px;font-weight:700;font-size:13px;margin-right:8px;">Abrir Panel Buscaopos</a>
            <a href="{esc(ics_url)}" style="display:inline-block;padding:7px 14px;background:#334155;color:#f8fafc;text-decoration:none;border-radius:6px;font-weight:600;font-size:13px;">📅 Calendario ICS</a>
          </p>
        </div>
        {exam_section}
        {mod_section}
        {nov_section}
        {overview_section}
        {health_section}
        <p style="margin-top:20px;font-size:12px;color:#64748b;text-align:center;">
          Aviso automático diario de Buscaopos · <a href="{esc(dashboard_url)}" style="color:#2563eb;">{esc(dashboard_url)}</a>
        </p>
      </body>
    </html>
    """
    return subject, html, st


def send_telegram_alert(st: dict[str, Any], dashboard_url: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False

    mod = st["procesos_modificados"]
    nov = st["novedades_hoy"]
    ia_error = st["ia_error"]
    fuentes_error = st["fuentes_error"]
    exam_reminders_due = st["exam_reminders_due"]

    if not mod and not nov and not ia_error and not fuentes_error and not exam_reminders_due:
        print("[INFO] Telegram: sin novedades, recordatorios ni errores que alertar en esta pasada.")
        return False

    lines = [f"⚖️ <b>Buscaopos · Aviso ({esc(st['today_str'])})</b>"]

    if exam_reminders_due:
        lines.append("\n📅 <b>RECORDATORIO DE EXAMEN:</b>")
        for r in exam_reminders_due:
            p = r["proceso"]
            hora_txt = f" · {esc(r['hora_llamamiento'])}" if r["hora_llamamiento"] else ""
            lines.append(
                f"⏰ <b>Faltan {r['days_left']} día(s) (aviso {r['milestone']}d)</b>\n"
                f"• <b>{esc(p.get('titulo',''))}</b>\n"
                f"  🗓️ {esc(r['fecha_examen'])}{hora_txt}\n"
                f"  🔗 <a href=\"{esc(p.get('url_portal', dashboard_url))}\">Web</a> · "
                f"📅 <a href=\"{esc(r['gcal_url'])}\">Google Calendar</a>"
            )

    if ia_error:
        lines.append("\n🚨 <b>ERROR DE IA (Gemini):</b> falló el análisis automático. Se reintentará en la próxima pasada.")

    if mod:
        lines.append(f"\n🔔 <b>{len(mod)} proceso(s) modificado(s):</b>")
        for p in mod[:8]:
            tramite = p.get("ultimo_tramite") or p.get("estado") or "Actualización"
            siguiente = p.get("siguiente_paso") or ""
            portal_url = p.get("url_portal") or dashboard_url
            doc_url = p.get("ultimo_documento_url") or ""
            block = (
                f"• <b>{esc(p.get('titulo',''))}</b>\n"
                f"  📌 {esc(tramite)}\n"
                f"  ↪ {esc(siguiente)}\n"
                f"  🔗 <a href=\"{esc(portal_url)}\">Web del proceso</a>"
            )
            if doc_url:
                block += f" · 📎 <a href=\"{esc(doc_url)}\">Último doc</a>"
            lines.append(block)

    if fuentes_error:
        lines.append(f"\n⚠️ <b>{len(fuentes_error)} portal(es) con error HTTP:</b>")
        for fe in fuentes_error[:6]:
            lines.append(
                f"• {esc(fe.get('nombre',''))} (HTTP {esc(fe.get('http_status',0))}) — "
                f"<a href=\"{esc(fe.get('url','#'))}\">Abrir</a>"
            )

    lines.append(f"\n🌐 <a href=\"{esc(dashboard_url)}\">Abrir Panel Buscaopos</a>")
    text = "\n".join(lines)[:4000]

    try:
        payload = json.dumps(
            {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status == 200:
                print("[OK] Alerta enviada por Telegram.")
                return True
            print(f"[WARN] Telegram API devolvió {resp.status}")
            return False
    except Exception as exc:
        print(f"[WARN] Error enviando alerta por Telegram: {exc}")
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Buscaopos Daily Email Digest & Telegram Alerter")
    parser.add_argument("--output-html", help="Guardar el HTML generado en un archivo y salir sin enviar")
    args = parser.parse_args()

    if not DASHBOARD_FILE.exists():
        print("[INFO] No existe data/dashboard.json. Se omite el aviso.")
        return

    data = json.loads(DASHBOARD_FILE.read_text(encoding="utf-8"))
    dashboard_url = os.environ.get(
        "DASHBOARD_URL", "https://ozonito.github.io/buscaopos/"
    ).strip()

    subject, html, st = build_email(data, dashboard_url)

    if args.output_html:
        Path(args.output_html).write_text(html, encoding="utf-8")
        print(f"SUBJECT: {subject}")
        print(f"[OK] HTML guardado en {args.output_html}")
        return

    # 1. Instant Telegram alerts (always runs on both 11:00 and 17:30 passes if news, exam reminders, or errors)
    tg_sent = send_telegram_alert(st, dashboard_url)

    # 2. Email dispatch:
    # On morning 11:00 pass, send email immediately ONLY if there are updates/novedades, exam reminders, or IA error.
    # On evening 17:30 pass (or manual run), ALWAYS send the full daily digest email.
    schedule = os.environ.get("GITHUB_EVENT_SCHEDULE", "").strip()
    is_morning_pass = schedule == "0 11 * * *"
    has_urgent = bool(
        st["procesos_modificados"]
        or st["novedades_hoy"]
        or st["ia_error"]
        or st["exam_reminders_due"]
    )
    if is_morning_pass and not has_urgent:
        print("[INFO] Pasada de las 11:00 sin novedades, recordatorios ni errores de IA; el parte diario completo se enviará a las 17:30.")
        return

    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_port = int((os.environ.get("SMTP_PORT") or "587").strip())
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    email_to = os.environ.get("EMAIL_TO", "").strip()

    email_sent = False
    if not all([smtp_host, smtp_user, smtp_pass, email_to]):
        print(
            f"[INFO] Parte diario listo ({subject}), pero faltan secrets SMTP "
            "(SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, EMAIL_TO) para enviarlo automáticamente."
        )
    else:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = smtp_user
        msg["To"] = email_to
        msg.attach(MIMEText(html, "html", "utf-8"))

        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as server:
                server.login(smtp_user, smtp_pass)
                server.sendmail(smtp_user, [email_to], msg.as_string())
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
                server.starttls()
                server.login(smtp_user, smtp_pass)
                server.sendmail(smtp_user, [email_to], msg.as_string())
        print(f"[OK] Parte diario enviado a {email_to}: {subject}")
        email_sent = True

    if (tg_sent or email_sent) and st["exam_reminders_due"]:
        mark_exam_reminders_sent([r["key"] for r in st["exam_reminders_due"]])


if __name__ == "__main__":
    main()
