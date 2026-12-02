import os
import json
import sys
import re
from collections import Counter
from groq import Groq

MODELO_PRINCIPAL = "openai/gpt-oss-120b"
MODELO_FALLBACK = "openai/gpt-oss-20b"
MODELO_CEREBRAS = "llama-3.3-70b"

FICHA_POR_DEFECTO = {
    "caso": "Vuelo Aeroperú 603",
    "fecha": "2 de octubre de 1996",
    "avion": "Boeing 757-200 (matrícula N52AW)",
    "ruta": "Lima (Perú) a Santiago (Chile)",
    "ocupantes": "70 personas (61 pasajeros y 9 tripulantes, sin sobrevivientes)",
    "causa_oficial": "Un operario de limpieza cubrió los 3 puertos estáticos del lado izquierdo del fuselaje con cinta adhesiva plateada y nadie la retiró antes del despegue (Informe Final CIAA).",
    "cronologia": [
        {"hora": "00:40 AM", "hecho": "Despegue desde el aeropuerto de Lima bajo niebla densa"},
        {"hora": "00:42 AM", "hecho": "Velocímetro y altímetro muestran lecturas erróneas en ascenso"},
        {"hora": "00:44 AM", "hecho": "La tripulación declara emergencia y pide vectores de regreso"},
        {"hora": "00:58 AM", "hecho": "El radar de Lima lee 9700 pies falsos enviados por el transpondedor"},
        {"hora": "01:11 AM", "hecho": "El ala izquierda golpea el mar frente a la costa de Lima tras 31 minutos de vuelo"},
    ],
    "consecuencias": [
        "Prohibición de cinta camuflada y uso obligatorio de cubiertas de alta visibilidad con banderines",
        "Refuerzo de las listas de verificación prevuelo y doble inspección de sensores",
    ],
    "fuentes": [
        "Informe Final de la Comisión Investigadora de Accidentes de Aviación (CIAA - Perú)",
        "Registros técnicos y recomendaciones de seguridad de la OACI",
    ],
}

BANCO_PLANOS = {
    "cinta_puerto": "Extreme macro close-up of silver metallic duct tape wrapped over and completely sealing a round chrome static port sensor on a smooth matte dark blue aircraft fuselage, warm directional spotlight, shallow depth of field",
    "cabina_pilotos": "Dark cinematic view from behind empty cockpit seats looking through windshield into dense night fog and distant lightning over the black ocean, moody blue instrument glow, smooth unmarked surfaces",
    "ala_nubes": "Close-up of a commercial airliner wingtip with red navigation strobe light cutting through dense dark storm clouds and rain at night, dramatic rim lighting, smooth unmarked metal",
    "pista_lluvia": "Low angle shot of wet dark airport runway centerlines reflecting distant amber lights in dense night fog, dark vignette at bottom edge, smooth wet asphalt",
    "turbina": "Close-up exterior shot of commercial jet engine fan blades illuminated by subtle blue and amber night lights in mist, smooth unmarked metallic cowling",
    "mar_tormenta": "Dramatic low-angle close-up of a commercial airliner wingtip slicing into dark turbulent Pacific ocean waves at night sending white sea spray into the air, storm lighting",
    "barco_rescate": "Night aerial view of bright white searchlight beams scanning dark stormy ocean waves from above in rain and fog, dark blue cinematic documentary lighting",
    "caja_negra": "Underwater spotlight illuminating a plain smooth bright orange rectangular flight data recorder box resting on dark sandy seabed, completely unmarked painted metal surface",
    "hangar": "Wide side-angle cinematic shot of a commercial Boeing 757 parked inside a dimly lit maintenance hangar at night under overhead floodlights, smooth unmarked white and blue fuselage",
    "avion_frontal": "Dramatic low-angle three-quarter view of an unmarked commercial airliner climbing into dark stormy night clouds, landing lights glowing, smooth clean fuselage",
    "torre_noche": "Exterior shot of an airport air traffic control tower at night surrounded by dense mist with glowing green radar room windows, moody cinematic lighting",
}

PLANOS_POR_ACTO = {
    1: ["cinta_puerto", "cabina_pilotos", "pista_lluvia", "turbina", "hangar", "torre_noche", "avion_frontal"],
    2: ["cabina_pilotos", "ala_nubes", "turbina", "avion_frontal", "torre_noche", "cinta_puerto"],
    3: ["barco_rescate", "hangar", "cinta_puerto", "torre_noche", "avion_frontal", "cabina_pilotos"],
}

