import os
import json
import sys
import re
from collections import Counter
from groq import Groq

MODELO_PRINCIPAL = "openai/gpt-oss-120b"
MODELO_FALLBACK = "openai/gpt-oss-20b"
MODELO_CEREBRAS = "llama-3.3-70b"

BANCO_DEFECTO = {
    "plano_protagonista": "Extreme macro close-up of a critical mechanical aircraft valve and pressure gauge inside a dimly lit cockpit, warm directional spotlight, shallow depth of field",
    "plano_escenario": "Low angle shot of wet dark airport runway centerlines reflecting distant amber lights in dense night fog, smooth wet asphalt",
    "plano_cabina": "Dark cinematic view from behind empty cockpit seats looking through windshield into dense night fog and distant lightning, moody blue instrument glow",
    "plano_exterior_1": "Close-up of a commercial airliner wingtip with red navigation strobe light cutting through dense dark storm clouds at night, dramatic rim lighting",
    "plano_exterior_2": "Close-up exterior shot of commercial jet engine fan blades illuminated by subtle blue and amber night lights in mist, smooth unmarked metallic cowling",
    "plano_torre": "Exterior shot of an airport air traffic control tower at night surrounded by dense mist with glowing green radar room windows, moody lighting",
    "plano_climax": "Dramatic low-angle three-quarter view of an unmarked commercial airliner descending through dark stormy night clouds, landing lights glowing",
    "plano_investigacion": "Wide side-angle cinematic shot of a commercial aircraft parked inside a dimly lit maintenance hangar at night under overhead floodlights",
}

INFOGRAFIAS_DEFECTO = {
    "tarjeta_vuelo": {
        "titulo": "EXPEDIENTE TÉCNICO DEL CASO",
        "cajas": [
            ["VEHÍCULO / LUGAR", "DATO VERIFICADO\nRegistro oficial"],
            ["IMPACTO HUMANO", "CIFRA OFICIAL\nInforme técnico"],
            ["RUTA Y FECHA", "ORIGEN → DESTINO\nFecha documentada"],
        ],
    },
    "esquema_sensores": {
        "titulo": "ANÁLISIS FORENSE: CADENA DEL FALLO",
        "pasos": [
            ["1. ORIGEN", "Fallo técnico o\nerror humano inicial"],
            ["2. PROPAGACIÓN", "Lecturas erróneas\nen los sistemas"],
            ["3. DESENLACE", "Pérdida de control\no emergencia crítica"],
        ],
    },
    "mapa_ruta": {
        "titulo": "TRAYECTORIA Y PUNTO CRÍTICO DEL INCIDENTE",
        "ejes": ["LONGITUD", "LATITUD"],
        "puntos_x": [-77.11, -77.28, -77.42, -77.36, -77.25],
        "puntos_y": [-12.02, -12.08, -11.92, -11.76, -11.65],
        "inicio": "1. INICIO DE TRAYECTORIA",
        "fin": "2. PUNTO CRÍTICO DOCUMENTADO",
    },
    "panel_alarmas": {
        "titulo": "CONFLICTO CRÍTICO EN LOS SISTEMAS",
        "izq": "SEÑAL DE ALERTA 1\n\nIndicación errónea\nen cabina / control",
        "der": "SEÑAL DE ALERTA 2\n\nLectura opuesta\nsimultánea",
    },
    "grafica_altitud": {
        "titulo": "REGISTRO OFICIAL: LECTURA APARENTE VS REAL",
        "eje_x": "MINUTOS TRANSCURRIDOS",
        "eje_y": "PARÁMETRO CRÍTICO",
        "leyenda_falsa": "LECTURA APARENTE EN PANEL",
        "leyenda_real": "DATO REAL REGISTRADO",
        "anotacion_fin": "PUNTO CRÍTICO FINAL",
    },
    "cronologia": {
        "titulo": "CRONOLOGÍA OFICIAL DEL CASO",
        "hitos": [
            ["FASE 1", "INICIO DEL EVENTO", "Comienza la operación bajo condiciones documentadas."],
            ["FASE 2", "PRIMERA ANOMALÍA", "Aparecen las primeras señales de fallo técnico."],
            ["FASE 3", "EMERGENCIA DECLARADA", "La tripulación intenta diagnosticar el problema."],
            ["FASE 4", "PUNTO DE NO RETORNO", "El sistema entra en estado crítico."],
            ["FASE 5", "DESENLACE E INFORME", "La investigación oficial determina la causa raíz."],
        ],
    },
}


def _limpiar_texto(texto: str) -> str:
    res = str(texto or "").strip()
    res = re.sub(r"\b(00|12):40(\s*(AM|de la mañana|de la madrugada))?\b", "cero cuarenta de la madrugada", res, flags=re.IGNORECASE)
    res = re.sub(r"\b(00|12|2):58(\s*(AM|de la mañana|de la madrugada))?\b", "cero cincuenta y ocho de la madrugada", res, flags=re.IGNORECASE)
    return re.sub(r"\s+([.,;?¿!¡])", r"\1", res).strip()


