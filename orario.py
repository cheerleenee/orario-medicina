#!/usr/bin/env python3
"""
Feed .ics dell'orario lezioni UniBo (Medicina e Chirurgia) filtrato per canale.

- Scarica l'orario mese per mese dal servizio JSON della pagina orario-lezioni
- Tiene solo le lezioni del canale scelto (default A-K) + quelle senza canale
- Scrive un file .ics per ogni anno di corso in /data
- Lo serve via HTTP (porta 8080 nel container) e lo rigenera agli orari impostati

Configurazione tramite variabili d'ambiente (vedi docker-compose.yml).
Solo libreria standard Python.
"""
import datetime as dt
import hashlib
import http.server
import json
import os
import re
import socketserver
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Rome")

CORSO_URL = os.environ.get(
    "CORSO_URL", "https://corsi.unibo.it/magistralecu/MedicinaChirurgia/orario-lezioni"
).rstrip("/")
ANNI = [a.strip() for a in os.environ.get("ANNI", "4").split(",") if a.strip()]
CURRICULA = os.environ.get("CURRICULA", "")
CANALE = os.environ.get("CANALE", "AK").upper().replace("-", "").replace("/", "")
# Frazionamenti da tenere (es. "A" oppure "A,C"); vuoto = tutti
FRAZIONAMENTI = {f.strip().upper() for f in os.environ.get("FRAZIONAMENTI", "").split(",") if f.strip()}
ORARI = [o.strip() for o in os.environ.get("ORARI_AGGIORNAMENTO", "07:00,19:00").split(",") if o.strip()]
DATA_INIZIO = os.environ.get("DATA_INIZIO", "")  # YYYY-MM-DD, vuoto = 1 settembre dell'anno accademico
DATA_FINE = os.environ.get("DATA_FINE", "")      # YYYY-MM-DD, vuoto = 31 agosto successivo
OUT_DIR = os.environ.get("OUT_DIR", "/data")
PORTA = int(os.environ.get("PORTA", "8080"))

CANALI_NOTI = {"AK", "LZ"}

stato = {"ultimo_aggiornamento": None, "esito": "mai eseguito", "conteggi": {}}


