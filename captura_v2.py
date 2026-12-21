"""
captura_v2.py  -  Zcode Contrarian Bets (TODAS las ligas) -> CSV + alertas por Telegram

Uso:
    python captura_v2.py          una captura
    python captura_v2.py loop     captura cada INTERVALO segundos
    python captura_v2.py test     envia un mensaje de prueba a Telegram
    python captura_v2.py resumen  envia ya el resumen de los partidos de manana (prueba)

Telegram: edita TG_TOKEN y TG_CHAT en la seccion de configuracion
(o define las variables de entorno TG_TOKEN y TG_CHAT, que tienen prioridad).

Requisitos:  pip install requests beautifulsoup4 tzdata
"""
import requests, csv, os, re, sys, time, json
import html as _html
from collections import Counter
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo          # en Windows requiere: pip install tzdata

NY = ZoneInfo("America/New_York")
BOG = ZoneInfo("America/Bogota")
from bs4 import BeautifulSoup

URL = "https://zcodesystem.com/vipclub/contrarianbets_games_list.php"
HOME = "https://zcodesystem.com/vipclub/contrarianbets.php"
SALIDA = "contrarian_capturas_v2.csv"   # archivo nuevo: las columnas cambiaron
ESTADO_DIR = os.getenv("ESTADO_DIR", ".")    # en GitHub Actions: carpeta "estado" (se guarda en cache)
os.makedirs(ESTADO_DIR, exist_ok=True)
ENVIADAS = os.path.join(ESTADO_DIR, "alertas_enviadas.json")
GUARDAR_CSV = os.getenv("GUARDAR_CSV", "1") != "0"   # en GitHub Actions: 0 (no se guarda historico)
INTERVALO = 300                          # segundos entre capturas en modo loop (5 min)
FMT = "%Y-%m-%d %H:%M:%S"

# ---------------- Configuracion ----------------
DIAS_ATRAS = 1          # fechas EDT a consultar: ayer ...
DIAS_ADELANTE = 1       # ... hasta manana (partidos de madrugada en Bogota)

# Ligas: vacio = TODAS. Usa fragmentos en minuscula, ej. ["premier", "la liga"]
LIGAS_INCLUIR = []
LIGAS_EXCLUIR = []

# Filtro de consenso
UMBRAL_RATIO = 1.0       # Cash Ratio minimo
MIN_DROP_OP = 3          # caida minima de la cuota desde apertura (%)
MIN_CASH_TOTAL = 10000   # cash total minimo del partido
SOLO_CONSENSO = False    # True = guarda en el CSV solo filas con consenso

# Hacia donde va el dinero: el lado alertado debe tener la mayor parte del
# "ALL Cash" entre los 3 resultados (local / empate / visitante)
EXIGIR_LADO_DINERO = True   # True = obligatorio; False = solo suma puntos
MIN_CASH_PCT = 40           # % minimo del cash total que debe tener ese lado

# Alertas
ALERTAR_EMPATE = True    # True = tambien alerta si el dinero va al empate

# Alerta por dinero: se dispara si un lado (local, visitante o empate) tiene
# >= ALERTA_CASH_PCT del "ALL Cash", SIN importar consenso, puntaje, ratio ni cuota.
ALERTA_CASH_ACTIVA = True
ALERTA_CASH_PCT = 60            # % minimo del ALL Cash
ALERTA_CASH_VENTANA_MIN = 20    # minutos antes del inicio (sube este numero para recibirla antes)

# Historico de alertas (se guarda en el repo) y reporte diario
ALERTAS_CSV = os.getenv("ALERTAS_CSV", "alertas_guardadas.csv")
RESULTADO_MIN_ESPERA = 170      # minutos tras el inicio antes de dar el partido por terminado
RESULTADO_DIAS_MAX = 3          # si no aparece el marcador en N dias -> "sin_resultado"
REPORTE_ACTIVO = True
HORA_REPORTE = "20:00"          # HH:MM, hora de Bogota
REPORTE_ESTADO = os.path.join(ESTADO_DIR, "reporte_enviado.json")
REPORTE_VENTANA_MIN = int(os.getenv("REPORTE_VENTANA_MIN", "0"))   # 0 = sin limite; en Actions: 12
CSV_COLS = ["fecha_alerta", "game_id", "team_idx", "tipo", "liga", "local", "visita", "lado",
            "cuota", "prob_cuota", "senal_pts", "senal_nivel", "cash_pct", "publico_pct",
            "cash_ratio", "dinero_monto", "fuerte", "vegas_trap", "kickoff_bog", "gdate_edt", "marcador",
            "goles_local", "goles_visita", "lado_marca_gol", "gana_sin_empate",
            "gana_favorito", "estado"]

# Resumen diario: una vez al dia, a HORA_RESUMEN (hora de Bogota), envia en un solo mensaje
# los partidos del DIA SIGUIENTE que cumplen el consenso o tienen ALL Cash >= ALERTA_CASH_PCT.
RESUMEN_ACTIVO = True
HORA_RESUMEN = "21:20"          # HH:MM, hora de Bogota
RESUMEN_DIAS_ADELANTE = 1       # 1 = partidos de manana
RESUMEN_ESTADO = os.path.join(ESTADO_DIR, "resumen_enviado.json")
RESUMEN_VENTANA_MIN = int(os.getenv("RESUMEN_VENTANA_MIN", "0"))   # 0 = sin limite; en Actions: 12
MIN_SCORE = 0            # puntaje minimo (0-100). 0 = alerta todo consenso y el puntaje solo ordena/informa
CUOTA_MIN = 1.30         # no alertar cuotas mas comprimidas
MAX_ALERTAS = 20         # maximo de mensajes por captura (varios partidos comparten hora)
VENTANA_MIN = 20         # alerta solo cuando faltan entre 0 y N minutos para el inicio
                         # (mantener VENTANA_MIN > INTERVALO/60 para no perder partidos)
DIV_TOTALES = 20         # divergencia minima (pts) dinero vs publico en Over/Under

# Telegram: pega aqui tu token (BotFather) y el id del chat.
# Si defines las variables de entorno TG_TOKEN / TG_CHAT, esas tienen prioridad.
TG_TOKEN = os.getenv("TG_TOKEN") or "PEGA_AQUI_TU_TOKEN"
TG_CHAT = os.getenv("TG_CHAT") or "-1003887899315"
# Grupo extra: recibe SOLO las alertas de dinero (ALL Cash >= ALERTA_CASH_PCT), ademas del chat principal.
# Vacio ("") = desactivado. El bot debe estar en el grupo.
TG_CHAT_DINERO = os.getenv("TG_CHAT_DINERO", "-5531143862")
DINERO_SOLO_GRUPO = True        # True = las alertas de dinero van SOLO al grupo; False = grupo y chat principal
# Alerta FUERTE: el lado alertado es el LOCAL, con Cash Ratio > FUERTE_RATIO_MIN y dinero > FUERTE_DINERO_MIN
FUERTE_RATIO_MIN = 2
FUERTE_DINERO_MIN = 10000
ALERTA_CONSENSO_ACTIVA = False  # False = no se envian ni se guardan alertas que solo cumplen el consenso

CAMPOS = ["captura_utc", "game_id", "gdate_edt", "min_para", "liga", "team_idx",
          "team1", "team2", "equipo_fila", "odd1_attr", "odd2_attr", "ml_open", "ml_cur",
          "drop_1", "drop_3", "drop_6", "drop_12", "drop_24", "drop_OP",
          "tickets_all", "tickets_ml", "cash_all_pct", "cash_ml_pct",
          "cash_all_amt", "cash_ml_amt", "cash_ratio", "div_ml",
          "pub_over", "pub_under", "cash_over", "cash_under", "div_over",
          "cash_diff", "tot_diff", "t_tickets", "t_cash", "c_pc_diff", "c_diff",
          "marcador", "goles", "estado_partido", "vegas_trap", "lr_signals", "prepartido",
          "lado_dinero", "es_lado_dinero", "dif_cash_lado", "consenso", "puntaje"]


