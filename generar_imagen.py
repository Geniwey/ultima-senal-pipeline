import os
import sys
import json
import base64
import shutil
import requests
import urllib.parse
import re

ESTILO_BASE = (
    "cinematic aviation documentary photography, photorealistic, commercial passenger airliner, "
    "authentic realistic engineering, sharp focus, smooth unmarked metallic surfaces, dramatic moody lighting, 8k"
)
TIMEOUT = 40
TAMANO_MINIMO_BYTES = 12_000
_agotado = {"cf_flux": False, "cf_sdxl": False, "hf": False, "pol": False, "gemini": False}
_ultima_fue_emergencia = [False]
_hashes_usados = []
_aprobadas_por_plano = {}
_aprobadas_generales = []
_reutilizaciones = {}
_idx_banco = [0]
_urls_usadas = set()
_contexto_global_cache = [None]
_stats = {"generadas_ia": 0, "archivo_real": 0, "rechazadas_qa": 0, "reutilizadas_banco": 0, "infografias": 0}


def fue_ultima_generacion_emergencia() -> bool:
    return _ultima_fue_emergencia[0]


def obtener_estadisticas_imagenes() -> dict:
    return dict(_stats)


def obtener_mejor_imagen_plano(plano: str) -> str:
    for _, ruta in sorted(_aprobadas_por_plano.get(plano, []), key=lambda x: x[0], reverse=True):
        if os.path.exists(ruta):
            return ruta
    return ""


def _obtener_contexto_caso() -> str:
    if _contexto_global_cache[0] is not None:
        return _contexto_global_cache[0]

    texto_total = ""
    for nombre in ("guion.json", "salida/guion.json", "output/guion.json"):
        if os.path.exists(nombre):
            try:
                with open(nombre, "r", encoding="utf-8") as f:
                    texto_total = f.read().lower()
                break
            except Exception:
                pass

    pistas = []
    if any(w in texto_total for w in ("noche", "nocturn", "madrugada", "oscuridad", "night")):
        pistas.append("nighttime sky, dark atmospheric lighting")
    if any(w in texto_total for w in ("océano", "oceano", "mar ", "pacífico", "atlántico", "agua")):
        pistas.append("over dark open ocean")
    if any(w in texto_total for w in ("tormenta", "niebla", "lluvia", "nubes densas", "storm")):
        pistas.append("heavy storm clouds, low visibility")

    _contexto_global_cache[0] = ", ".join(pistas)
    return _contexto_global_cache[0]


def _cargar_datos_infografias() -> dict:
    from generar_guion import INFOGRAFIAS_DEFECTO
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "infografias_data.json")
    if os.path.exists(ruta):
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return INFOGRAFIAS_DEFECTO


