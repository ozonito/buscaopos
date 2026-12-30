#!/usr/bin/env python3
"""
Buscaopos Daily Tracker & AI Investigator
-----------------------------------------
1. Lee las fuentes configuradas en webs.md.
2. Lee las fichas activas en fichas/*.md y las reglas en TRAINING_RULES.md + data/feedback_rules.json.
3. Rastrea las webs y descarga/investiga documentos (HTML y PDF) del BOP de Las Palmas y del BOC.
4. Detecta cambios y coincidencias por palabras clave y, si GEMINI_API_KEY está configurada,
   usa IA para analizar las novedades, descartar falsos positivos según TRAINING_RULES.md
   y actualizar el historial y la 'Situación actual del proceso selectivo' de cada ficha.
5. Genera data/dashboard.json ordenado por prioridad de Administración Pública:
   1. Gobierno de Canarias -> 2. Cabildo de Gran Canaria -> 3. Ayuntamientos y Otros.
"""

import hashlib
import io
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
import urllib3
import yaml
from bs4 import BeautifulSoup
from pypdf import PdfReader

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ROOT_DIR = Path(__file__).resolve().parent.parent
WEBS_FILE = ROOT_DIR / "webs.md"
FICHAS_DIR = ROOT_DIR / "fichas"
DATA_DIR = ROOT_DIR / "data"
RULES_MD_FILE = ROOT_DIR / "TRAINING_RULES.md"
RULES_JSON_FILE = DATA_DIR / "feedback_rules.json"
STATE_FILE = DATA_DIR / "scrape_state.json"
DASHBOARD_FILE = DATA_DIR / "dashboard.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}

TIMEOUT = 25


def load_json(path: Path, default: Any) -> Any:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default
    return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_webs_md() -> list[dict[str, Any]]:
    """Extrae la tabla de fuentes activas desde webs.md."""
    if not WEBS_FILE.exists():
        return []
    lines = WEBS_FILE.read_text(encoding="utf-8").splitlines()
    sources = []
    for line in lines:
        line = line.strip()
        if not line.startswith("|"):
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) < 4:
            continue
        name_raw, scope, url_raw, freq = parts[0], parts[1], parts[2], parts[3]
        ficha = parts[4] if len(parts) > 4 else "—"
        if name_raw.startswith("Organismo") or name_raw.startswith(":---") or set(name_raw) <= {"-", ":"}:
            continue
        name = re.sub(r"\*\*(.*?)\*\*", r"\1", name_raw).strip()
        # Extract URL from markdown link or <url>
        m = re.search(r"https?://[^\s\)\]>]+", url_raw)
        if not m:
            continue
        url = m.group(0).rstrip(".,;")
        sources.append(
            {
                "nombre": name,
                "ambito": scope,
                "url": url,
                "frecuencia": freq,
                "ficha": ficha.strip("` "),
            }
        )
    return sources


def parse_ficha(path: Path) -> dict[str, Any]:
    """Lee una ficha Markdown con frontmatter YAML y extrae sus secciones."""
    text = path.read_text(encoding="utf-8")
    meta: dict[str, Any] = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            meta = yaml.safe_load(parts[1]) or {}
            body = parts[2].strip()

    sections: dict[str, str] = {}
    current_heading = "_intro"
    buffer: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            sections[current_heading] = "\n".join(buffer).strip()
            current_heading = line[3:].strip()
            buffer = []
        else:
            buffer.append(line)
    sections[current_heading] = "\n".join(buffer).strip()

    def clean_md_text(s: str) -> str:
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
        return s.strip()

    situacion_actual = clean_md_text(sections.get("Situación actual del proceso selectivo", ""))
    historial_raw = sections.get("Historial de hitos y publicaciones", "")
    historial = [
        clean_md_text(ln.lstrip("- ").strip())
        for ln in historial_raw.splitlines()
        if ln.strip().startswith("-")
    ]

    def infer_tramite_y_siguiente(
        estado_txt: str, situacion_txt: str, ultimo_doc_txt: str
    ) -> tuple[str, str]:
        combined = f"{estado_txt} {situacion_txt} {ultimo_doc_txt}".lower()
        if "lista de reserva" in combined and "publicad" in combined:
            return (
                "Publicada la lista de reserva",
                "Seguimiento de posibles llamamientos de la lista de reserva",
            )
        if "calificaciones definitivas" in combined or "valoración definitiva" in combined:
            return (
                "Publicadas calificaciones definitivas",
                "Esperar propuesta de nombramiento y publicación de lista de reserva",
            )
        if "calificaciones provisionales" in combined or "notas provisionales" in combined:
            return (
                "Publicadas calificaciones provisionales",
                "Esperar fin de alegaciones y calificaciones definitivas",
            )
        if "plantilla" in combined or "respuestas correctas" in combined or "celebrada primera parte" in combined:
            return (
                "Publicada plantilla de respuestas del ejercicio",
                "Esperar calificaciones provisionales del ejercicio",
            )
        if "lista definitiva" in combined or "listado definitivo" in combined:
            if "fecha de examen" in combined or "fecha del ejercicio" in combined:
                return (
                    "Publicada lista definitiva de admitidos, Tribunal y fecha de examen",
                    "Celebración del ejercicio en la fecha convocada",
                )
            return (
                "Publicada lista definitiva de admitidos y excluidos",
                "Esperar convocatoria y fecha del primer ejercicio",
            )
        if "lista provisional" in combined or "listado provisional" in combined:
            return (
                "Publicada lista provisional de admitidos y excluidos",
                "Esperar lista definitiva de admitidos y excluidos",
            )
        if "ampliación de plazo" in combined:
            return (
                "Concedida ampliación de plazo",
                "Esperar resolución definitiva tras finalizar el plazo ampliado",
            )
        if "temario" in combined or "nota informativa" in combined:
            return (
                "Publicada nota informativa / actualización de temario",
                "Esperar lista provisional de admitidos y excluidos o nueva resolución",
            )
        if "bases" in combined or "solicitud" in combined or "convocatoria" in combined:
            return (
                "Publicadas bases / convocatoria oficial",
                "Esperar cierre de instancias y lista provisional de admitidos y excluidos",
            )
        return (
            estado_txt or "Sin trámite específico detectado aún",
            "Esperar próxima publicación oficial en el portal o boletín",
        )

    estado_val = meta.get("estado", "A la espera de publicación de novedades")
    inferred_tramite, inferred_siguiente = infer_tramite_y_siguiente(
        str(estado_val), situacion_actual, str(meta.get("ultimo_documento_titulo", ""))
    )
    ultimo_tramite = str(meta.get("ultimo_tramite", "")).strip() or inferred_tramite
    siguiente_paso = str(meta.get("siguiente_paso", "")).strip() or inferred_siguiente

    return {
        "id": meta.get("id", path.stem),
        "archivo": f"fichas/{path.name}",
        "titulo": meta.get("titulo", path.stem),
        "administracion": meta.get("administracion", "Ayuntamientos y Otros"),
        "nivel_prioridad": int(meta.get("nivel_prioridad", 3)),
        "organismo": meta.get("organismo", meta.get("administracion", "")),
        "cuerpo": meta.get("cuerpo", ""),
        "grupo": meta.get("grupo", "A1/A2/C1"),
        "sistema": meta.get("sistema", ""),
        "estado": estado_val,
        "ultimo_tramite": ultimo_tramite,
        "siguiente_paso": siguiente_paso,
        "url_portal": meta.get("url_portal", ""),
        "ultimo_documento_url": meta.get("ultimo_documento_url", ""),
        "ultimo_documento_titulo": meta.get("ultimo_documento_titulo", ""),
        "ultimo_documento_fecha": str(meta.get("ultimo_documento_fecha", "")),
        "fecha_examen": str(meta.get("fecha_examen", "")),
        "hora_llamamiento": str(meta.get("hora_llamamiento", "")),
        "fecha_examen_manual": bool(meta.get("fecha_examen_manual", False)),
        "fecha_examen_auto": str(meta.get("fecha_examen_auto", "")),
        "fecha_examen_nota": str(meta.get("fecha_examen_nota", "")),
        "solo_lista_reserva": bool(meta.get("solo_lista_reserva", False)),
        "lista_reserva_publicada": bool(meta.get("lista_reserva_publicada", False)),
        "motivo_baja": str(meta.get("motivo_baja", "")),
        "off_pausa": bool(meta.get("off_pausa", False)),
        "motivo_off": str(meta.get("motivo_off", "")),
        "keywords": meta.get("keywords", []),
        "ultima_revision": str(meta.get("ultima_revision", "")),
        "descripcion": sections.get("Descripción del proceso", ""),
        "fuentes_texto": sections.get("Fuentes oficiales de seguimiento", ""),
        "historial": historial,
        "situacion_actual": situacion_actual,
        "_raw_meta": meta,
        "_sections": sections,
    }


