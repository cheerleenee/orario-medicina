"""
Calendario iscrizioni ai tirocini (pagina del corso "calendario-iscrizioni-ai-tirocini").

Dalla pagina si ricavano:
- per ogni tirocinio: anno di corso, durata, data e ora di apertura delle iscrizioni,
  primo e ultimo periodo in cui si può svolgere;
- i periodi di sospensione dei tirocini ("dal gg/mm/aaaa al gg/mm/aaaa").
Le tabelle sono lette per intestazione di colonna, così l'ordine delle colonne non conta.
"""
import datetime as dt
import hashlib
import html
import re

URL_RELATIVO = "/calendario-iscrizioni-ai-tirocini"
COLONNE = {  # parola chiave nell'intestazione -> campo
    "tirocinio": "nome", "anno di corso": "anno", "durata": "durata",
    "data apertura": "apertura", "orario apertura": "ora", "inizio 1": "primo",
    "inizio ultimo": "inizio_ultimo", "fine ultimo": "fine_ultimo",
}


def _get(url):
    import orario
    return orario.richiesta(url)


def _testo(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _data(s):
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s or "")
    return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None


def analizza(pagina):
    """Restituisce (tirocini, sospensioni)."""
    main = re.search(r"<main\b.*?</main>", pagina, re.S | re.I)
    pagina = main.group(0) if main else pagina
    tirocini, sezione = [], ""
    # ogni tabella è preceduta dal titolo della sezione (h2) che indica a chi si riferisce
    for m in re.finditer(r"(?:<h2[^>]*>(?P<tit>.*?)</h2>)|(?P<tab><table\b.*?</table>)", pagina, re.S | re.I):
        if m.group("tit") is not None:
            sezione = _testo(m.group("tit"))
            continue
        righe = [[_testo(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S)]
                 for r in re.findall(r"<tr\b.*?</tr>", m.group("tab"), re.S | re.I)]
        righe = [r for r in righe if any(r)]
        if len(righe) < 2:
            continue
        intest = [h.lower() for h in righe[0]]
        mappa = {}
        for i, h in enumerate(intest):
            for chiave, campo in COLONNE.items():
                if chiave in h and campo not in mappa:
                    mappa[campo] = i
        if "nome" not in mappa or "anno" not in mappa:
            continue
        for r in righe[1:]:
            v = {campo: (r[i] if i < len(r) else "") for campo, i in mappa.items()}
            if not v["nome"]:
                continue
            ap = _data(v.get("apertura"))
            ora = re.search(r"(\d{1,2})[:.](\d{2})", v.get("ora", ""))
            tirocini.append({
                "nome": re.sub(r"\s+", " ", v["nome"]).strip(),
                "anno": re.sub(r"\D", "", v["anno"])[:1],
                "durata": v.get("durata", ""),
                "apertura": ap.isoformat() if ap else "",
                "ora": f"{int(ora.group(1)):02d}:{ora.group(2)}" if (ap and ora) else "",
                "nota": "" if ap else (v.get("apertura") or v.get("ora") or ""),
                "primo": (_data(v.get("primo")) or "") and _data(v.get("primo")).isoformat(),
                "inizio_ultimo": (_data(v.get("inizio_ultimo")) or "") and _data(v.get("inizio_ultimo")).isoformat(),
                "fine_ultimo": (_data(v.get("fine_ultimo")) or "") and _data(v.get("fine_ultimo")).isoformat(),
                "sezione": sezione,
            })
    testo = _testo(pagina)
    sospensioni = []
    for a, b in re.findall(r"dal\s+(\d{1,2}/\d{1,2}/\d{4})\s+al\s+(\d{1,2}/\d{1,2}/\d{4})", testo, re.I):
        da, al = _data(a), _data(b)
        if da and al and {"dal": da.isoformat(), "al": al.isoformat()} not in sospensioni:
            sospensioni.append({"dal": da.isoformat(), "al": al.isoformat()})
    return tirocini, sospensioni


def scarica(corso_url, log=print):
    base = corso_url.rsplit("/orario-lezioni", 1)[0]
    url = base + URL_RELATIVO
    tirocini, sospensioni = analizza(_get(url))
    if not tirocini:
        raise RuntimeError("nessun tirocinio trovato: la pagina potrebbe essere cambiata")
    log(f"tirocini: {len(tirocini)} righe, {sum(1 for t in tirocini if t['apertura'])} con data di apertura, "
        f"{len(sospensioni)} periodi di sospensione")
    return {"tirocini": tirocini, "sospensioni": sospensioni, "link": url}


def fmt(d):
    return dt.date.fromisoformat(d).strftime("%d/%m/%Y") if d else ""


