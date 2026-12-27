import os
import re
import json
import asyncio
import shutil
import subprocess
from datetime import datetime, timezone
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageStat
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

HISTORIAL_PATH = "shorts_historial.json"
ULTIMO_SHORT_PATH = "ultimo_short.json"
MAX_SHORTS_POR_VIDEO = 3
GROQ_API_KEY = (os.environ.get("GROQ_API_KEY") or "").strip()
GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip()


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


def cargar_historial():
    if os.path.exists(HISTORIAL_PATH):
        with open(HISTORIAL_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"shorts_publicados": []}


def guardar_historial(historial):
    with open(HISTORIAL_PATH, "w", encoding="utf-8") as f:
        json.dump(historial, f, ensure_ascii=False, indent=2)


def iso_a_segundos(duracion_iso):
    match = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duracion_iso or "")
    if not match:
        return 0
    horas = int(match.group(1) or 0)
    minutos = int(match.group(2) or 0)
    segundos = int(match.group(3) or 0)
    return horas * 3600 + minutos * 60 + segundos


def _extraer_json_texto(texto):
    texto = (texto or "").strip()
    try:
        return json.loads(texto)
    except Exception:
        pass
    limpio = re.sub(r"^```(?:json)?\s*", "", texto, flags=re.IGNORECASE)
    limpio = re.sub(r"\s*```$", "", limpio).strip()
    try:
        return json.loads(limpio)
    except Exception:
        pass
    inicio = texto.find("{")
    if inicio != -1:
        obj, _ = json.JSONDecoder().raw_decode(texto[inicio:])
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"No se pudo extraer JSON válido: {texto[:200]}")


def _listar_modelos_groq():
    respaldo = [
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
        "openai/gpt-oss-120b",
        "qwen/qwen3-32b",
    ]
    if not GROQ_API_KEY:
        return []
    try:
        r = requests.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            timeout=20,
        )
        if r.status_code != 200:
            print(f"[Groq] Error listando modelos -> HTTP {r.status_code}: {r.text[:250]}")
            return respaldo

        bloqueados = (
            "whisper", "tts", "playai", "orpheus", "guard", "embed",
            "rerank", "moderation", "audio", "transcri", "speech",
            "image", "flux", "sdxl", "llava", "compound",
        )
        encontrados = []
        for m in r.json().get("data", []):
            mid = m.get("id", "")
            if not mid or m.get("active", True) is False:
                continue
            if any(b in mid.lower() for b in bloqueados):
                continue
            encontrados.append(mid)

        if not encontrados:
            return respaldo

        def _prioridad(mid):
            low = mid.lower()
            if low == "llama-3.3-70b-versatile":
                return (0, mid)
            if "gpt-oss-120b" in low:
                return (1, mid)
            if "70b" in low and "llama" in low:
                return (2, mid)
            if "qwen" in low and "32b" in low:
                return (3, mid)
            if "gpt-oss-20b" in low:
                return (4, mid)
            if "llama-4" in low:
                return (5, mid)
            if "llama-3.1-8b" in low:
                return (6, mid)
            if any(k in low for k in ("llama", "qwen", "gpt-oss", "mixtral", "deepseek", "gemma", "kimi")):
                return (7, mid)
            return (8, mid)

        encontrados.sort(key=_prioridad)
        print(f"[Groq] Modelos activos detectados: {', '.join(encontrados[:6])}")
        return encontrados
    except Exception as e:
        print(f"[Groq] Aviso consultando /models: {e}")
        return respaldo


def _llamar_groq_json(prompt, temperature=0.5):
    if not GROQ_API_KEY:
        return None
    for modelo in _listar_modelos_groq()[:6]:
        for usar_json_mode in (True, False):
            payload = {
                "model": modelo,
                "temperature": temperature,
                "messages": [{"role": "user", "content": prompt}],
            }
            if usar_json_mode:
                payload["response_format"] = {"type": "json_object"}
            try:
                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {GROQ_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=60,
                )
                if resp.status_code == 200:
                    contenido = resp.json()["choices"][0]["message"]["content"]
                    print(f"[Groq] Respuesta correcta con modelo: {modelo}")
                    return _extraer_json_texto(contenido)
                print(f"[Groq] {modelo} (json={usar_json_mode}) -> HTTP {resp.status_code}: {resp.text[:220]}")
                if resp.status_code in (401, 403):
                    return None
                if resp.status_code == 400 and usar_json_mode:
                    continue
                break
            except Exception as e:
                print(f"[Groq] Error con {modelo} (json={usar_json_mode}): {e}")
                if usar_json_mode:
                    continue
                break
    return None


def _listar_modelos_gemini():
    if not GEMINI_API_KEY:
        return []
    try:
        r = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}",
            timeout=20,
        )
        if r.status_code != 200:
            print(f"[Gemini] Error listando modelos -> HTTP {r.status_code}: {r.text[:200]}")
            return []

        bloqueados = (
            "embedding", "aqa", "imagen", "veo", "tts", "audio",
            "robotics", "computer-use", "image", "learnlm",
        )
        candidatos = []
        for m in r.json().get("models", []):
            nombre = m.get("name", "")
            metodos = m.get("supportedGenerationMethods", [])
            if not nombre or "generateContent" not in metodos:
                continue
            low = nombre.lower()
            if "gemini" not in low or any(b in low for b in bloqueados):
                continue
            candidatos.append(nombre)

        def _prioridad_gemini(n):
            low = n.lower()
            grupo = (
                0 if ("flash" in low and "lite" not in low and "exp" not in low and "thinking" not in low)
                else 1 if "flash" in low
                else 2
            )
            match_ver = re.search(r"gemini-(\d+(?:\.\d+)?)", low)
            version = -float(match_ver.group(1)) if match_ver else 0.0
            return (grupo, version, n)

        candidatos.sort(key=_prioridad_gemini)
        return candidatos
    except Exception as e:
        print(f"[Gemini] Aviso listando modelos: {e}")
        return []