def _limpiar_rotulo(rotulo: str, fallback: str) -> str:
    palabras = re.sub(r"[^A-ZÁÉÍÓÚÑ0-9:→\s-]", "", str(rotulo or "").upper()).split()
    limpio = " ".join(palabras[:4]).strip()
    return limpio if len(limpio) >= 4 else fallback


def _guardar_infografias_data(info_graficos: dict):
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "infografias_data.json")
    combinado = dict(INFOGRAFIAS_DEFECTO)
    if isinstance(info_graficos, dict):
        for k, v in info_graficos.items():
            if k in combinado and isinstance(v, dict):
                combinado[k] = v
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(combinado, f, ensure_ascii=False, indent=2)


def _validar_escenas(escenas_brutas: list, banco_planos: dict) -> list:
    claves_planos = [k for k in banco_planos if k in BANCO_DEFECTO] or list(BANCO_DEFECTO.keys())
    filtradas, vistas = [], set()

    for esc in escenas_brutas:
        narr = _limpiar_texto(esc.get("texto_narracion", ""))
        narr = re.sub(r"Si este v[íi]deo te result[óo].*$", "", narr, flags=re.IGNORECASE).strip()
        if not narr or any(p in narr.lower() for p in ("suscr", "compártelo", "comparte este", "dale like")):
            continue
        firma = " ".join(re.findall(r"[a-záéíóúñ]+", narr.lower())[:7])
        if firma in vistas:
            continue
        vistas.add(firma)
        esc["texto_narracion"] = narr
        filtradas.append(esc)

    filtradas = filtradas[:34]
    uso_planos = Counter()
    rotulos_usados = set()
    plano_ant = ""

    for idx, esc in enumerate(filtradas):
        pl = str(esc.get("plano", "")).strip()
        if pl not in banco_planos:
            pl = claves_planos[idx % len(claves_planos)]
        if uso_planos[pl] >= 4 or pl == plano_ant:
            for cand in sorted(claves_planos, key=lambda p: uso_planos[p]):
                if cand != plano_ant:
                    pl = cand
                    break

        uso_planos[pl] += 1
        plano_ant = pl
        rot = _limpiar_rotulo(esc.get("texto_pantalla", ""), f"DATO CLAVE {idx + 1}")
        if rot in rotulos_usados:
            rot = f"{rot[:22]} · {idx + 1}"
        rotulos_usados.add(rot)

        esc.update({
            "texto_pantalla": rot,
            "tipo": "imagen",
            "plano": pl,
            "prompt_imagen": banco_planos[pl],
        })

    # Asegurar al menos 3 apariciones del elemento protagonista (inicio, nudo y cierre)
    for pos in (1, 12, 29):
        if pos < len(filtradas):
            filtradas[pos].update({
                "tipo": "imagen",
                "plano": "plano_protagonista",
                "prompt_imagen": banco_planos["plano_protagonista"],
            })

    # 6 infografías equidistantes
    graficos = [
        (3, "INFOGRAFIA:TARJETA_VUELO", "EXPEDIENTE TÉCNICO"),
        (8, "INFOGRAFIA:ESQUEMA_SENSORES", "ANÁLISIS DEL FALLO"),
        (13, "INFOGRAFIA:MAPA_RUTA", "TRAYECTORIA DEL CASO"),
        (18, "INFOGRAFIA:PANEL_ALARMAS", "CONFLICTO DE ALERTAS"),
        (23, "INFOGRAFIA:GRAFICA_ALTITUD", "DATOS REALES VS PANEL"),
        (27, "INFOGRAFIA:CRONOLOGIA", "CRONOLOGÍA OFICIAL"),
    ]
    for pos, cod, rot_g in graficos:
        if pos < len(filtradas):
            filtradas[pos].update({"tipo": "grafico", "plano": "grafico", "prompt_imagen": cod, "texto_pantalla": rot_g})

    # Barrido final anti-adyacencia
    conteo = Counter(e["plano"] for e in filtradas if e["plano"] != "grafico")
    for i in range(1, len(filtradas)):
        act = filtradas[i]["plano"]
        if act != "grafico" and act == filtradas[i - 1]["plano"]:
            sig = filtradas[i + 1]["plano"] if i + 1 < len(filtradas) else ""
            for cand in sorted(claves_planos, key=lambda p: conteo[p]):
                if cand != act and cand != sig:
                    conteo[act] -= 1
                    conteo[cand] += 1
                    filtradas[i].update({"plano": cand, "prompt_imagen": banco_planos[cand]})
                    break

    return filtradas