# ---------------- Utilidades ----------------
def ahora_edt():
    return datetime.now(NY).replace(tzinfo=None)


def fechas_edt():
    base = ahora_edt()
    return [(base + timedelta(days=d)).strftime("%Y-%m-%d")
            for d in range(-DIAS_ATRAS, DIAS_ADELANTE + 1)]


def txt(el):
    return el.get_text(" ", strip=True) if el else ""


def num(patron, s):
    m = re.search(patron, s)
    return float(m.group(1)) if m else ""


def par(patron, s):
    m = re.search(patron, s)
    return (float(m.group(1)), float(m.group(2))) if m else ("", "")


def monto(prefijo, s):
    """Monto de cash (numero NO seguido de %). Ej: 'ALL Cash: 594068'."""
    for m in re.finditer(prefijo + r"\s*(-?\d+(?:\.\d+)?)(%?)", s):
        if not m.group(2):
            return float(m.group(1))
    return ""


def a_float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def liga_ok(liga):
    l = (liga or "").lower()
    if LIGAS_INCLUIR and not any(x in l for x in LIGAS_INCLUIR):
        return False
    if any(x in l for x in LIGAS_EXCLUIR):
        return False
    return True


# ---------------- Descarga ----------------
def sesion():
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/155.0.0.0 Safari/537.36",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://zcodesystem.com",
        "Referer": HOME,
        "Accept": "application/json, text/javascript, */*; q=0.01"})
    s.get(HOME, timeout=30)
    s.cookies.update({"TCB_SPORT_N1": "SOCCER", "TICKETS_RANKS_N1": "1",
                      "TICKETS_PUBLICPC_TYPE_N1": "all"})
    return s


def pedir(s, fecha):
    r = s.post(URL, data={"current_sport": "SOCCER", "current_sport2": "",
                          "current_date": fecha, "only_selected_game": 0,
                          "force_get_json": 1, "lock_test": 0, "format": 618},
               timeout=60)
    return r.json()


def diagnostico(data, html, fecha):
    """Avisa si el HTML trae menos partidos de los que declaran los bloques."""
    try:
        esperados = sum(c["length"] for c in data["time_chunks"]["chunks"])
    except Exception:
        return
    ids = set(re.findall(r'data-game-id="(\d+)"', html))
    if len(ids) < esperados:
        print(f"AVISO {fecha}: el HTML trae {len(ids)} partidos pero los bloques "
              f"declaran {esperados}. Puede faltar contenido (carga por bloques).")


# ---------------- Parseo ----------------
def _goles(g):
    """Goles del equipo de esta fila. En la tarjeta: nombre, MARCADOR, cuota ('Daegu', '1', '1.74', ...)."""
    def val(x):
        m = re.fullmatch(r"\s*(\d{1,2})\s*", x or "")
        return m.group(1) if m else None
    for el in g.select(".Score, .Score1, .Score2, .score"):
        v = val(txt(el))
        if v is not None:
            return v
    inp = g.select_one("input[name=score]")
    if inp and val(inp.get("value")) is not None:
        return val(inp.get("value"))
    toks = list(g.stripped_strings)
    nombre = txt(g.select_one(".team"))
    i = toks.index(nombre) if nombre in toks else 0
    if len(toks) > i + 2 and val(toks[i + 1]) is not None and (
            re.fullmatch(r"\d+(?:\.\d+)?", toks[i + 2]) or toks[i + 2].startswith("Odds")):
        return val(toks[i + 1])
    return None


def _estado(g):
    inp = g.select_one("input[name=status]")
    if inp and inp.get("value"):
        return inp.get("value")
    el = g.select_one(".Status, .status, .GameStatus")
    return txt(el) if el else (g.get("data-status") or "")


def filas(html, ahora_utc, ahora_e):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for g in soup.select("div.game[data-game-id]"):
        if "TeamData" in g.get("class", []):
            continue
        a = g.attrs
        if not liga_ok(a.get("data-league")):
            continue

        mls = [x.get_text(strip=True) for x in g.select(".MoneyLine")]
        if any("Unlock" in m for m in mls):
            continue  # bloqueado (solo VIP)

        drops = {x.get("data-interval"): x.get("data-value")
                 for x in g.select(".ML .DroppingOdd")}
        tk = " | ".join(txt(x) for x in g.select(".PublicTickets > div")
                        if "Short" not in x.get("class", []))
        ch = " | ".join(txt(x) for x in g.select(".PublicCash > div")
                        if "Short" not in x.get("class", []))

        ratio = num(r"Cash Ratio:\s*(\d+(?:\.\d+)?)", ch)
        drop_op = a_float(drops.get("OP"))
        t_cash = a_float(a.get("data-t_cash")) or 0

        tickets_all = num(r"ALL public:\s*(\d+(?:\.\d+)?)%", tk)
        cash_all_pct = num(r"ALL Cash:\s*(\d+(?:\.\d+)?)%", ch)
        div_ml = (cash_all_pct - tickets_all) if "" not in (cash_all_pct, tickets_all) else ""

        pub_over, pub_under = par(r"Public Over:\s*(\d+(?:\.\d+)?)%,?\s*Under:\s*(\d+(?:\.\d+)?)%", tk)
        cash_over, cash_under = par(r"Cash Over:\s*(\d+(?:\.\d+)?)%,?\s*Under:\s*(\d+(?:\.\d+)?)%", ch)
        div_over = (cash_over - pub_over) if "" not in (cash_over, pub_over) else ""

        minutos, prepartido = "", ""
        try:
            gd = datetime.strptime(a.get("data-gdate"), FMT)
            minutos = round((gd - ahora_e).total_seconds() / 60)
            prepartido = 1 if minutos > 0 else 0
        except Exception:
            pass

        consenso = 1 if (ratio != "" and ratio >= UMBRAL_RATIO
                         and drop_op is not None and drop_op >= MIN_DROP_OP
                         and t_cash >= MIN_CASH_TOTAL) else 0

        r = {
            "captura_utc": ahora_utc, "game_id": a.get("data-game-id"),
            "gdate_edt": a.get("data-gdate"), "min_para": minutos,
            "liga": a.get("data-league"), "team_idx": a.get("data-team-idx"),
            "team1": a.get("data-team1"), "team2": a.get("data-team2"),
            "equipo_fila": txt(g.select_one(".team")),
            "odd1_attr": a.get("data-odd1"), "odd2_attr": a.get("data-odd2"),
            "ml_open": mls[0] if mls else "", "ml_cur": mls[-1] if mls else "",
            "drop_1": drops.get("1", ""), "drop_3": drops.get("3", ""),
            "drop_6": drops.get("6", ""), "drop_12": drops.get("12", ""),
            "drop_24": drops.get("24", ""), "drop_OP": drops.get("OP", ""),
            "tickets_all": tickets_all,
            "tickets_ml": num(r"ML public:\s*(\d+(?:\.\d+)?)%", tk),
            "cash_all_pct": cash_all_pct,
            "cash_ml_pct": num(r"ML Cash:\s*(\d+(?:\.\d+)?)%", ch),
            "cash_all_amt": monto(r"ALL Cash:", ch),
            "cash_ml_amt": monto(r"ML Cash:", ch),
            "cash_ratio": ratio, "div_ml": div_ml,
            "pub_over": pub_over, "pub_under": pub_under,
            "cash_over": cash_over, "cash_under": cash_under, "div_over": div_over,
            "cash_diff": num(r"ALL cash difference:\s*(-?\d+)", ch),
            "tot_diff": num(r"Totals cash difference:\s*(-?\d+)", ch),
            "t_tickets": a.get("data-t_tickets"), "t_cash": a.get("data-t_cash"),
            "c_pc_diff": a.get("data-c_pc_diff"), "c_diff": a.get("data-c_diff"),
            "marcador": txt(g.select_one(".Score")),
            "goles": _goles(g), "estado_partido": _estado(g),
            "vegas_trap": 1 if g.select_one(".VegasTrap") else 0,
            "lr_signals": " ".join(txt(p) for p in g.select(".LRSignals .Text p")),
            "lado_dinero": "", "es_lado_dinero": "", "dif_cash_lado": "",
            "prepartido": prepartido, "consenso": consenso, "puntaje": 0}
        out.append(r)
    return out


