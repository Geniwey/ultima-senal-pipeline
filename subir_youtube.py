import os
import re
import json
import subprocess
import requests
from PIL import Image
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

CARPETAS_IGNORADAS = {".git", ".github", "__pycache__", "venv", ".venv", "node_modules"}
PREFIJOS_TEMPORALES = ("escena_", "clip_", "temp_", "intro", "outro", "short_final", "audio_")


def deduplicar_texto(texto: str) -> str:
    if not texto:
        return ""
    limpio = " ".join(str(texto).split()).strip()
    n = len(limpio)
    if n >= 8 and n % 2 == 0:
        mitad = n // 2
        if limpio[:mitad].strip().lower() == limpio[mitad:].strip().lower():
            limpio = limpio[:mitad].strip()
    match_dup = re.match(r"^(.{8,}?)\s*\1$", limpio, flags=re.IGNORECASE)
    if match_dup:
        limpio = match_dup.group(1).strip()
    return limpio


def obtener_cliente_youtube():
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=[
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.force-ssl",
        ],
    )
    creds.refresh(Request())
    return build("youtube", "v3", credentials=creds)


def listar_archivos_proyecto(extensiones):
    encontrados = []
    for root, dirs, files in os.walk("."):
        dirs[:] = [d for d in dirs if d not in CARPETAS_IGNORADAS]
        for nombre in files:
            if nombre.lower().endswith(extensiones):
                encontrados.append(os.path.join(root, nombre))
    return encontrados


def buscar_video_final():
    mp4s = listar_archivos_proyecto((".mp4",))
    candidatos = []
    for ruta in mp4s:
        base = os.path.basename(ruta).lower()
        if any(base.startswith(p) for p in PREFIJOS_TEMPORALES):
            continue
        tamano = os.path.getsize(ruta)
        prioridad = 0
        if any(k in base for k in ("final", "documental", "completo", "render")):
            prioridad += 2
        if any(c in ruta.lower() for c in ("salida", "output", "final", "dist", "entregables")):
            prioridad += 1
        candidatos.append((prioridad, tamano, ruta))

    if not candidatos:
        todos = [(0, os.path.getsize(r), r) for r in mp4s]
        if not todos:
            raise FileNotFoundError("No se encontró ningún archivo .mp4 generado para subir.")
        candidatos = todos

    candidatos.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidatos[0][2]


def buscar_miniatura():
    imagenes = listar_archivos_proyecto((".png", ".jpg", ".jpeg", ".webp"))
    candidatas = []
    for ruta in imagenes:
        base = os.path.basename(ruta).lower()
        if any(base.startswith(p) for p in PREFIJOS_TEMPORALES):
            continue
        prioridad = 0
        if any(k in base for k in ("miniatura", "thumbnail", "portada", "cover")):
            prioridad += 3
        if any(c in ruta.lower() for c in ("salida", "output", "final", "dist")):
            prioridad += 1
        candidatas.append((prioridad, os.path.getmtime(ruta), ruta))

    if not candidatas:
        return None

    candidatas.sort(key=lambda x: (x[0], x[1]), reverse=True)
    ruta_img = candidatas[0][2]

    if os.path.getsize(ruta_img) > 1_900_000 or ruta_img.lower().endswith(".webp"):
        salida_jpg = "miniatura_youtube_opt.jpg"
        with Image.open(ruta_img) as img:
            img = img.convert("RGB")
            img.thumbnail((1920, 1080), Image.Resampling.LANCZOS)
            img.save(salida_jpg, format="JPEG", quality=90, optimize=True)
        return salida_jpg

    return ruta_img