ROTULOS_POR_ACTO = {
    1: {
        "cinta_puerto": ["CINTA SOBRE PUERTOS ESTÁTICOS", "3 SENSORES BLOQUEADOS", "CINTA PLATEADA EN FUSELAJE"],
        "cabina_pilotos": ["INSTRUMENTOS SIN REFERENCIA", "REVISIÓN PREVUELO OMITIDA", "SENSORES SIN VERIFICAR"],
        "pista_lluvia": ["DESPEGUE 00:40 AM LIMA", "PISTA BAJO NIEBLA DENSA", "RODAJE NOCTURNO EN PERÚ"],
        "turbina": ["BOEING 757-200 N52AW", "MOTORES LISTOS EN LIMA", "PREPARACIÓN NOCTURNA"],
        "hangar": ["MANTENIMIENTO EN HANGAR", "INSPECCIÓN VISUAL OMITIDA", "TURNO DE LIMPIEZA NOCTURNO"],
        "avion_frontal": ["SALIDA NOCTURNA EN PERÚ", "VUELO AEROPERÚ 603", "RUTA LIMA A SANTIAGO"],
        "torre_noche": ["TORRE DE CONTROL LIMA", "AUTORIZACIÓN DE DESPEGUE", "CONTROL AÉREO NOCTURNO"],
    },
    2: {
        "cinta_puerto": ["PUERTOS ESTÁTICOS SELLADOS", "PRESIÓN ATMOSFÉRICA BLOQUEADA", "SENSORES SIN LECTURA REAL"],
        "cabina_pilotos": ["ALTÍMETRO Y VELOCÍMETRO FALLAN", "EMERGENCIA EN CABINA", "PILOTO AUTOMÁTICO CONFUNDIDO", "FALLO DE INSTRUMENTOS"],
        "turbina": ["ASCENSO SOBRE EL PACÍFICO", "PÉRDIDA DE VELOCIDAD REAL", "POTENCIA DE DESPEGUE"],
        "ala_nubes": ["VUELO CIEGO EN TORMENTA", "DESCENSO SIN REFERENCIA", "SIN VISIBILIDAD EXTERIOR", "NOCHE CERRADA EN EL PACÍFICO"],
        "mar_tormenta": ["01:11 AM IMPACTO EN EL MAR", "FRENTE A LA COSTA DE LIMA"],
        "avion_frontal": ["31 MINUTOS DE VUELO CIEGO", "TRAYECTORIA ERRÓNEA", "VUELO SIN REFERENCIA"],
        "torre_noche": ["RADAR DE LIMA ENGAÑADO", "VECTORES DE REGRESO", "9700 PIES FALSOS EN PANTALLA"],
    },
    3: {
        "cinta_puerto": ["CINTA PROHIBIDA TRAS EL CASO", "CAUSA OFICIAL DEL ACCIDENTE", "CUBIERTAS CON BANDERÍN"],
        "barco_rescate": ["BÚSQUEDA MARÍTIMA NOCTURNA", "OPERATIVO DE RESCATE", "RASTREO EN EL PACÍFICO"],
        "caja_negra": ["CAJA NEGRA RECUPERADA", "DATOS DEL REGISTRADOR FDR", "GRABACIONES ANALIZADAS"],
        "hangar": ["INFORME FINAL DE LA CIAA", "INVESTIGACIÓN TÉCNICA OFICIAL", "AUDITORÍA DE MANTENIMIENTO"],
        "avion_frontal": ["NORMAS REFORZADAS OACI", "70 VIDAS PERDIDAS", "SEGURIDAD AÉREA REFORZADA"],
        "torre_noche": ["CONTROL AÉREO EN ALERTA", "REGISTRO RADAR ANALIZADO", "SEÑAL RADAR DOCUMENTADA"],
        "cabina_pilotos": ["DOBLE INSPECCIÓN PREVUELO", "PROTOCOLOS DE CABINA", "LECCIÓN DE SEGURIDAD AÉREA"],
    },
}