def update_ficha_file(
    ficha_path: Path,
    new_estado: str | None,
    new_hito: str | None,
    new_situacion: str | None,
    today_str: str,
    ultimo_doc_url: str | None = None,
    ultimo_doc_titulo: str | None = None,
    ultimo_doc_fecha: str | None = None,
    fecha_examen: str | None = None,
    hora_llamamiento: str | None = None,
    ultimo_tramite: str | None = None,
    siguiente_paso: str | None = None,
) -> None:
    """Actualiza una ficha .md manteniendo siempre 'Situación actual del proceso selectivo' al final."""
    ficha = parse_ficha(ficha_path)
    meta = ficha["_raw_meta"]
    meta["ultima_revision"] = today_str
    if new_estado:
        meta["estado"] = new_estado
    if ultimo_tramite:
        meta["ultimo_tramite"] = ultimo_tramite
    if siguiente_paso:
        meta["siguiente_paso"] = siguiente_paso
    if ultimo_doc_url:
        meta["ultimo_documento_url"] = ultimo_doc_url
    if ultimo_doc_titulo:
        meta["ultimo_documento_titulo"] = ultimo_doc_titulo
    if ultimo_doc_fecha:
        meta["ultimo_documento_fecha"] = ultimo_doc_fecha
    if fecha_examen:
        meta["fecha_examen_auto"] = fecha_examen
        if not meta.get("fecha_examen_manual", False):
            meta["fecha_examen"] = fecha_examen
    if hora_llamamiento and not meta.get("fecha_examen_manual", False):
        meta["hora_llamamiento"] = hora_llamamiento
    if meta.get("solo_lista_reserva", False):
        meta["lista_reserva_publicada"] = True
        meta["activo"] = True

    sections = ficha["_sections"]
    if new_hito:
        hist = sections.get("Historial de hitos y publicaciones", "").strip()
        hito_date = ultimo_doc_fecha or today_str
        entry = f"- **{hito_date}**: {new_hito}"
        if new_hito not in hist:
            sections["Historial de hitos y publicaciones"] = (
                f"{entry}\n{hist}" if hist else entry
            )
    if new_situacion:
        sections["Situación actual del proceso selectivo"] = new_situacion.strip()

    # Reassemble markdown keeping 'Situación actual del proceso selectivo' strictly last
    ordered_keys = [
        "Descripción del proceso",
        "Fuentes oficiales de seguimiento",
        "Historial de hitos y publicaciones",
    ]
    for k in sections:
        if k not in ordered_keys and k not in ("_intro", "Situación actual del proceso selectivo"):
            ordered_keys.append(k)
    ordered_keys.append("Situación actual del proceso selectivo")

    yaml_str = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    parts = [f"---\n{yaml_str}\n---"]
    for k in ordered_keys:
        if k in sections and sections[k].strip():
            parts.append(f"## {k}\n{sections[k].strip()}")

    ficha_path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")


JS_RENDER_DOMAINS = (
    "sedelectronica.es",
    "laspalmasgc.es",
)


_LAST_HOST_REQUEST: dict[str, float] = {}
HOST_DELAY_SECONDS = float(os.environ.get("HOST_DELAY_SECONDS", "3.0"))


def fetch_url(url: str, retries: int = 3) -> tuple[int, str, bytes]:
    """Descarga una URL con pausa cortés por dominio y reintentos ante fallos transitorios."""
    host = (urlparse(url).netloc or "").lower()
    if host and HOST_DELAY_SECONDS > 0:
        elapsed = time.time() - _LAST_HOST_REQUEST.get(host, 0.0)
        if elapsed < HOST_DELAY_SECONDS:
            time.sleep(HOST_DELAY_SECONDS - elapsed)
        _LAST_HOST_REQUEST[host] = time.time()

    last_status, last_ctype, last_content = 0, "", b""
    for attempt in range(retries):
        try:
            resp = requests.get(
                url, headers=HEADERS, timeout=TIMEOUT, verify=False, allow_redirects=True
            )
            ctype = resp.headers.get("Content-Type", "").lower()
            last_status, last_ctype, last_content = resp.status_code, ctype, resp.content
            # Retry only on transient server/rate-limit errors (never retry 403/404)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            return last_status, last_ctype, last_content
        except Exception as exc:
            last_status, last_ctype, last_content = 0, f"error: {exc}", b""
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
    return last_status, last_ctype, last_content