def _llamar_gemini_json(prompt, temperature=0.5):
    if not GEMINI_API_KEY:
        return None
    for modelo in _listar_modelos_gemini()[:4]:
        nombre_api = modelo if modelo.startswith("models/") else f"models/{modelo}"
        url = f"https://generativelanguage.googleapis.com/v1beta/{nombre_api}:generateContent?key={GEMINI_API_KEY}"
        for usar_mime_json in (True, False):
            gen_cfg = {"temperature": temperature}
            if usar_mime_json:
                gen_cfg["responseMimeType"] = "application/json"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": gen_cfg,
            }
            try:
                resp = requests.post(url, json=payload, timeout=60)
                if resp.status_code == 200:
                    cands = resp.json().get("candidates", [])
                    if cands:
                        partes = cands[0].get("content", {}).get("parts", [])
                        texto = "".join(p.get("text", "") for p in partes if isinstance(p, dict))
                        if texto.strip():
                            print(f"[Gemini] Respuesta correcta con modelo: {nombre_api}")
                            return _extraer_json_texto(texto)
                print(f"[Gemini] {nombre_api} (json={usar_mime_json}) -> HTTP {resp.status_code}: {resp.text[:220]}")
                if resp.status_code in (401, 403):
                    return None
                if resp.status_code == 400 and usar_mime_json:
                    continue
                break
            except Exception as e:
                print(f"[Gemini] Error con {nombre_api}: {e}")
                if usar_mime_json:
                    continue
                break
    return None


def _llamar_llm_json(prompt, temperature=0.5):
    res = _llamar_groq_json(prompt, temperature=temperature)
    if res:
        return res
    print("[Aviso] Ningún modelo de Groq respondió. Probando respaldo con Gemini...")
    res = _llamar_gemini_json(prompt, temperature=temperature)
    if res:
        return res
    print("[Aviso] Ningún LLM respondió. Usando guion tráiler de respaldo.")
    return None


def buscar_video_candidato(youtube, historial):
    canal = youtube.channels().list(part="contentDetails", mine=True).execute()
    items_canal = canal.get("items", [])
    if not items_canal:
        raise RuntimeError("No se encontró ningún canal asociado a las credenciales.")

    uploads_id = items_canal[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    playlist = (
        youtube.playlistItems()
        .list(part="snippet,contentDetails", playlistId=uploads_id, maxResults=25)
        .execute()
    )

    video_ids = [
        item["contentDetails"]["videoId"]
        for item in playlist.get("items", [])
        if item.get("contentDetails", {}).get("videoId")
    ]
    if not video_ids:
        return None, []

    detalles = (
        youtube.videos()
        .list(part="snippet,contentDetails,status", id=",".join(video_ids))
        .execute()
    )

    conteo_por_video = {}
    rangos_usados = {}
    for entry in historial.get("shorts_publicados", []):
        vid = entry["source_video_id"]
        conteo_por_video[vid] = conteo_por_video.get(vid, 0) + 1
        rangos_usados.setdefault(vid, []).append((entry.get("start_time", 0), entry.get("end_time", 0)))

    for v in detalles.get("items", []):
        estado = v.get("status", {}).get("privacyStatus")
        duracion = iso_a_segundos(v.get("contentDetails", {}).get("duration"))
        vid = v["id"]
        if estado == "public" and duracion >= 180:
            usados = conteo_por_video.get(vid, 0)
            if usados < MAX_SHORTS_POR_VIDEO:
                return {
                    "id": vid,
                    "title": v["snippet"]["title"],
                    "description": v["snippet"].get("description", ""),
                    "duration": duracion,
                    "numero_clip": usados + 1,
                }, rangos_usados.get(vid, [])

    return None, []


def _recuperar_desde_artefacto_actions(video_id, salida_mp4):
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not (shutil.which("gh") and os.environ.get("GH_TOKEN") and repo):
        return False

    try:
        res_art = subprocess.run(
            ["gh", "api", f"repos/{repo}/actions/artifacts?per_page=30"],
            capture_output=True,
            text=True,
        )
        if res_art.returncode != 0:
            return False

        for art in json.loads(res_art.stdout).get("artifacts", []):
            if art.get("expired") or "documental" not in art.get("name", "").lower():
                continue

            run_id = str(art["workflow_run"]["id"])
            tmp_dir = "artifact_tmp"
            os.makedirs(tmp_dir, exist_ok=True)
            dl = subprocess.run(
                ["gh", "run", "download", run_id, "-n", art["name"], "-D", tmp_dir],
                capture_output=True,
                text=True,
            )
            if dl.returncode == 0:
                candidatos = []
                for r_dir, _, files in os.walk(tmp_dir):
                    for fn in files:
                        if fn.lower().endswith(".mp4") and not fn.lower().startswith(("escena_", "clip_", "temp_")):
                            full_p = os.path.join(r_dir, fn)
                            candidatos.append((os.path.getsize(full_p), full_p))
                if candidatos:
                    candidatos.sort(reverse=True)
                    shutil.copy2(candidatos[0][1], salida_mp4)
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    subprocess.run(
                        [
                            "gh", "release", "create", f"vid-{video_id}", salida_mp4,
                            "--title", f"Backup {video_id}",
                            "--notes", "Cache automático desde artefacto de Actions",
                        ],
                        capture_output=True,
                        text=True,
                    )
                    print(f"Vídeo {video_id} recuperado desde artefacto (run {run_id}).")
                    return True
            shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception as e:
        print(f"Aviso leyendo artefactos: {e}")
    return False


def descargar_video(video_id, salida_mp4="source_video.mp4"):
    if shutil.which("gh") and os.environ.get("GH_TOKEN"):
        res_gh = subprocess.run(
            ["gh", "release", "download", f"vid-{video_id}", "-p", "*.mp4", "-O", salida_mp4],
            capture_output=True,
            text=True,
        )
        if res_gh.returncode == 0 and os.path.exists(salida_mp4) and os.path.getsize(salida_mp4) > 100_000:
            print(f"Vídeo {video_id} obtenido desde GitHub Release.")
            return salida_mp4

    if _recuperar_desde_artefacto_actions(video_id, salida_mp4):
        return salida_mp4

    url = f"https://www.youtube.com/watch?v={video_id}"
    flags_extra = ["--js-runtimes", "deno"] if shutil.which("deno") else []
    intentos = [
        [
            "yt-dlp", *flags_extra,
            "--extractor-args", "youtube:player_client=android_vr",
            "-f", "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "--merge-output-format", "mp4", "-o", salida_mp4, url,
        ],
        [
            "yt-dlp", *flags_extra,
            "--extractor-args", "youtube:player_client=mediaconnect,ios",
            "-f", "best[ext=mp4]/best", "-o", salida_mp4, url,
        ],
    ]
    for cmd in intentos:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and os.path.exists(salida_mp4) and os.path.getsize(salida_mp4) > 100_000:
            print(f"Vídeo {video_id} descargado desde YouTube.")
            return salida_mp4

    print(f"Aviso: sin vídeo fuente para {video_id}. Activando modo visual autónomo.")
    return None


def _duracion_media(ruta):
    res = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", ruta,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(res.stdout.strip())


def transcribir_audio_groq(ruta_audio):
    if not GROQ_API_KEY:
        raise RuntimeError("Falta GROQ_API_KEY para transcribir con Whisper.")
    es_wav = ruta_audio.lower().endswith(".wav")
    mime = "audio/wav" if es_wav else "audio/mpeg"
    nombre = "audio.wav" if es_wav else "audio.mp3"
    with open(ruta_audio, "rb") as f:
        resp = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            files={"file": (nombre, f, mime)},
            data={
                "model": "whisper-large-v3-turbo",
                "language": "es",
                "response_format": "verbose_json",
                "timestamp_granularities[]": ["word", "segment"],
            },
            timeout=120,
        )
    resp.raise_for_status()
    return resp.json()