def enriquecer(rows):
    """Hacia donde va el dinero. Se calcula con las 3 filas del partido juntas
    (1 = visitante, 2 = local, 3 = empate), por eso va despues de parsear."""
    por_juego = {}
    for r in rows:
        por_juego.setdefault(r["game_id"], {})[r["team_idx"]] = r

    for filas_j in por_juego.values():
        pcts = {k: v["cash_all_pct"] for k, v in filas_j.items()
                if k in ("1", "2", "3") and v["cash_all_pct"] != ""}
        mayor = max(pcts.values()) if pcts else None
        lado = ",".join(sorted(k for k, p in pcts.items() if p == mayor)) if pcts else ""

        for k, r in filas_j.items():
            r["lado_dinero"] = lado
            r["es_lado_dinero"] = 1 if (mayor is not None and pcts.get(k) == mayor) else 0

            # Ventaja de cash de este lado sobre su rival, calculada con los MONTOS
            # (local vs visitante). No dependo del signo de 'ALL cash difference'.
            rival = filas_j.get("2" if k == "1" else "1") if k in ("1", "2") else None
            if rival and r["cash_all_amt"] != "" and rival["cash_all_amt"] != "":
                r["dif_cash_lado"] = r["cash_all_amt"] - rival["cash_all_amt"]

            # El consenso exige que el dinero realmente vaya hacia este lado
            if EXIGIR_LADO_DINERO and r["consenso"] == 1:
                pct = r["cash_all_pct"]
                if not r["es_lado_dinero"] or pct == "" or pct < MIN_CASH_PCT:
                    r["consenso"] = 0

            r["puntaje"] = puntaje(r)


# ---------------- Puntaje ----------------
def puntaje(r):
    """Prioridad 0-100. Pesos arbitrarios: ajustalos con tu historico.
    Ratio 25 | caida de cuota 15 | dinero-publico 15 | volumen 10 |
    parte del dinero total 15 | zona de cuota 10 | sin Vegas Trap 10"""
    ratio = r["cash_ratio"] if r["cash_ratio"] != "" else 0
    drop = a_float(r["drop_OP"]) or 0
    cash = r["cash_all_amt"] if r["cash_all_amt"] != "" else 0
    div = r["div_ml"] if r["div_ml"] != "" else 0
    pct = r["cash_all_pct"] if r["cash_all_pct"] != "" else 0
    cuota = a_float(r["ml_cur"]) or 0

    p = min(ratio, 10) / 10 * 25              # dinero vs publico (ratio)
    p += min(max(drop, 0), 20) / 20 * 15      # cuanto bajo la cuota desde apertura
    p += min(max(div, 0), 40) / 40 * 15       # % dinero - % apuestas
    p += min(cash / 100000, 1) * 10           # volumen
    if r["es_lado_dinero"] == 1:              # el dinero va hacia este lado
        p += min(pct, 70) / 70 * 15
    if 1.8 <= cuota <= 4.0:                   # zona con margen de valor
        p += 10
    elif cuota >= CUOTA_MIN:
        p += 4
    if r["vegas_trap"] == 0:
        p += 10
    return round(p)


# ---------------- Telegram ----------------
def enviar_telegram(texto, chat=None):
    chat = chat or TG_CHAT
    if not TG_TOKEN or TG_TOKEN.startswith("PEGA_AQUI") or not chat:
        print("Telegram sin configurar: pega tu token en TG_TOKEN al inicio del archivo")
        return False
    for _ in range(3):
        resp = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                             data={"chat_id": chat, "text": texto, "parse_mode": "HTML"},
                             timeout=30)
        if resp.status_code == 200:
            return True
        if resp.status_code == 429:
            time.sleep(resp.json().get("parameters", {}).get("retry_after", 5) + 1)
            continue
        print("Telegram error:", resp.status_code, resp.text[:200])
        return False
    return False


def enviar_foto(ruta, caption="", chat=None):
    chat = chat or TG_CHAT
    if not TG_TOKEN or TG_TOKEN.startswith("PEGA_AQUI") or not chat:
        print("Telegram sin configurar")
        return False
    for _ in range(3):
        with open(ruta, "rb") as fh:
            resp = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
                                 data={"chat_id": chat, "caption": caption[:1000], "parse_mode": "HTML"},
                                 files={"photo": fh}, timeout=90)
        if resp.status_code == 200:
            return True
        if resp.status_code == 429:
            time.sleep(resp.json().get("parameters", {}).get("retry_after", 5) + 1)
            continue
        print("Telegram error (foto):", resp.status_code, resp.text[:200])
        return False
    return False


def hora_bogota(gdate):
    try:
        d = datetime.strptime(gdate, FMT).replace(tzinfo=NY)
        return d.astimezone(BOG).strftime("%d/%m %H:%M")
    except Exception:
        return gdate


def fmt(x, nd=0):
    return "-" if x == "" or x is None else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))


def senal_pts(r):
    """Fuerza de la senal (0-6) del lado alertado. NO es una probabilidad de ganar;
    los pesos no estan validados con resultados."""
    pct = a_float(r["cash_all_pct"]) or 0
    p = 2 if pct >= 75 else 1 if pct >= 60 else 0
    p += (a_float(r["tickets_all"]) or 0) >= 60      # publico
    p += (a_float(r["cash_ratio"]) or 0) >= 2        # cash ratio
    p += (a_float(r["drop_OP"]) or 0) > 0            # la cuota bajo desde la apertura
    p += not r["vegas_trap"]
    return int(p)


def nivel_senal(p):
    return "ALTA" if p >= 5 else "MEDIA" if p >= 3 else "BAJA"


def senal_zcode(r):
    p = senal_pts(r)
    n = nivel_senal(p)
    return f"{ {'ALTA': '🟢', 'MEDIA': '🟡', 'BAJA': '🔴'}[n] } <b>{n}</b> ({p}/6)"


def prob_cuota(cuota):
    """Probabilidad implicita en la cuota actual (incluye el margen de la casa)."""
    c = a_float(cuota)
    return f"{100 / c:.0f}%" if c and c > 1 else "sin dato"


def es_fuerte(r):
    """Local alertado con Cash Ratio > 2 y dinero > 10.000 (sin importar la cuota)."""
    ratio, monto = a_float(r["cash_ratio"]), a_float(r["cash_all_amt"])
    return (r["team_idx"] == "2" and ratio is not None and ratio > FUERTE_RATIO_MIN
            and monto is not None and monto > FUERTE_DINERO_MIN)


