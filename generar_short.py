import os
import re
import json
import asyncio
import shutil
import subprocess
from datetime import datetime, timezone
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

HISTORIAL_PATH = "shorts_historial.json"
MAX_SHORTS_POR_VIDEO = 3
GROQ_API_KEY = os.environ["GROQ_API_KEY"]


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
        rangos_usados.setdefault(vid, []).append((entry["start_time"], entry["end_time"]))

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

        artifacts = json.loads(res_art.stdout).get("artifacts", [])
        for art in artifacts:
            if art.get("expired"):
                continue
            if "documental" not in art.get("name", "").lower():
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
                            "gh",
                            "release",
                            "create",
                            f"vid-{video_id}",
                            salida_mp4,
                            "--title",
                            f"Backup {video_id}",
                            "--notes",
                            "Cache automático desde artefacto de Actions",
                        ],
                        capture_output=True,
                        text=True,
                    )
                    print(f"Vídeo {video_id} recuperado automáticamente desde artefacto de GitHub (run {run_id}).")
                    return True
            shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception as e:
        print(f"Aviso leyendo artefactos: {e}")
    return False


def descargar_video(video_id, salida_mp4="source_video.mp4"):
    # Capa 1: GitHub Release creada automáticamente al subir el documental
    if shutil.which("gh") and os.environ.get("GH_TOKEN"):
        res_gh = subprocess.run(
            ["gh", "release", "download", f"vid-{video_id}", "-p", "*.mp4", "-O", salida_mp4],
            capture_output=True,
            text=True,
        )
        if res_gh.returncode == 0 and os.path.exists(salida_mp4) and os.path.getsize(salida_mp4) > 100_000:
            print(f"Vídeo {video_id} obtenido desde GitHub Release.")
            return salida_mp4

    # Capa 2: Artefactos guardados en ejecuciones anteriores de GitHub Actions
    if _recuperar_desde_artefacto_actions(video_id, salida_mp4):
        return salida_mp4

    # Capa 3: Descarga directa con yt-dlp + Deno
    url = f"https://www.youtube.com/watch?v={video_id}"
    flags_extra = ["--js-runtimes", "deno"] if shutil.which("deno") else []
    intentos = [
        [
            "yt-dlp",
            *flags_extra,
            "--extractor-args",
            "youtube:player_client=android_vr",
            "-f",
            "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "--merge-output-format",
            "mp4",
            "-o",
            salida_mp4,
            url,
        ],
        [
            "yt-dlp",
            *flags_extra,
            "--extractor-args",
            "youtube:player_client=mediaconnect,ios",
            "-f",
            "best[ext=mp4]/best",
            "-o",
            salida_mp4,
            url,
        ],
    ]

    for cmd in intentos:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and os.path.exists(salida_mp4) and os.path.getsize(salida_mp4) > 100_000:
            print(f"Vídeo {video_id} descargado desde YouTube.")
            return salida_mp4

    # Capa 4: Devuelve None para activar la generación autónoma sin depender de descarga
    print(f"Aviso: No hay archivo local ni descarga directa para {video_id}. Activando modo autónomo de respaldo.")
    return None


def transcribir_audio_groq(audio_mp3):
    with open(audio_mp3, "rb") as f:
        resp = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            files={"file": ("audio.mp3", f, "audio/mpeg")},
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


def transcribir_con_tiempos(video_mp4):
    audio_mp3 = "audio_temp.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            video_mp4,
            "-vn",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-b:a",
            "48k",
            audio_mp3,
        ],
        check=True,
        capture_output=True,
    )
    return transcribir_audio_groq(audio_mp3)


async def _generar_voz_tts(texto, salida_mp3):
    com = edge_tts.Communicate(texto, voice="es-ES-AlvaroNeural", rate="+5%")
    await com.save(salida_mp3)


def _duracion_media(ruta):
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            ruta,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(res.stdout.strip())