CORRECCIONES = {
    r"\bOCCUPANTES\b": "OCUPANTES",
    r"\bNIEBLA DENSAS\b": "NIEBLA DENSA",
    r"\bIMPÁCTO\b": "IMPACTO",
    r"\bAEROPERU\b": "AEROPERÚ",
    r"\bFUSELAGE\b": "FUSELAJE",
    r"\bRESCUE\b": "RESCATE",
    r"puertos estáticos del ala izquierda": "puertos estáticos del fuselaje izquierdo",
    r"la izquierda del ala": "el ala izquierda",
    r"\bla ala\b": "el ala",
    r"\b9\.700\b": "9700",
    r"\b(00|12):40(\s*(AM|de la mañana|de la madrugada))?\b": "cero cuarenta de la madrugada",
    r"\b(00|12|2):58(\s*(AM|de la mañana|de la madrugada))?\b": "cero cincuenta y ocho de la madrugada",
    r"\btubos?\s+pitot\b": "puertos estáticos",
    r"\bpitot\b": "puerto estático",
}


def _limpiar_texto(texto: str) -> str:
    res = texto.strip()
    for pat, rep in CORRECCIONES.items():
        res = re.sub(pat, rep, res, flags=re.IGNORECASE)
    res = re.sub(r",?\s*\ben\s+20\d{2}\b", "", res, flags=re.IGNORECASE)
    return re.sub(r"\s+([.,;?¿!¡])", r"\1", res).strip()


def _cargar_ficha() -> dict:
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ficha.json")
    if os.path.exists(ruta):
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return FICHA_POR_DEFECTO


def _acto_de_escena(idx: int) -> int:
    if idx <= 10:
        return 1
    if idx <= 24:
        return 2
    return 3


def _asignar_plano_acto(esc: dict, idx: int) -> str:
    acto = _acto_de_escena(idx)
    permitidos = PLANOS_POR_ACTO[acto]
    txt = f"{esc.get('texto_narracion', '')} {esc.get('texto_pantalla', '')}".lower()

    if acto == 1:
        reglas = [
            (("cinta", "puerto", "estático", "sensor", "adhesiv", "cubierta"), "cinta_puerto"),
            (("pista", "despeg", "rodaje", "niebla"), "pista_lluvia"),
            (("hangar", "mantenimiento", "manual", "inspección", "verificación"), "hangar"),
            (("torre", "control"), "torre_noche"),
            (("turbina", "motor"), "turbina"),
            (("cabina", "instrumento", "piloto"), "cabina_pilotos"),
        ]
    elif acto == 2:
        reglas = [
            (("cinta", "puerto", "estático", "sensor"), "cinta_puerto"),
            (("torre", "radar", "controlador", "vectores", "transpondedor", "9700"), "torre_noche"),
            (("cabina", "piloto", "alarma", "altímetro", "velocímetro", "automático"), "cabina_pilotos"),
            (("ala", "nubes", "tormenta", "niebla", "oscilaciones"), "ala_nubes"),
            (("turbina", "motor", "ascenso"), "turbina"),
        ]
    else:
        reglas = [
            (("cinta", "prohib", "camuflada", "bander", "cubierta"), "cinta_puerto"),
            (("rescate", "barco", "búsqueda", "escombros", "sitio"), "barco_rescate"),
            (("ciaa", "investig", "informe", "inspección", "verificación"), "hangar"),
            (("torre", "control", "radar"), "torre_noche"),
        ]

    for claves, destino in reglas:
        if any(k in txt for k in claves) and destino in permitidos:
            return destino
    plano_llm = str(esc.get("plano", "")).strip().lower()
    if plano_llm in permitidos:
        return plano_llm
    return permitidos[idx % len(permitidos)]


def _elegir_rotulo_propio(idx: int, plano: str, rotulos_globales: set) -> str:
    acto = _acto_de_escena(idx)
    propias = list(ROTULOS_POR_ACTO[acto].get(plano, []))
    for a_alt in (1, 2, 3):
        if a_alt != acto and plano in ROTULOS_POR_ACTO[a_alt]:
            propias.extend(ROTULOS_POR_ACTO[a_alt][plano])
    for cand in propias:
        if cand not in rotulos_globales:
            rotulos_globales.add(cand)
            return cand
    base = propias[0] if propias else "VUELO AEROPERÚ 603"
    return f"{base} ({idx + 1})"


