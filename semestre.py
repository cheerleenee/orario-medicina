"""
Semestre aperto (o "semestre filtro") del 1° anno: lezioni ed esami.

Le lezioni non sono nel servizio orari del corso: stanno nella pagina "il-semestre-aperto-come-si-svolge",
divise per settimana (titolo "Lezioni dal … al … 2026") e, in ogni settimana, in una tabella per aula:
  riga 1: "AULA Nuove Patologie (in presenza e online)"
  riga 2: "settimana 1 | 31-ago | 01-set | …"   (date dei giorni)
  riga 3: "Orario | Lunedì | Martedì | …"
  righe successive: fascia oraria ("9-10", "11:30-12:30") e lezioni, con rowspan/colspan.
Gli esami sono nel testo: "primo appello il 10 dicembre 2026; secondo appello il 11 gennaio 2027".

Si producono un calendario "online" (in ogni settimana la tabella marcata "online") e uno per aula.
"""
import datetime as dt
import hashlib
import html
import re

URL_RELATIVO = "/il-semestre-aperto-come-si-svolge"
MESI = "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split()
MESI_BREVI = {m[:3]: i for i, m in enumerate(MESI, 1)}
DA_SALTARE = re.compile(r"^(pausa|)$", re.I)


def _get(url):
    import orario
    return orario.richiesta(url)


def _testo(s):
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s)).replace("\xa0", " ")).strip()


def _righe(s):
    """Testo di una cella conservando gli a capo (<br>): alcune celle contengono due lezioni."""
    s = re.sub(r"<br\s*/?>|</p>", "\n", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s)).replace("\xa0", " ")
    return "\n".join(r for r in (re.sub(r"[ \t]+", " ", x).strip() for x in s.split("\n")) if r)


def _attr(attrs, nome):
    m = re.search(rf'{nome}\s*=\s*"?(\d+)', attrs or "", re.I)
    return int(m.group(1)) if m else 1


def griglia(tabella):
    """Espande rowspan/colspan: lista di righe; ogni cella è (testo, è_origine, righe_coperte)."""
    righe = re.findall(r"<tr\b[^>]*>(.*?)</tr>", tabella, re.S | re.I)
    occupate = {}  # (riga, colonna) -> (testo, riga di origine)
    out = []
    for r, contenuto in enumerate(righe):
        c = 0
        riga = {}
        for m in re.finditer(r"<t([dh])([^>]*)>(.*?)</t\1>", contenuto, re.S | re.I):
            while (r, c) in occupate:
                riga[c] = occupate[(r, c)]
                c += 1
            testo, rs, cs = _righe(m.group(3)), _attr(m.group(2), "rowspan"), _attr(m.group(2), "colspan")
            for dr in range(rs):
                for dc in range(cs):
                    val = (testo, dr == 0 and dc == 0, rs, cs)
                    occupate[(r + dr, c + dc)] = val
                    if dr == 0:
                        riga[c + dc] = val
            c += cs
        while (r, c) in occupate:  # celle coperte in fondo alla riga
            riga[c] = occupate[(r, c)]
            c += 1
        out.append([riga.get(i, ("", False, 1, 1)) for i in range(max(riga) + 1 if riga else 0)])
    return out


def _fascia(s):
    """'9-10' -> (09:00, 10:00); '11:30-12:30' -> (11:30, 12:30)."""
    m = re.match(r"\s*(\d{1,2})(?:[:.](\d{2}))?\s*-\s*(\d{1,2})(?:[:.](\d{2}))?", s or "")
    if not m:
        return None
    return dt.time(int(m.group(1)), int(m.group(2) or 0)), dt.time(int(m.group(3)), int(m.group(4) or 0))


def _giorno(s, anno):
    m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})", s or "")  # variante "21/10/2026*"
    if m:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    m = re.match(r"\s*(\d{1,2})[-/ ]([a-zA-Z]{3})", s or "")
    if not m or m.group(2).lower() not in MESI_BREVI:
        return None
    return dt.date(anno, MESI_BREVI[m.group(2).lower()], int(m.group(1)))