def preparar_short_autonomo(video_info):
    from generar_imagen import generar_imagen

    enfoque_por_clip = {
        1: "ÁNGULO 1 (EL GANCHO / MISTERIO): El inicio desconcertante y la primera anomalía en cabina.",
        2: "ÁNGULO 2 (CLÍMAX / TENSIÓN MÁXIMA): El momento más crítico del vuelo y las alarmas contradictorias.",
        3: "ÁNGULO 3 (HALLAZGO DE CAJA NEGRA): El detalle técnico oculto que resolvió la investigación.",
    }
    enfoque = enfoque_por_clip.get(video_info["numero_clip"], enfoque_por_clip[1])

    prompt = f"""Eres el guionista jefe de Shorts de 'Última Señal', canal documental de investigación aérea.
Crea un guion autónomo de 40 segundos (entre 95 y 110 palabras en español) sobre este documental:
TÍTULO: {video_info['title']}
CONTEXTO: {video_info.get('description', '')[:1200]}
ENFOQUE: {enfoque}

Responde ÚNICAMENTE con un JSON válido:
{{
  "narracion": "Texto narrado continuo, tenso y documental en español, con gancho fuerte en los primeros 3 segundos",
  "escenas_en": [
    "cinematic commercial airliner cockpit warning lights at night, documentary realism",
    "aviation radar screen displaying abnormal altitude telemetry, dark control room",
    "commercial passenger jet flying through dark storm clouds over ocean at night",
    "aircraft pitot tube sensor close up metallic fuselage, dramatic moody lighting",
    "orange flight data recorder black box in forensic aviation lab"
  ],
  "hook_banner": "TEXTO CORTO EN MAYÚSCULAS (MÁX 4 PALABRAS)",
  "short_title": "Título viral sin hashtags (máx 58 caracteres)",
  "hook_descripcion": "2 frases cortas con gancho sobre este caso",
  "palabras_clave": ["palabra1", "palabra2", "palabra3", "palabra4", "palabra5", "palabra6"]
}}"""

    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": "llama-3.3-70b-versatile",
            "temperature": 0.45,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=60,
    )
    resp.raise_for_status()
    data = json.loads(resp.json()["choices"][0]["message"]["content"])

    voz_mp3 = "voz_autonoma.mp3"
    asyncio.run(_generar_voz_tts(data["narracion"], voz_mp3))
    dur_total = _duracion_media(voz_mp3)
    transcripcion = transcribir_audio_groq(voz_mp3)

    prompts_img = data.get("escenas_en") or [
        "commercial airliner flying at night over dark ocean, aviation documentary",
        "airplane cockpit instruments glowing red warning at night",
        "air traffic control radar screen telemetry dark room",
        "black box flight recorder forensic investigation lab",
    ]
    imgs = []
    for i, p in enumerate(prompts_img[:5]):
        ruta_img = f"auto_img_{i}.png"
        if generar_imagen(p, ruta_img, semilla=100 + i + video_info["numero_clip"] * 17):
            imgs.append(ruta_img)

    dur_cada = dur_total / max(1, len(imgs))
    clips = []
    for idx, img_p in enumerate(imgs):
        clip_p = f"auto_clip_{idx}.mp4"
        frames = max(30, int(dur_cada * 30))
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loop",
                "1",
                "-i",
                img_p,
                "-vf",
                f"scale=2100:-2,zoompan=z='min(zoom+0.0007,1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1920x1080:fps=30",
                "-t",
                f"{dur_cada:.2f}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                clip_p,
            ],
            check=True,
            capture_output=True,
        )
        clips.append(clip_p)

    with open("auto_concat.txt", "w", encoding="utf-8") as f:
        for c in clips:
            f.write(f"file '{c}'\n")

    base_mp4 = "auto_base.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            "auto_concat.txt",
            "-i",
            voz_mp3,
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            base_mp4,
        ],
        check=True,
        capture_output=True,
    )

    seleccion = {
        "start_time": 0.0,
        "end_time": round(dur_total, 2),
        "hook_banner": data["hook_banner"],
        "short_title": data["short_title"],
        "hook_descripcion": data["hook_descripcion"],
        "palabras_clave": data.get("palabras_clave", []),
    }
    return base_mp4, seleccion, transcripcion