def _validar_escenas(escenas_brutas: list) -> list:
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
    rotulos_globales = set()
    plano_ant = ""

    for idx, esc in enumerate(filtradas):
        acto = _acto_de_escena(idx)
        permitidos = PLANOS_POR_ACTO[acto]
        plano = _asignar_plano_acto(esc, idx)
        if uso_planos[plano] >= 3 or plano == plano_ant:
            for c in sorted(permitidos, key=lambda p: uso_planos[p]):
                if c != plano_ant:
                    plano = c
                    break

        uso_planos[plano] += 1
        plano_ant = plano
        rot = _elegir_rotulo_propio(idx, plano, rotulos_globales)
        esc.update({
            "texto_pantalla": rot,
            "tipo": "imagen",
            "plano": plano,
            "prompt_imagen": BANCO_PLANOS[plano],
        })

    # Anclas narrativas exactas (ninguna coincide con los 6 gráficos en 3, 8, 13, 18, 23, 27)
    anclas = [
        (1, "cinta_puerto", "CINTA SOBRE PUERTOS ESTÁTICOS"),
        (4, "cinta_puerto", "3 SENSORES BLOQUEADOS"),
        (10, "pista_lluvia", "DESPEGUE 00:40 AM LIMA"),
        (15, "cinta_puerto", "PUERTOS ESTÁTICOS SELLADOS"),
        (24, "mar_tormenta", "01:11 AM IMPACTO EN EL MAR"),
        (25, "barco_rescate", "BÚSQUEDA MARÍTIMA NOCTURNA"),
        (26, "caja_negra", "CAJA NEGRA RECUPERADA"),
        (28, "hangar", "INFORME FINAL DE LA CIAA"),
        (29, "cinta_puerto", "CINTA PROHIBIDA TRAS EL CASO"),
        (30, "torre_noche", "REGISTRO RADAR ANALIZADO"),
        (31, "avion_frontal", "NORMAS REFORZADAS OACI"),
        (32, "cabina_pilotos", "DOBLE INSPECCIÓN PREVUELO"),
        (33, "avion_frontal", "70 VIDAS PERDIDAS"),
    ]
    anclas_idx = set()
    for pos, pl, rot_fijo in anclas:
        if pos < len(filtradas):
            anclas_idx.add(pos)
            rotulos_globales.add(rot_fijo)
            filtradas[pos].update({
                "tipo": "imagen",
                "plano": pl,
                "prompt_imagen": BANCO_PLANOS[pl],
                "texto_pantalla": rot_fijo,
            })

    total = len(filtradas)
    graficos = [
        (3, "INFOGRAFIA:TARJETA_VUELO", "70 OCUPANTES A BORDO"),
        (8, "INFOGRAFIA:ESQUEMA_SENSORES", "3 PUERTOS ESTÁTICOS TAPADOS"),
        (13, "INFOGRAFIA:MAPA_RUTA", "DESVÍO HACIA EL PACÍFICO"),
        (18, "INFOGRAFIA:PANEL_ALARMAS", "ALARMAS CONTRADICTORIAS"),
        (23, "INFOGRAFIA:GRAFICA_ALTITUD", "9700 PIES FALSOS EN RADAR"),
        (27, "INFOGRAFIA:CRONOLOGIA", "CRONOLOGÍA OFICIAL CIAA"),
    ]
    for pos, cod, rot in graficos:
        if pos < total:
            anclas_idx.add(pos)
            rotulos_globales.add(rot)
            filtradas[pos].update({"tipo": "grafico", "plano": "grafico", "prompt_imagen": cod, "texto_pantalla": rot})

    # Barrido final anti-adyacencia respetando las escenas ancladas
    conteo_final = Counter(e["plano"] for e in filtradas if e["plano"] != "grafico")
    vistos_rot = {filtradas[k]["texto_pantalla"] for k in anclas_idx if k < len(filtradas)}

    for i in range(1, len(filtradas)):
        if filtradas[i]["plano"] != "grafico" and filtradas[i]["plano"] == filtradas[i - 1]["plano"]:
            objetivo = i if i not in anclas_idx else (i - 1 if (i - 1) not in anclas_idx else i)
            prev_pl = filtradas[objetivo - 1]["plano"] if objetivo > 0 else ""
            next_pl = filtradas[objetivo + 1]["plano"] if objetivo + 1 < len(filtradas) else ""
            permitidos_obj = PLANOS_POR_ACTO[_acto_de_escena(objetivo)]
            for cand in sorted(permitidos_obj, key=lambda p: conteo_final[p]):
                if cand != prev_pl and cand != next_pl:
                    conteo_final[filtradas[objetivo]["plano"]] -= 1
                    conteo_final[cand] += 1
                    filtradas[objetivo].update({
                        "plano": cand,
                        "prompt_imagen": BANCO_PLANOS[cand],
                        "texto_pantalla": _elegir_rotulo_propio(objetivo, cand, vistos_rot),
                    })
                    break

    for i, esc in enumerate(filtradas):
        if i in anclas_idx:
            continue
        if esc["texto_pantalla"] in vistos_rot:
            esc["texto_pantalla"] = _elegir_rotulo_propio(i, esc["plano"], vistos_rot)
        vistos_rot.add(esc["texto_pantalla"])

    return filtradas


