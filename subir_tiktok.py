import os
import json
import time
import base64
import re
from playwright.sync_api import sync_playwright

META_PATH = "ultimo_short.json"
DEFAULT_HASHTAGS = "#aviacion #documental #ultimasenal #cajasnegras #accidentesaereos #historia"


def normalizar_cookies_playwright(raw: str) -> list:
    raw = (raw or "").strip()
    if not raw:
        return []

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        decodificado = base64.b64decode(raw).decode("utf-8", errors="ignore")
        data = json.loads(decodificado)

    if not isinstance(data, list):
        raise ValueError("TIKTOK_COOKIES debe ser un array JSON exportado con Cookie-Editor.")

    cookies_validas = []
    for c in data:
        if not isinstance(c, dict) or not c.get("name") or "value" not in c or not c.get("domain"):
            continue

        cookie = {
            "name": str(c["name"]),
            "value": str(c["value"]),
            "domain": str(c["domain"]),
            "path": str(c.get("path") or "/"),
            "secure": bool(c.get("secure", True)),
            "httpOnly": bool(c.get("httpOnly", False)),
        }

        if not c.get("session"):
            exp = c.get("expirationDate", c.get("expires"))
            if exp is not None:
                try:
                    exp_num = float(exp)
                    if exp_num > 0:
                        cookie["expires"] = exp_num
                except (TypeError, ValueError):
                    pass

        same_site = c.get("sameSite")
        if isinstance(same_site, str):
            ss = same_site.strip().lower()
            if ss in ("no_restriction", "none"):
                cookie["sameSite"] = "None"
                cookie["secure"] = True
            elif ss == "lax":
                cookie["sameSite"] = "Lax"
            elif ss == "strict":
                cookie["sameSite"] = "Strict"

        cookies_validas.append(cookie)

    return cookies_validas


def construir_descripcion(meta: dict) -> str:
    titulo = " ".join(str(meta.get("short_title") or "").split()).strip()
    gancho = " ".join(str(meta.get("hook_descripcion") or "").split()).strip()
    url_yt = str(meta.get("source_url") or "").strip()
    if not url_yt and meta.get("source_video_id"):
        url_yt = f"https://youtu.be/{meta['source_video_id']}"

    lineas = []
    if titulo:
        lineas.append(titulo)
    if gancho and gancho.lower() != titulo.lower():
        lineas.append("")
        lineas.append(gancho)
    if url_yt:
        lineas.append("")
        lineas.append("▶ Documental completo en YouTube:")
        lineas.append(url_yt)
    lineas.append("")
    lineas.append(DEFAULT_HASHTAGS)
    return "\n".join(lineas)[:2150]


def cerrar_popups(page):
    patrones = (
        "Aceptar todas",
        "Permitir todas",
        "Accept all",
        "Entendido",
        "Got it",
        "Ahora no",
        "Not now",
        "Omitir",
        "Skip",
    )
    for texto in patrones:
        try:
            btn = page.get_by_role("button", name=re.compile(f"^{re.escape(texto)}$", re.IGNORECASE)).first
            if btn.is_visible(timeout=800):
                btn.click(timeout=1500)
                time.sleep(0.4)
        except Exception:
            pass


def encontrar_input_video(page, timeout_seg=45):
    fin = time.time() + timeout_seg
    while time.time() < fin:
        for ctx in [page] + list(page.frames):
            try:
                loc = ctx.locator('input[type="file"]').first
                if loc.count() > 0:
                    return loc
            except Exception:
                continue
        cerrar_popups(page)
        time.sleep(1.0)
    return None


def encontrar_editor_descripcion(page, timeout_seg=90):
    fin = time.time() + timeout_seg
    while time.time() < fin:
        for ctx in [page] + list(page.frames):
            try:
                loc = ctx.locator('div[contenteditable="true"]').first
                if loc.count() > 0 and loc.is_visible():
                    return loc, ctx
            except Exception:
                continue
        cerrar_popups(page)
        time.sleep(1.5)
    return None, page


def escribir_descripcion(page, editor, texto: str):
    editor.scroll_into_view_if_needed()
    editor.click(timeout=10_000)
    time.sleep(0.4)
    page.keyboard.press("Control+a")
    time.sleep(0.2)
    page.keyboard.press("Backspace")
    time.sleep(0.2)

    lineas = texto.split("\n")
    for idx, linea in enumerate(lineas):
        if linea:
            page.keyboard.insert_text(linea)
        if idx < len(lineas) - 1:
            page.keyboard.press("Enter")
            time.sleep(0.1)

    time.sleep(0.8)
    page.keyboard.press("Escape")
    time.sleep(0.3)


def buscar_boton_publicar(page):
    selectores = [
        '[data-e2e="post_video_button"]',
        'button:has-text("Publicar")',
        'button:has-text("Post")',
    ]
    for ctx in [page] + list(page.frames):
        for sel in selectores:
            try:
                btns = ctx.locator(sel)
                for i in range(btns.count()):
                    b = btns.nth(i)
                    if not b.is_visible():
                        continue
                    txt = (b.inner_text() or "").strip().lower()
                    if any(excl in txt for excl in ("borrador", "draft", "programar", "schedule", "cancelar", "cancel", "descartar", "discard")):
                        continue
                    disabled_attr = b.get_attribute("disabled")
                    aria_disabled = (b.get_attribute("aria-disabled") or "").lower()
                    if disabled_attr is None and aria_disabled != "true":
                        return b
            except Exception:
                continue
    return None