def elegir_momento_viral(video_info, transcripcion, rangos_usados):
    segmentos = transcripcion.get("segments", [])
    lineas = [f"[{s['start']:.2f}s - {s['end']:.2f}s] {s['text'].strip()}" for s in segmentos]
    guion_con_tiempos = "\n".join(lineas)

    enfoque_por_clip = {
        1: "CLIP 1 (EL GANCHO / MISTERIO): El arranque más magnético o la anomalía inicial que atrapa al espectador.",
        2: "CLIP 2 (CLÍMAX / TENSIÓN MÁXIMA): El momento más crítico en cabina, el fallo fatal o el punto de no retorno.",
        3: "CLIP 3 (INVESTIGACIÓN / GIRO FINAL): El hallazgo clave de la caja negra o la conclusión impactante.",
    }
    enfoque = enfoque_por_clip.get(video_info["numero_clip"], enfoque_por_clip[1])
    evitar_texto = (
        ", ".join([f"{a:.1f}s-{b:.1f}s" for a, b in rangos_usados])
        if rangos_usados
        else "Ninguno todavía"
    )

    prompt = f"""Eres el director editorial y editor jefe de Shorts de 'Última Señal', un canal documental de aviación de altísima retención.
Analiza la transcripción con marcas de tiempo del documental "{video_info['title']}" y selecciona UN único fragmento para convertirlo en un YouTube Short viral.

OBJETIVO DE ESTE CLIP: {enfoque}
FRANJAS YA USADAS (NO SOLAPAR): {evitar_texto}

REGLAS ESTRICTAS:
1. Duración ideal: entre 35 y 55 segundos (nunca menos de 30s ni más de 58s).
2. Usa exactamente los tiempos de inicio y fin de los segmentos disponibles para que ninguna frase quede cortada a la mitad.
3. El clip debe funcionar por sí solo con un gancho potente en los primeros 3 segundos y un cierre tenso.
4. Responde ÚNICAMENTE con un JSON válido:
{{
  "start_time": 12.40,
  "end_time": 58.90,
  "hook_banner": "TEXTO CORTO EN MAYÚSCULAS (MÁX 4 PALABRAS)",
  "short_title": "Título viral sin hashtags (máx 58 caracteres)",
  "hook_descripcion": "2 frases cortas con gancho sobre este momento",
  "palabras_clave": ["palabra1", "palabra2", "palabra3", "palabra4", "palabra5", "palabra6"]
}}

TRANSCRIPCIÓN:
{guion_con_tiempos}
"""

    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": "llama-3.3-70b-versatile",
            "temperature": 0.4,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=60,
    )
    resp.raise_for_status()
    data = json.loads(resp.json()["choices"][0]["message"]["content"])

    start = float(data["start_time"])
    end = float(data["end_time"])
    if end - start > 58.0:
        end = start + 56.0
    if end - start < 25.0:
        end = min(float(video_info["duration"]), start + 42.0)

    data["start_time"] = round(start, 2)
    data["end_time"] = round(end, 2)
    return data


def cargar_fuente(size, bold=True):
    rutas = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for r in rutas:
        if os.path.exists(r):
            return ImageFont.truetype(r, size)
    return ImageFont.load_default()