def mensaje(r, emp):
    """Formato unico de alerta. En Zcode team1 es el VISITANTE y team2 el LOCAL."""
    es_dinero = r["cash_all_pct"] != "" and r["cash_all_pct"] >= ALERTA_CASH_PCT
    titulo = "💰 <b>ALERTA DE DINERO" if es_dinero else "⚽ <b>ALERTA DE CONSENSO"
    local = _html.escape(r["team2"] or "")
    visita = _html.escape(r["team1"] or "")
    if r["team_idx"] == "3":
        lado = "⚪ Empate"
    else:
        lado = (f"{_html.escape(r['equipo_fila'])} "
                f"{'(local)' if r['team_idx'] == '2' else '(visita)'}")

    drop = a_float(r["drop_OP"])
    if drop is None:
        mov = ""
    elif drop > 0:
        mov = f" · 📉 cuota bajó {drop:g}%"
    elif drop < 0:
        mov = f" · 📈 cuota subió {abs(drop):g}%"
    else:
        mov = " · ➖ cuota sin cambio"

    lineas = [
        f"{titulo} · {fmt(r['cash_all_pct'])}% del ALL Cash</b>",
        "",
        f"🏠 <b>{local}</b> (local)",
        f"✈️ <b>{visita}</b> (visita)",
        f"🏆 {_html.escape(r['liga'] or '')}",
        f"🕘 {hora_bogota(r['gdate_edt'])} Bogotá · ⏳ <b>empieza en {fmt(r['min_para'])} min</b>",
        "",
        f"🎯 <b>Lado:</b> {lado} @ <b>{r['ml_cur']}</b>",
        f"📊 <b>Señal Zcode:</b> {senal_zcode(r)}",
        f"🏦 <b>Probabilidad según cuota:</b> {prob_cuota(r['ml_cur'])}",
        f"🔁 <b>Apertura:</b> {r['ml_open']}{mov}",
        f"💵 <b>Dinero:</b> {fmt(r['cash_all_amt'])}",
        f"👥 <b>Público:</b> {fmt(r['tickets_all'])}%",
        f"⚖️ <b>Cash Ratio:</b> {fmt(r['cash_ratio'], 2)}"]
    if r["dif_cash_lado"] != "":
        lineas.append(f"💪 <b>Ventaja de cash vs rival:</b> {r['dif_cash_lado']:+,.0f}")
    if r["team_idx"] in ("1", "2"):
        lineas.append(f"🤝 <b>Empate:</b> {'sin dato' if emp == '' else fmt(emp) + '% del cash'}")
    d = r["div_over"]
    if d != "" and abs(d) >= DIV_TOTALES:
        lineas.append(f"🥅 <b>Totales:</b> dinero Over {fmt(r['cash_over'])}% vs público Over "
                      f"{fmt(r['pub_over'])}% → dinero en <b>{'Over' if d > 0 else 'Under'}</b>")
    lineas.append(f"🪤 <b>Vegas Trap:</b> {'🟠 sí' if r['vegas_trap'] else '🟢 no'}")
    if r["consenso"] == 1:
        lineas.append(f"✅ <b>Consenso:</b> sí · puntaje {r['puntaje']}/100")
    if es_fuerte(r):
        lineas.insert(1, "🔥 <b>ALERTA FUERTE</b> · local con Cash Ratio mayor a "
                         f"{FUERTE_RATIO_MIN} y dinero mayor a {FUERTE_DINERO_MIN:,}".replace(",", "."))
    return "\n".join(lineas)


def alertar(rows):
    """Un solo mensaje por partido: entra por consenso o por ALL Cash >= ALERTA_CASH_PCT."""
    try:
        vistas = json.load(open(ENVIADAS))
        if isinstance(vistas, list):              # formato antiguo
            vistas = {k: 100 for k in vistas}
    except Exception:
        vistas = {}

    por_juego = {}
    for r in rows:
        por_juego.setdefault(r["game_id"], {})[r["team_idx"]] = r

    elegidas = {}                                  # game_id -> fila a alertar
    for r in rows:
        if r["team_idx"] not in ("1", "2", "3") or r["prepartido"] != 1 or r["min_para"] == "":
            continue
        m, pct = r["min_para"], r["cash_all_pct"]
        por_consenso = (ALERTA_CONSENSO_ACTIVA and r["consenso"] == 1 and 0 < m <= VENTANA_MIN
                        and (r["team_idx"] != "3" or ALERTAR_EMPATE)
                        and (a_float(r["ml_cur"]) or 0) >= CUOTA_MIN
                        and r["puntaje"] >= MIN_SCORE)
        por_dinero = (ALERTA_CASH_ACTIVA and pct != "" and pct >= ALERTA_CASH_PCT
                      and 0 < m <= ALERTA_CASH_VENTANA_MIN)
        if not (por_consenso or por_dinero) or f'{r["game_id"]}-msg' in vistas:
            continue
        previa = elegidas.get(r["game_id"])
        if previa is None or (a_float(pct) or 0) > (a_float(previa["cash_all_pct"]) or 0):
            elegidas[r["game_id"]] = r

    orden = sorted(elegidas.values(), key=lambda r: -(a_float(r["cash_all_pct"]) or 0))
    for r in orden[:MAX_ALERTAS]:
        emp = por_juego[r["game_id"]].get("3", {}).get("cash_all_pct", "")
        texto = mensaje(r, emp)
        pct = r["cash_all_pct"]
        es_dinero = bool(TG_CHAT_DINERO) and pct != "" and pct >= ALERTA_CASH_PCT
        solo_grupo = es_dinero and DINERO_SOLO_GRUPO
        if enviar_telegram(texto, TG_CHAT_DINERO if solo_grupo else None):
            vistas[f'{r["game_id"]}-msg'] = 1
            if es_dinero and not solo_grupo:
                if not enviar_telegram(texto, TG_CHAT_DINERO):
                    print("no se pudo enviar al grupo de dinero:", r["team1"], "vs", r["team2"])
            try:
                guardar_alerta(r)
            except Exception as e:
                print("error guardando alerta:", e)
        time.sleep(0.6)
    json.dump(vistas, open(ENVIADAS, "w"))


# ---------------- Historico y resultados ----------------
def leer_alertas():
    try:
        with open(ALERTAS_CSV, newline="", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))
    except FileNotFoundError:
        return []


