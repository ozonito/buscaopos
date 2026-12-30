# 🧠 Reglas de Entrenamiento y Corrección de Fallos (Buscaopos)

Este documento recoge las instrucciones, correcciones de fallos y criterios de filtrado que vas indicando para entrenar al bot de Buscaopos.
El script diario (`scripts/track.py`) inyecta estas reglas en el análisis con IA y aplica las reglas estructuradas de `data/feedback_rules.json` en cada ejecución.

## 📌 Criterios Generales de Priorización y Ordenación
1. **Jerarquía de Administraciones Públicas** (de mayor a menor importancia):
   - **Nivel 1 — Gobierno de Canarias** (y organismos autonómicos principales).
   - **Nivel 2 — Cabildo de Gran Canaria** (y sus organismos/consorcios dependientes como AUTGC o Valora Gestión Tributaria).
   - **Nivel 3 — Ayuntamientos y Otros** (Ayuntamientos de Gran Canaria, ULPGC, Puertos de Las Palmas, Audiencia de Cuentas, AEAT, etc.).
2. **Múltiples procesos por organismo**: Un mismo organismo puede tener varios procesos selectivos de distintos cuerpos/grupos activos simultáneamente. Cada proceso debe mantenerse separado en su propia ficha sin mezclar estados ni fechas.
3. **Grupos de interés**: Priorizar cuerpos técnicos **A1, A2 y C1** (especialmente gestión administrativa, jurídica, económica, tributaria, técnica y digital).

## 🚫 Falsos Positivos / Exclusiones Aprendidas
- Ignorar convocatorias exclusivamente de personal laboral temporal de oficios, peones, operarios o bolsas de empleo ajenas a grupos A1/A2/C1, salvo que pertenezcan a un proceso ya vigilado.
- En el BOP de Las Palmas y el BOC, distinguir claramente entre **bases/convocatoria**, **lista provisional/definitiva de admitidos y excluidos**, **nombramiento de tribunal**, **fecha de examen**, **calificaciones** y **nombramiento**.

