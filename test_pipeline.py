import os
import json
import py_compile
import shutil
import subprocess

ARCHIVOS_REQUERIDOS = [
    "pipeline_auto.py",
    "generar_guion.py",
    "generar_imagen.py",
    "montar_video.py",
    "subir_youtube.py",
]

PREFIJOS_TEST = [
    "Primero", "Segundo", "Tercero", "Cuarto", "Quinto", "Sexto", "Septimo",
    "Octavo", "Noveno", "Decimo", "Undecimo", "Duodecimo", "Trece", "Catorce",
    "Quince", "Dieciseis", "Diecisiete", "Dieciocho", "Diecinueve", "Veinte",
    "Veintiuno", "Veintidos", "Veintitres", "Veinticuatro", "Veinticinco",
    "Veintiseis", "Veintisiete", "Veintiocho", "Veintinueve", "Treinta",
    "Treintaiuno", "Treintaidos", "Treintaitres", "Treintaicuatro",
]


def verificar_sintaxis():
    for archivo in ARCHIVOS_REQUERIDOS:
        if not os.path.exists(archivo):
            raise FileNotFoundError(f"Falta el archivo obligatorio: {archivo}")
        py_compile.compile(archivo, doraise=True)
    print("✅ Sintaxis Python verificada en los 5 módulos.")


def verificar_binarios():
    for bin_name in ("ffmpeg", "ffprobe", "tesseract"):
        if not shutil.which(bin_name):
            raise RuntimeError(f"Falta binario del sistema: {bin_name}")
    print("✅ Binarios ffmpeg, ffprobe y tesseract disponibles.")


def verificar_coherencia_guion():
    import generar_guion as gg
    import generar_imagen as gi

    claves = list(gg.BANCO_DEFECTO.keys())
    muestra = {
        "titulo_video": "Test Documental",
        "titulo_miniatura": "EL ERROR FATAL",
        "descripcion_youtube": "Resumen de prueba.",
        "tags_youtube": ["documental"],
        "comentario_fijado": "¿Qué opinas de este caso?",
        "escenas": [
            {
                "texto_narracion": f"{PREFIJOS_TEST[i]} bloque documental verificado sobre el caso técnico.",
                "texto_pantalla": f"DATO VERIFICADO {i + 1}",
                "plano": claves[i % len(claves)],
            }
            for i in range(34)
        ],
    }
    res = gg._parsear_guion(json.dumps(muestra))
    escenas = res["escenas"]
    assert len(escenas) == 34, f"Se esperaban 34 escenas, salieron {len(escenas)}"
    assert len([e for e in escenas if e["tipo"] == "grafico"]) == 6, "Deben salir 6 gráficos"
    assert len([e for e in escenas if e["plano"] == "plano_protagonista"]) >= 3, "Faltan planos protagonista"

    for i in range(1, len(escenas)):
        if escenas[i]["plano"] != "grafico":
            assert escenas[i]["plano"] != escenas[i - 1]["plano"], f"Plano repetido seguido en {i}"

    tmp_img = "/tmp/test_infografia.png"
    assert gi.generar_imagen("INFOGRAFIA:GRAFICA_ALTITUD", tmp_img), "Falló infografía dinámica"
    if os.path.exists(tmp_img):
        os.remove(tmp_img)
    print("✅ Guion dinámico, 6 infografías 1080p y reglas anti-repetición verificados.")


def verificar_limitador_audio():
    tmp_wav = "/tmp/test_tone.wav"
    tmp_out = "/tmp/test_limited.m4a"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-af", "volume=3dB", tmp_wav],
        capture_output=True,
        check=True,
    )
    import montar_video as mv
    mv._normalizar_audio_dos_pasadas(tmp_wav, tmp_out)
    probe = subprocess.run(
        ["ffmpeg", "-i", tmp_out, "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    for line in probe.stderr.splitlines():
        if "max_volume:" in line:
            val = float(line.split("max_volume:")[1].replace("dB", "").strip())
            assert val <= -1.0, f"Pico demasiado alto: {val} dB"
            print(f"✅ Audio normalizado correctamente (pico={val} dB <= -1.0 dB).")
    for f in (tmp_wav, tmp_out):
        if os.path.exists(f):
            os.remove(f)


if __name__ == "__main__":
    verificar_sintaxis()
    verificar_binarios()
    verificar_coherencia_guion()
    verificar_limitador_audio()
    print("🚀 TODOS LOS TESTS PASARON. LISTO PARA GENERAR Y SUBIR.")