def fetch_html_with_playwright(url: str) -> bytes | None:
    """Renderiza una página dinámica con JavaScript usando Chromium headless (solo HTTP 200 sin CAPTCHA)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent=HEADERS["User-Agent"],
                locale="es-ES",
                ignore_https_errors=True,
            )
            page = context.new_page()
            resp = page.goto(url, wait_until="networkidle", timeout=25000)
            if resp is None or resp.status >= 400:
                browser.close()
                return None
            page.wait_for_timeout(1200)
            html_str = page.content()
            browser.close()
            lower_html = html_str.lower()
            # Never attempt to interact with or bypass CAPTCHAs / anti-bot challenges
            if any(tok in lower_html for tok in ("captcha", "cf-turnstile", "verify you are human")):
                return None
            return html_str.encode("utf-8")
    except Exception as exc:
        print(f"[WARN] Playwright render skipped for {url}: {exc}")
        return None


DOC_LINK_RE = re.compile(
    r"\.pdf(\?|$)|/documents/|/descarga|/archivo|resoluc|anuncio|lista|admitid|excluid|"
    r"calificaci|nota|plantilla|examen|ejercicio|tribunal|idioma|ingl[eé]s|acta|convocatoria|bases|bop|boc",
    re.IGNORECASE,
)


def extract_text_from_html(html_bytes: bytes, base_url: str) -> tuple[str, list[dict[str, str]]]:
    """Extrae texto limpio del contenido principal y prioriza enlaces a documentos/PDFs."""
    soup = BeautifulSoup(html_bytes, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    # Collect links before stripping chrome, prioritizing document/process links
    doc_links: list[dict[str, str]] = []
    other_links: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        label = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if not href or href.startswith("#") or href.startswith("javascript:") or href.startswith("mailto:"):
            continue
        full_url = urljoin(base_url, href)
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)
        item = {"text": label[:180], "url": full_url}
        if DOC_LINK_RE.search(full_url) or DOC_LINK_RE.search(label):
            doc_links.append(item)
        else:
            other_links.append(item)
    links = doc_links + other_links

    # Prefer main content container for clean text so nav/menus don't crowd out the documents
    main_el = (
        soup.find("main")
        or soup.find("article")
        or soup.find(id=re.compile(r"main|content|contenido", re.I))
        or soup
    )
    for chrome in main_el.find_all(["nav", "footer"]):
        chrome.decompose()
    text = re.sub(r"\s+", " ", main_el.get_text(" ", strip=True))
    if len(text) < 200:
        text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    return text, links


def extract_text_from_pdf(pdf_bytes: bytes, max_pages: int = 12) -> str:
    """Extrae texto de un PDF usando pypdf (si es largo, lee primeras y últimas páginas para no perder Anexos finales)."""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        pages = reader.pages
        if len(pages) > max_pages:
            head_n = max(4, max_pages // 2)
            tail_n = max(4, max_pages - head_n)
            selected = list(pages[:head_n]) + list(pages[-tail_n:])
        else:
            selected = list(pages)
        chunks = []
        for page in selected:
            txt = page.extract_text() or ""
            if txt.strip():
                chunks.append(txt)
        return re.sub(r"\s+", " ", "\n".join(chunks))
    except Exception:
        return ""


def investigate_bulletin(
    name: str,
    url: str,
    links: list[dict[str, str]],
    rules: dict[str, Any],
    fichas: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Investiga enlaces recientes dentro del BOP de Las Palmas o BOC,
    descargando hasta 5 documentos/PDFs que coincidan con palabras clave.
    """
    findings = []
    all_keywords = set(k.lower() for k in rules.get("include_keywords", []))
    for f in fichas:
        for kw in f.get("keywords", []):
            all_keywords.add(kw.lower())
    exclude_kw = [k.lower() for k in rules.get("exclude_keywords", [])]

    candidate_links = []
    for lk in links:
        txt_low = lk["text"].lower()
        url_low = lk["url"].lower()
        if any(ex in txt_low for ex in exclude_kw):
            continue
        is_pdf = ".pdf" in url_low
        is_relevant_text = any(kw in txt_low for kw in all_keywords)
        is_bulletin_doc = any(
            token in url_low for token in ["boc-", "/boc/", "bop", "sumario", "ver_pdf", "anuncio"]
        )
        if is_relevant_text or (is_pdf and is_bulletin_doc):
            candidate_links.append(lk)

    # Deduplicate and limit to avoid long runs
    seen_urls = set()
    checked = 0
    for lk in candidate_links:
        if lk["url"] in seen_urls or checked >= 5:
            continue
        seen_urls.add(lk["url"])
        checked += 1
        status, ctype, content = fetch_url(lk["url"])
        if status != 200 or not content:
            continue
        doc_text = ""
        if "pdf" in ctype or lk["url"].lower().endswith(".pdf"):
            doc_text = extract_text_from_pdf(content)
        elif "html" in ctype:
            doc_text, _ = extract_text_from_html(content, lk["url"])

        if doc_text:
            doc_low = doc_text.lower()
            matched = [kw for kw in all_keywords if kw in doc_low]
            if matched:
                findings.append(
                    {
                        "fuente": name,
                        "titulo": lk["text"] or lk["url"],
                        "url": lk["url"],
                        "keywords_detectadas": matched[:8],
                        "extracto": doc_text[:1200],
                    }
                )
    return findings