def dettagli(testo):
    """'Fisica - G. Castellani UD1 Mat' -> ('Fisica', 'G. Castellani', 'UD1 Mat')."""
    parti = [p.strip() for p in re.split(r"\s+-\s*|\s*-\s+", testo) if p.strip()]
    materia = parti[0]
    resto = " ".join(parti[1:])
    m = re.search(r"\s*(UD\s*\d.*)$", resto)
    ud = m.group(1).strip() if m else ""
    docente = resto[: m.start()].strip() if m else resto
    if not parti[1:]:  # es. "Chimica Ripasso"
        mm = re.match(r"(\w+)\s+(.*)", materia)
        if mm:
            materia, ud = mm.group(1), mm.group(2)
    return materia, docente, ud


def analizza(pagina):
    main = re.search(r"<main\b.*?</main>", pagina, re.S | re.I)
    pagina = main.group(0) if main else pagina
    lezioni, settimana_anno, ultimo_anno = [], None, dt.date.today().year
    for m in re.finditer(r"<h[23][^>]*>(?P<h>.*?)</h[23]>|(?P<t><table\b.*?</table>)", pagina, re.S | re.I):
        if m.group("h") is not None:
            h = _testo(m.group("h"))
            a = re.search(r"\b(20\d\d)\b", h)
            if h.lower().startswith("lezioni"):
                settimana_anno = int(a.group(1)) if a else (settimana_anno or ultimo_anno)
                ultimo_anno = settimana_anno
            else:
                settimana_anno = None
            continue
        if not settimana_anno:
            continue
        g = griglia(m.group("t"))
        if len(g) < 4 or not g[0] or "aula" not in g[0][0][0].lower():
            continue
        intest = g[0][0][0].replace("\n", " ")
        aula = re.sub(r"(?i)^aula\s+", "", re.sub(r"\s*\(.*?\)\s*", " ", intest)).strip()
        online = "online" in intest.lower()
        date = {}
        for c, cella in enumerate(g[1][1:], 1):
            d = _giorno(cella[0].replace("\n", " "), settimana_anno)
            if d:
                # settimana a cavallo d'anno (dicembre -> gennaio)
                if date and d < min(date.values()):
                    d = d.replace(year=d.year + 1)
                date[c] = d
        fasce = [(_fascia(riga[0][0].replace("\n", " ")) if riga else None) for riga in g]
        for r in range(3, len(g)):
            for c in range(1, len(g[r])):
                testo, origine, rs, cs = g[r][c]
                if not origine or DA_SALTARE.match(testo.replace("\n", " ")) or c not in date:
                    continue
                f_ini, f_fin = fasce[r], fasce[min(r + rs - 1, len(fasce) - 1)]
                if not f_ini or not f_fin:
                    continue
                # pezzi della cella: di norma uno; con "9-9:30 --> …" uno per riga, con il proprio orario
                pezzi = []
                for riga_cella in testo.split("\n"):
                    mm = re.match(r"\s*([\d:.]+\s*-\s*[\d:.]+)\s*-+>\s*(.*)", riga_cella)
                    if mm and _fascia(mm.group(1)):
                        pezzi.append((_fascia(mm.group(1)), mm.group(2).strip()))
                    elif pezzi:  # riga che continua il pezzo precedente
                        pezzi[-1] = (pezzi[-1][0], pezzi[-1][1] + " " + riga_cella.strip())
                if not pezzi:
                    pezzi = [((f_ini[0], f_fin[1]), " ".join(testo.split("\n")))]
                for dc in range(cs):
                    giorno = date.get(c + dc)
                    if not giorno:
                        continue
                    for (t_ini, t_fin), txt in pezzi:
                        if DA_SALTARE.match(txt):
                            continue
                        materia, docente, ud = dettagli(txt)
                        lezioni.append({
                            "inizio": dt.datetime.combine(giorno, t_ini).isoformat(),
                            "fine": dt.datetime.combine(giorno, t_fin).isoformat(),
                            "materia": materia, "docente": docente, "ud": ud, "testo": txt,
                            "aula": aula, "online": online,
                        })
    testo = _testo(pagina)
    esami = []
    for nome, g, mese, anno in re.findall(
            r"(\w+)\s+appello\s+(?:il\s+)?(\d{1,2})\s+(" + "|".join(MESI) + r")\s+(20\d\d)", testo, re.I):
        d = dt.date(int(anno), MESI.index(mese.lower()) + 1, int(g))
        voce = {"data": d.isoformat(), "nome": f"{nome.capitalize()} appello"}
        if voce not in esami:
            esami.append(voce)
    return lezioni, esami