def _generar_infografia_codigo(tipo: str, ruta_salida: str) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np

        data = _cargar_datos_infografias()
        plt.rcParams["font.sans-serif"] = "DejaVu Sans"
        plt.rcParams["axes.edgecolor"] = "#2A3F5F"
        fig, ax = plt.subplots(figsize=(19.2, 10.8), dpi=100)
        fig.patch.set_facecolor("#070B12")
        ax.set_facecolor("#0B1320")
        fig.subplots_adjust(left=0.11, right=0.92, top=0.84, bottom=0.22)

        if "TARJETA_VUELO" in tipo:
            d = data["tarjeta_vuelo"]
            ax.axis("off")
            ax.set_title(d["titulo"], color="#00E5FF", fontsize=27, fontweight="bold", pad=22)
            colores = ["#00E5FF", "#FFAA00", "#FF3333"]
            for idx, (x, caja) in enumerate(zip([0.18, 0.50, 0.82], d["cajas"][:3])):
                bbox = dict(boxstyle="round,pad=0.65", facecolor="#101C2E", edgecolor=colores[idx], linewidth=4)
                ax.text(x, 0.56, f"{caja[0]}\n\n{caja[1]}", color="#FFFFFF", fontsize=21, fontweight="bold", ha="center", va="center", bbox=bbox, transform=ax.transAxes)

        elif "ESQUEMA_SENSORES" in tipo:
            d = data["esquema_sensores"]
            ax.axis("off")
            ax.set_title(d["titulo"], color="#FFFFFF", fontsize=27, fontweight="bold", pad=22)
            colores = ["#FF3333", "#FFAA00", "#00E5FF"]
            for idx, (x, paso) in enumerate(zip([0.18, 0.50, 0.82], d["pasos"][:3])):
                bbox = dict(boxstyle="round,pad=0.65", facecolor="#101C2E", edgecolor=colores[idx], linewidth=4)
                ax.text(x, 0.56, f"{paso[0]}\n\n{paso[1]}", color="#FFFFFF", fontsize=21, fontweight="bold", ha="center", va="center", bbox=bbox, transform=ax.transAxes)
            ax.annotate("", xy=(0.35, 0.56), xytext=(0.31, 0.56), arrowprops=dict(facecolor="#FFFFFF", width=4), transform=ax.transAxes)
            ax.annotate("", xy=(0.67, 0.56), xytext=(0.63, 0.56), arrowprops=dict(facecolor="#FFFFFF", width=4), transform=ax.transAxes)

        elif "MAPA_RUTA" in tipo:
            d = data["mapa_ruta"]
            rx = [float(v) for v in d.get("puntos_x", [-77.11, -77.28, -77.42, -77.36, -77.25])]
            ry = [float(v) for v in d.get("puntos_y", [-12.02, -12.08, -11.92, -11.76, -11.65])]
            ax.plot(rx, ry, color="#00E5FF", linewidth=6.0, label="TRAYECTORIA DOCUMENTADA")
            ax.scatter([rx[0]], [ry[0]], color="#00FF88", s=280, zorder=5)
            ax.text(rx[0], ry[0], f"  {d['inicio']}", color="#00FF88", fontweight="bold", fontsize=20)
            ax.scatter([rx[-1]], [ry[-1]], color="#FF2222", s=320, marker="X", zorder=6)
            ax.text(rx[-1], ry[-1], f"  {d['fin']}", color="#FF4444", fontweight="bold", fontsize=20)
            ax.set_title(d["titulo"], color="#FFFFFF", fontsize=26, fontweight="bold", pad=22)
            ax.set_xlabel(d["ejes"][0], color="#B0C4DE", fontsize=19, fontweight="bold")
            ax.set_ylabel(d["ejes"][1], color="#B0C4DE", fontsize=19, fontweight="bold")
            ax.margins(0.22)
            ax.grid(True, color="#1C2D42", linestyle="--", linewidth=1.2)
            ax.tick_params(colors="#FFFFFF", labelsize=17)

        elif "PANEL_ALARMAS" in tipo:
            d = data["panel_alarmas"]
            ax.axis("off")
            ax.set_title(d["titulo"], color="#FFAA00", fontsize=27, fontweight="bold", pad=22)
            for x, txt, col in [(0.26, d["izq"], "#FF3333"), (0.74, d["der"], "#00E5FF")]:
                bbox = dict(boxstyle="round,pad=0.7", facecolor="#101C2E", edgecolor=col, linewidth=4)
                ax.text(x, 0.56, txt, color="#FFFFFF", fontsize=22, fontweight="bold", ha="center", va="center", bbox=bbox, transform=ax.transAxes)
            ax.text(0.50, 0.56, "VS", color="#FFAA00", fontsize=34, fontweight="bold", ha="center", va="center", transform=ax.transAxes)

        elif "GRAFICA_ALTITUD" in tipo:
            d = data["grafica_altitud"]
            m = np.linspace(0, 30, 200)
            alt_f = np.piecewise(m, [m < 6, m >= 6], [lambda t: (t / 6.0) * 100, 100])
            alt_r = np.piecewise(
                m, [m < 6, (m >= 6) & (m < 18), m >= 18],
                [lambda t: (t / 6.0) * 100, lambda t: 100 - ((t - 6.0) / 12.0) * 55, lambda t: 45 * (1.0 - ((t - 18.0) / 12.0) ** 1.4)],
            )
            ax.plot(m, alt_f, color="#FFAA00", linewidth=5.5, linestyle="--", label=d["leyenda_falsa"])
            ax.plot(m, alt_r, color="#FF2A2A", linewidth=6.5, label=d["leyenda_real"])
            ax.fill_between(m, alt_r, 0, color="#FF2A2A", alpha=0.18)
            ax.scatter([30], [0], color="#FFFFFF", s=260, zorder=5)
            ax.annotate(d["anotacion_fin"], xy=(29.8, 2), xytext=(14.5, 32), color="#FFFFFF", fontweight="bold", fontsize=21, arrowprops=dict(facecolor="#FF2A2A", shrink=0.08, width=3))
            ax.set_title(d["titulo"], color="#FFFFFF", fontsize=26, fontweight="bold", pad=22)
            ax.set_xlabel(d["eje_x"], color="#B0C4DE", fontsize=19, fontweight="bold", labelpad=12)
            ax.set_ylabel(d["eje_y"], color="#B0C4DE", fontsize=19, fontweight="bold", labelpad=12)
            ax.set_ylim(-6, 128)
            ax.set_xlim(0, 33)
            ax.grid(True, color="#1C2D42", linestyle=":", linewidth=1.5)
            ax.tick_params(colors="#FFFFFF", labelsize=17)
            leg = ax.legend(loc="upper left", facecolor="#070B12", edgecolor="#2A3F5F", fontsize=18)
            for t in leg.get_texts():
                t.set_color("#FFFFFF")

        else:
            d = data["cronologia"]
            ax.axis("off")
            ax.set_title(d["titulo"], color="#FFFFFF", fontsize=27, fontweight="bold", pad=20)
            ys = [0.85, 0.67, 0.49, 0.31, 0.13]
            ax.plot([0.21, 0.21], [0.13, 0.85], color="#00E5FF", linewidth=5, transform=ax.transAxes)
            for (hora, tit, det), y in zip(d["hitos"][:5], ys):
                col_p = "#FF2A2A" if y == 0.13 else "#FFAA00"
                ax.scatter([0.21], [y], color=col_p, s=280, zorder=5, transform=ax.transAxes)
                ax.text(0.03, y, hora, color="#00E5FF", fontsize=21, fontweight="bold", va="center", transform=ax.transAxes)
                ax.text(0.25, y + 0.025, tit, color="#FFFFFF", fontsize=21, fontweight="bold", va="center", transform=ax.transAxes)
                ax.text(0.25, y - 0.035, det, color="#C0D4EE", fontsize=19, va="center", transform=ax.transAxes)

        fig.savefig(ruta_salida, facecolor=fig.get_facecolor(), edgecolor="none")
        plt.close(fig)
        _stats["infografias"] += 1
        return _validar_imagen(ruta_salida)
    except Exception as e:
        print(f"  [Aviso] Falló infografía ({e})")
        return False