def analyze_with_gemini(
    api_key: str,
    fichas: list[dict[str, Any]],
    changed_sources: list[dict[str, Any]],
    bulletin_findings: list[dict[str, Any]],
    training_rules_md: str,
    today_str: str,
) -> dict[str, Any] | None:
    """Envía las novedades detectadas a Gemini para análisis estructurado."""
    if not api_key or (not changed_sources and not bulletin_findings):
        return None

    fichas_summary = [
        {
            "id": f["id"],
            "titulo": f["titulo"],
            "organismo": f["organismo"],
            "cuerpo": f["cuerpo"],
            "grupo": f["grupo"],
            "estado": f["estado"],
            "ultimo_tramite": f.get("ultimo_tramite", ""),
            "ultimo_documento_url": f.get("ultimo_documento_url", ""),
            "ultimo_documento_fecha": f.get("ultimo_documento_fecha", ""),
            "fecha_examen": f.get("fecha_examen", ""),
            "solo_lista_reserva": bool(f["_raw_meta"].get("solo_lista_reserva", False)),
            "situacion_actual": f["situacion_actual"],
        }
        for f in fichas
    ]

    candidate_models = [
        "gemini-2.5-flash",
        "gemini-flash-latest",
        "gemini-2.5-flash-lite",
    ]

    def discover_flash_models() -> list[str]:
        try:
            r = requests.get(
                f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}",
                timeout=20,
            )
            if r.status_code != 200:
                return []
            models = r.json().get("models", [])
            found = []
            for m in models:
                methods = m.get("supportedGenerationMethods", [])
                name = m.get("name", "").replace("models/", "")
                if (
                    "generateContent" in methods
                    and "flash" in name.lower()
                    and "tts" not in name.lower()
                    and "image" not in name.lower()
                ):
                    found.append(name)
            found.sort(reverse=True)
            return found[:5]
        except Exception as exc:
            print(f"[WARN] Could not discover Gemini models: {exc}")
            return []

    working_model: list[str] = []
    last_error: list[str] = []

    def call_gemini(prompt_text: str) -> dict[str, Any] | None:
        queue = list(working_model) if working_model else list(candidate_models)
        tried: set[str] = set()
        discovered = False
        while queue:
            model = queue.pop(0)
            if model in tried:
                continue
            tried.add(model)
            endpoint = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model}:generateContent?key={api_key}"
            )
            for attempt in range(3):
                try:
                    resp = requests.post(
                        endpoint,
                        json={
                            "contents": [{"parts": [{"text": prompt_text}]}],
                            "generationConfig": {"responseMimeType": "application/json"},
                        },
                        timeout=90,
                    )
                    if resp.status_code == 404:
                        print(f"[WARN] Gemini model {model} returned 404, trying fallback...")
                        last_error.append(f"{model}: HTTP 404")
                        if not discovered:
                            discovered = True
                            for dm in discover_flash_models():
                                if dm not in tried and dm not in queue:
                                    queue.append(dm)
                        break
                    if resp.status_code in (429, 500, 502, 503, 504):
                        print(f"[WARN] Gemini ({model}) transient HTTP {resp.status_code} (attempt {attempt + 1}/3)")
                        last_error.append(f"{model}: HTTP {resp.status_code}")
                        if attempt < 2:
                            time.sleep(3 * (attempt + 1))
                            continue
                        break
                    if resp.status_code != 200:
                        msg = f"{model}: HTTP {resp.status_code} {resp.text[:200]}"
                        print(f"[WARN] Gemini API error: {msg}")
                        last_error.append(msg)
                        break
                    data = resp.json()
                    raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                    raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()
                    if not working_model:
                        working_model.append(model)
                    return json.loads(raw_text)
                except Exception as exc:
                    print(f"[WARN] Error calling/parsing Gemini ({model}, attempt {attempt + 1}/3): {exc}")
                    last_error.append(f"{model}: {exc}")
                    if attempt < 2:
                        time.sleep(3 * (attempt + 1))
                        continue
                    break
        return None

    # Split changed_sources into batches of 3 so NO process or PDF list is ever truncated!
    batch_size = 3
    batches: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
    if changed_sources:
        for i in range(0, len(changed_sources), batch_size):
            chunk = changed_sources[i : i + batch_size]
            bf_chunk = bulletin_findings if i == 0 else []
            batches.append((chunk, bf_chunk))
    elif bulletin_findings:
        batches.append(([], bulletin_findings))

    merged_novedades: list[dict[str, Any]] = []
    merged_updates: dict[str, dict[str, Any]] = {}
    any_success = False

    for b_idx, (src_chunk, bf_chunk) in enumerate(batches, start=1):
        prompt = f"""Eres el asistente experto de Buscaopos (fecha de hoy: {today_str}).
Tu tarea es analizar EN PROFUNDIDAD todos los documentos y enlaces publicados en los portales web de este lote (lote {b_idx}/{len(batches)}) y en el BOP/BOC, comparándolos con el estado actual de cada ficha.

ORDEN CRONOLÓGICO ESTÁNDAR DE UN PROCESO SELECTIVO EN ESPAÑA (úsalo SIEMPRE para identificar el trámite más avanzado y anticipar el siguiente paso):
1. Bases específicas / Convocatoria en BOP o BOC -> siguiente paso: publicación en el BOE y apertura de plazo de instancias.
2. Publicación en el BOE / Plazo de instancias -> siguiente paso: esperar lista provisional de admitidos y excluidos.
3. Lista provisional de admitidos y excluidos -> siguiente paso: esperar lista definitiva de admitidos y excluidos (y nombramiento de Tribunal).
4. Lista definitiva de admitidos y excluidos (sin fecha de examen) -> siguiente paso: esperar convocatoria y fecha del primer ejercicio.
5. Lista definitiva + Tribunal + Fecha de examen -> siguiente paso: celebración del ejercicio en la fecha convocada.
6. Celebración de ejercicio / Plantilla provisional de respuestas -> siguiente paso: esperar fin de alegaciones y plantilla definitiva / calificaciones provisionales.
7. Plantilla definitiva / Calificaciones provisionales -> siguiente paso: esperar plazo de alegaciones y calificaciones definitivas (o siguiente ejercicio).
8. Prueba de idiomas / siguiente ejercicio convocado -> siguiente paso: celebración de la prueba y publicación de calificaciones.
9. Calificaciones definitivas / Fase de concurso / Valoración de méritos -> siguiente paso: propuesta de nombramiento y lista de reserva.
10. Publicación de lista de reserva -> siguiente paso: seguimiento de posibles llamamientos.

REGLAS OBLIGATORIAS:
1. Revisa TODOS los enlaces de PDFs/documentos en "enlaces_destacados" de cada portal. Si existe un PDF/trámite MÁS AVANZADO o MÁS RECIENTE que el "ultimo_tramite" o "ultimo_documento_url" actual de la ficha (por ejemplo, ya existe un PDF de lista provisional, lista definitiva, plantilla, notas provisionales, prueba de idiomas o BOE), DEBES generar una entrada en "actualizaciones_fichas" para esa ficha!
2. Si una ficha tiene "solo_lista_reserva": true, NO generes novedades ni actualizaciones salvo que se publique explícitamente la LISTA DE RESERVA.
3. El campo "nuevo_estado" NO puede referirse nunca a la tarea del bot (PROHIBIDO usar "En seguimiento", "Vigilado", etc.). Debe ser un titular breve de la FASE ADMINISTRATIVA REAL.
4. Devuelve en "ultimo_documento_url" la URL directa del PDF/documento MÁS RECIENTE y avanzado, en "ultimo_documento_titulo" su título claro, y en "ultimo_documento_fecha" su fecha real (YYYY-MM-DD, extraída del texto o nombre del PDF si figura; si no figura fecha exacta, usa "{today_str}").
5. Si en algún documento o en "extractos_pdfs_examen" se convoca una fecha de examen (especialmente si la ficha aún tiene "fecha_examen": ""), DEBES generar una actualización en "actualizaciones_fichas" extrayendo "fecha_examen" (YYYY-MM-DD) y "hora_llamamiento" (ej. "09:30").
6. NO dupliques actualizaciones de fichas ya existentes dentro de "novedades": los cambios de procesos que ya tienen ficha van EXCLUSIVAMENTE en "actualizaciones_fichas". Reserva "novedades" SOLO para nuevas convocatorias, bolsas de empleo o anuncios relevantes de grupos A1/A2/C1 que NO tengan ficha creada todavía ("ficha_id": null) y que tengan URL específica del anuncio/PDF (nunca la portada genérica del boletín).

REGLAS DE ENTRENAMIENTO DEL USUARIO:
{training_rules_md[:2500]}

PROCESOS SELECTIVOS ACTIVOS ACTUALMENTE:
{json.dumps(fichas_summary, ensure_ascii=False, indent=2)}

PORTALES WEB DE ESTE LOTE ({len(src_chunk)} fuente(s)):
{json.dumps(src_chunk, ensure_ascii=False, indent=2)}

DOCUMENTOS INVESTIGADOS EN BOP / BOC:
{json.dumps(bf_chunk, ensure_ascii=False, indent=2)[:12000]}

Devuelve EXCLUSIVAMENTE un JSON válido con esta estructura:
{{
  "novedades": [
    {{
      "fecha": "{today_str}",
      "fuente": "Nombre del organismo o boletín",
      "titulo": "Título claro de la nueva convocatoria o bolsa no vigilada aún",
      "url": "URL directa del anuncio o PDF (nunca portada genérica)",
      "ficha_id": null,
      "categoria": "convocatoria|bolsa|boletin|otro",
      "relevancia": "alta|media|baja",
      "resumen": "Explicación breve de las plazas, grupo (A1/A2/C1) y plazo"
    }}
  ],
  "actualizaciones_fichas": [
    {{
      "ficha_id": "id de la ficha a actualizar",
      "nuevo_estado": "Fase administrativa real del proceso",
      "ultimo_tramite": "Trámite concreto más reciente acaecido",
      "siguiente_paso": "Próximo paso lógico previsto en el proceso",
      "nuevo_hito": "Texto corto del hito con referencia al documento",
      "nueva_situacion_actual": "Párrafo claro haciendo especial referencia al último documento publicado y a qué fase se espera ahora",
      "ultimo_documento_url": "URL directa del último documento publicado",
      "ultimo_documento_titulo": "Título del último documento",
      "ultimo_documento_fecha": "YYYY-MM-DD",
      "fecha_examen": "YYYY-MM-DD o null",
      "hora_llamamiento": "HH:MM o null"
    }}
  ]
}}
Si ninguna fuente de este lote tiene trámites más recientes que los ya registrados en su ficha, devuelve {{"novedades": [], "actualizaciones_fichas": []}}.
"""
        res = call_gemini(prompt)
        if res is not None:
            any_success = True
            merged_novedades.extend(res.get("novedades") or [])
            for upd in res.get("actualizaciones_fichas") or []:
                fid = upd.get("ficha_id")
                if fid:
                    merged_updates[fid] = upd

    if not any_success:
        print(f"[ERROR] All Gemini batch calls failed ({'; '.join(last_error[-3:])}); AI analysis skipped.")
        return None

    used_model = working_model[0] if working_model else "flash"
    print(
        f"[OK] Gemini ({used_model}) completó "
        f"{len(batches)} lote(s): {len(merged_novedades)} novedades, "
        f"{len(merged_updates)} fichas actualizadas."
    )
    return {
        "novedades": merged_novedades,
        "actualizaciones_fichas": list(merged_updates.values()),
        "_modelo": used_model,
    }