def generar_overlays_png(hook_banner):
    hud = Image.new("RGBA", (1080, 260), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hud)

    draw.rounded_rectangle([290, 20, 790, 76], radius=28, fill=(15, 17, 22, 225), outline=(229, 37, 37, 255), width=2)
    draw.ellipse([322, 39, 340, 57], fill=(229, 37, 37, 255))
    f_tag = cargar_fuente(24, bold=True)
    draw.text((356, 34), "ÚLTIMA SEÑAL · ARCHIVO", font=f_tag, fill=(240, 240, 245, 255))

    texto_banner = hook_banner.upper().strip()[:32]
    f_hook = cargar_fuente(50, bold=True)
    bbox = draw.textbbox((0, 0), texto_banner, font=f_hook)
    tw = bbox[2] - bbox[0]
    tx = max(40, (1080 - tw) // 2)
    draw.text((tx + 3, 113), texto_banner, font=f_hook, fill=(0, 0, 0, 210))
    draw.text((tx, 110), texto_banner, font=f_hook, fill=(255, 255, 255, 255))
    hud.save("hud_top.png")

    cta = Image.new("RGBA", (1080, 140), (0, 0, 0, 0))
    draw_cta = ImageDraw.Draw(cta)
    draw_cta.rounded_rectangle([215, 25, 865, 92], radius=32, fill=(15, 17, 22, 215), outline=(255, 255, 255, 70), width=2)
    f_cta = cargar_fuente(27, bold=True)
    label = "▼  DOCUMENTAL COMPLETO EN EL CANAL"
    bb = draw_cta.textbbox((0, 0), label, font=f_cta)
    cx = (1080 - (bb[2] - bb[0])) // 2
    draw_cta.text((cx, 43), label, font=f_cta, fill=(245, 245, 245, 255))
    cta.save("cta_bottom.png")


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
        dur_seg = max(0.2, se - ss)
        paso = dur_seg / len(palabras)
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


def generar_subtitulos_ass(transcripcion, start_time, end_time, palabras_clave, ruta_ass="subtitulos.ass"):
    filtradas = extraer_palabras(transcripcion, start_time, end_time)
    claves_set = {re.sub(r"[^\wáéíóúüñ]", "", p.lower()) for p in palabras_clave}

    cabecera = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,DejaVu Sans,68,&H00FFFFFF,&H0000B8FF,&H00000000,&H96000000,-1,0,0,0,100,100,1,0,1,6,3,2,60,60,430,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    eventos = []
    tam_bloque = 3
    for i in range(0, len(filtradas), tam_bloque):
        bloque = filtradas[i : i + tam_bloque]
        if not bloque:
            continue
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
                    partes_texto.append(f"{{\\c{color}\\fscx110\\fscy110}}{palabra_txt}{{\\fscx100\\fscy100\\c&H00FFFFFF&}}")
                else:
                    partes_texto.append(palabra_txt)

            linea_ass = f"Dialogue: 0,{formato_tiempo_ass(t_ini)},{formato_tiempo_ass(t_fin)},Karaoke,,0,0,0,,{' '.join(partes_texto)}"
            eventos.append(linea_ass)

    with open(ruta_ass, "w", encoding="utf-8") as f:
        f.write(cabecera + "\n".join(eventos) + "\n")


def renderizar_short(video_mp4, seleccion, transcripcion, salida_short="short_final.mp4"):
    start = seleccion["start_time"]
    end = seleccion["end_time"]
    duracion = round(end - start, 2)

    generar_overlays_png(seleccion["hook_banner"])
    generar_subtitulos_ass(transcripcion, start, end, seleccion.get("palabras_clave", []))

    filtro_complejo = (
        f"[0:v]trim=start={start}:end={end},setpts=PTS-STARTPTS[vtrim];"
        f"[vtrim]split=2[vbg][vfg];"
        f"[vbg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=38,eq=brightness=-0.22:saturation=1.15[bg];"
        f"[vfg]scale=-2:810,crop=1080:810:(iw-1080)/2:0,pad=1080:818:0:4:color=#CC1F1F[fg];"
        f"[bg][fg]overlay=0:430[v1];"
        f"[v1][1:v]overlay=0:130[v2];"
        f"[v2]drawbox=x=0:y=1248:w='iw*(t/{duracion})':h=8:color=#E52525@0.95:t=fill[v3];"
        f"[v3][2:v]overlay=0:1620[v4];"
        f"[v4]ass=subtitulos.ass[vout];"
        f"[0:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        video_mp4,
        "-i",
        "hud_top.png",
        "-i",
        "cta_bottom.png",
        "-filter_complex",
        filtro_complejo,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-r",
        "30",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        salida_short,
    ]
    subprocess.run(cmd, check=True)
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

    video_info, rangos_usados = buscar_video_candidato(youtube, historial)
    if not video_info:
        print("No hay documentales largos públicos nuevos con cupo disponible para Shorts. Saliendo sin errores.")
        return

    print(f"Procesando Short #{video_info['numero_clip']} de: {video_info['title']} ({video_info['id']})")
    mp4_origen = descargar_video(video_info["id"])

    if mp4_origen:
        transcripcion = transcribir_con_tiempos(mp4_origen)
        seleccion = elegir_momento_viral(video_info, transcripcion, rangos_usados)
    else:
        mp4_origen, seleccion, transcripcion = preparar_short_autonomo(video_info)

    print(f"Clip elegido: {seleccion['start_time']}s -> {seleccion['end_time']}s | {seleccion['short_title']}")

    short_mp4 = renderizar_short(mp4_origen, seleccion, transcripcion)
    short_id = subir_short_youtube(youtube, short_mp4, video_info, seleccion)
    print(f"Short publicado correctamente: https://youtube.com/shorts/{short_id}")

    historial["shorts_publicados"].append(
        {
            "short_id": short_id,
            "source_video_id": video_info["id"],
            "source_title": video_info["title"],
            "clip_number": video_info["numero_clip"],
            "start_time": seleccion["start_time"],
            "end_time": seleccion["end_time"],
            "short_title": seleccion["short_title"],
            "published_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    guardar_historial(historial)


if __name__ == "__main__":
    main()
