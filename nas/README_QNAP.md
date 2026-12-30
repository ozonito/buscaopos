# 🏠 Ejecutar el rastreo de Buscaopos desde tu QNAP NAS (IP residencial española)

Las webs de administraciones locales españolas (Cabildo de Gran Canaria, `sedelectronica.es`, Santa Lucía, Maspalomas, Audiencia de Cuentas, etc.) bloquean las IPs en la nube de GitHub Actions (`HTTP 403` / `timeout`), pero responden normalmente desde tu conexión doméstica en España.

Además, `scripts/track.py` incluye ya una **pausa cortés de 3 segundos entre peticiones al mismo dominio** (`HOST_DELAY_SECONDS=3.0`) para comportarse como una navegación normal y evitar baneos en tu IP residencial.

---

## Paso 1 · Arrancar el runner en QNAP Container Station (2 minutos)

1. Genera un token de GitHub (solo hace falta 1 vez):
   - Ve a **GitHub → Settings → Developer settings → Personal access tokens → Tokens (classic) → Generate new token (classic)**.
   - Marca únicamente el permiso **`repo`** y copia el token (`ghp_...`).
2. Abre **Container Station** en tu QNAP → **Aplicaciones** → **Crear**.
3. Nombre: `buscaopos-runner`.
4. Pega el contenido de [`nas/docker-compose.yml`](./docker-compose.yml), sustituyendo `${GITHUB_PAT}` por tu token `ghp_...`, y pulsa **Crear**.
5. En ~30 segundos verás el runner **`qnap-nas-buscaopos`** con estado **Idle (verde)** en:
   `https://github.com/ozonito/buscaopos/settings/actions/runners`

> **Nota sobre Playwright/Python:** la imagen `myoung34/github-runner:latest` incluye Ubuntu + `python3` + `pip` + `git`. En la primera ejecución tardará ~1 minuto en instalar `requirements.txt` y Chromium; las siguientes reutilizan la caché del contenedor.

---

## Paso 2 · Activar el rastreo desde el NAS

1. Ve a **GitHub → `ozonito/buscaopos` → Settings → Secrets and variables → Actions → pestaña `Variables`**.
2. Pulsa **New repository variable**:
   - **Name**: `USE_QNAP_RUNNER`
   - **Value**: `true`
3. (Opcional) Si algún día apagas el NAS durante un viaje, basta con cambiar `USE_QNAP_RUNNER` a `false` (o lanzar manualmente el workflow eligiendo `ubuntu-latest`) para volver al rastreo en la nube al instante.