def scarica(corso_url, log=print):
    base = corso_url.rsplit("/orario-lezioni", 1)[0]
    url = base + URL_RELATIVO
    lezioni, esami = analizza(_get(url))
    aule = sorted({l["aula"] for l in lezioni})
    log(f"semestre aperto: {len(lezioni)} lezioni in {len(aule)} aule ({', '.join(aule)}), {len(esami)} appelli")
    if not lezioni and not esami:
        raise RuntimeError("nessuna lezione né esame trovati: la pagina potrebbe essere cambiata")
    return {"lezioni": lezioni, "esami": esami, "aule": aule, "link": url}


def slug(aula):
    return re.sub(r"[^a-z0-9]+", "-", aula.lower()).strip("-")


def eventi_ics(dati, quale, esc, piega):
    """quale = 'online' oppure il nome di un'aula."""
    adesso = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    righe = []
    for l in dati["lezioni"]:
        if (quale == "online" and not l["online"]) or (quale != "online" and l["aula"] != quale):
            continue
        ini, fin = dt.datetime.fromisoformat(l["inizio"]), dt.datetime.fromisoformat(l["fine"])
        uid = hashlib.sha1(f"sa|{quale}|{l['inizio']}|{l['testo']}".encode()).hexdigest()
        titolo = f"{l['materia']}" + (f" – {l['ud']}" if l["ud"] else "")
        desc = (f"Semestre aperto. {('Docente: ' + l['docente'] + '. ') if l['docente'] else ''}"
                f"Aula {l['aula']}{' (anche online)' if l['online'] else ''}.\n{dati['link']}")
        righe += ["BEGIN:VEVENT", f"UID:{uid}@orario-unibo", f"DTSTAMP:{adesso}",
                  f"DTSTART;TZID=Europe/Rome:{ini:%Y%m%dT%H%M%S}", f"DTEND;TZID=Europe/Rome:{fin:%Y%m%dT%H%M%S}",
                  f"SUMMARY:{esc(titolo)}", f"DESCRIPTION:{esc(desc)}",
                  f"LOCATION:{esc('Online (Zoom)' if quale == 'online' else 'Aula ' + l['aula'])}", "END:VEVENT"]
    for e in dati["esami"]:
        d = dt.date.fromisoformat(e["data"])
        uid = hashlib.sha1(f"sa-esame|{e['data']}".encode()).hexdigest()
        titolo = f"Esami semestre aperto – {e['nome'].lower()}"
        righe += ["BEGIN:VEVENT", f"UID:{uid}@orario-unibo", f"DTSTAMP:{adesso}",
                  f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + dt.timedelta(days=1):%Y%m%d}",
                  f"SUMMARY:{esc(titolo)}",
                  f"DESCRIPTION:{esc('Esami di Chimica, Fisica e Biologia, in presenza a Bologna: luogo e orario di convocazione nel bando. ' + dati['link'])}",
                  "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(titolo)}", "TRIGGER:-P2D", "END:VALARM",
                  "END:VEVENT"]
    return "".join(piega(r) + "\r\n" for r in righe)


def eventi_json(dati):
    ev = []
    for l in dati["lezioni"]:
        ev.append({"title": l["materia"] + (f" – {l['ud']}" if l["ud"] else ""), "start": l["inizio"], "end": l["fine"],
                   "classNames": ["semestre"],
                   "extendedProps": {"sa_aula": l["aula"], "sa_online": l["online"], "completo": l["testo"],
                                     "docente": l["docente"], "aula": "Online" if l["online"] else l["aula"],
                                     "luogo": f"Aula {l['aula']}" + (" (in presenza e online)" if l["online"] else " (in presenza)"),
                                     "note": "", "teams": "", "link": dati["link"]}})
    for e in dati["esami"]:
        ev.append({"title": f"Esami semestre aperto – {e['nome'].lower()}", "start": e["data"], "allDay": True,
                   "classNames": ["esame"], "extendedProps": {"esame": True, "sa_esame": True,
                   "completo": "Esami di Chimica, Fisica e Biologia (semestre aperto)", "docente": "",
                   "luogo": "Bologna – convocazione nel bando", "aula": "", "note": "", "teams": "", "link": dati["link"]}})
    return ev