def transcribir_video_fuente(video_mp4):
    audio_mp3 = "source_audio_tmp.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-i", video_mp4, "-vn", "-ar", "16000", "-ac", "1", "-b:a", "48k", audio_mp3],
        check=True,
        capture_output=True,
    )
    return transcribir_audio_groq(audio_mp3)


async def _generar_voz_tts(texto, salida_mp3, rate="+10%"):
    com = edge_tts.Communicate(texto, voice="es-ES-AlvaroNeural", rate=rate)
    await com.save(salida_mp3)


def _concatenar_cuerpo_y_cta(mp3_cuerpo, mp3_cta, salida_wav, pausa=0.35):
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", mp3_cuerpo,
            "-f", "lavfi", "-t", f"{pausa:.2f}", "-i", "anullsrc=r=24000:cl=mono",
            "-i", mp3_cta,
            "-filter_complex",
            "[0:a]aresample=24000,aformat=channel_layouts=mono[a0];"
            "[1:a]aresample=24000,aformat=channel_layouts=mono[a1];"
            "[2:a]aresample=24000,aformat=channel_layouts=mono[a2];"
            "[a0][a1][a2]concat=n=3:v=0:a=1[aout]",
            "-map", "[aout]",
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
            salida_wav,
        ],
        check=True,
        capture_output=True,
    )
    return round(_duracion_media(salida_wav), 2)


def construir_audios_trailer(narracion_cuerpo, narracion_cta_yt, narracion_cta_tt):
    mp3_cuerpo = "voz_cuerpo_tmp.mp3"
    mp3_cta_yt = "voz_cta_yt_tmp.mp3"
    mp3_cta_tt = "voz_cta_tt_tmp.mp3"
    asyncio.run(_generar_voz_tts(narracion_cuerpo.strip(), mp3_cuerpo, rate="+10%"))
    asyncio.run(_generar_voz_tts(narracion_cta_yt.strip(), mp3_cta_yt, rate="+8%"))
    asyncio.run(_generar_voz_tts(narracion_cta_tt.strip(), mp3_cta_tt, rate="+8%"))

    dur_cuerpo = _duracion_media(mp3_cuerpo)
    pausa = 0.35
    cta_start = round(dur_cuerpo + pausa * 0.5, 2)

    voz_yt = "trailer_voz_yt.wav"
    voz_tt = "trailer_voz_tt.wav"
    dur_yt = _concatenar_cuerpo_y_cta(mp3_cuerpo, mp3_cta_yt, voz_yt, pausa=pausa)
    dur_tt = _concatenar_cuerpo_y_cta(mp3_cuerpo, mp3_cta_tt, voz_tt, pausa=pausa)

    return voz_yt, dur_yt, cta_start, voz_tt, dur_tt, cta_start


