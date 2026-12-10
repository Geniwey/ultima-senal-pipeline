import os
import json
import glob
from PIL import Image
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

CARPETAS_IGNORADAS = {".git", ".github", "__pycache__", "venv", ".venv", "node_modules"}
PREFIJOS_TEMPORALES = ("escena_", "clip_", "temp_", "intro", "outro", "short_final", "audio_")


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
        # Respaldo: cualquier mp4 más pesado del workspace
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

    # YouTube rechaza miniaturas de más de 2 MB: convertir a JPG optimizado si supera 1.9 MB
    if os.path.getsize(ruta_img) > 1_900_000 or ruta_img.lower().endswith(".webp"):
        salida_jpg = "miniatura_youtube_opt.jpg"
        with Image.open(ruta_img) as img:
            img = img.convert("RGB")
            img.thumbnail((1920, 1080), Image.Resampling.LANCZOS)
            img.save(salida_jpg, format="JPEG", quality=90, optimize=True)
        return salida_jpg

    return ruta_img


def buscar_metadatos():
    jsons = listar_archivos_proyecto((".json",))
    ignorar = {"shorts_historial.json", "package.json", "package-lock.json", "tsconfig.json"}

    ordenados = sorted(
        [j for j in jsons if os.path.basename(j).lower() not in ignorar],
        key=lambda r: (
            1 if "guion" in os.path.basename(r).lower() else 0,
            os.path.getmtime(r),
        ),
        reverse=True,
    )

    for ruta in ordenados:
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                continue

            titulo = data.get("titulo") or data.get("title") or data.get("titulo_youtube")
            descripcion = data.get("descripcion") or data.get("description") or data.get("resumen")
            tags = data.get("tags") or data.get("etiquetas") or data.get("palabras_clave") or []

            if titulo:
                if isinstance(tags, str):
                    tags = [t.strip() for t in tags.split(",") if t.strip()]
                return {
                    "titulo": str(titulo).strip(),
                    "descripcion": str(descripcion or "").strip(),
                    "tags": [str(t).strip() for t in tags if str(t).strip()],
                }
        except Exception:
            continue

    tema_env = os.environ.get("TEMA", "").strip()
    titulo_fallback = tema_env if tema_env else "Investigación Aérea | Última Señal"
    return {
        "titulo": titulo_fallback,
        "descripcion": (
            f"{titulo_fallback}\n\n"
            "Reconstrucción documental basada en informes oficiales de investigación aérea y registros de caja negra.\n\n"
            "Suscríbete a Última Señal para nuevas investigaciones cada domingo."
        ),
        "tags": [
            "ultima señal",
            "accidentes aereos",
            "investigacion aerea",
            "cajas negras",
            "documentales de aviacion",
            "historia de la aviacion",
        ],
    }


def limpiar_etiquetas(tags):
    limpias = []
    total_chars = 0
    for tag in tags:
        t = tag.replace("#", "").strip()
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

    titulo = meta["titulo"][:98]
    descripcion = meta["descripcion"]
    if "Última Señal" not in descripcion:
        descripcion = (
            f"{descripcion}\n\n"
            "Suscríbete a Última Señal para nuevos documentales de investigación aérea cada domingo.\n"
            "#UltimaSenal #InvestigacionAerea #Aviacion #Documental"
        ).strip()

    tags = limpiar_etiquetas(meta.get("tags", []))

    print(f"Subiendo vídeo: {video_path}")
    print(f"Título: {titulo}")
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
            media_body=MediaFileUpload(thumb_path, mimetype="image/jpeg" if thumb_path.lower().endswith((".jpg", ".jpeg")) else "image/png"),
        ).execute()
        print("Miniatura aplicada correctamente.")
    else:
        print("Aviso: No se encontró miniatura para aplicar automáticamente.")

    return video_id


if __name__ == "__main__":
    subir_video_a_youtube(privacidad="private")