def _validar_imagen(ruta: str) -> bool:
    if not os.path.exists(ruta) or os.path.getsize(ruta) < TAMANO_MINIMO_BYTES:
        return False
    with open(ruta, "rb") as f:
        cab = f.read(8)
        return cab.startswith(b"\x89PNG") or cab.startswith(b"\xff\xd8\xff")


def _normalizar_16_9(ruta: str, recortar_wm: bool = False, tono_doc: bool = False):
    try:
        import numpy as np
        from PIL import Image, ImageEnhance, ImageOps

        img = Image.open(ruta).convert("RGB")
        if recortar_wm:
            w, h = img.size
            img = img.crop((int(w * 0.02), int(h * 0.02), int(w * 0.95), int(h * 0.93)))
        img = ImageOps.fit(img, (1920, 1080), method=Image.Resampling.LANCZOS)
        arr = np.array(img, dtype=np.float32)
        if tono_doc:
            arr[:, :, 0] *= 0.62
            arr[:, :, 1] *= 0.72
            arr[:, :, 2] *= 0.88
            img = ImageEnhance.Contrast(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))).enhance(1.18)
        elif float(arr.mean()) < 52.0:
            gamma = 0.68 if float(arr.mean()) < 32.0 else 0.78
            arr_g = np.power(np.clip(arr / 255.0, 0.0, 1.0), gamma) * 255.0
            img = ImageEnhance.Contrast(Image.fromarray(np.clip(arr_g, 0, 255).astype(np.uint8))).enhance(1.10)
        img.save(ruta, quality=95)
    except Exception:
        pass


def _calcular_dhash(img_rgb) -> int:
    from PIL import Image
    pix = list(img_rgb.convert("L").resize((9, 8), Image.Resampling.LANCZOS).getdata())
    bits = 0
    for r in range(8):
        for c in range(8):
            if pix[r * 9 + c] > pix[r * 9 + c + 1]:
                bits |= 1 << (r * 8 + c)
    return bits