def crear_guion_trailer_puente(video_info, contexto_texto):
    angulos = {
        1: (
            "ÁNGULO 1 (EL MISTERIO IMPOSIBLE): Abre con la situación más absurda o inquietante del vuelo "
            "(ej. un avión volando solo, una sola letra mortal, unos sensores ciegos). Da 2 datos de tensión "
            "y corta justo ANTES de explicar qué pasó dentro o cómo acabó."
        ),
        2: (
            "ÁNGULO 2 (EL SEGUNDO CRÍTICO): Arranca en pleno momento de pánico en cabina o radar. "
            "Muestra el choque entre lo que creían los pilotos y la realidad, y corta en el pico máximo "
            "de tensión SIN contar el desenlace ni el rescate."
        ),
        3: (
            "ÁNGULO 3 (LA PISTA DE LA CAJA NEGRA): Plantea la pregunta forense que desconcertó a los "
            "investigadores después del suceso. Da un adelanto de que el fallo fue algo minúsculo e inesperado, "
            "pero NO digas cuál fue la causa exacta ni el final."
        ),
    }
    angulo = angulos.get(video_info["numero_clip"], angulos[1])

    prompt = f"""Eres un director experto en retención de YouTube Shorts y TikTok cuyo ÚNICO objetivo es convertir espectadores en clics hacia el documental largo en YouTube.

DOCUMENTAL LARGO: "{video_info['title']}"
DATOS REALES DEL DOCUMENTAL (usa SOLO hechos presentes aquí, NO inventes nada):
{contexto_texto[:4200]}

MISIÓN:
{angulo}

REGLAS DE ORO ANTI-DESLIZAMIENTO (OBLIGATORIAS):
1. "narracion_cuerpo": Entre 52 y 68 palabras en español (aprox 22-27 segundos).
   - PRIMERA FRASE (0-3s): Golpe directo, paradoja brutal o dato escalofriante con cifra o detalle concreto del caso.
   - PROHIBIDO empezar con "La tripulación realizó", "En este vídeo", "El día...", "Hoy te cuento", "El vuelo despegó".
   - PROHIBIDO resolver el misterio, dar la causa final o contar el desenlace del vuelo. DEJA UN BUCLE ABIERTO INSOPORTABLE en la última frase (ej. "Pero cuando se acercaron a la cabina... nadie esperaba lo que vieron." o "Y lo que grabó la caja negra en los últimos segundos lo cambió todo.").
2. "narracion_cta": EXACTAMENTE 1 frase corta y urgente (10-16 palabras) para YouTube Shorts apuntando al vídeo relacionado de abajo.
   - Ejemplo: "Qué pasó realmente en esa cabina lo tienes completo en el vídeo relacionado de aquí abajo."
3. "narracion_cta_tiktok": EXACTAMENTE 1 frase corta y urgente (10-16 palabras) para TikTok apuntando al link de la descripción y del perfil.
   - Ejemplo: "El desenlace completo minuto a minuto lo tienes en el link de la descripción y en nuestro perfil."
4. "hook_banner": Titular intriga EN MAYÚSCULAS (máx 4 palabras y máx 24 caracteres). PROHIBIDO poner cosas genéricas como "MISTERIO EN EL CIELO". Debe mencionar el conflicto o una pregunta brutal (ej. "¿QUIÉN VOLABA EL 522?", "3 HORAS SIN PILOTOS", "UN ERROR INVISIBLE").
5. "short_title": Título con curiosidad sin spoilers ni hashtags (máx 58 caracteres).
6. "hook_descripcion": 2 frases cortas de intriga sin revelar el final.
7. "palabras_clave": 6 palabras del guion para destacar en rojo.
8. "escenas_en": 6 prompts cortos en inglés estilo fotografía documental realista de aviación comercial (solo para respaldo si falta vídeo fuente).

Responde ÚNICAMENTE con JSON válido:
{{
  "narracion_cuerpo": "...",
  "narracion_cta": "...",
  "narracion_cta_tiktok": "...",
  "hook_banner": "...",
  "short_title": "...",
  "hook_descripcion": "...",
  "palabras_clave": ["...", "...", "...", "...", "...", "..."],
  "escenas_en": ["...", "...", "...", "...", "...", "..."]
}}"""

    data = _llamar_llm_json(prompt, temperature=0.55)
    if data and data.get("narracion_cuerpo") and data.get("narracion_cta"):
        if not data.get("narracion_cta_tiktok"):
            data["narracion_cta_tiktok"] = (
                "El desenlace completo minuto a minuto lo tienes en el link de la descripción y en nuestro perfil."
            )
        return data

    titulo_corto = video_info["title"].split(":")[0].strip()[:34]
    banners = {1: "EL ERROR IMPOSIBLE", 2: "NADIE RESPONDÍA", 3: "LO QUE OCULTÓ LA CAJA"}
    cuerpos = {
        1: (
            f"¿Cómo pudo el caso {titulo_corto} terminar así sin que nadie en torre entendiera qué ocurría? "
            f"En cuestión de minutos las lecturas empezaron a contradecirse y el silencio en cabina lo empeoró todo. "
            f"Pero lo más inquietante no fue el fallo inicial... sino lo que ocurrió justo después."
        ),
        2: (
            f"Durante los minutos más críticos de {titulo_corto}, las alarmas sonaban mientras nadie encontraba la causa real. "
            f"Cada decisión dentro de esa cabina acercaba el vuelo al punto de no retorno. "
            f"Y nadie supo la verdad hasta que abrieron las grabaciones."
        ),
        3: (
            f"Cuando los investigadores analizaron {titulo_corto}, pensaron al principio que era un fallo complejo. "
            f"Pero al revisar la caja negra apareció un detalle minúsculo que nadie había detectado antes del despegue. "
            f"Un detalle capaz de cambiar por completo la historia del vuelo."
        ),
    }
    return {
        "narracion_cuerpo": cuerpos.get(video_info["numero_clip"], cuerpos[1]),
        "narracion_cta": "El desenlace completo minuto a minuto lo tienes en el vídeo relacionado de aquí abajo.",
        "narracion_cta_tiktok": "El desenlace completo minuto a minuto lo tienes en el link de la descripción y en nuestro perfil.",
        "hook_banner": banners.get(video_info["numero_clip"], "ARCHIVO SIN RESOLVER"),
        "short_title": f"{titulo_corto}: lo que no te contaron"[:58],
        "hook_descripcion": f"¿Qué ocurrió realmente en {titulo_corto}? Reconstrucción basada en la caja negra.",
        "palabras_clave": ["cabina", "alarma", "silencio", "error", "caja", "negra"],
        "escenas_en": [
            "commercial passenger airliner flying above clouds at dusk, cinematic documentary",
            "dark commercial airliner cockpit instruments glowing subtle lights, realistic photography",
            "air traffic control radar screen in dark tower room, documentary style",
            "commercial passenger jet wing over dark ocean storm clouds, realistic",
            "orange black box flight recorder forensic desk lighting",
            "commercial airliner silhouette night sky moody documentary",
        ],
    }


