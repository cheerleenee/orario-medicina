"""
Scadenze amministrative (tasse, ISEE, ...).

- Le scadenze "ufficiali" del sito stanno in scadenze.json (titoli chiari, modificabili da GitHub).
- Inoltre si leggono le pagine indicate in "fonti" e si raccolgono le frasi con una data futura
  (es. "entro il 18 dicembre 2026") che NON corrispondono a nessuna scadenza in elenco:
  vengono mostrate sul sito come "da verificare", così le date nuove non sfuggono.
"""
import datetime as dt
import html
import json
import os
import re
import urllib.request

MESI = "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split()
RE_DATA = re.compile(r"\b(\d{1,2})\s+(" + "|".join(MESI) + r")\s+(20\d\d)\b", re.I)
PAROLE_SCADENZA = re.compile(r"\b(entro|fino al|scadenz|termine|dal\b.*\bal\b)", re.I)
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scadenze.json")


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (orario-ics)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def testo_pagina(pagina):
    m = re.search(r"<main\b.*?</main>", pagina, re.S | re.I)
    s = m.group(0) if m else pagina
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"</(p|li|h\d|div|tr|td|th)>|<br\s*/?>", "\n", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    righe = (re.sub(r"[ \t\xa0]+", " ", r).strip() for r in s.split("\n"))
    return "\n".join(r for r in righe if r)


def _sezione(testo, da=None, a=None, occorrenza=1):
    if da:
        pos = -1
        for _ in range(max(1, occorrenza)):
            pos = testo.find(da, pos + 1)
            if pos < 0:
                return ""  # pagina cambiata: meglio niente che la sezione sbagliata
        testo = testo[pos:]
    if a and a in testo:
        testo = testo[: testo.find(a)]
    return testo


def frasi_con_date(testo, oggi):
    trovate = []
    for frase in re.split(r"\n|(?<=[.;])\s+", testo):
        if not PAROLE_SCADENZA.search(frase) or re.search(r"\btra l['’]", frase, re.I):
            continue
        for g, m, a in RE_DATA.findall(frase):
            d = dt.date(int(a), MESI.index(m.lower()) + 1, int(g))
            if d >= oggi:
                trovate.append((d, frase.strip()))
    return trovate


def carica():
    with open(FILE, encoding="utf-8") as f:
        return json.load(f)


def raccogli(oggi=None, log=print):
    """Restituisce (scadenze in elenco, segnalazioni da verificare, errori)."""
    oggi = oggi or dt.date.today()
    conf = carica()
    scadenze = sorted(conf.get("scadenze", []), key=lambda s: (s["data"], s.get("ora", "")))
    note = {dt.date.fromisoformat(s["data"]) for s in scadenze}
    segnalazioni, errori, viste = [], [], set()
    for fonte in conf.get("fonti", []):
        try:
            testo = testo_pagina(_get(fonte["url"]))
        except Exception as e:  # noqa: BLE001
            errori.append(f"{fonte.get('nome', fonte['url'])}: {e}")
            continue
        sez = _sezione(testo, fonte.get("da"), fonte.get("a"), fonte.get("occorrenza", 1))
        if not sez:
            errori.append(f"{fonte.get('nome')}: la pagina è cambiata, sezione non trovata")
            continue
        for d, frase in frasi_con_date(sez, oggi):
            if d in note or (d, frase) in viste:
                continue
            viste.add((d, frase))
            segnalazioni.append({"data": d.isoformat(), "frase": frase,
                                 "fonte": fonte.get("nome", ""), "link": fonte["url"]})
    segnalazioni.sort(key=lambda s: s["data"])
    log(f"scadenze in elenco: {len(scadenze)}, date nuove da verificare: {len(segnalazioni)}")
    return scadenze, segnalazioni, errori


def eventi_ics(scadenze, esc, piega):
    """Eventi di un'intera giornata per le scadenze (con promemoria il giorno prima)."""
    import hashlib
    adesso = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    righe = []
    for s in scadenze:
        d = dt.date.fromisoformat(s["data"])
        uid = hashlib.sha1(f"scadenza|{s['data']}|{s['titolo']}".encode()).hexdigest()
        titolo = f"⚠ {s['titolo']}" + (f" (entro le {s['ora']})" if s.get("ora") else "")
        desc = s.get("dettaglio", "") + (f"\n{s['link']}" if s.get("link") else "")
        righe += [
            "BEGIN:VEVENT", f"UID:{uid}@orario-unibo", f"DTSTAMP:{adesso}",
            f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + dt.timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{esc(titolo)}", f"DESCRIPTION:{esc(desc)}", "CATEGORIES:Scadenza",
            "TRANSP:TRANSPARENT",
            "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(titolo)}", "TRIGGER:-PT15H", "END:VALARM",
            "END:VEVENT",
        ]
        if s.get("link"):
            righe.insert(-1, f"URL:{s['link']}")
    return "".join(piega(r) + "\r\n" for r in righe)