def confirmar_modal_publicar(page):
    patrones = ("Publicar ahora", "Post now", "Continuar publicando", "Continue", "Publicar", "Post")
    for _ in range(3):
        time.sleep(2.0)
        for texto in patrones:
            try:
                modal_btn = page.locator('[role="dialog"] button', has_text=re.compile(f"^{re.escape(texto)}$", re.IGNORECASE)).first
                if modal_btn.count() > 0 and modal_btn.is_visible():
                    modal_btn.click(timeout=5000)
                    print(f"[TikTok] Confirmado modal: {texto}")
                    return
            except Exception:
                continue


def subir_a_tiktok(video_path: str, descripcion: str, cookies_raw: str):
    cookies = normalizar_cookies_playwright(cookies_raw)
    if not cookies:
        raise RuntimeError("TIKTOK_COOKIES está vacío o no contiene cookies válidas.")

    nombres = {c["name"] for c in cookies}
    if "sessionid" not in nombres and "sid_tt" not in nombres:
        print("[TikTok] Aviso: no se detecta sessionid/sid_tt en las cookies.")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            locale="es-ES",
            timezone_id="Europe/Madrid",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")

        cargadas = 0
        for ck in cookies:
            try:
                context.add_cookies([ck])
                cargadas += 1
            except Exception as e:
                print(f"[TikTok] Cookie omitida ({ck.get('name')}): {e}")
        print(f"[TikTok] Cookies cargadas: {cargadas}/{len(cookies)}")

        page = context.new_page()
        try:
            rutas_upload = [
                "https://www.tiktok.com/tiktokstudio/upload?from=webapp",
                "https://www.tiktok.com/creator-center/upload",
            ]
            input_file = None
            for url in rutas_upload:
                print(f"[TikTok] Abriendo {url} ...")
                page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                time.sleep(5)
                cerrar_popups(page)
                if "login" in page.url.lower():
                    page.screenshot(path="tiktok_debug_login.png", full_page=True)
                    raise RuntimeError(
                        "TikTok redirigió a login (cookies caducadas o IP de GitHub Actions bloqueada)."
                    )
                input_file = encontrar_input_video(page, timeout_seg=30)
                if input_file is not None:
                    break

            if input_file is None:
                page.screenshot(path="tiktok_debug_no_input.png", full_page=True)
                raise RuntimeError(f"No se encontró el selector de archivo en {page.url}")

            print(f"[TikTok] Cargando vídeo: {video_path}")
            input_file.set_input_files(video_path)
            time.sleep(4)

            editor, _ = encontrar_editor_descripcion(page, timeout_seg=90)
            if editor is None:
                page.screenshot(path="tiktok_debug_no_editor.png", full_page=True)
                raise RuntimeError("No apareció el cuadro de descripción después de subir el vídeo.")

            escribir_descripcion(page, editor, descripcion)
            print("[TikTok] Descripción con enlace de YouTube escrita correctamente.")

            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            boton = None
            limite = time.time() + 120
            while time.time() < limite:
                cerrar_popups(page)
                boton = buscar_boton_publicar(page)
                if boton is not None:
                    break
                time.sleep(2.5)

            if boton is None:
                page.screenshot(path="tiktok_debug_no_post_btn.png", full_page=True)
                raise RuntimeError("El botón de Publicar no se habilitó a tiempo.")

            boton.scroll_into_view_if_needed()
            time.sleep(1.0)
            boton.click(timeout=15_000)
            confirmar_modal_publicar(page)

            exito = False
            for _ in range(12):
                time.sleep(2.0)
                url_actual = page.url.lower()
                cuerpo = ""
                try:
                    cuerpo = page.inner_text("body").lower()
                except Exception:
                    pass
                if (
                    "/content" in url_actual
                    or any(
                        m in cuerpo
                        for m in (
                            "se ha subido",
                            "se está publicando",
                            "publicado",
                            "gestionar tus publicaciones",
                            "your video has been uploaded",
                            "manage your posts",
                            "uploaded",
                        )
                    )
                ):
                    exito = True
                    break

            page.screenshot(path="tiktok_debug_final.png", full_page=True)
            if exito:
                print("[TikTok] Vídeo publicado en TikTok correctamente.")
            else:
                print(
                    f"[TikTok] Clic en Publicar realizado, pero no se confirmó mensaje final (URL: {page.url}). "
                    f"Revisa el artefacto tiktok_debug_final.png."
                )
        except Exception:
            try:
                page.screenshot(path="tiktok_debug_error.png", full_page=True)
            except Exception:
                pass
            raise
        finally:
            browser.close()


def main():
    cookies_raw = (os.environ.get("TIKTOK_COOKIES") or "").strip()
    if not cookies_raw:
        print("[TikTok] Secret TIKTOK_COOKIES vacío. Omitiendo subida a TikTok.")
        return

    if not os.path.exists(META_PATH):
        print(f"[TikTok] No existe {META_PATH} (no se generó ningún Short nuevo en esta ejecución). Saliendo.")
        return

    with open(META_PATH, "r", encoding="utf-8") as f:
        meta = json.load(f)

    video_path = meta.get("video_tiktok") or meta.get("video_youtube") or "short_final.mp4"
    if not os.path.exists(video_path):
        video_path = meta.get("video_youtube") or "short_final.mp4"
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"No se encontró el archivo de vídeo para TikTok: {video_path}")

    descripcion = construir_descripcion(meta)
    print(f"[TikTok] Preparando subida de '{video_path}'...")
    print(f"[TikTok] Enlace incluido: {meta.get('source_url')}")
    subir_a_tiktok(video_path, descripcion, cookies_raw)


if __name__ == "__main__":
    main()