def _es_parecido(thumb_a, thumb_b):
    diff = sum(abs(x - y) for x, y in zip(thumb_a, thumb_b)) / float(len(thumb_a))
    return diff < 14.0


def seleccionar_planos_dinamicos(video_mp4, dur_origen, dur_objetivo, numero_clip=1):
    num_planos = max(5, min(10, int(round(dur_objetivo / 3.8))))
    margen_fin = 5.0
    rango_util = max(10.0, dur_origen - margen_fin)

    offset_frac = ((numero_clip - 1) * 0.03) % 0.09
    candidatos = []
    for k in range(20):
        t = (0.04 + offset_frac + (k / 20.0) * 0.88) % 0.94 * rango_util
        ruta_tmp = f"probe_frame_{k}.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-ss", f"{t:.2f}", "-i", video_mp4, "-frames:v", "1", "-vf", "crop=iw:ih*0.80:0:0,scale=160:90", ruta_tmp],
            capture_output=True,
        )
        if not os.path.exists(ruta_tmp):
            continue
        try:
            with Image.open(ruta_tmp) as im:
                rgb = im.convert("RGB")
                gris = rgb.convert("L")
                sat_mean = ImageStat.Stat(rgb.convert("HSV")).mean[1]
                luma_stat = ImageStat.Stat(gris)
                luma_mean, luma_std = luma_stat.mean[0], luma_stat.stddev[0]
                hist = gris.histogram()
                pct_oscuro = sum(hist[:28]) / float(gris.width * gris.height)
                firma = list(gris.resize((16, 9), Image.Resampling.BILINEAR).tobytes())

                if pct_oscuro > 0.58 or luma_std < 28.0:
                    continue
                score = luma_std * 1.2 + sat_mean * 0.9 - abs(luma_mean - 105.0) * 0.35
                candidatos.append((score, t, firma))
        except Exception:
            pass
        finally:
            if os.path.exists(ruta_tmp):
                os.remove(ruta_tmp)

    candidatos.sort(key=lambda x: x[0], reverse=True)
    elegidos = []
    firmas_elegidas = []
    for _, t, firma in candidatos:
        if any(_es_parecido(firma, f_prev) for f_prev in firmas_elegidas):
            continue
        elegidos.append(t)
        firmas_elegidas.append(firma)
        if len(elegidos) >= num_planos:
            break

    if len(elegidos) < num_planos:
        for k in range(num_planos):
            if len(elegidos) >= num_planos:
                break
            t_fb = (k + 0.5) * (rango_util / num_planos)
            if all(abs(t_fb - e) > 4.0 for e in elegidos):
                elegidos.append(t_fb)

    if not elegidos:
        elegidos = [min(dur_origen - 5.0, i * (rango_util / num_planos)) for i in range(num_planos)]

    return elegidos[:num_planos]


def generar_imagenes_autonomas(video_info, escenas_en, dur_total):
    from generar_imagen import generar_imagen

    imgs = []
    for i, p in enumerate((escenas_en or [])[:6]):
        ruta_img = f"auto_img_{i}.png"
        if generar_imagen(p, ruta_img, semilla=200 + i + video_info["numero_clip"] * 23):
            imgs.append(ruta_img)

    if not imgs:
        raise RuntimeError("No se pudieron generar imágenes de respaldo.")

    dur_cada = (dur_total + 1.0) / len(imgs)
    clips = []
    for idx, img_p in enumerate(imgs):
        clip_p = f"auto_raw_{idx}.mp4"
        frames = max(30, int(round(dur_cada * 30)))
        subprocess.run(
            [
                "ffmpeg", "-y", "-loop", "1", "-i", img_p,
                "-vf", f"scale=2100:-2,zoompan=z='min(zoom+0.0009,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1920x1080:fps=30",
                "-t", f"{dur_cada:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                clip_p,
            ],
            check=True,
            capture_output=True,
        )
        clips.append(clip_p)

    with open("auto_concat_raw.txt", "w", encoding="utf-8") as f:
        for c in clips:
            f.write(f"file '{c}'\n")
    salida = "auto_source.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "auto_concat_raw.txt", "-c", "copy", salida],
        check=True,
        capture_output=True,
    )
    return salida