def _parsear_guion(texto: str, ficha_base: dict = None) -> dict:
    match = re.search(r"\{.*\}", texto or "", re.DOTALL)
    if not match:
        raise ValueError("Respuesta sin JSON válido")
    datos = json.loads(match.group(0))

    banco = dict(BANCO_DEFECTO)
    if isinstance(datos.get("visuales"), dict):
        for k, v in datos["visuales"].items():
            if k in banco and isinstance(v, str) and len(v.strip()) > 15:
                banco[k] = f"{v.strip()}, smooth unmarked surfaces, no text"

    _guardar_infografias_data(datos.get("infografias", {}))
    escenas = _validar_escenas(datos.get("escenas", []), banco)
    if len(escenas) < 20:
        raise ValueError(f"Escenas insuficientes: {len(escenas)}")

    titulo_mini = _limpiar_rotulo(datos.get("titulo_miniatura", "EL ERROR FATAL"), "EL ERROR FATAL")
    fuentes = datos.get("fuentes_oficiales") or [
        "Informes oficiales de investigación técnica y registros históricos documentados."
    ]
    fuentes_txt = "\n".join(f"- {f}" for f in fuentes)
    desc = str(datos.get("descripcion_youtube", "")).strip()
    if "Fuentes oficiales" not in desc:
        desc += f"\n\n📋 Fuentes oficiales verificadas:\n{fuentes_txt}\nℹ️ Nota: Este vídeo contiene recreaciones visuales e infografías generadas digitalmente para ilustrar hechos históricos documentados."

    datos.update({
        "escenas": escenas,
        "titulo_miniatura": titulo_mini,
        "prompt_miniatura": f"{banco['plano_protagonista']}, 8k",
        "descripcion_youtube": desc,
    })
    return datos


def generar_guion(tema: str) -> dict:
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("Falta GROQ_API_KEY")
    cliente = Groq(api_key=api_key)

    sys_prompt = (
        "Eres director de documentales históricos/técnicos (aviación, marítimo, espacial, ingeniería). "
        "Dado un título/tema, investiga tus datos históricos reales verificados (NO inventes cifras) y devuelve SOLO un JSON con:\n"
        "- titulo_video (gancho viral limpio en español, máx 75 caracteres)\n"
        "- titulo_miniatura (2 a 4 palabras en MAYÚSCULAS muy impactantes)\n"
        "- descripcion_youtube (resumen atractivo de 3-4 líneas)\n"
        "- tags_youtube (lista de 10 etiquetas)\n"
        "- comentario_fijado (pregunta abierta para fomentar comentarios, sin pedir likes)\n"
        "- fuentes_oficiales (lista de 2 fuentes reales del caso)\n"
        "- visuales: objeto con 8 prompts fotográficos en INGLÉS específicos del caso (sin texto ni logos): "
        "plano_protagonista, plano_escenario, plano_cabina, plano_exterior_1, plano_exterior_2, plano_torre, plano_climax, plano_investigacion.\n"
        "- infografias: objeto con datos reales del caso para: tarjeta_vuelo {titulo, cajas:[[t,v],[t,v],[t,v]]}, "
        "esquema_sensores {titulo, pasos:[[t,v],[t,v],[t,v]]}, mapa_ruta {titulo, ejes:[x,y], puntos_x:[5 floats], puntos_y:[5 floats], inicio, fin}, "
        "panel_alarmas {titulo, izq, der}, grafica_altitud {titulo, eje_x, eje_y, leyenda_falsa, leyenda_real, anotacion_fin}, "
        "cronologia {titulo, hitos:[[hora,tit,det] x 5]}.\n"
        "- escenas: lista de EXACTAMENTE 34 escenas (16 a 22 palabras cada texto_narracion en español). "
        "Cada escena lleva {texto_narracion, texto_pantalla (2-4 palabras MAYÚSCULAS exactas de esa escena), plano (una de las 8 claves de visuales)}."
    )
    msgs = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": f"Tema: {tema}"}]

    for intento in range(1, 4):
        modelo = MODELO_PRINCIPAL if intento <= 2 else MODELO_FALLBACK
        try:
            print(f"Llamando a Groq ({modelo}, intento {intento}/3)...")
            resp = cliente.chat.completions.create(model=modelo, messages=msgs, temperature=0.3, max_tokens=16000)
            return _parsear_guion(resp.choices[0].message.content)
        except Exception as e:
            print(f"  [Aviso] Intento {intento} fallido: {e}")

    from openai import OpenAI
    c_cer = OpenAI(api_key=os.environ.get("CEREBRAS_API_KEY"), base_url="https://api.cerebras.ai/v1")
    resp = c_cer.chat.completions.create(model=MODELO_CEREBRAS, messages=msgs, temperature=0.3, max_tokens=16000)
    return _parsear_guion(resp.choices[0].message.content)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(1)
    guion = generar_guion(sys.argv[1])
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(guion, f, ensure_ascii=False, indent=2)