def _duracion_audio(ruta_audio: str) -> float:
    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                ruta_audio,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def _construir_capitulos(data_guion: dict) -> str:
    escenas = data_guion.get("escenas") or data_guion.get("scenes") or []
    if not isinstance(escenas, list) or not escenas:
        return ""

    audios = sorted(
        [
            r
            for r in listar_archivos_proyecto((".mp3", ".wav"))
            if re.search(r"escena[_-]?\d+", os.path.basename(r).lower())
        ],
        key=lambda p: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", os.path.basename(p))],
    )

    acumulado = 0.0
    hitos = []
    ultimo_rotulo = ""

    for idx, esc in enumerate(escenas):
        if not isinstance(esc, dict):
            continue
        rotulo = (
            esc.get("rotulo")
            or esc.get("subtitulo_escena")
            or esc.get("titulo_escena")
            or esc.get("capitulo")
            or ""
        ).strip()
        rotulo_limpio = rotulo.title() if rotulo.isupper() else rotulo

        if idx == 0 or (rotulo_limpio and rotulo_limpio.lower() != ultimo_rotulo.lower() and len(hitos) < 8):
            mins = int(acumulado // 60)
            segs = int(acumulado % 60)
            etiqueta = rotulo_limpio if rotulo_limpio else "Inicio de la investigación"
            hitos.append(f"{mins:02d}:{segs:02d} {etiqueta}")
            ultimo_rotulo = rotulo_limpio

        dur = float(esc.get("duracion") or esc.get("duration") or 0.0)
        if dur <= 0 and idx < len(audios):
            dur = _duracion_audio(audios[idx])
        if dur <= 0:
            palabras = len(str(esc.get("narracion") or esc.get("texto") or "").split())
            dur = max(4.0, palabras / 2.4)
        acumulado += dur

    if len(hitos) < 2:
        return ""
    return "Capítulos de la investigación:\n" + "\n".join(hitos)


def _enriquecer_seo_con_groq(titulo_base: str, resumen_guion: str, capitulos: str) -> dict:
    api_key = (os.environ.get("GROQ_API_KEY") or "").strip()
    if not api_key:
        return {}

    prompt = f"""Eres el especialista en SEO y retención de 'Última Señal', un canal documental serio de investigación de accidentes aéreos.
Genera metadatos listos para publicar en YouTube a partir de estos datos del documental:

TEMA / TÍTULO BASE: {titulo_base}
RESUMEN DEL GUION: {resumen_guion[:1800]}

REGLAS ESTRICTAS:
1. "titulo": Título documental magnético, claro y sin repeticiones ni clickbait barato (entre 55 y 88 caracteres).
2. "gancho": 2 párrafos cortos y atrapantes (sin inventar datos fuera del resumen) que expliquen el caso aéreo y el misterio técnico.
3. "tags": Lista de 12 etiquetas SEO relevantes en español sin almohadillas.
4. "hashtags": Exactamente 5 hashtags relevantes en una línea.
5. Responde ÚNICAMENTE con JSON válido:
{{
  "titulo": "...",
  "gancho": "...",
  "tags": ["...", "..."],
  "hashtags": "#UltimaSenal #InvestigacionAerea #Aviacion #CajasNegras #Documental"
}}"""

    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "llama-3.3-70b-versatile",
                "temperature": 0.35,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=45,
        )
        resp.raise_for_status()
        parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
        titulo_nuevo = deduplicar_texto(parsed.get("titulo", ""))
        gancho = str(parsed.get("gancho", "")).strip()
        hashtags = str(parsed.get("hashtags", "#UltimaSenal #InvestigacionAerea #Aviacion #CajasNegras #Documental")).strip()
        tags = [str(t).strip() for t in parsed.get("tags", []) if str(t).strip()]

        bloques = [gancho]
        if capitulos:
            bloques.append(capitulos)
        bloques.append("Reconstrucción documental basada en informes oficiales de investigación aérea y registros de caja negra.")
        bloques.append("Suscríbete a Última Señal para nuevas investigaciones aéreas cada domingo.")
        bloques.append(hashtags)

        return {
            "titulo": titulo_nuevo if titulo_nuevo else titulo_base,
            "descripcion": "\n\n".join([b for b in bloques if b]),
            "tags": tags,
        }
    except Exception as e:
        print(f"Aviso SEO Groq: {e}")
        return {}