def cargar_fuente(size, bold=True):
    rutas = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
        if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for r in rutas:
        if os.path.exists(r):
            return ImageFont.truetype(r, size)
    return ImageFont.load_default()


def _ajustar_fuente_ancho(draw, texto, max_ancho, size_inicial, min_size=22):
    size = size_inicial
    while size >= min_size:
        f = cargar_fuente(size, bold=True)
        bb = draw.textbbox((0, 0), texto, font=f)
        if (bb[2] - bb[0]) <= max_ancho:
            return f, bb[2] - bb[0], bb[3] - bb[1]
        size -= 2
    f = cargar_fuente(min_size, bold=True)
    bb = draw.textbbox((0, 0), texto, font=f)
    return f, bb[2] - bb[0], bb[3] - bb[1]


def _dibujar_barra_cta(ruta_salida, texto, relleno, borde, grosor, font_size):
    img = Image.new("RGBA", (1080, 110), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x0, x1 = (90, 990) if grosor >= 3 else (120, 960)
    y0, y1 = (14, 94) if grosor >= 3 else (18, 90)
    d.rounded_rectangle([x0, y0, x1, y1], radius=38, fill=relleno, outline=borde, width=grosor)
    f, tw, th = _ajustar_fuente_ancho(d, texto, (x1 - x0) - 56, font_size, min_size=19)
    d.text(((1080 - tw) // 2, y0 + ((y1 - y0) - th) // 2 - 2), texto, font=f, fill=(255, 255, 255, 255))
    img.save(ruta_salida)


def generar_overlays_png(hook_banner, numero_clip=1):
    hud = Image.new("RGBA", (1080, 240), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hud)

    draw.rounded_rectangle([265, 16, 815, 72], radius=28, fill=(14, 16, 22, 232), outline=(229, 37, 37, 255), width=2)
    draw.ellipse([296, 35, 314, 53], fill=(229, 37, 37, 255))
    f_tag = cargar_fuente(23, bold=True)
    etiqueta_top = f"ÚLTIMA SEÑAL · ARCHIVO #{numero_clip}"
    bb_tag = draw.textbbox((0, 0), etiqueta_top, font=f_tag)
    draw.text((330 + max(0, (460 - (bb_tag[2] - bb_tag[0])) // 2), 31), etiqueta_top, font=f_tag, fill=(242, 242, 247, 255))

    texto_banner = hook_banner.upper().strip()[:28]
    f_hook, tw, _ = _ajustar_fuente_ancho(draw, texto_banner, 940, 56, min_size=34)
    tx = (1080 - tw) // 2
    draw.text((tx + 3, 114), texto_banner, font=f_hook, fill=(0, 0, 0, 220))
    draw.text((tx, 110), texto_banner, font=f_hook, fill=(255, 255, 255, 255))
    hud.save("hud_top.png")

    # Overlays YouTube Shorts
    _dibujar_barra_cta("cta_yt_normal.png", "▼  CASO COMPLETO EN EL VÍDEO DE ABAJO", (14, 16, 22, 220), (255, 255, 255, 95), 2, 27)
    _dibujar_barra_cta("cta_yt_urgente.png", "▼  PULSA «VÍDEO RELACIONADO» AQUÍ ABAJO", (220, 30, 30, 248), (255, 255, 255, 235), 3, 29)

    # Overlays TikTok
    _dibujar_barra_cta("cta_tt_normal.png", "▼  LINK AL DOCUMENTAL EN LA DESCRIPCIÓN", (14, 16, 22, 220), (255, 255, 255, 95), 2, 26)
    _dibujar_barra_cta("cta_tt_urgente.png", "▼  LINK COMPLETO EN DESCRIPCIÓN Y PERFIL", (220, 30, 30, 248), (255, 255, 255, 235), 3, 28)


def formato_tiempo_ass(segundos):
    segundos = max(0.0, segundos)
    h = int(segundos // 3600)
    m = int((segundos % 3600) // 60)
    s = int(segundos % 60)
    cs = int(round((segundos - int(segundos)) * 100))
    if cs >= 100:
        s += 1
        cs = 0
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def extraer_palabras(transcripcion, start_time, end_time):
    palabras_raw = transcripcion.get("words") or []
    filtradas = []
    if palabras_raw:
        for w in palabras_raw:
            ws = float(w["start"])
            we = float(w["end"])
            if we > start_time and ws < end_time:
                filtradas.append(
                    {
                        "word": w["word"].strip(),
                        "start": max(0.0, ws - start_time),
                        "end": min(end_time - start_time, we - start_time),
                    }
                )
        return filtradas

    for seg in transcripcion.get("segments", []):
        ss = float(seg["start"])
        se = float(seg["end"])
        if se <= start_time or ss >= end_time:
            continue
        palabras = seg.get("text", "").strip().split()
        if not palabras:
            continue
        paso = max(0.2, se - ss) / len(palabras)
        for idx, p in enumerate(palabras):
            ws = ss + idx * paso
            we = ws + paso
            if we > start_time and ws < end_time:
                filtradas.append(
                    {
                        "word": p,
                        "start": max(0.0, ws - start_time),
                        "end": min(end_time - start_time, we - start_time),
                    }
                )
    return filtradas


def _agrupar_bloques_cortos(palabras, max_palabras=2, max_chars=17):
    bloques = []
    actual = []
    for w in palabras:
        txt = w["word"].strip()
        if not txt:
            continue
        if not actual:
            actual = [w]
            continue
        propuesta = " ".join(x["word"] for x in actual) + " " + txt
        if len(actual) < max_palabras and len(propuesta) <= max_chars:
            actual.append(w)
        else:
            bloques.append(actual)
            actual = [w]
    if actual:
        bloques.append(actual)
    return bloques


def generar_subtitulos_ass(transcripcion, duracion, palabras_clave, ruta_ass="subtitulos.ass"):
    filtradas = extraer_palabras(transcripcion, 0.0, duracion)
    bloques = _agrupar_bloques_cortos(filtradas, max_palabras=2, max_chars=17)
    claves_set = {re.sub(r"[^\wáéíóúüñ]", "", p.lower()) for p in palabras_clave}

    cabecera = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,DejaVu Sans,54,&H00FFFFFF,&H0000B8FF,&H00000000,&H96000000,-1,0,0,0,100,100,1,0,1,5,3,2,80,80,550,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    eventos = []
    for bloque in bloques:
        for idx_activo, w_act in enumerate(bloque):
            t_ini = w_act["start"]
            t_fin = bloque[idx_activo + 1]["start"] if idx_activo + 1 < len(bloque) else w_act["end"]
            if t_fin <= t_ini:
                t_fin = t_ini + 0.12

            partes_texto = []
            for j, w_item in enumerate(bloque):
                palabra_txt = w_item["word"].upper()
                limpia = re.sub(r"[^\wáéíóúüñ]", "", palabra_txt.lower())
                if j == idx_activo:
                    color = "&H003333FF&" if limpia in claves_set else "&H0000B8FF&"
                    partes_texto.append(f"{{\\c{color}\\fscx108\\fscy108}}{palabra_txt}{{\\fscx100\\fscy100\\c&H00FFFFFF&}}")
                else:
                    partes_texto.append(palabra_txt)

            eventos.append(
                f"Dialogue: 0,{formato_tiempo_ass(t_ini)},{formato_tiempo_ass(t_fin)},Karaoke,,0,0,0,,{' '.join(partes_texto)}"
            )

    with open(ruta_ass, "w", encoding="utf-8") as f:
        f.write(cabecera + "\n".join(eventos) + "\n")


def renderizar_montage_base(video_mp4, timestamps_planos, dur_montage, recortar_abajo=True, salida="montage_vert.mp4"):
    dur_clip = (dur_montage + 0.6) / max(1, len(timestamps_planos))
    dur_origen = _duracion_media(video_mp4)
    filtro_crop = "crop=iw:ih*0.80:0:0," if recortar_abajo else ""

    clips_vert = []
    for idx, ts in enumerate(timestamps_planos):
        ts_seguro = max(0.0, min(max(0.0, dur_origen - dur_clip - 0.5), ts))
        clip_out = f"vert_slice_{idx}.mp4"
        filtro_slice = (
            f"[0:v]{filtro_crop}fps=30,split=2[vbg][vfg];"
            f"[vbg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=38,eq=brightness=-0.26:saturation=1.12[bg];"
            f"[vfg]scale=1080:780:force_original_aspect_ratio=increase,crop=1080:780,pad=1080:788:0:4:color=#CC1F1F[fg];"
            f"[bg][fg]overlay=0:415,setsar=1[vout]"
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-ss", f"{ts_seguro:.2f}", "-i", video_mp4,
                "-t", f"{dur_clip:.2f}", "-an",
                "-filter_complex", filtro_slice,
                "-map", "[vout]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                "-r", "30", "-pix_fmt", "yuv420p",
                clip_out,
            ],
            check=True,
            capture_output=True,
        )
        clips_vert.append(clip_out)

    with open("montage_concat.txt", "w", encoding="utf-8") as f:
        for c in clips_vert:
            f.write(f"file '{c}'\n")

    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "montage_concat.txt", "-c", "copy", salida],
        check=True,
        capture_output=True,
    )
    return salida


def renderizar_variante_short(
    montage_mp4,
    cta_normal_png,
    cta_urgente_png,
    voz_wav,
    duracion,
    cta_start,
    transcripcion,
    palabras_clave,
    ruta_ass,
    salida_short,
):
    duracion = max(4.0, round(duracion, 2))
    cta_start = max(1.0, min(duracion - 1.5, round(cta_start, 2)))
    generar_subtitulos_ass(transcripcion, duracion, palabras_clave, ruta_ass=ruta_ass)

    filtro_final = (
        f"[0:v][1:v]overlay=0:160[v1];"
        f"[v1]drawbox=x=0:y=1203:w='iw*(t/{duracion})':h=8:color=#E52525@0.95:t=fill[v2];"
        f"[v2][2:v]overlay=0:1420:enable='lt(t,{cta_start})'[v3];"
        f"[v3][3:v]overlay=0:1420:enable='gte(t,{cta_start})'[v4];"
        f"[v4]ass={ruta_ass}[vout];"
        f"[4:a]loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
    )

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", montage_mp4,
            "-i", "hud_top.png",
            "-i", cta_normal_png,
            "-i", cta_urgente_png,
            "-i", voz_wav,
            "-filter_complex", filtro_final,
            "-map", "[vout]",
            "-map", "[aout]",
            "-t", f"{duracion:.2f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-r", "30", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            salida_short,
        ],
        check=True,
    )
    return salida_short


def subir_short_youtube(youtube, ruta_mp4, video_info, seleccion):
    descripcion = (
        f"{seleccion['hook_descripcion'].strip()}\n\n"
        f"▶ Documental completo aquí: https://youtu.be/{video_info['id']}\n\n"
        f"#aviacion #documental #ultimasenal #historia #shorts"
    )

    cuerpo = {
        "snippet": {
            "title": seleccion["short_title"][:95],
            "description": descripcion,
            "tags": [
                "aviacion",
                "documental",
                "ultima senal",
                "accidentes aereos",
                "caja negra",
                "shorts",
            ],
            "categoryId": "27",
            "defaultLanguage": "es",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }

    media = MediaFileUpload(ruta_mp4, chunksize=2 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=cuerpo, media_body=media)

    response = None
    while response is None:
        _, response = request.next_chunk()

    return response["id"]


def main():
    youtube = obtener_cliente_youtube()
    historial = cargar_historial()

    video_info, _ = buscar_video_candidato(youtube, historial)
    if not video_info:
        print("No hay documentales largos públicos nuevos con cupo disponible para Shorts. Saliendo sin errores.")
        return

    print(f"Procesando Tráiler Short #{video_info['numero_clip']} de: {video_info['title']} ({video_info['id']})")
    mp4_origen = descargar_video(video_info["id"])

    contexto_texto = video_info.get("description", "")
    if mp4_origen:
        trans_origen = transcribir_video_fuente(mp4_origen)
        texto_trans = " ".join(s.get("text", "").strip() for s in trans_origen.get("segments", []))
        if texto_trans:
            contexto_texto = texto_trans

    seleccion = crear_guion_trailer_puente(video_info, contexto_texto)
    voz_yt, dur_yt, cta_start_yt, voz_tt, dur_tt, cta_start_tt = construir_audios_trailer(
        seleccion["narracion_cuerpo"],
        seleccion["narracion_cta"],
        seleccion["narracion_cta_tiktok"],
    )
    trans_yt = transcribir_audio_groq(voz_yt)
    trans_tt = transcribir_audio_groq(voz_tt)
    dur_montage = max(dur_yt, dur_tt)

    if mp4_origen:
        dur_origen = _duracion_media(mp4_origen)
        timestamps = seleccionar_planos_dinamicos(
            mp4_origen,
            dur_origen,
            dur_montage,
            numero_clip=video_info["numero_clip"],
        )
        video_base = mp4_origen
        recortar_abajo = True
    else:
        video_base = generar_imagenes_autonomas(video_info, seleccion.get("escenas_en"), dur_montage)
        dur_base = _duracion_media(video_base)
        n_imgs = max(4, min(6, len(seleccion.get("escenas_en") or [])))
        timestamps = [i * (dur_base / n_imgs) for i in range(n_imgs)]
        recortar_abajo = False

    print(f"Short tráiler: YT {dur_yt}s / TikTok {dur_tt}s (CTA rojo en {cta_start_yt}s) | {seleccion['hook_banner']} | {seleccion['short_title']}")
    montage_mp4 = renderizar_montage_base(video_base, timestamps, dur_montage, recortar_abajo=recortar_abajo)
    generar_overlays_png(seleccion["hook_banner"], numero_clip=video_info["numero_clip"])

    short_yt = renderizar_variante_short(
        montage_mp4,
        "cta_yt_normal.png",
        "cta_yt_urgente.png",
        voz_yt,
        dur_yt,
        cta_start_yt,
        trans_yt,
        seleccion.get("palabras_clave", []),
        "subtitulos_yt.ass",
        "short_final.mp4",
    )

    short_tt = "short_final.mp4"
    try:
        short_tt = renderizar_variante_short(
            montage_mp4,
            "cta_tt_normal.png",
            "cta_tt_urgente.png",
            voz_tt,
            dur_tt,
            cta_start_tt,
            trans_tt,
            seleccion.get("palabras_clave", []),
            "subtitulos_tt.ass",
            "short_tiktok.mp4",
        )
    except Exception as e:
        print(f"[Aviso] No se pudo renderizar variante TikTok ({e}); se usará short_final.mp4.")

    short_id = subir_short_youtube(youtube, short_yt, video_info, seleccion)
    print(f"Short tráiler publicado en YouTube: https://youtube.com/shorts/{short_id}")

    with open(ULTIMO_SHORT_PATH, "w", encoding="utf-8") as f:
        json.dump(
            {
                "video_youtube": short_yt,
                "video_tiktok": short_tt,
                "short_id": short_id,
                "source_video_id": video_info["id"],
                "source_title": video_info["title"],
                "source_url": f"https://youtu.be/{video_info['id']}",
                "short_title": seleccion["short_title"],
                "hook_banner": seleccion["hook_banner"],
                "hook_descripcion": seleccion["hook_descripcion"],
                "clip_number": video_info["numero_clip"],
                "published_at": datetime.now(timezone.utc).isoformat(),
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    historial["shorts_publicados"].append(
        {
            "short_id": short_id,
            "source_video_id": video_info["id"],
            "source_title": video_info["title"],
            "clip_number": video_info["numero_clip"],
            "start_time": 0.0,
            "end_time": dur_yt,
            "short_title": seleccion["short_title"],
            "mode": "trailer_puente",
            "published_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    guardar_historial(historial)


if __name__ == "__main__":
    main()