def main() -> None:
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")
    now_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    force_reanalyze = os.environ.get("FORCE_REANALYZE", "").strip().lower() in ("1", "true", "yes")

    rules_json = load_json(RULES_JSON_FILE, {})
    training_rules_md = (
        RULES_MD_FILE.read_text(encoding="utf-8") if RULES_MD_FILE.exists() else ""
    )
    prev_state = load_json(
        STATE_FILE,
        {"hashes": {}, "novedades": [], "last_checked": {}, "known_doc_links": {}},
    )
    prev_hashes: dict[str, str] = prev_state.get("hashes", {})
    prev_last_checked: dict[str, str] = prev_state.get("last_checked", {})
    prev_known_doc_links: dict[str, list[str]] = prev_state.get("known_doc_links", {})

    sources = parse_webs_md()
    ficha_files = sorted(FICHAS_DIR.glob("*.md"))
    fichas = [parse_ficha(p) for p in ficha_files]
    ficha_by_id = {f["id"]: f for f in fichas}

    # Ensure every active ficha's direct url_portal is always monitored daily
    existing_urls = {s["url"].rstrip("/") for s in sources}
    for f in fichas:
        if f["_raw_meta"].get("activo", True) is False:
            continue
        portal_url = (f.get("url_portal") or "").strip()
        if portal_url and portal_url.rstrip("/") not in existing_urls:
            sources.append(
                {
                    "nombre": f"{f['organismo']} · {f['titulo']}",
                    "ambito": f.get("cuerpo") or f.get("grupo") or "Proceso activo",
                    "url": portal_url,
                    "frecuencia": "Mensual (Lista de reserva)" if f.get("solo_lista_reserva") else "Diario",
                    "ficha": f["id"],
                }
            )
            existing_urls.add(portal_url.rstrip("/"))

    source_statuses = []
    changed_sources = []
    changed_urls: set[str] = set()
    bulletin_findings = []
    playwright_used: list[str] = []
    new_hashes = dict(prev_hashes)
    new_last_checked = dict(prev_last_checked)
    new_known_doc_links = {k: list(v) for k, v in prev_known_doc_links.items()}

    for src in sources:
        url = src["url"]
        linked_ficha = ficha_by_id.get(src["ficha"])
        is_monthly = "mensual" in src["frecuencia"].lower() or (
            linked_ficha and bool(linked_ficha["_raw_meta"].get("solo_lista_reserva", False))
        )
        last_chk_str = prev_last_checked.get(url, "")
        if is_monthly and last_chk_str and not force_reanalyze:
            try:
                days_since = (now_utc.date() - datetime.strptime(last_chk_str, "%Y-%m-%d").date()).days
                if days_since < 30:
                    source_statuses.append(
                        {
                            "nombre": src["nombre"],
                            "ambito": src["ambito"],
                            "url": url,
                            "frecuencia": "Mensual (Lista de reserva)" if (linked_ficha and linked_ficha["_raw_meta"].get("solo_lista_reserva")) else src["frecuencia"],
                            "ficha": src["ficha"],
                            "http_status": 200,
                            "estado_rastreo": "ok",
                            "cambio_detectado": False,
                            "ultima_comprobacion": f"{last_chk_str} (próxima en {30 - days_since}d)",
                        }
                    )
                    continue
            except ValueError:
                pass

        new_last_checked[url] = today_str
        status, ctype, content = fetch_url(url)
        ok = 200 <= status < 400 and len(content) > 0
        text_sample = ""
        changed = False

        if ok and "html" in ctype:
            clean_text, links = extract_text_from_html(content, url)
            pdf_count = sum(
                1 for lk in links if ".pdf" in lk["url"].lower() or "/documents/" in lk["url"].lower()
            )
            needs_js = any(dom in url.lower() for dom in JS_RENDER_DOMAINS) or (
                linked_ficha is not None and pdf_count == 0
            )
            if needs_js:
                rendered = fetch_html_with_playwright(url)
                if rendered:
                    r_text, r_links = extract_text_from_html(rendered, url)
                    if len(r_links) >= len(links) or len(r_text) > len(clean_text):
                        clean_text, links = r_text, r_links
                        playwright_used.append(url)
                        print(f"[OK] Playwright renderizó contenido JS en: {url} ({len(links)} enlaces)")

            content_hash = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()[:16]
            old_hash = prev_hashes.get(url)
            cur_doc_urls = [
                lk["url"]
                for lk in links
                if DOC_LINK_RE.search(lk["url"]) or DOC_LINK_RE.search(lk["text"])
            ][:60]
            old_doc_urls = set(prev_known_doc_links.get(url, []))
            added_doc_links = [
                lk for lk in links if lk["url"] in set(cur_doc_urls) - old_doc_urls
            ]

            if old_hash and old_hash != content_hash:
                changed = True
            if old_doc_urls and added_doc_links:
                changed = True
            if force_reanalyze and linked_ficha and linked_ficha["_raw_meta"].get("activo", True) is not False:
                changed = True

            new_hashes[url] = content_hash
            new_known_doc_links[url] = cur_doc_urls
            text_sample = clean_text[:4000]

            if changed:
                changed_urls.add(url)
                exam_pdf_re = re.compile(
                    r"examen|ejercicio|idioma|ingl[eé]s|lista_def|listado_def|llamamiento|lugar|fecha|tribunal|convoca",
                    re.IGNORECASE,
                )
                pdf_candidates = []
                if linked_ficha and linked_ficha.get("ultimo_documento_url"):
                    u_doc = linked_ficha["ultimo_documento_url"]
                    if ".pdf" in u_doc.lower() or "/documents/" in u_doc.lower():
                        pdf_candidates.append(
                            {"url": u_doc, "text": linked_ficha.get("ultimo_documento_titulo", "Último documento")}
                        )
                pdf_candidates.extend(
                    lk
                    for lk in (added_doc_links + list(reversed(links)))
                    if (".pdf" in lk["url"].lower() or "/documents/" in lk["url"].lower())
                    and (exam_pdf_re.search(lk["url"]) or exam_pdf_re.search(lk["text"]))
                )
                seen_pdf_urls: set[str] = set()
                exam_pdf_extracts = []
                for lk in pdf_candidates:
                    purl = lk["url"]
                    if purl in seen_pdf_urls:
                        continue
                    seen_pdf_urls.add(purl)
                    p_st, p_ct, p_bytes = fetch_url(purl, retries=2)
                    if 200 <= p_st < 400 and p_bytes and ("pdf" in p_ct or purl.lower().endswith(".pdf") or p_bytes[:4] == b"%PDF"):
                        p_txt = extract_text_from_pdf(p_bytes, max_pages=12)
                        if p_txt:
                            snippet = (
                                p_txt
                                if len(p_txt) <= 3600
                                else p_txt[:1500] + " [...] " + p_txt[-2000:]
                            )
                            exam_pdf_extracts.append(
                                {"url": purl, "titulo": lk["text"][:140], "texto": snippet}
                            )
                    if len(exam_pdf_extracts) >= 2:
                        break

                changed_sources.append(
                    {
                        "nombre": src["nombre"],
                        "ficha_id": src["ficha"],
                        "url": url,
                        "nuevos_enlaces_detectados": added_doc_links[:15],
                        "extracto": text_sample,
                        "enlaces_destacados": links[:35],
                        "extractos_pdfs_examen": exam_pdf_extracts,
                    }
                )

            # Deep investigation for BOP Las Palmas and BOC
            if "boplaspalmas.net" in url or "gobiernodecanarias.org/boc" in url:
                found = investigate_bulletin(src["nombre"], url, links, rules_json, fichas)
                bulletin_findings.extend(found)
        elif ok:
            content_hash = hashlib.sha256(content).hexdigest()[:16]
            if prev_hashes.get(url) and prev_hashes.get(url) != content_hash:
                changed = True
                changed_urls.add(url)
            new_hashes[url] = content_hash

        source_statuses.append(
            {
                "nombre": src["nombre"],
                "ambito": src["ambito"],
                "url": url,
                "frecuencia": src["frecuencia"],
                "ficha": src["ficha"],
                "http_status": status,
                "estado_rastreo": "ok" if ok else "error",
                "cambio_detectado": changed,
                "ultima_comprobacion": now_iso,
            }
        )

    # AI analysis if GEMINI_API_KEY is present
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    ai_result = analyze_with_gemini(
        gemini_key, fichas, changed_sources, bulletin_findings, training_rules_md, today_str
    )

    # CRITICAL: If Gemini was configured and failed while there were changed sources,
    # do NOT advance their hashes/known_doc_links so the next run retries them instead of swallowing changes!
    if gemini_key and changed_urls and ai_result is None:
        print(f"[WARN] Preserving previous hashes for {len(changed_urls)} changed source(s) due to AI failure.")
        for u in changed_urls:
            if u in prev_hashes:
                new_hashes[u] = prev_hashes[u]
            else:
                new_hashes.pop(u, None)
            if u in prev_known_doc_links:
                new_known_doc_links[u] = prev_known_doc_links[u]
            else:
                new_known_doc_links.pop(u, None)

    new_novedades = list(prev_state.get("novedades", []))
    if ai_result:
        for nov in ai_result.get("novedades", []):
            new_novedades.insert(0, nov)
        for upd in ai_result.get("actualizaciones_fichas", []):
            fid = upd.get("ficha_id")
            target_path = FICHAS_DIR / f"{fid}.md"
            if target_path.exists():
                update_ficha_file(
                    target_path,
                    upd.get("nuevo_estado"),
                    upd.get("nuevo_hito"),
                    upd.get("nueva_situacion_actual"),
                    today_str,
                    ultimo_doc_url=upd.get("ultimo_documento_url"),
                    ultimo_doc_titulo=upd.get("ultimo_documento_titulo"),
                    ultimo_doc_fecha=upd.get("ultimo_documento_fecha"),
                    fecha_examen=upd.get("fecha_examen"),
                    hora_llamamiento=upd.get("hora_llamamiento"),
                    ultimo_tramite=upd.get("ultimo_tramite"),
                    siguiente_paso=upd.get("siguiente_paso"),
                )
    else:
        # Deterministic fallback novedades when changes/bulletin matches are detected without AI
        for bf in bulletin_findings:
            new_novedades.insert(
                0,
                {
                    "fecha": today_str,
                    "fuente": bf["fuente"],
                    "titulo": f"Coincidencia en boletín: {bf['titulo'][:100]}",
                    "url": bf["url"],
                    "ficha_id": None,
                    "relevancia": "media",
                    "resumen": f"Palabras clave detectadas: {', '.join(bf['keywords_detectadas'])}.",
                },
            )

    # Reload fichas after potential AI updates and sort strictly by Administration Priority
    fichas_final = [
        parse_ficha(p)
        for p in sorted(FICHAS_DIR.glob("*.md"))
        if parse_ficha(p)["_raw_meta"].get("activo", True) is not False
        or (
            parse_ficha(p)["_raw_meta"].get("solo_lista_reserva", False)
            and parse_ficha(p)["_raw_meta"].get("lista_reserva_publicada", False)
        )
    ]
    fichas_final.sort(key=lambda x: (x["nivel_prioridad"], x["organismo"], x["titulo"]))

    # Keep only NEW/UNTRACKED novedades (not already covered by an active ficha),
    # drop generic homepage URLs, and deduplicate strictly by normalized URL & title.
    def _norm_url(u: str) -> str:
        return re.sub(r"[?&]t=\d+", "", str(u or "").strip()).rstrip("/").lower()

    tracked_ids = {f["id"] for f in fichas_final}
    tracked_urls = {
        _norm_url(u)
        for f in fichas_final
        for u in (f.get("url_portal", ""), f.get("ultimo_documento_url", ""))
        if u
    }
    generic_roots = {
        "https://www.gobiernodecanarias.org",
        "https://www.gobiernodecanarias.org/boc",
        "https://www.boplaspalmas.net/nbop2/index.php",
        "https://www.boplaspalmas.net",
    }

    dedup_nov = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for n in new_novedades:
        fid = n.get("ficha_id")
        if fid and fid in tracked_ids:
            continue
        nu = _norm_url(n.get("url", ""))
        if not nu or nu in generic_roots or nu in tracked_urls:
            continue
        title_key = (
            str(n.get("fuente", "")).strip().lower(),
            re.sub(r"\s+", " ", str(n.get("titulo", "")).strip().lower()),
        )
        if nu in seen_urls or title_key in seen_titles:
            continue
        seen_urls.add(nu)
        seen_titles.add(title_key)
        dedup_nov.append(n)
    dedup_nov = dedup_nov[:40]

    # Candidatos descartados bajo sospecha (anuncios de boletines/portales descartados por el filtro
    # pero mantenidos resumidos en el radar web para revisión rápida, sin columna de causa).
    def _fix_mojibake(txt: str) -> str:
        s = str(txt or "").strip()
        if any(tok in s for tok in ("Ã¡", "Ã©", "Ã­", "Ã³", "Ãº", "Ã±", "Ã¼", "Âº", "Âª")):
            try:
                s = s.encode("latin-1").decode("utf-8")
            except Exception:
                pass
        return re.sub(r"\s+", " ", s).strip()

    def _summarize_descartado(txt: str, max_len: int = 165) -> str:
        s = _fix_mojibake(txt)
        # Simplificar encabezados administrativos muy largos
        s = re.sub(
            r"^Secretar[ií]a General T[eé]cnica\.?-?\s*Resoluci[oó]n de\s+([^,]+),\s*por la que se\s+",
            r"Resolución SGT (\1): ",
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(
            r"^Direcci[oó]n General de ([^.\-]+?)\.?-?\s*Resoluci[oó]n de\s+([^,]+),\s*por la que se\s+",
            r"DG \1 (\2): ",
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(
            r"^RESOLUCI[OÓ]N de\s+([^,]+),\s*(?:de la Presidencia,\s*)?por la que se\s+",
            r"Resolución (\1): ",
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(
            r"^ANUNCIO de\s+([^,]+),\s*(?:por el que se|relativo a la)\s+",
            r"Anuncio (\1): ",
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(r"^dispone la publicaci[oó]n del?\s+", "", s, flags=re.IGNORECASE)
        s = re.sub(r"^ordena la publicaci[oó]n del?\s+", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\s+", " ", s).strip()
        if len(s) > max_len:
            cut = s[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-")
            s = cut + "…"
        return s

    prev_descartados = list(prev_state.get("descartados_sospecha", []))
    # Añadir hallazgos de boletines que la IA no promovió a novedades ni pertenecen a una ficha activa
    new_descartados: list[dict[str, Any]] = []
    for bf in bulletin_findings:
        nu = _norm_url(bf.get("url", ""))
        if not nu or nu in generic_roots or nu in tracked_urls or nu in seen_urls:
            continue
        raw_title = _fix_mojibake(bf.get("titulo", ""))
        if not raw_title:
            continue
        new_descartados.append(
            {
                "fecha": today_str,
                "organismo": _fix_mojibake(bf.get("fuente", "Boletín Oficial")),
                "titulo": _summarize_descartado(raw_title),
                "titulo_completo": raw_title,
                "url": bf.get("url", ""),
            }
        )

    dedup_descartados: list[dict[str, Any]] = []
    seen_desc_keys: set[tuple[str, str]] = set()
    for item in new_descartados + prev_descartados:
        nu = _norm_url(item.get("url", ""))
        if not nu or nu in generic_roots or nu in tracked_urls or nu in seen_urls:
            continue
        org = _fix_mojibake(item.get("organismo") or item.get("fuente") or "Boletín Oficial")
        full_t = _fix_mojibake(item.get("titulo_completo") or item.get("titulo") or "")
        short_t = _summarize_descartado(item.get("titulo") or full_t)
        if not short_t:
            continue
        dkey = (nu, short_t.lower()[:90])
        if dkey in seen_desc_keys:
            continue
        seen_desc_keys.add(dkey)
        dedup_descartados.append(
            {
                "fecha": item.get("fecha") or today_str,
                "organismo": org,
                "titulo": short_t,
                "titulo_completo": full_t,
                "url": item.get("url", ""),
            }
        )
    dedup_descartados = dedup_descartados[:35]

    # Remove internal fields before serializing
    procesos_out = []
    for f in fichas_final:
        procesos_out.append(
            {
                "id": f["id"],
                "archivo": f["archivo"],
                "titulo": f["titulo"],
                "administracion": f["administracion"],
                "nivel_prioridad": f["nivel_prioridad"],
                "organismo": f["organismo"],
                "cuerpo": f["cuerpo"],
                "grupo": f["grupo"],
                "sistema": f["sistema"],
                "estado": f["estado"],
                "ultimo_tramite": f["ultimo_tramite"],
                "siguiente_paso": f["siguiente_paso"],
                "url_portal": f["url_portal"],
                "ultimo_documento_url": f["ultimo_documento_url"],
                "ultimo_documento_titulo": f["ultimo_documento_titulo"],
                "ultimo_documento_fecha": f["ultimo_documento_fecha"],
                "fecha_examen": f["fecha_examen"],
                "hora_llamamiento": f["hora_llamamiento"],
                "fecha_examen_manual": f["fecha_examen_manual"],
                "fecha_examen_auto": f["fecha_examen_auto"],
                "fecha_examen_nota": f["fecha_examen_nota"],
                "solo_lista_reserva": f["solo_lista_reserva"],
                "lista_reserva_publicada": f["lista_reserva_publicada"],
                "motivo_baja": f["motivo_baja"],
                "off_pausa": f["off_pausa"],
                "motivo_off": f["motivo_off"],
                "keywords": f["keywords"],
                "ultima_revision": f["ultima_revision"],
                "descripcion": f["descripcion"],
                "historial": f["historial"],
                "situacion_actual": f["situacion_actual"],
            }
        )

    fuentes_error = [
        {
            "nombre": s["nombre"],
            "url": s["url"],
            "ficha": s.get("ficha", "—"),
            "http_status": s.get("http_status", 0),
        }
        for s in source_statuses
        if s.get("estado_rastreo") != "ok"
    ]
    if not gemini_key:
        ia_estado = "disabled"
        ia_modelo = ""
    elif not changed_sources and not bulletin_findings:
        ia_estado = "skipped"
        ia_modelo = ""
    elif ai_result is None:
        ia_estado = "error"
        ia_modelo = ""
    else:
        ia_estado = "ok"
        ia_modelo = str(ai_result.get("_modelo") or "")

    dashboard_payload = {
        "ultima_actualizacion": now_iso,
        "fecha_legible": today_str,
        "ia_activa": bool(gemini_key) and ia_estado != "error",
        "salud": {
            "ia_estado": ia_estado,
            "ia_modelo": ia_modelo,
            "fuentes_error": fuentes_error,
            "playwright_usado": playwright_used,
        },
        "resumen": {
            "total_procesos": len(procesos_out),
            "total_fuentes": len(source_statuses),
            "fuentes_ok": sum(1 for s in source_statuses if s["estado_rastreo"] == "ok"),
            "novedades_recientes": len(dedup_nov),
        },
        "procesos": procesos_out,
        "novedades": dedup_nov,
        "descartados_sospecha": dedup_descartados,
        "fuentes": source_statuses,
        "reglas_entrenamiento_url": "TRAINING_RULES.md",
    }

    save_json(
        STATE_FILE,
        {
            "hashes": new_hashes,
            "novedades": dedup_nov,
            "descartados_sospecha": dedup_descartados,
            "last_checked": new_last_checked,
            "known_doc_links": new_known_doc_links,
        },
    )
    save_json(DASHBOARD_FILE, dashboard_payload)
    # Also copy dashboard.json to docs/data/dashboard.json so GitHub Pages serves it cleanly
    save_json(ROOT_DIR / "docs" / "data" / "dashboard.json", dashboard_payload)
    generate_exams_ics(procesos_out, ROOT_DIR / "docs" / "data" / "examenes.ics")
    print(f"[OK] Dashboard actualizado: {len(procesos_out)} procesos, {len(source_statuses)} fuentes.")


def generate_exams_ics(procesos: list[dict[str, Any]], out_path: Path) -> None:
    """Genera un calendario .ics suscribible con todos los exámenes convocados y avisos 15 y 7 días antes."""
    from datetime import timedelta

    def ics_esc(s: str) -> str:
        return (
            str(s or "")
            .replace("\\", "\\\\")
            .replace("\n", "\\n")
            .replace(",", "\\,")
            .replace(";", "\\;")
        )

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Buscaopos//Calendario de Examenes//ES",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Buscaopos · Exámenes Oposiciones",
        "X-WR-TIMEZONE:Atlantic/Canary",
    ]
    now_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    count = 0
    for p in procesos:
        f_ex = str(p.get("fecha_examen") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", f_ex):
            continue
        try:
            d_ex = datetime.strptime(f_ex, "%Y-%m-%d").date()
        except ValueError:
            continue
        hora = str(p.get("hora_llamamiento") or "").strip()
        summary = f"📝 EXAMEN: {p.get('titulo', '')}" + (f" ({hora})" if hora else "")
        desc = (
            f"Organismo: {p.get('organismo', '')}\n"
            f"Último trámite: {p.get('ultimo_tramite', '')}\n"
            f"Web: {p.get('url_portal', '')}\n"
            f"Documento: {p.get('ultimo_documento_url', '')}"
        )
        uid = f"{p.get('id', 'exam')}-{f_ex}@buscaopos"
        dt_start = d_ex.strftime("%Y%m%d")
        dt_end = (d_ex + timedelta(days=1)).strftime("%Y%m%d")
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{now_stamp}",
                f"DTSTART;VALUE=DATE:{dt_start}",
                f"DTEND;VALUE=DATE:{dt_end}",
                f"SUMMARY:{ics_esc(summary)}",
                f"DESCRIPTION:{ics_esc(desc)}",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-P15D",
                f"DESCRIPTION:Faltan 15 días para el examen: {ics_esc(p.get('titulo', ''))}",
                "END:VALARM",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-P7D",
                f"DESCRIPTION:Faltan 7 días para el examen: {ics_esc(p.get('titulo', ''))}",
                "END:VALARM",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-P3D",
                f"DESCRIPTION:Faltan 3 días para el examen: {ics_esc(p.get('titulo', ''))}",
                "END:VALARM",
                "END:VEVENT",
            ]
        )
        count += 1
    lines.append("END:VCALENDAR")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    print(f"[OK] Calendario ICS generado ({count} exámenes): {out_path}")


if __name__ == "__main__":
    main()