def eventi_ics(dati, anno, esc, piega):
    """Aperture delle iscrizioni (con promemoria) e sospensioni, per un anno di corso."""
    if not dati:
        return ""
    adesso = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    righe = []
    propri = [t for t in dati["tirocini"] if t["anno"] == str(anno) and t["apertura"]]
    for t in propri:
        d = dt.date.fromisoformat(t["apertura"])
        uid = hashlib.sha1(f"tirocinio|{t['nome']}|{t['anno']}|{t['apertura']}".encode()).hexdigest()
        titolo = f"🩺 Apertura iscrizioni tirocinio: {t['nome'].title()}"
        desc = (f"Iscrizioni dalle {t['ora'] or '—'} del {fmt(t['apertura'])} su Studenti Online (Tirocinio Medicina).\n"
                f"Durata: {t['durata']} settimane. Primo periodo dal {fmt(t['primo'])}; "
                f"ultimo periodo dal {fmt(t['inizio_ultimo'])} al {fmt(t['fine_ultimo'])}.\n{dati['link']}")
        if t["ora"]:
            h, m = map(int, t["ora"].split(":"))
            inizio = dt.datetime(d.year, d.month, d.day, h, m)
            fine = inizio + dt.timedelta(minutes=30)
            tempi = [f"DTSTART;TZID=Europe/Rome:{inizio:%Y%m%dT%H%M%S}", f"DTEND;TZID=Europe/Rome:{fine:%Y%m%dT%H%M%S}"]
            allarmi = ["-P1D", "-PT15M"]
        else:
            tempi = [f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + dt.timedelta(days=1):%Y%m%d}"]
            allarmi = ["-PT15H"]
        righe += ["BEGIN:VEVENT", f"UID:{uid}@orario-unibo", f"DTSTAMP:{adesso}", *tempi,
                  f"SUMMARY:{esc(titolo)}", f"DESCRIPTION:{esc(desc)}", f"URL:{dati['link']}", "CATEGORIES:Tirocinio"]
        for a in allarmi:
            righe += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(titolo)}", f"TRIGGER:{a}", "END:VALARM"]
        righe.append("END:VEVENT")
    # le sospensioni interessano solo gli anni che hanno tirocini
    if any(t["anno"] == str(anno) for t in dati["tirocini"]):
        for s in dati["sospensioni"]:
            da, al = dt.date.fromisoformat(s["dal"]), dt.date.fromisoformat(s["al"])
            uid = hashlib.sha1(f"sospensione|{s['dal']}|{s['al']}".encode()).hexdigest()
            righe += ["BEGIN:VEVENT", f"UID:{uid}@orario-unibo", f"DTSTAMP:{adesso}",
                      f"DTSTART;VALUE=DATE:{da:%Y%m%d}", f"DTEND;VALUE=DATE:{al + dt.timedelta(days=1):%Y%m%d}",
                      f"SUMMARY:{esc('Tirocini sospesi')}",
                      f"DESCRIPTION:{esc('Periodo di sospensione dei tirocini: non si svolgono attività di tirocinio. ' + dati['link'])}",
                      "TRANSP:TRANSPARENT", "CATEGORIES:Tirocinio", "END:VEVENT"]
    return "".join(piega(r) + "\r\n" for r in righe)


def eventi_json(dati, anno):
    if not dati:
        return []
    ev = []
    for t in dati["tirocini"]:
        if t["anno"] != str(anno) or not t["apertura"]:
            continue
        props = {"tirocinio": True, "completo": f"Durata {t['durata']} settimane · primo periodo dal {fmt(t['primo'])} · "
                 f"ultimo dal {fmt(t['inizio_ultimo'])} al {fmt(t['fine_ultimo'])}",
                 "luogo": "Studenti Online → Tirocinio Medicina", "aula": "", "docente": "", "note": "",
                 "link": dati["link"]}
        if t["ora"]:
            ini = dt.datetime.fromisoformat(f"{t['apertura']}T{t['ora']}:00")
            ev.append({"title": f"🩺 Iscrizioni tirocinio: {t['nome'].title()}", "start": ini.isoformat(),
                       "end": (ini + dt.timedelta(minutes=30)).isoformat(),
                       "classNames": ["tirocinio"], "extendedProps": props})
        else:
            ev.append({"title": f"🩺 Iscrizioni tirocinio: {t['nome'].title()}", "start": t["apertura"], "allDay": True,
                       "classNames": ["tirocinio"], "extendedProps": props})
    if any(t["anno"] == str(anno) for t in dati["tirocini"]):
        for s in dati["sospensioni"]:
            fine = (dt.date.fromisoformat(s["al"]) + dt.timedelta(days=1)).isoformat()
            ev.append({"title": "Tirocini sospesi", "start": s["dal"], "end": fine, "allDay": True,
                       "classNames": ["sospensione"], "display": "background",
                       "extendedProps": {"sospensione": True}})
    return ev