def _parsear_guion(texto: str, ficha: dict) -> dict:
    match = re.search(r"\{.*\}", texto or "", re.DOTALL)
    if not match:
        raise ValueError("Respuesta sin JSON válido")
    datos = json.loads(match.group(0))
    escenas = _validar_escenas(datos.get("escenas", []))
    if len(escenas) < 20:
        raise ValueError(f"Escenas insuficientes: {len(escenas)}")
    datos.update({
        "escenas": escenas,
        "titulo_miniatura": "LA CINTA MORTAL",
        "prompt_miniatura": f"{BANCO_PLANOS['cinta_puerto']}, 8k",
    })
    fuentes_txt = "\n".join(f"- {f}" for f in ficha.get("fuentes", []))
    desc = datos.get("descripcion_youtube", "").strip()
    if "Fuentes oficiales" not in desc:
        desc += f"\n\n📋 Fuentes oficiales verificadas:\n{fuentes_txt}\nℹ️ Nota: Este vídeo contiene recreaciones visuales e infografías generadas digitalmente para ilustrar hechos históricos documentados."
    datos["descripcion_youtube"] = desc
    return datos


def generar_guion(tema: str) -> dict:
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("Falta GROQ_API_KEY")
    cliente = Groq(api_key=api_key)
    ficha = _cargar_ficha()
    sys_prompt = (
        f"Director documental de aviación. Escribe un guion de exactamente 34 escenas (16 a 22 palabras por escena) basado SOLO en esta ficha (los puertos estáticos están en el fuselaje izquierdo, NO en el ala):\n"
        f"{json.dumps(ficha, ensure_ascii=False)}\n"
        f"Bloques: 1-3 clímax 01:10 AM; 4-10 cinta en puertos estáticos del fuselaje; 11-18 despegue 00:40 AM y emergencia; 19-24 9700 pies falsos a las 00:58 AM; escena 25 impacto 01:11 AM; 26-31 rescate, caja negra e informe CIAA; 32-34 normas OACI y pregunta final.\n"
        f"Devuelve SOLO JSON con: titulo_video, descripcion_youtube, tags_youtube, comentario_fijado, escenas:[{{texto_narracion, texto_pantalla, plano}}]."
    )
    msgs = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": f"Tema: {tema}"}]
    for intento in range(1, 4):
        modelo = MODELO_PRINCIPAL if intento <= 2 else MODELO_FALLBACK
        try:
            print(f"Llamando a Groq ({modelo}, intento {intento}/3)...")
            resp = cliente.chat.completions.create(model=modelo, messages=msgs, temperature=0.3, max_tokens=16000)
            return _parsear_guion(resp.choices[0].message.content, ficha)
        except Exception as e:
            print(f"  [Aviso] Intento {intento} fallido: {e}")
    from openai import OpenAI
    c_cer = OpenAI(api_key=os.environ.get("CEREBRAS_API_KEY"), base_url="https://api.cerebras.ai/v1")
    resp = c_cer.chat.completions.create(model=MODELO_CEREBRAS, messages=msgs, temperature=0.3, max_tokens=16000)
    return _parsear_guion(resp.choices[0].message.content, ficha)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(1)
    guion = generar_guion(sys.argv[1])
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(guion, f, ensure_ascii=False, indent=2)