def log(msg):
    print(f"[{dt.datetime.now(TZ):%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------- download

def intervallo_date():
    oggi = dt.date.today()
    if DATA_INIZIO:
        inizio = dt.date.fromisoformat(DATA_INIZIO)
    else:
        anno = oggi.year if oggi.month >= 9 else oggi.year - 1
        inizio = dt.date(anno, 9, 1)
    fine = dt.date.fromisoformat(DATA_FINE) if DATA_FINE else dt.date(inizio.year + 1, 8, 31)
    return inizio, fine


def blocchi_mensili(inizio, fine):
    d = inizio
    while d <= fine:
        prossimo = (d.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        yield d, min(prossimo - dt.timedelta(days=1), fine)
        d = prossimo


# Il server dell'università rifiuta le connessioni se le richieste sono troppo fitte:
# tra una richiesta e l'altra si aspetta PAUSA secondi, e in caso di errore si riprova
# con attese crescenti.
PAUSA = float(os.environ.get("PAUSA_RICHIESTE", "1.5"))
ATTESE = (10, 30, 90)
MAX_FALLITE_DI_FILA = 2  # dopo tante richieste fallite di fila il server è considerato irraggiungibile
_ultima = [0.0]
_stato_rete = {"fallite_di_fila": 0, "bloccato": False}


class ServerIrraggiungibile(RuntimeError):
    """Il server rifiuta le connessioni in modo continuato: inutile insistere in questo giro."""


def sblocca_rete():
    """Consente un ultimo tentativo dopo un blocco (secondo giro sugli anni falliti):
    basta un'altra richiesta fallita per fermarsi di nuovo."""
    _stato_rete.update(fallite_di_fila=MAX_FALLITE_DI_FILA - 1, bloccato=False)


def richiesta(url, assenza_ok=False):
    """GET gentile verso i siti UniBo. Restituisce il testo; None se assenza_ok e la pagina non c'è."""
    if _stato_rete["bloccato"]:
        raise ServerIrraggiungibile(f"{url}: salto, il server non risponde in questo giro")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (orario-ics; aggiornamento 2 volte al giorno)"})
    for tentativo in range(len(ATTESE) + 1):
        attesa = _ultima[0] + PAUSA - time.time()
        if attesa > 0:
            time.sleep(attesa)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                testo = r.read().decode("utf-8", "replace")
            _stato_rete["fallite_di_fila"] = 0
            return testo
        except urllib.error.HTTPError as e:
            if assenza_ok and e.code in (404, 500):
                _stato_rete["fallite_di_fila"] = 0
                return None
            errore = e
        except Exception as e:  # noqa: BLE001  (connessione rifiutata, timeout, ...)
            errore = e
        finally:
            _ultima[0] = time.time()
        if tentativo < len(ATTESE):
            log(f"richiesta non riuscita ({errore}), riprovo tra {ATTESE[tentativo]} s")
            time.sleep(ATTESE[tentativo])
    _stato_rete["fallite_di_fila"] += 1
    if _stato_rete["fallite_di_fila"] >= MAX_FALLITE_DI_FILA:
        _stato_rete["bloccato"] = True
        log(f"{MAX_FALLITE_DI_FILA} richieste fallite di fila: il server non risponde, salto le altre richieste")
    raise RuntimeError(f"{url}: {errore}")


def scarica(anno, start, end):
    qs = urllib.parse.urlencode(
        {"anno": anno, "curricula": CURRICULA, "start": start.isoformat(), "end": end.isoformat()}
    )
    return json.loads(richiesta(f"{CORSO_URL}/@@orario_reale_json?{qs}"))

# ---------------------------------------------------------------- filtro

def canale_di(lez):
    """Restituisce 'AK', 'LZ' oppure None (lezione comune a tutti)."""
    cod = lez.get("cod_sdoppiamento") or ""
    if "--" in cod:
        # forme viste: "AK", "A-K", "A-K ", "LZ A", "LZA", "AK C" (canale + eventuale gruppo)
        c = re.sub(r"[^A-Z]", "", cod.rsplit("--", 1)[1].upper())[:2]
        if c in CANALI_NOTI:
            return c
    titolo = (lez.get("title") or "").upper()
    m = re.search(r"\((A-?K|L-?Z)\)", titolo)
    return m.group(1).replace("-", "") if m else None


def frazionamento_di(lez):
    m = re.search(r"Frazionamento\s+([A-Z])", lez.get("title") or "", re.I)
    return m.group(1).upper() if m else None


def da_tenere(lez):
    c = canale_di(lez)
    if c is not None and c != CANALE:
        return False
    if FRAZIONAMENTI:
        f = frazionamento_di(lez)
        if f is not None and f not in FRAZIONAMENTI:
            return False
    return True


# ---------------------------------------------------------------- ics

VTIMEZONE = """BEGIN:VTIMEZONE
TZID:Europe/Rome
BEGIN:DAYLIGHT
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
TZNAME:CEST
DTSTART:19700329T020000
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU
END:DAYLIGHT
BEGIN:STANDARD
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
TZNAME:CET
DTSTART:19701025T030000
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU
END:STANDARD
END:VTIMEZONE"""


def esc(s):
    return (str(s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def piega(riga):
    """Spezza le righe a 75 ottetti come richiesto da RFC 5545."""
    b = riga.encode("utf-8")
    if len(b) <= 75:
        return riga
    parti, cur, lim = [], b"", 75
    for ch in riga:
        cb = ch.encode("utf-8")
        if len(cur) + len(cb) > lim:
            parti.append(cur.decode("utf-8"))
            cur, lim = b"", 74
        cur += cb
    parti.append(cur.decode("utf-8"))
    return "\r\n ".join(parti)


def titolo_breve(lez):
    parti = [p.strip() for p in (lez.get("title") or "").split(" / ")]
    # Il secondo pezzo è il modulo (es. "ENDOCRINOLOGIA"); il primo il corso integrato
    nome = parti[1] if len(parti) > 1 else parti[0]
    f = frazionamento_di(lez)
    return bel_nome(nome) + (f" (fraz. {f})" if f else "")


PICCOLE = {"E", "ED", "DI", "DEL", "DELLA", "DELLE", "DEGLI", "DEI", "IN", "NEL", "NELLA", "CON", "PER",
           "A", "AL", "ALLA", "DA", "DALLA", "LA", "IL", "LE", "LO", "GLI", "TRA", "SU"}


def bel_nome(nome):
    """'PATOLOGIA E FISIOPATOLOGIA' -> 'Patologia e Fisiopatologia'."""
    parole = [w.lower() if i and w.upper() in PICCOLE else w[:1].upper() + w[1:].lower()
              for i, w in enumerate(nome.split())]
    return re.sub(r"\b(Dell|Nell|All|Dall|Sull)'(\w)", lambda m: m.group(1).lower() + "'" + m.group(2).upper(),
                  " ".join(parole))


def evento(lez, adesso):
    inizio = dt.datetime.fromisoformat(lez["start"])
    fine = dt.datetime.fromisoformat(lez["end"])
    aule = lez.get("aule") or []
    luogo = "; ".join(
        ", ".join(x for x in (a.get("des_risorsa"), a.get("des_ubicazione"), a.get("des_indirizzo")) if x)
        for a in aule
    )
    desc = [lez.get("title") or ""]
    if lez.get("docente"):
        desc.append(f"Docente: {lez['docente']}")
    if lez.get("cfu"):
        desc.append(f"CFU: {lez['cfu']}")
    if lez.get("note"):
        desc.append(f"Note: {lez['note']}")
    if lez.get("teams"):
        desc.append(f"Teams: {lez['teams']}")
    if lez.get("teledidattica"):
        desc.append("Teledidattica")
    base = f"{lez.get('extCode') or lez.get('cod_sdoppiamento')}|{lez['start']}"
    uid = hashlib.sha1(base.encode()).hexdigest() + "@orario-unibo"
    righe = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{adesso}",
        f"DTSTART;TZID=Europe/Rome:{inizio:%Y%m%dT%H%M%S}",
        f"DTEND;TZID=Europe/Rome:{fine:%Y%m%dT%H%M%S}",
        f"SUMMARY:{esc(titolo_breve(lez))}",
        f"DESCRIPTION:{esc(chr(10).join(desc))}",
    ]
    if luogo:
        righe.append(f"LOCATION:{esc(luogo)}")
    righe.append("END:VEVENT")
    return righe


def genera_ics(anno, lezioni):
    adesso = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    righe = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//orario-unibo-ics//IT",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:Medicina {anno}° anno - canale {CANALE[0]}-{CANALE[1]}",
        "X-WR-TIMEZONE:Europe/Rome",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
        "X-PUBLISHED-TTL:PT6H",
        VTIMEZONE,
    ]
    for lez in sorted(lezioni, key=lambda x: x["start"]):
        righe.extend(evento(lez, adesso))
    righe.append("END:VCALENDAR")
    testo = "\r\n".join(piega(r) for blocco in righe for r in blocco.split("\n"))
    return testo + "\r\n"


def nome_file(anno):
    return f"medicina-anno{anno}-{CANALE.lower()}.ics"


def aggiorna():
    inizio, fine = intervallo_date()
    conteggi = {}
    os.makedirs(OUT_DIR, exist_ok=True)
    try:
        for anno in ANNI:
            tutte, viste = [], set()
            for a, b in blocchi_mensili(inizio, fine):
                for lez in scarica(anno, a, b):
                    chiave = (lez.get("extCode"), lez.get("start"))
                    if chiave in viste:
                        continue
                    viste.add(chiave)
                    tutte.append(lez)
            tenute = [l for l in tutte if da_tenere(l)]
            if not tutte:
                raise RuntimeError(f"anno {anno}: nessuna lezione ricevuta, file precedente mantenuto")
            path = os.path.join(OUT_DIR, nome_file(anno))
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(genera_ics(anno, tenute))
            os.replace(tmp, path)  # sostituzione atomica: mai un file a metà
            conteggi[anno] = (len(tenute), len(tutte))
            log(f"anno {anno}: {len(tenute)} lezioni tenute su {len(tutte)} ({inizio} → {fine})")
        stato["esito"] = "ok"
    except Exception as e:  # noqa: BLE001
        stato["esito"] = f"errore: {e}"
        log(stato["esito"])
    stato["ultimo_aggiornamento"] = dt.datetime.now(TZ).strftime("%d/%m/%Y %H:%M")
    stato["conteggi"].update(conteggi)


def prossima_esecuzione():
    adesso = dt.datetime.now(TZ)
    candidati = []
    for o in ORARI:
        h, m = map(int, o.split(":"))
        t = adesso.replace(hour=h, minute=m, second=0, microsecond=0)
        if t <= adesso:
            t += dt.timedelta(days=1)
        candidati.append(t)
    return min(candidati)


def ciclo():
    aggiorna()
    while True:
        t = prossima_esecuzione()
        log(f"prossimo aggiornamento: {t:%d/%m %H:%M}")
        time.sleep(max(1, (t - dt.datetime.now(TZ)).total_seconds()))
        aggiorna()


# ---------------------------------------------------------------- http

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=OUT_DIR, **kw)

    def guess_type(self, path):
        return "text/calendar; charset=utf-8" if str(path).endswith(".ics") else super().guess_type(path)

    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/index.html"):
            host = self.headers.get("Host", "")
            righe = "".join(
                f"<li><a href='/{nome_file(a)}'>{a}° anno</a> &mdash; <code>http://{host}/{nome_file(a)}</code>"
                f" ({stato['conteggi'].get(a, ('?', '?'))[0]} lezioni)</li>"
                for a in ANNI
            )
            html = (
                "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
                "<title>Orario Medicina</title><body style='font-family:sans-serif;max-width:40em;margin:2em auto'>"
                f"<h2>Orario Medicina &ndash; canale {CANALE[0]}-{CANALE[1]}</h2><ul>{righe}</ul>"
                f"<p>Ultimo aggiornamento: {stato['ultimo_aggiornamento'] or '-'} &middot; esito: {stato['esito']}</p>"
                f"<p>Aggiornamenti automatici alle {', '.join(ORARI)}. "
                "<a href='/aggiorna'>Aggiorna ora</a></p>"
            ).encode("utf-8")
            self._rispondi(html, "text/html; charset=utf-8")
        elif self.path.split("?")[0] == "/aggiorna":
            aggiorna()
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()
        else:
            super().do_GET()

    def _rispondi(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    log(f"avvio: anni={ANNI} canale={CANALE} frazionamenti={sorted(FRAZIONAMENTI) or 'tutti'} orari={ORARI}")
    threading.Thread(target=ciclo, daemon=True).start()
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer(("", PORTA), Handler) as srv:
        srv.serve_forever()


if __name__ == "__main__":
    main()