def _evaluar_calidad(ruta: str, permitir_dup: bool = False, es_mini: bool = False) -> tuple:
    import numpy as np
    import pytesseract
    from PIL import Image, ImageFilter, ImageOps

    img_rgb = Image.open(ruta).convert("RGB")
    arr = np.array(img_rgb, dtype=np.float32)
    brillo, contraste = float(arr.mean()), float(arr.std())
    pct_quemado = float((arr.mean(axis=2) > 245).mean())
    if brillo < 12.0 or brillo > 215.0 or contraste < 16.0:
        return (False, f"brillo/contraste ({brillo:.1f}/{contraste:.1f})")
    if es_mini and pct_quemado > 0.08:
        return (False, f"zona quemada ({pct_quemado:.2f})")

    nitidez = float(np.array(img_rgb.convert("L").filter(ImageFilter.FIND_EDGES), dtype=np.float32).std())
    if nitidez < 1.5:
        return (False, f"borrosa ({nitidez:.1f})")

    gris = img_rgb.resize((1024, 576), Image.Resampling.LANCZOS).convert("L")
    for variante in (gris, ImageOps.invert(gris)):
        datos = pytesseract.image_to_data(variante, config="--psm 11", output_type=pytesseract.Output.DICT)
        for txt, conf in zip(datos["text"], datos["conf"]):
            letras = re.sub(r"[^A-Za-z]", "", txt.strip())
            c_val = float(conf) if str(conf).lstrip("-").isdigit() else 0.0
            if len(letras) >= 3 and c_val >= 58.0:
                return (False, f"texto basura OCR: '{txt}'")

    dh = _calcular_dhash(img_rgb)
    if not permitir_dup and any(bin(dh ^ h).count("1") <= 6 for h in _hashes_usados):
        return (False, "imagen duplicada")
    return (True, contraste + nitidez * 2.5 - pct_quemado * 150.0)


def _descargar_cf(prompt: str, destino: str, modelo: str) -> bool:
    clave = "cf_flux" if "flux" in modelo else "cf_sdxl"
    if _agotado[clave]:
        return False
    acc = (os.environ.get("CF_ACCOUNT_ID") or "").strip()
    tok = (os.environ.get("CF_API_TOKEN") or "").strip()
    if not acc or not tok:
        return False
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{modelo}"
    try:
        payload = {"prompt": prompt, "steps": 4} if clave == "cf_flux" else {"prompt": prompt}
        r = requests.post(url, headers={"Authorization": f"Bearer {tok}"}, json=payload, timeout=TIMEOUT)
        if r.status_code == 200:
            if "application/json" in r.headers.get("Content-Type", ""):
                b64 = r.json().get("result", {}).get("image")
                if b64:
                    with open(destino, "wb") as f:
                        f.write(base64.b64decode(b64))
            else:
                with open(destino, "wb") as f:
                    f.write(r.content)
            if _validar_imagen(destino):
                _normalizar_16_9(destino)
                return True
        elif r.status_code == 429:
            _agotado[clave] = True
    except Exception:
        pass
    return False


def _descargar_hf(prompt: str, destino: str) -> bool:
    if _agotado["hf"]:
        return False
    tok = (os.environ.get("HF_TOKEN") or os.environ.get("HF_API_TOKEN") or "").strip()
    if not tok:
        return False
    modelos = [
        "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
        "https://router.huggingface.co/hf-inference/models/stabilityai/stable-diffusion-xl-base-1.0",
    ]
    for url in modelos:
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {tok}"}, json={"inputs": prompt}, timeout=TIMEOUT)
            if r.status_code == 200:
                with open(destino, "wb") as f:
                    f.write(r.content)
                if _validar_imagen(destino):
                    _normalizar_16_9(destino)
                    return True
            elif r.status_code in (401, 402, 429):
                _agotado["hf"] = True
                break
        except Exception:
            continue
    return False