## 📝 Historial de Correcciones del Usuario
- **2026-11-17 · Estado real de la convocatoria**: El campo `estado` NO puede referirse a la tarea del bot (nunca usar `"En seguimiento"`, `"Vigilado"` o similar). Debe expresar la fase administrativa real: ej. *"A la espera del término del plazo de presentación de instancias"*, *"Publicada relación de admitidos; a la espera de fecha de examen"*, *"A la espera de calificaciones provisionales"*, etc.
- **2026-11-17 · Análisis documental ordenado y enlace rápido**: Analizar en profundidad todos los documentos publicados en cada convocatoria, ordenados cronológicamente por fecha, haciendo especial referencia al último documento y enlazándolo directamente (`ultimo_documento_url`) para acceso rápido en el dashboard.
- **2026-11-17 · Avisos inmediatos**: Enviar un aviso por correo electrónico cada vez que se produzca una modificación en cualquiera de las convocatorias.
- **2026-11-17 · Google Calendar para exámenes**: Si se estima o convoca una fecha de examen, crear una tarea/evento de día completo en Google Calendar con al menos dos semanas de antelación que dure las dos semanas previas al examen para verlo todos los días, incluyendo en el título la hora del llamamiento.
- **2026-11-17 · Tema oscuro siempre**: El dashboard web debe mostrarse siempre en tema oscuro.
- **2026-11-17 · Frecuencia mensual en lista de reserva**: Si un proceso está suspendido y solo queda a la espera de la lista de reserva (`solo_lista_reserva: true`), reducir su comprobación web a una frecuencia **mensual** (cada 30 días).
- **2026-11-20 · Fallo o mejora detectada**: hay que añadir una ficha nueva con este nuevo proceso: https://www3.gobiernodecanarias.org/tributos/atc/w/gestores-tributarios-grupo-a-subgrupo-a2-ope-2024?ida=136410625&prnt=992-1014-768-1656
- **2026-11-30 · Fallo o mejora detectada**: - **ID / Ficha**: - **Organismo**: - **URL**: Hay que añadir un botón en cada proceso, para dejar de seguir el mismo. (Botón de desconección definitiva, por ejemplo, por no echar la instancia). Añade tambien la opción de poner causa en un desplegable: No eche la instancia; no me presento; otros) ¿Qué debería hacer Buscaopos a partir de ahora en `TR
- **2026-11-30 · Fallo o mejora detectada**: - **ID / Ficha**: - **Organismo**: - **URL**: Hay que incluir un nuevo botón de desconexión total (eliminar el proceso). 📄 Ficha e historial [📎 Último doc](https://www.gobiernodecanarias.org/administracionespublicas/funcionpublica/docs_web/procesos_selectivos/procesos_2026/aft_li/convoca_lect_3_ejercicio_TFE_A112L26_09112026.pdf) [🔗 Web del proceso
- **2026-12-03 · Fallo o mejora detectada**: - **ID / Ficha**: - **Organismo**: - **URL**: Hay que crear un calendario con las fechas de exámen anunciadas, dato que es fundamental. Al final del dashboard, con el mes presente más grande, y los dos siguientes más pequeños a su derecha. ¿Qué debería hacer Buscaopos a partir de ahora en `TRAINING_RULES.md` o `data/feedback_rules.json`?
- **2026-12-22 · Fallo o mejora detectada**: A2 Técnico/a de Gestión · Cabildo de Gran Canaria (2 plazas · OEP 2023) - **ID / Ficha**: - **Organismo**: - **URL**: Describe qué ha fallado (falso positivo, enlace roto, fecha o estado incorrecto, filtro nuevo, etc.): web incorrecta [¿Qué debería hacer Buscaopos a partir de ahora en `TRAINING_RULES.md` o `data/feedback_rules.json`?] Web incorrect
- **2026-12-22 · Fallo o mejora detectada**: A1 LADE - **ID / Ficha**: - **Organismo**: - **URL**: Describe qué ha fallado (falso positivo, enlace roto, fecha o estado incorrecto, filtro nuevo, etc.): TIENE FECHA DE EXAMEN 27-04-2027 ¿Qué debería hacer Buscaopos a partir de ahora en `TRAINING_RULES.md` o `data/feedback_rules.json`?
- **2026-12-27 · Fallo o mejora detectada**: - **C1 · Proceso selectivo**: - **Ayuntamiento de Arucas**: - **https://arucas.sedelectronica.es/transparency/8d4753d7-f05c-498b-b245-abc88ebf4c24/**: Describe qué ha fallado (falso positivo, enlace roto, fecha o estado incorrecto, filtro nuevo, etc.): Cambiar URL ¿Qué debería hacer Buscaopos a partir de ahora en `TRAINING_RULES.md` o `data/feedbac
- **2026-12-30 · Ajuste en: A2 Técnico/a de Gestión · Cabildo de Gran Canaria (2 plazas · OEP 2023)**: - **ID**: `cabildo_a2_tecnico_gestion_2_plazas` - **Organismo**: Cabildo de Gran Canaria - **URL**: https://cabildo.grancanaria.com/ciu/empleo-publico?articleId=10886877 URL nueva; anterior incorrecta
- **2026-12-30 · Ajuste en: C2 (B.O.P. 27-11-2026) · Cabildo de Gran Canaria**: - **ID**: `cabildo_de_gran_canaria_c2_c2_b_o_p_27_11_2026` - **Organismo**: Cabildo de Gran Canaria - **Grupo**: C2 - **URL**: https://cabildo.grancanaria.com/ciu/empleo-publico?articleId=11859689 - **Último trámite actual**: A la espera de nuevas publicaciones en la web oficial - **Siguiente paso actual**: Esperar próxima publicación oficial en el
