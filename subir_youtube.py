import os
import glob
import json
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload


def _buscar_archivos(carpeta: str = "artefactos_finales"):
    mp4s = [f for f in glob.glob(os.path.join(carpeta, "*.mp4")) if os.path.getsize(f) > 500_000]
    if not mp4s:
        raise FileNotFoundError("No se encontró ningún vídeo largo .mp4 en artefactos_finales/")
    video_largo = max(mp4s, key=os.path.getsize)

    imgs = [
        f for f in (
            glob.glob(os.path.join(carpeta, "*.jpg"))
            + glob.glob(os.path.join(carpeta, "*.jpeg"))
            + glob.glob(os.path.join(carpeta, "*.png"))
        )
        if os.path.getsize(f) > 20_000
    ]
    miniatura = max(imgs, key=os.path.getsize) if imgs else None

    guion_path = os.path.join(carpeta, "guion.json")
    guion = {}
    if os.path.exists(guion_path):
        with open(guion_path, "r", encoding="utf-8") as f:
            guion = json.load(f)

    return video_largo, miniatura, guion


def subir_a_youtube():
    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YT_REFRESH_TOKEN", "").strip()

    if not (client_id and client_secret and refresh_token):
        print("⚠️ Faltan credenciales YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN. Se omite subida.")
        return

    video_path, mini_path, guion = _buscar_archivos()
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
    )
    creds.refresh(Request())
    yt = build("youtube", "v3", credentials=creds)

    titulo = str(guion.get("titulo_video", "Documental Histórico"))[:98]
    descripcion = str(guion.get("descripcion_youtube", "Documental histórico."))[:4900]
    tags = [str(t)[:30] for t in guion.get("tags_youtube", [])][:15]

    cuerpo = {
        "snippet": {
            "title": titulo,
            "description": descripcion,
            "tags": tags,
            "categoryId": "27",
            "defaultLanguage": "es",
            "defaultAudioLanguage": "es",
        },
        "status": {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": False,
        },
    }

    print(f"📤 Subiendo a YouTube: {video_path} -> '{titulo}'")
    media = MediaFileUpload(video_path, chunksize=5 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    req = yt.videos().insert(part="snippet,status", body=cuerpo, media_body=media)
    resp = None
    while resp is None:
        status, resp = req.next_chunk()
        if status:
            print(f"   Progreso subida: {int(status.progress() * 100)}%")

    video_id = resp["id"]
    print(f"✅ Vídeo subido en Privado: https://studio.youtube.com/video/{video_id}/edit")

    if mini_path and os.path.exists(mini_path):
        yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(mini_path)).execute()
        print(f"✅ Miniatura aplicada: {os.path.basename(mini_path)}")

    comentario = str(guion.get("comentario_fijado", "")).strip()
    if comentario:
        try:
            yt.commentThreads().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "topLevelComment": {"snippet": {"textOriginal": comentario}},
                    }
                },
            ).execute()
            print("✅ Comentario inicial publicado.")
        except Exception as e:
            print(f"ℹ️ No se pudo comentar en vídeo privado ({e}).")


if __name__ == "__main__":
    subir_a_youtube()