def _descargar_pol(prompt: str, destino: str, semilla: int) -> bool:
    if _agotado["pol"]:
        return False
    key = (os.environ.get("POLLINATIONS_API_KEY") or os.environ.get("POLLINATIONS_API_TOKEN") or "").strip()
    q = urllib.parse.quote(prompt)
    rutas = []
    if key:
        rutas.append((f"https://gen.pollinations.ai/image/{q}?model=flux&width=1280&height=720&seed={semilla}", {"Authorization": f"Bearer {key}", "User-Agent": "Mozilla/5.0"}, False))
    rutas.append((f"https://image.pollinations.ai/prompt/{q}?width=1280&height=720&seed={semilla}&model=flux&nologo=true", {"User-Agent": "Mozilla/5.0"}, True))

    for url, headers, recortar in rutas:
        try:
            r = requests.get(url, headers=headers, timeout=TIMEOUT)
            if r.status_code == 200:
                with open(destino, "wb") as f:
                    f.write(r.content)
                if _validar_imagen(destino):
                    _normalizar_16_9(destino, recortar_wm=recortar)
                    return True
        except Exception:
            continue
    return False


def _descargar_gemini(prompt: str, destino: str) -> bool:
    if _agotado["gemini"]:
        return False
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        return False
    url = f"https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict?key={key}"
    payload = {
        "instances": [{"prompt": prompt}],
        "parameters": {"sampleCount": 1, "aspectRatio": "16:9"},
    }
    try:
        r = requests.post(url, json=payload, timeout=TIMEOUT)
        if r.status_code == 200:
            preds = r.json().get("predictions", [])
            if preds and preds[0].get("bytesBase64Encoded"):
                with open(destino, "wb") as f:
                    f.write(base64.b64decode(preds[0]["bytesBase64Encoded"]))
                if _validar_imagen(destino):
                    _normalizar_16_9(destino)
                    return True
        elif r.status_code in (400, 403, 429):
            _agotado["gemini"] = True
    except Exception:
        pass
    return False


def _descargar_archivo(prompt: str, destino: str, semilla: int) -> bool:
    query = " ".join(re.findall(r"[A-Za-z0-9]+", prompt)[:5]) or "documentary night sky"
    pexels_key = (os.environ.get("PEXELS_API_KEY") or "").strip()
    if pexels_key:
        try:
            rp = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": pexels_key}, params={"query": query, "orientation": "landscape", "per_page": 10}, timeout=20)
            fotos = rp.json().get("photos", []) if rp.status_code == 200 else []
            for f in fotos[semilla % max(1, len(fotos)):] + fotos[:semilla % max(1, len(fotos))]:
                u = f.get("src", {}).get("large2x")
                if u and u not in _urls_usadas:
                    ri = requests.get(u, timeout=25)
                    if ri.status_code == 200:
                        with open(destino, "wb") as out:
                            out.write(ri.content)
                        if _validar_imagen(destino):
                            _normalizar_16_9(destino, tono_doc=True)
                            _urls_usadas.add(u)
                            _stats["archivo_real"] += 1
                            return True
        except Exception:
            pass
    return False


def _generar_fondo_radar_emergencia(ruta_salida: str, semilla: int) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np

        rng = np.random.default_rng(semilla)
        fig, ax = plt.subplots(figsize=(19.2, 10.8), dpi=100)
        fig.patch.set_facecolor("#060B14")
        ax.set_facecolor("#08101E")
        ax.set_xlim(-1.8, 1.8)
        ax.set_ylim(-1.0, 1.0)
        ax.axis("off")

        for r in [0.25, 0.5, 0.75, 0.95]:
            circ = plt.Circle((0, 0), r, color="#173454", fill=False, linewidth=1.8, linestyle="--")
            ax.add_patch(circ)

        ax.axhline(0, color="#173454", linewidth=1.4)
        ax.axvline(0, color="#173454", linewidth=1.4)

        ang = (semilla % 360) * np.pi / 180.0
        ax.plot([0, np.cos(ang)], [0, np.sin(ang)], color="#00E5FF", linewidth=3.0, alpha=0.85)

        xs = np.linspace(-1.6, 1.6, 120)
        ys = -0.68 + 0.14 * np.sin(xs * 4.5 + semilla) + rng.normal(0, 0.025, size=120)
        ax.plot(xs, ys, color="#FF6B1A", linewidth=2.6, alpha=0.8)

        bx = rng.uniform(-0.7, 0.7, 4)
        by = rng.uniform(-0.7, 0.7, 4)
        ax.scatter(bx, by, color="#FF3B30", s=110, zorder=5)

        fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
        fig.savefig(ruta_salida, facecolor=fig.get_facecolor(), edgecolor="none")
        plt.close(fig)
        _normalizar_16_9(ruta_salida)
        return _validar_imagen(ruta_salida)
    except Exception:
        return False