def buscar_metadatos():
    jsons = listar_archivos_proyecto((".json",))
    ignorar = {"shorts_historial.json", "package.json", "package-lock.json", "tsconfig.json", "infografias_data.json"}

    ordenados = sorted(
        [j for j in jsons if os.path.basename(j).lower() not in ignorar],
        key=lambda r: (
            1 if "guion" in os.path.basename(r).lower() else 0,
            os.path.getmtime(r),
        ),
        reverse=True,
    )

    data_guion = {}
    for ruta in ordenados:
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and (data.get("titulo") or data.get("title") or data.get("escenas")):
                data_guion = data
                break
        except Exception:
            continue

    tema_input = deduplicar_texto(os.environ.get("TEMA_INPUT", ""))
    titulo_raw = deduplicar_texto(
        data_guion.get("titulo") or data_guion.get("title") or data_guion.get("titulo_youtube") or tema_input
    )
    if not titulo_raw:
        titulo_raw = "Investigación Aérea | Última Señal"

    escenas = data_guion.get("escenas") or []
    resumen_texto = str(data_guion.get("descripcion") or data_guion.get("resumen") or "").strip()
    if not resumen_texto and isinstance(escenas, list):
        resumen_texto = " ".join(str(e.get("narracion") or e.get("texto") or "") for e in escenas[:10] if isinstance(e, dict))

    capitulos = _construir_capitulos(data_guion)
    seo_ia = _enriquecer_seo_con_groq(titulo_raw, resumen_texto, capitulos)
    if seo_ia.get("titulo") and seo_ia.get("descripcion"):
        return seo_ia

    tags_raw = data_guion.get("tags") or data_guion.get("etiquetas") or []
    if isinstance(tags_raw, str):
        tags_raw = [t.strip() for t in tags_raw.split(",") if t.strip()]

    bloques = [deduplicar_texto(resumen_texto[:600]) or titulo_raw]
    if capitulos:
        bloques.append(capitulos)
    bloques.append("Reconstrucción documental basada en informes oficiales de investigación aérea y registros de caja negra.")
    bloques.append("Suscríbete a Última Señal para nuevas investigaciones aéreas cada domingo.")
    bloques.append("#UltimaSenal #InvestigacionAerea #Aviacion #CajasNegras #Documental")

    return {
        "titulo": titulo_raw,
        "descripcion": "\n\n".join(bloques),
        "tags": tags_raw
        or [
            "ultima señal",
            "accidentes aereos",
            "investigacion aerea",
            "cajas negras",
            "documentales de aviacion",
            "historia de la aviacion",
            "desastres aereos",
            "seguridad aerea",
        ],
    }


def limpiar_etiquetas(tags):
    limpias = []
    total_chars = 0
    for tag in tags:
        t = deduplicar_texto(tag.replace("#", ""))
        if not t or len(t) > 45:
            continue
        if total_chars + len(t) + 1 > 450:
            break
        limpias.append(t)
        total_chars += len(t) + 1
    return limpias


def subir_video_a_youtube(ruta_video=None, ruta_miniatura=None, metadatos=None, privacidad="private"):
    youtube = obtener_cliente_youtube()
    video_path = ruta_video or buscar_video_final()
    thumb_path = ruta_miniatura or buscar_miniatura()
    meta = metadatos or buscar_metadatos()

    titulo = deduplicar_texto(meta["titulo"])[:98]
    descripcion = meta["descripcion"]
    tags = limpiar_etiquetas(meta.get("tags", []))

    print(f"Subiendo vídeo: {video_path}")
    print(f"Título limpio: {titulo}")
    print(f"Miniatura detectada: {thumb_path}")
    print(f"Visibilidad: {privacidad}")

    cuerpo = {
        "snippet": {
            "title": titulo,
            "description": descripcion[:4900],
            "tags": tags,
            "categoryId": "27",
            "defaultLanguage": "es",
            "defaultAudioLanguage": "es",
        },
        "status": {
            "privacyStatus": privacidad,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }

    media = MediaFileUpload(video_path, chunksize=4 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=cuerpo, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"Progreso subida: {int(status.progress() * 100)}%")

    video_id = response["id"]
    print(f"Vídeo subido en estado '{privacidad}' correctamente. ID: {video_id}")
    print(f"Editar en YouTube Studio: https://studio.youtube.com/video/{video_id}/edit")

    if thumb_path and os.path.exists(thumb_path):
        youtube.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(
                thumb_path,
                mimetype="image/jpeg" if thumb_path.lower().endswith((".jpg", ".jpeg")) else "image/png",
            ),
        ).execute()
        print("Miniatura aplicada correctamente.")
    else:
        print("Aviso: No se encontró miniatura para aplicar automáticamente.")

    return video_id


if __name__ == "__main__":
    subir_video_a_youtube(privacidad="private")
