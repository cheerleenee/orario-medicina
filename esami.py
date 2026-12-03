"""
Appelli d'esame dalla pagina pubblica del corso (…/appelli), abbinati ad anno e canale.

La pagina non indica né anno né canale: per ogni appello si guarda
- l'anno: il nome dell'insegnamento deve coincidere con un corso integrato o un modulo
  che compare nell'orario delle lezioni di quell'anno;
- il canale: il docente (presidente) deve insegnare nelle lezioni di quel canale;
  se non si riesce a capirlo, l'appello va in entrambi i canali.
"""
import datetime as dt
import html
import re
import time
import urllib.request

MESI = {m: i for i, m in enumerate(
    "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split(), 1)}
DURATA_ORE = 2  # la pagina non indica la durata


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (orario-ics)"})
    for t in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            if t == 2:
                raise
            time.sleep(5 * (t + 1))


def _testo(frammento):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", frammento))).strip()


def _data(s):
    m = re.search(r"(\d{1,2})\s+(\w+)\s+(\d{4})(?:\s+ore\s+(\d{1,2}):(\d{2}))?", s or "")
    if not m or m.group(2).lower() not in MESI:
        return None
    return dt.datetime(int(m.group(3)), MESI[m.group(2).lower()], int(m.group(1)),
                       int(m.group(4) or 9), int(m.group(5) or 0))


def scarica_appelli(corso_url):
    """Restituisce la lista di appelli: dict con codice, nome, docente, inizio, campi."""
    base = corso_url.rsplit("/orario-lezioni", 1)[0] + "/appelli"
    appelli, visti = [], set()
    for start in range(0, 2000, 20):
        pagina = _get(f"{base}?b_start:int={start}")
        blocchi = re.split(r"<h3[^>]*role=\"tab\"", pagina)[1:]
        if not blocchi:
            break
        for b in blocchi:
            testa, _, corpo = b.partition("</h3>")
            testa = testa.split(">", 1)[1] if ">" in testa else testa  # resto del tag <h3 ...>
            codice = _testo((re.search(r'class="code"[^>]*>(.*?)</span>', testa, re.S) or [None, ""])[1])
            docente = _testo((re.search(r'class="docente"[^>]*>(.*?)</span>', testa, re.S) or [None, ""])[1])
            nome = _testo(re.sub(r'<span class="(code|docente)".*?</span>', " ", testa, flags=re.S))
            for tab in re.findall(r'<table class="single-item">(.*?)</table>', corpo, re.S):
                campi = {_testo(k).rstrip(":"): _testo(v)
                         for k, v in re.findall(r"<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>", tab, re.S)}
                inizio = _data(campi.get("Data e ora"))
                if not inizio:
                    continue
                chiave = (codice, docente, inizio, campi.get("Luogo"), campi.get("Componente"))
                if chiave in visti:  # la pagina a volte ripete lo stesso appello
                    continue
                visti.add(chiave)
                appelli.append({"codice": codice, "nome": nome, "docente": docente,
                                "inizio": inizio, "campi": campi})
    return appelli


# ------------------------------------------------------------------ abbinamento

def norm(s):
    s = (s or "").upper()
    s = re.sub(r"C\.\s?I\.?|\(CI\)|CORSO INTEGRATO|\bCI\b", " ", s)
    s = re.sub(r"[^A-Z0-9À-Ü ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _parole(s):
    return set(re.sub(r"[^A-ZÀ-Ü ]", " ", (s or "").upper()).split())


def stesso_docente(nome_esame, nome_lezione):
    a = _parole(nome_esame)
    return bool(a) and a <= _parole(nome_lezione)


def indice_corsi(lezioni, canale_di):
    """Da lezioni di un anno: {nome normalizzato (corso integrato o modulo): {canale: set docenti}}."""
    idx = {}
    for l in lezioni:
        parti = [p.strip() for p in (l.get("title") or "").split(" / ")]
        c = canale_di(l) or "X"
        for nome in parti[:2]:
            k = norm(nome)
            if k:
                idx.setdefault(k, {}).setdefault(c, set()).add(l.get("docente") or "")
    return idx


def appelli_per(appelli, idx, canale):
    """Appelli che riguardano i corsi dell'indice e il canale indicato ('AK' / 'LZ')."""
    scelti = []
    for a in appelli:
        corso = idx.get(norm(a["nome"]))
        if not corso:
            continue
        nei = {c for c, docenti in corso.items() if c in ("AK", "LZ")
               and any(stesso_docente(a["docente"], d) for d in docenti)}
        if len(nei) == 1 and canale not in nei:
            continue
        scelti.append(a)
    # stesso appello pubblicato con codici di ordinamenti diversi: tienine uno
    unici = {}
    # (si preferisce la versione con più informazioni, poi quella del corso integrato)
    for a in sorted(scelti, key=lambda x: (-len(x["campi"]), -len(x["nome"]), x["nome"])):
        k = (a["docente"], a["inizio"], a["campi"].get("Luogo"))
        unici.setdefault(k, a)
    return sorted(unici.values(), key=lambda x: x["inizio"])


def titolo(a):
    nome = re.sub(r"\s*\((C\.I\.?|CI|CORSO INTEGRATO)\)|\s*C\.I\.?-?$|^C\.I\.\s*", "", a["nome"]).strip()
    tipo = a["campi"].get("Tipo prova")
    piccole = {"E", "ED", "DI", "DEL", "DELLA", "DELLE", "DEGLI", "DEI", "IN", "NEL", "NELLA", "CON", "PER", "A", "AL", "ALLA", "DA", "DALLA"}
    parole = [w.lower() if i and w in piccole else w.capitalize() for i, w in enumerate(nome.split())]
    nome = re.sub(r"\b(Dell|Nell|All|Dall)'(\w)", lambda m: m.group(1).lower() + "'" + m.group(2).upper(), " ".join(parole))
    return f"Esame: {nome}" + (f" ({tipo.lower()})" if tipo else "")


def descrizione(a):
    c = a["campi"]
    righe = [f"{a['codice']} {a['nome']}", f"Docente: {a['docente'].title()}"]
    for k in ("Tipo prova", "Lista iscrizioni", "Componente", "Note"):
        if c.get(k):
            righe.append(f"{k}: {c[k]}")
    righe.append("Iscrizione su AlmaEsami. Orario di fine indicativo.")
    return "\n".join(righe)