def generar_imagen(prompt_escena: str, ruta_salida: str, semilla: int = None, es_miniatura: bool = False, plano: str = "general") -> bool:
    os.makedirs(os.path.dirname(os.path.abspath(ruta_salida)), exist_ok=True)
    _ultima_fue_emergencia[0] = False
    if prompt_escena.startswith("INFOGRAFIA:"):
        return _generar_infografia_codigo(prompt_escena, ruta_salida)

    prompt_limpio = re.sub(r"\bno\s+\w+\b", "", prompt_escena, flags=re.IGNORECASE).strip(" ,.")
    contexto_caso = _obtener_contexto_caso()
    es_exterior = any(w in prompt_limpio.lower() for w in ("airplane", "aircraft", "jet", "flight", "sky", "ocean", "avión", "avion", "vuelo", "cielo", "mar"))
    extra_ambiente = f", {contexto_caso}" if (contexto_caso and es_exterior and not es_miniatura) else ""
    prompt_completo = f"{prompt_limpio}{extra_ambiente}, {ESTILO_BASE}"
    seed_base = semilla if semilla is not None else abs(hash(prompt_escena)) % 10000

    validas, objetivo = [], (3 if es_miniatura else 1)
    intentos = [("cf_flux", 0), ("cf_sdxl", 1), ("hf", 2), ("pol", seed_base + 11), ("gemini", 3)] + ([("cf_flux_2", 4)] if es_miniatura else [])

    for i, (prov, s) in enumerate(intentos):
        cand = f"{ruta_salida}_cand_{i}.png"
        if prov.startswith("cf_flux"):
            ok = _descargar_cf(prompt_completo, cand, "@cf/black-forest-labs/flux-1-schnell")
        elif prov.startswith("cf_sdxl"):
            ok = _descargar_cf(prompt_completo, cand, "@cf/bytedance/stable-diffusion-xl-lightning")
        elif prov == "hf":
            ok = _descargar_hf(prompt_completo, cand)
        elif prov == "gemini":
            ok = _descargar_gemini(prompt_completo, cand)
        else:
            ok = _descargar_pol(prompt_completo, cand, s)

        if ok:
            es_val, info = _evaluar_calidad(cand, permitir_dup=es_miniatura, es_mini=es_miniatura)
            if es_val:
                validas.append((info, cand))
                if len(validas) >= objetivo:
                    break
            else:
                _stats["rechazadas_qa"] += 1
                if os.path.exists(cand):
                    os.remove(cand)

    if validas:
        validas.sort(key=lambda x: x[0], reverse=True)
        score, ganadora = validas[0]
        os.replace(ganadora, ruta_salida)
        for _, sob in validas[1:]:
            if os.path.exists(sob):
                os.remove(sob)
        if not es_miniatura:
            _stats["generadas_ia"] += 1
            from PIL import Image
            _hashes_usados.append(_calcular_dhash(Image.open(ruta_salida).convert("RGB")))
            _aprobadas_por_plano.setdefault(plano, []).append((score, ruta_salida))
            if plano != "plano_protagonista":
                _aprobadas_generales.append(ruta_salida)
        return True

    if not es_miniatura and _descargar_archivo(prompt_limpio, ruta_salida, seed_base):
        _aprobadas_por_plano.setdefault(plano, []).append((40.0, ruta_salida))
        return True

    _ultima_fue_emergencia[0] = True
    mismo_p = [r for _, r in _aprobadas_por_plano.get(plano, []) if _reutilizaciones.get(r, 0) < 1]
    gen_libre = [r for r in _aprobadas_generales if _reutilizaciones.get(r, 0) < 1]
    pool = mismo_p or gen_libre or _aprobadas_generales
    fuente = pool[_idx_banco[0] % len(pool)] if pool else None
    _idx_banco[0] += 1

    if fuente and os.path.exists(fuente):
        shutil.copy2(fuente, ruta_salida)
        _reutilizaciones[fuente] = _reutilizaciones.get(fuente, 0) + 1
        _stats["reutilizadas_banco"] += 1
        return True

    if _generar_fondo_radar_emergencia(ruta_salida, seed_base):
        _stats["reutilizadas_banco"] += 1
        return True

    return False


if __name__ == "__main__":
    if len(sys.argv) == 3:
        sys.exit(0 if generar_imagen(sys.argv[1], sys.argv[2]) else 1)