def escribir_alertas(lista):
    d = os.path.dirname(ALERTAS_CSV)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(ALERTAS_CSV, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(lista)


def guardar_alerta(r):
    """Agrega al CSV la alerta enviada (sin duplicar partido + lado)."""
    lista = leer_alertas()
    if any(a["game_id"] == str(r["game_id"]) and a["team_idx"] == str(r["team_idx"])
           and a["gdate_edt"] == r["gdate_edt"] for a in lista):
        return
    ko = datetime.strptime(r["gdate_edt"], FMT).replace(tzinfo=NY).astimezone(BOG)
    pct = r["cash_all_pct"]
    p = senal_pts(r)
    lado = "Empate" if r["team_idx"] == "3" else r["equipo_fila"]
    lista.append({
        "fecha_alerta": datetime.now(BOG).strftime("%Y-%m-%d %H:%M"),
        "game_id": r["game_id"], "team_idx": r["team_idx"],
        "tipo": "dinero" if pct != "" and pct >= ALERTA_CASH_PCT else "consenso",
        "liga": r["liga"], "local": r["team2"], "visita": r["team1"], "lado": lado,
        "cuota": r["ml_cur"], "prob_cuota": prob_cuota(r["ml_cur"]),
        "senal_pts": p, "senal_nivel": nivel_senal(p),
        "cash_pct": pct, "publico_pct": r["tickets_all"], "cash_ratio": r["cash_ratio"],
        "dinero_monto": r["cash_all_amt"], "fuerte": 1 if es_fuerte(r) else 0,
        "vegas_trap": r["vegas_trap"], "kickoff_bog": ko.strftime("%Y-%m-%d %H:%M"),
        "gdate_edt": r["gdate_edt"], "estado": "pendiente"})
    escribir_alertas(lista)


def leer_marcador(txt_):
    """'1 - 0' -> (1, 0) en el orden de Zcode: primero VISITA, luego LOCAL."""
    m = re.search(r"(\d+)\s*[-:]\s*(\d+)", txt_ or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def evaluar(a, gol_visita, gol_local):
    """Rellena marcador y las 3 columnas de resultado del lado alertado (el 'favorito')."""
    a["goles_visita"], a["goles_local"] = gol_visita, gol_local
    a["marcador"] = f"{gol_local}-{gol_visita} (local-visita)"
    if a["team_idx"] == "3":                      # alerta al empate
        a["lado_marca_gol"] = a["gana_sin_empate"] = "N/A"
        a["gana_favorito"] = "Sí" if gol_local == gol_visita else "No"
    else:
        propio, rival = (gol_local, gol_visita) if a["team_idx"] == "2" else (gol_visita, gol_local)
        a["lado_marca_gol"] = "Sí" if propio >= 1 else "No"
        a["gana_favorito"] = "Sí" if propio > rival else "No"
        a["gana_sin_empate"] = ("Anulada (empate)" if propio == rival
                                else "Sí" if propio > rival else "No")
    a["estado"] = "final"


def actualizar_resultados(s):
    """Busca el marcador de las alertas pendientes cuyo partido ya debio terminar."""
    lista = leer_alertas()
    ahora = datetime.now(BOG)
    listas = {}
    for a in lista:
        if a["estado"] != "pendiente":
            continue
        ko = datetime.strptime(a["kickoff_bog"], "%Y-%m-%d %H:%M").replace(tzinfo=BOG)
        if (ahora - ko).total_seconds() / 60 >= RESULTADO_MIN_ESPERA:
            listas.setdefault(a["gdate_edt"][:10], []).append((a, ko))
    if not listas:
        return
    ok = 0
    for fecha, items in listas.items():
        marcadores, anulados, estados = {}, set(), Counter()
        data = pedir(s, fecha)
        por_fila = {}
        for r in filas(data["html"], "", ahora_edt()):
            estados[r["estado_partido"]] += 1
            if re.search(r"postp|aplaz|cancel|susp|aband|walkover", r["estado_partido"] or "", re.I):
                anulados.add(r["game_id"])
            por_fila.setdefault(r["game_id"], {})[r["team_idx"]] = r
            sc = leer_marcador(r["marcador"])            # respaldo: "a - b" en un solo elemento
            if sc:
                marcadores.setdefault(r["game_id"], sc)
        for gid, f in por_fila.items():                  # fila 1 = visita, fila 2 = local
            v, l = (f.get("1") or {}).get("goles"), (f.get("2") or {}).get("goles")
            if v is not None and l is not None:
                marcadores[gid] = (int(v), int(l))
        try:   # diagnostico: por que no aparece el marcador
            soup = BeautifulSoup(data["html"], "html.parser")
            ids_html = {g.get("data-game-id") for g in soup.select("div.game[data-game-id]")}
            pend = {x["game_id"] for x, _ in items}
            print(f"DIAG {fecha}: partidos en HTML={len(ids_html)} | pendientes presentes="
                  f"{len(pend & ids_html)}/{len(pend)} | con marcador={len(marcadores)} "
                  f"| estados={dict(estados.most_common(8))}")
            for gid in sorted(pend & ids_html)[:2]:
                g = soup.select_one(f'div.game[data-game-id="{gid}"]')
                clases = sorted({c for el in g.find_all(True) for c in el.get("class", [])})
                print(f"DIAG muestra {gid} | texto: {g.get_text(' ', strip=True)[:300]} | clases: {clases[:40]}")
        except Exception as e:
            print("DIAG error:", e)
        for a, ko in items:
            sc = marcadores.get(a["game_id"])
            if a["game_id"] in anulados:
                a["estado"] = "sin_resultado"
            elif sc:
                evaluar(a, sc[0], sc[1])
                ok += 1
            elif (ahora - ko).days >= RESULTADO_DIAS_MAX:
                a["estado"] = "sin_resultado"
    escribir_alertas(lista)
    print(f"Resultados: {ok} partido(s) actualizados de {sum(len(v) for v in listas.values())} pendientes")


# ---------------- Reporte diario ----------------
def _pct(n, d):
    return f"{100 * n / d:.0f}% ({n}/{d})" if d else "sin datos"


def estadisticas(lista):
    fin = [a for a in lista if a["estado"] == "final" and a["team_idx"] in ("1", "2")]
    lineas = []
    for nombre, grupo in [("Todas", fin)] + [(f"Señal {n}", [a for a in fin if a["senal_nivel"] == n])
                                              for n in ("ALTA", "MEDIA", "BAJA")]:
        if not grupo:
            continue
        g = sum(a["gana_favorito"] == "Sí" for a in grupo)
        m = sum(a["lado_marca_gol"] == "Sí" for a in grupo)
        dnb = [a for a in grupo if a["gana_sin_empate"] in ("Sí", "No")]
        w = sum(a["gana_sin_empate"] == "Sí" for a in dnb)
        lineas.append(f"<b>{nombre}</b> ({len(grupo)}): gana {_pct(g, len(grupo))} · "
                      f"marca gol {_pct(m, len(grupo))} · sin empate {_pct(w, len(dnb))}")
    return lineas or ["(aún no hay partidos terminados)"]


def linea_reporte(a):
    icono = {"Sí": "✅", "No": "❌"}.get(a["gana_favorito"], "⏳")
    if a["estado"] == "final" and a["gana_sin_empate"].startswith("Anulada"):
        icono = "➖"
    res = a["marcador"] if a["estado"] == "final" else \
        ("sin resultado" if a["estado"] == "sin_resultado" else "pendiente")
    extra = (f" · gol: {a['lado_marca_gol']} · sin empate: {a['gana_sin_empate']}"
             if a["estado"] == "final" else "")
    lado = a["lado"] if a["team_idx"] == "3" else \
        f"{a['lado']} ({'local' if a['team_idx'] == '2' else 'visita'})"
    return (f"{icono} {a['kickoff_bog'][11:]} {_html.escape(a['local'])} vs {_html.escape(a['visita'])}\n"
            f"    {lado} @{a['cuota']} · {a['senal_nivel']} {a['senal_pts']}/6 · {res}{extra}")


def construir_reporte(lista, hoy):
    ayer = hoy - timedelta(days=1)
    def del_dia(d):
        return sorted((a for a in lista if a["kickoff_bog"][:10] == d.isoformat()),
                      key=lambda a: a["kickoff_bog"])
    bloques = [f"📈 <b>Reporte de alertas · {hoy.strftime('%d/%m')}</b> (20:00 Bogotá)"]
    for titulo, d in (("Hoy", hoy), ("Ayer", ayer)):
        items = del_dia(d)
        bloques.append(f"<b>{titulo} ({len(items)})</b>")
        bloques += [linea_reporte(a) for a in items] or ["   (sin alertas)"]
    bloques.append("📊 <b>Acumulado</b> (lado alertado = favorito)")
    bloques += estadisticas(lista)
    bloques.append("✅ gana · ❌ no · ➖ empate (anulada) · ⏳ pendiente")
    return bloques


def _resultado(a):
    """(texto, clave) del resultado del lado alertado: gana / empata / pierde / pend."""
    if a["estado"] != "final":
        return ("Sin resultado", "pend") if a["estado"] == "sin_resultado" else ("Pendiente", "pend")
    if a["team_idx"] == "3":                                   # alerta al empate
        return ("Ganó", "gana") if a["gana_favorito"] == "Sí" else ("Perdió", "pierde")
    if a["gana_favorito"] == "Sí":
        return "Ganó", "gana"
    if a["gana_sin_empate"].startswith("Anulada"):
        return "Empató", "empata"
    return "Perdió", "pierde"


def _recortar(t, n):
    t = t or ""
    return t if len(t) <= n else t[:n - 1] + "…"


def resumen_dia(lista, hoy):
    items = sorted((a for a in lista if a["kickoff_bog"][:10] == hoy.isoformat()),
                   key=lambda a: a["kickoff_bog"])
    c = Counter(_resultado(a)[1] for a in items)
    fin = c["gana"] + c["empata"] + c["pierde"]
    return items, c, fin


def generar_reporte_png(lista, hoy, carpeta, filas_p1=16, filas_pn=32):
    """Crea 1 o mas imagenes PNG: tarjetas + graficos + tabla de detalle. Devuelve las rutas."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle, FancyBboxPatch

    VERDE, AMBAR, ROJO, GRIS = "#2E9E6B", "#E0A526", "#D64545", "#8A94A6"
    TINTA, AZUL, CLARO = "#1F2937", "#1F2A44", "#F3F5F9"
    color = {"gana": VERDE, "empata": AMBAR, "pierde": ROJO, "pend": GRIS}
    tinte = {"gana": "#D9EFE4", "empata": "#FAECC9", "pierde": "#F7D9D9", "pend": "#E3E7EE"}
    plt.rcParams["font.family"] = "DejaVu Sans"

    items, c, fin = resumen_dia(lista, hoy)
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    titulo = f"Reporte de alertas · {dias[hoy.weekday()]} {hoy.strftime('%d/%m/%Y')}"

    paginas = [items[:filas_p1]]
    resto = items[filas_p1:]
    paginas += [resto[i:i + filas_pn] for i in range(0, len(resto), filas_pn)]
    rutas = []
    ancho, alto_fila = 11.0, 0.33

    for n_pag, filas_t in enumerate(paginas, 1):
        primera = n_pag == 1
        h_tabla = alto_fila * (max(len(filas_t), 1) + 2.1)
        alturas = ([0.8, 1.25, 3.3] if primera else [0.45]) + [h_tabla]
        fig = plt.figure(figsize=(ancho, sum(alturas) + 1.0), facecolor="white")
        gs = fig.add_gridspec(len(alturas), 2, height_ratios=alturas, hspace=0.28, wspace=0.18,
                              left=0.04, right=0.96, top=1 - 0.35 / (sum(alturas) + 1.0),
                              bottom=0.45 / (sum(alturas) + 1.0))
        # ---- encabezado
        axh = fig.add_subplot(gs[0, :]); axh.axis("off")
        axh.text(0, 0.62, titulo if primera else titulo + f"  (continuación {n_pag}/{len(paginas)})",
                 fontsize=19, fontweight="bold", color=AZUL, va="center", transform=axh.transAxes)
        axh.text(0, 0.12, "Alertas de dinero (ALL Cash 60% o más) · lado alertado = favorito · hora de Bogotá",
                 fontsize=10, color=GRIS, va="center", transform=axh.transAxes)
        if primera:
            # ---- tarjetas
            axk = fig.add_subplot(gs[1, :]); axk.axis("off"); axk.set_xlim(0, 5); axk.set_ylim(0, 1)
            acierto = f"{100 * c['gana'] / fin:.0f}%" if fin else "—"
            tarjetas = [("ENVIADAS", len(items), AZUL), ("GANADAS", c["gana"], VERDE),
                        ("EMPATADAS", c["empata"], AMBAR), ("PERDIDAS", c["pierde"], ROJO),
                        ("PENDIENTES", c["pend"], GRIS)]
            for i, (nombre, valor, col) in enumerate(tarjetas):
                axk.add_patch(FancyBboxPatch((i + 0.04, 0.06), 0.92, 0.88, boxstyle="round,pad=0,rounding_size=0.06",
                                             facecolor=CLARO, edgecolor="none"))
                axk.add_patch(Rectangle((i + 0.04, 0.06), 0.035, 0.88, facecolor=col, edgecolor="none"))
                axk.text(i + 0.5, 0.60, str(valor), ha="center", va="center", fontsize=28,
                         fontweight="bold", color=col)
                axk.text(i + 0.5, 0.22, nombre, ha="center", va="center", fontsize=9.5,
                         fontweight="bold", color=TINTA)
            fuertes = [a for a in items if a.get("fuerte") == "1"]
            f_gan = sum(_resultado(a)[1] == "gana" for a in fuertes)
            txt_f = f"  ·  ★ Fuertes: {len(fuertes)} ({f_gan} ganadas)" if fuertes else ""
            axk.text(5, 1.04, f"Acierto del día (terminados): {acierto}  ·  {fin} de {len(items)} terminados{txt_f}",
                     ha="right", va="bottom", fontsize=9.5, color=TINTA)
            # ---- grafico de barras del dia
            axb = fig.add_subplot(gs[2, 0])
            cats = ["Enviadas", "Ganadas", "Empatadas", "Perdidas", "Pendientes"]
            vals = [len(items), c["gana"], c["empata"], c["pierde"], c["pend"]]
            cols = [AZUL, VERDE, AMBAR, ROJO, GRIS]
            bars = axb.bar(cats, vals, color=cols, width=0.62)
            for b, v in zip(bars, vals):
                axb.text(b.get_x() + b.get_width() / 2, v + max(vals + [1]) * 0.02, str(v), ha="center",
                         va="bottom", fontsize=11, fontweight="bold", color=TINTA)
            axb.set_ylim(0, max(vals + [1]) * 1.18)
            axb.set_title("Alertas de hoy", loc="left", fontsize=12, fontweight="bold", color=AZUL)
            for sp in ("top", "right", "left"):
                axb.spines[sp].set_visible(False)
            axb.spines["bottom"].set_color("#C9CFDA")
            axb.tick_params(axis="y", left=False, labelleft=False)
            axb.tick_params(axis="x", labelsize=9, colors=TINTA, length=0)
            # ---- acumulado por tipo (100% apilado)
            axa = fig.add_subplot(gs[2, 1])
            hist = [a for a in lista if a["estado"] == "final"]
            grupos = [("Todas", hist), ("Local", [a for a in hist if a["team_idx"] == "2"]),
                      ("Visita", [a for a in hist if a["team_idx"] == "1"]),
                      ("★ Fuertes", [a for a in hist if a.get("fuerte") == "1"])]
            grupos = [(n, g) for n, g in grupos if g]
            for i, (nombre, g) in enumerate(grupos):
                cc = Counter(_resultado(a)[1] for a in g)
                izq = 0
                for clave in ("gana", "empata", "pierde"):
                    pct = 100 * cc[clave] / len(g)
                    axa.barh(i, pct, left=izq, color=color[clave], height=0.55)
                    if pct >= 7:
                        axa.text(izq + pct / 2, i, f"{pct:.0f}%", ha="center", va="center", color="white",
                                 fontsize=10, fontweight="bold")
                    izq += pct
            axa.set_yticks(range(len(grupos)))
            axa.set_yticklabels([f"{n} ({len(g)})" for n, g in grupos], fontsize=10, color=TINTA)
            axa.invert_yaxis(); axa.set_xlim(0, 100)
            axa.set_title("Acumulado histórico (alertas de dinero)", loc="left", fontsize=12, fontweight="bold", color=AZUL)
            from matplotlib.patches import Patch
            axa.legend(handles=[Patch(color=VERDE, label="Ganó"), Patch(color=AMBAR, label="Empató"),
                                Patch(color=ROJO, label="Perdió")], loc="upper center",
                       bbox_to_anchor=(0.5, -0.02), ncol=3, frameon=False, fontsize=9)
            for sp in ("top", "right", "bottom"):
                axa.spines[sp].set_visible(False)
            axa.spines["left"].set_color("#C9CFDA")
            axa.tick_params(axis="x", bottom=False, labelbottom=False)
            axa.tick_params(axis="y", length=0)
            if not grupos:
                axa.text(0.5, 0.5, "Aún sin partidos terminados", ha="center", transform=axa.transAxes)
        # ---- tabla de detalle
        axt = fig.add_subplot(gs[-1, :]); axt.axis("off")
        cols_t = [("Hora", 0.000, 0.055), ("Partido (local vs visita)", 0.055, 0.285),
                  ("Lado alertado", 0.340, 0.245), ("Cuota", 0.585, 0.065), ("Señal", 0.650, 0.105),
                  ("Marcador", 0.755, 0.085), ("Resultado", 0.840, 0.160)]
        n = max(len(filas_t), 1)
        axt.set_xlim(0, 1); axt.set_ylim(n + 2.1, 0)
        axt.add_patch(Rectangle((0, 0), 1, 1, facecolor=AZUL, edgecolor="none"))
        for nom, x, w in cols_t:
            axt.text(x + 0.008, 0.5, nom, color="white", fontsize=9, fontweight="bold", va="center")
        for i, a in enumerate(filas_t):
            y = i + 1
            if i % 2 == 0:
                axt.add_patch(Rectangle((0, y), 1, 1, facecolor=CLARO, edgecolor="none"))
            txt_res, clave = _resultado(a)
            lado = "Empate" if a["team_idx"] == "3" else \
                f"{a['lado']} ({'local' if a['team_idx'] == '2' else 'visita'})"
            marc = a["marcador"].split()[0] if a["estado"] == "final" and a["marcador"] else "—"
            try:
                cuota = f"{float(a['cuota']):g}"
            except (TypeError, ValueError):
                cuota = "—"
            vals_t = [a["kickoff_bog"][11:], _recortar(("★ " if a.get("fuerte") == "1" else "") + f"{a['local']} vs {a['visita']}", 40),
                      _recortar(lado, 33), cuota, f"{a['senal_nivel'].capitalize()} {a['senal_pts']}/6", marc]
            for (nom, x, w), v in zip(cols_t, vals_t):
                axt.text(x + 0.008, y + 0.5, v, fontsize=8.6, color=TINTA, va="center")
            axt.add_patch(Rectangle((0.840, y + 0.12), 0.152, 0.76, facecolor=tinte[clave], edgecolor="none"))
            axt.text(0.916, y + 0.5, txt_res, fontsize=8.8, fontweight="bold", color=color[clave],
                     va="center", ha="center")
        if not filas_t:
            axt.text(0.5, 1.6, "Sin alertas enviadas hoy", ha="center", va="center", fontsize=11, color=GRIS)
        if n_pag == len(paginas):
            axt.text(0, n + 1.2, "★ = alerta fuerte (local, Cash Ratio > 2, dinero > 10.000)  ·  Ganó = el lado alertado ganó  ·  "
                                 "Empató = empate (en apuesta sin empate se anula)",
                     fontsize=7.8, color=GRIS, va="center")
            axt.text(0, n + 1.75, "Perdió = ganó el rival  ·  Pendiente = partido sin terminar o sin marcador",
                     fontsize=7.8, color=GRIS, va="center")
        ruta = os.path.join(carpeta, f"reporte_{hoy.isoformat()}_{n_pag}.png")
        fig.savefig(ruta, dpi=140, facecolor="white")
        plt.close(fig)
        rutas.append(ruta)
    return rutas


def enviar_reporte_png(rutas, lista, hoy):
    items, c, fin = resumen_dia(lista, hoy)
    acierto = f"{100 * c['gana'] / fin:.0f}%" if fin else "—"
    caption = (f"📈 <b>Reporte de alertas · {hoy.strftime('%d/%m')}</b>\n"
               f"Enviadas: <b>{len(items)}</b> · ✅ Ganadas: <b>{c['gana']}</b> · ➖ Empatadas: <b>{c['empata']}</b> · "
               f"❌ Perdidas: <b>{c['pierde']}</b> · ⏳ Pendientes: <b>{c['pend']}</b>\n"
               f"Acierto del día: <b>{acierto}</b>")
    ok = enviar_foto(rutas[0], caption)
    for r in rutas[1:]:
        time.sleep(1)
        if not enviar_foto(r, "Detalle (continuación)"):
            print("no se pudo enviar la pagina:", r)
    return ok


def reporte_diario(forzar=False):
    if not REPORTE_ACTIVO and not forzar:
        return
    ahora = datetime.now(BOG)
    hoy = ahora.date().isoformat()
    if not forzar:
        hh, mm = HORA_REPORTE.split(":")
        pasados = ahora.hour * 60 + ahora.minute - (int(hh) * 60 + int(mm))
        try:
            enviado = json.load(open(REPORTE_ESTADO)).get("fecha") == hoy
        except Exception:
            enviado = False
        if pasados < 0 or enviado or (REPORTE_VENTANA_MIN and pasados > REPORTE_VENTANA_MIN):
            return
    try:
        actualizar_resultados(sesion())
    except Exception as e:
        print("error actualizando resultados:", e)
    lista = [a for a in leer_alertas() if a["tipo"] == "dinero"]   # el reporte ya no incluye consenso
    try:
        rutas = generar_reporte_png(lista, ahora.date(), ESTADO_DIR)
        ok, n = enviar_reporte_png(rutas, lista, ahora.date()), len(rutas)
    except Exception as e:
        print("no se pudo generar el grafico, se envia el reporte en texto:", e)
        ok, n = enviar_en_partes(construir_reporte(lista, ahora.date()))
    if ok and not forzar:
        json.dump({"fecha": hoy}, open(REPORTE_ESTADO, "w"))
    print(f"Reporte: {'enviado' if ok else 'FALLO el envio'} en {n} mensaje(s)")


# ---------------- Resumen diario ----------------
def partidos_del_dia(s, dia_bog):
    """Descarga y parsea los partidos que se juegan en la fecha dia_bog (hora de Bogota).
    Un dia de Bogota puede tocar 2 fechas de Nueva York (con horario de verano), se piden ambas."""
    ahora_utc = datetime.now(timezone.utc).strftime(FMT)
    ahora_e = ahora_edt()
    fechas_ny = [dia_bog.strftime("%Y-%m-%d"), (dia_bog + timedelta(days=1)).strftime("%Y-%m-%d")]
    todas = {}
    for f in fechas_ny:
        data = pedir(s, f)
        for r in filas(data["html"], ahora_utc, ahora_e):
            todas[(r["game_id"], r["team_idx"])] = r
    rows = list(todas.values())
    enriquecer(rows)

    out = []
    for r in rows:
        try:
            ko = datetime.strptime(r["gdate_edt"], FMT).replace(tzinfo=NY).astimezone(BOG)
        except Exception:
            continue
        if ko.date() == dia_bog:
            r["_ko_bog"] = ko
            out.append(r)
    return out


def linea_resumen(r, marca=""):
    drop = a_float(r["drop_OP"])
    mov = "" if not drop else f" · {'↓' if drop > 0 else '↑'}{abs(drop):g}%"
    return (f"{r['_ko_bog'].strftime('%H:%M')} {marca}<b>{_html.escape(r['equipo_fila'])}</b> "
            f"@{r['ml_cur']}{mov} · cash {fmt(r['cash_all_pct'])}% · R {fmt(r['cash_ratio'], 2)}\n"
            f"    {_html.escape(r['team2'])} vs {_html.escape(r['team1'])} · "
            f"{_html.escape((r['liga'] or '')[:30])}")


def construir_resumen(rows, dia):
    """Devuelve una lista de bloques de texto (cada partido es un bloque)."""
    lados = ("1", "2", "3")

    def alto(r):
        return r["cash_all_pct"] != "" and r["cash_all_pct"] >= ALERTA_CASH_PCT

    orden = lambda x: x["_ko_bog"]
    cons = sorted((r for r in rows if r["team_idx"] in lados and r["consenso"] == 1), key=orden)
    ids_cons = {(r["game_id"], r["team_idx"]) for r in cons}
    dinero = sorted((r for r in rows if r["team_idx"] in lados and alto(r)
                     and (r["game_id"], r["team_idx"]) not in ids_cons), key=orden)

    bloques = [f"📋 <b>Partidos del {dia.strftime('%d/%m')}</b> · resumen de las {HORA_RESUMEN} (Bogotá)",
               f"✅ <b>CONSENSO ({len(cons)})</b>"]
    bloques += [linea_resumen(r, "💰 " if alto(r) else "") for r in cons] or ["   (ninguno)"]
    bloques.append(f"💰 <b>ALL CASH ≥ {ALERTA_CASH_PCT}% ({len(dinero)})</b> · sin consenso")
    bloques += [linea_resumen(r) for r in dinero] or ["   (ninguno)"]
    bloques.append("R = Cash Ratio · ↓ = cuota bajó desde la apertura · 💰 = también ≥ "
                   f"{ALERTA_CASH_PCT}% de cash")
    return bloques


def enviar_en_partes(bloques, limite=3800):
    """Un solo mensaje; solo se divide si pasa el limite de Telegram (4096 caracteres)."""
    partes, actual = [], ""
    for b in bloques:
        if actual and len(actual) + len(b) + 1 > limite:
            partes.append(actual)
            actual = ""
        actual += ("\n" if actual else "") + b
    if actual:
        partes.append(actual)

    ok = True
    for i, p in enumerate(partes, 1):
        if len(partes) > 1:
            p = f"{p}\n\n(parte {i}/{len(partes)})"
        ok = enviar_telegram(p) and ok
        time.sleep(1)
    return ok, len(partes)


def _hora_resumen():
    hh, mm = HORA_RESUMEN.split(":")
    return int(hh), int(mm)


def _resumen_enviado_hoy(hoy):
    try:
        return json.load(open(RESUMEN_ESTADO)).get("fecha") == hoy
    except Exception:
        return False


def resumen_diario(forzar=False):
    """Envia el resumen del dia siguiente. forzar=True lo envia ya, sin marcarlo como enviado."""
    if not RESUMEN_ACTIVO and not forzar:
        return
    ahora = datetime.now(BOG)
    hoy = ahora.date().isoformat()
    if not forzar:
        hh, mm = _hora_resumen()
        pasados = ahora.hour * 60 + ahora.minute - (hh * 60 + mm)
        if pasados < 0 or _resumen_enviado_hoy(hoy):
            return
        if RESUMEN_VENTANA_MIN and pasados > RESUMEN_VENTANA_MIN:
            return   # ya paso la ventana: si se pierde el estado, no reenviar toda la noche
    dia = ahora.date() + timedelta(days=RESUMEN_DIAS_ADELANTE)
    rows = partidos_del_dia(sesion(), dia)
    ok, n = enviar_en_partes(construir_resumen(rows, dia))
    if ok and not forzar:
        json.dump({"fecha": hoy}, open(RESUMEN_ESTADO, "w"))
    print(f"Resumen del {dia}: {'enviado' if ok else 'FALLO el envio'} en {n} mensaje(s)")


def espera_hasta_resumen():
    """Segundos hasta la hora del resumen si hoy aun no se envia (para no pasarse de hora).
    None = no aplica (ya paso la hora y se enviara en la proxima captura, o esta desactivado)."""
    if not RESUMEN_ACTIVO:
        return None
    ahora = datetime.now(BOG)
    hh, mm = _hora_resumen()
    objetivo = ahora.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if _resumen_enviado_hoy(ahora.date().isoformat()):
        objetivo += timedelta(days=1)
    if objetivo <= ahora:
        return None
    return (objetivo - ahora).total_seconds()


# ---------------- Captura ----------------
def capturar():
    ahora_utc = datetime.now(timezone.utc).strftime(FMT)
    ahora_e = ahora_edt()
    s = sesion()
    todas = {}
    for f in fechas_edt():
        data = pedir(s, f)
        html = data["html"]
        diagnostico(data, html, f)
        for r in filas(html, ahora_utc, ahora_e):
            todas[(r["game_id"], r["team_idx"])] = r   # evita duplicados entre dias
    rows = list(todas.values())
    enriquecer(rows)   # lado con mas dinero, ventaja de cash, consenso final y puntaje

    a_guardar = [r for r in rows if r["consenso"] == 1 or not SOLO_CONSENSO]
    if GUARDAR_CSV:
        nuevo = not os.path.exists(SALIDA)
        with open(SALIDA, "a", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=CAMPOS, extrasaction="ignore")
            if nuevo:
                w.writeheader()
            w.writerows(a_guardar)

    try:
        alertar(rows)
    except Exception as e:
        print("error en alertas:", e)
    try:
        actualizar_resultados(s)
    except Exception as e:
        print("error actualizando resultados:", e)

    cons = [r for r in rows if r["consenso"] == 1 and r["prepartido"] == 1]
    dinero = [r for r in rows if r["prepartido"] == 1 and r["cash_all_pct"] != ""
              and r["cash_all_pct"] >= ALERTA_CASH_PCT]
    ligas = Counter(r["liga"] for r in rows if r["team_idx"] == "1")
    print(ahora_utc, "| partidos:", len({r["game_id"] for r in rows}),
          "| ligas:", len(ligas), "| filas guardadas:", len(a_guardar),
          "| consenso prepartido:", len(cons),
          f"| lados con >={ALERTA_CASH_PCT}% cash prepartido:", len(dinero))
    resumen_consenso(cons)


def resumen_consenso(cons):
    """Lista los partidos con consenso y explica si ya entran en la ventana de alerta."""
    for r in sorted(cons, key=lambda x: x["min_para"] if x["min_para"] != "" else 10**9):
        m = r["min_para"]
        if m == "":
            estado = "sin hora"
        elif m > VENTANA_MIN:
            estado = f"espera: alerta cuando falten {VENTANA_MIN} min"
        elif r["puntaje"] < MIN_SCORE:
            estado = f"descartado: puntaje {r['puntaje']} < {MIN_SCORE}"
        elif (a_float(r["ml_cur"]) or 0) < CUOTA_MIN:
            estado = f"descartado: cuota {r['ml_cur']} < {CUOTA_MIN}"
        elif r["team_idx"] == "3" and not ALERTAR_EMPATE:
            estado = "descartado: empate desactivado"
        else:
            estado = "EN VENTANA: se alerta en esta captura"
        print(f"   - {r['liga']} | {r['team2']} vs {r['team1']} | lado: {r['equipo_fila']} "
              f"@ {r['ml_cur']} | empieza en {m} min | puntaje {r['puntaje']} | {estado}")


if __name__ == "__main__":
    modo = sys.argv[1] if len(sys.argv) > 1 else ""
    if modo == "test":
        print("OK" if enviar_telegram("✅ Prueba del bot Zcode") else "FALLO")
        if TG_CHAT_DINERO:
            print("Grupo dinero:", "OK" if enviar_telegram("✅ Prueba del bot Zcode (grupo de alertas de dinero)",
                                                           TG_CHAT_DINERO) else "FALLO")
    elif modo == "resumen":
        resumen_diario(forzar=True)      # envia el resumen ya, para probarlo
    elif modo == "reporte":
        reporte_diario(forzar=True)      # actualiza resultados y envia el reporte ya
    elif modo == "loop":
        fallos = 0
        while True:
            try:
                capturar()
                fallos = 0
            except Exception as e:
                fallos += 1
                print("error:", e)
                if fallos == 3:
                    enviar_telegram(f"⚠️ Captura Zcode falla {fallos} veces seguidas: {e}")
            try:
                resumen_diario()
                reporte_diario()
            except Exception as e:
                print("error en resumen/reporte:", e)
            espera = INTERVALO
            s = espera_hasta_resumen()
            if s is not None and s < INTERVALO:
                espera = s + 1               # despierta justo a la hora del resumen
            time.sleep(espera)
    else:
        capturar()
        try:
            resumen_diario()
        except Exception as e:
            print("error en resumen:", e)
        try:
            reporte_diario()
        except Exception as e:
            print("error en reporte:", e)
