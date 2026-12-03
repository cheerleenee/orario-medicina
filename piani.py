"""
Piani didattici ufficiali: per ogni coorte (anno di immatricolazione) dicono quali
insegnamenti sono obbligatori e quali "a scelta dello studente".

Pagina: <corso>/insegnamenti/piano/<anno accademico>/<codice corso>/000/000/<coorte>
Il codice corso cambia con l'ordinamento (es. 5904 fino al 2024, 6733 dal 2025):
si provano tutti quelli elencati nella pagina "insegnamenti".
"""
import html
import re
import time
import urllib.error
import urllib.request

OBBLIGATORIO, ELETTIVO, ALTRO = "obbligatorio", "elettivo", "altro"


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (orario-ics)"})
    for t in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (404, 500):
                return None  # piano inesistente per quella combinazione
            if t == 2:
                raise
        except Exception:  # noqa: BLE001
            if t == 2:
                raise
        time.sleep(4 * (t + 1))


def _testo(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def codici_corso(base):
    pagina = _get(f"{base}/insegnamenti") or ""
    codici = list(dict.fromkeys(re.findall(r"insegnamenti\?code=(\d+)", pagina)))
    return codici or ["6733", "5904", "8415"]


def analizza(pagina):
    """Da una pagina di piano: {codice: (tipo, anno_di_corso, nome)}."""
    voci = {}
    anno, sezione = None, ALTRO
    for m in re.finditer(r"<h3[^>]*>(.*?)</h3>|<h4[^>]*>(.*?)</h4>|<tr\b([^>]*)>(.*?)</tr>", pagina, re.S):
        if m.group(1) is not None:
            t = _testo(m.group(1)).lower()
            if "anno di corso" in t:
                anno = next((i for i, p in enumerate(
                    ["primo", "secondo", "terzo", "quarto", "quinto", "sesto"], 1) if t.startswith(p)), None)
                sezione = ALTRO
        elif m.group(2) is not None:
            t = _testo(m.group(2)).lower()
            sezione = (ELETTIVO if "a scelta dello studente" in t
                       else OBBLIGATORIO if "obbligatori" in t else ALTRO)
        else:
            celle = re.findall(r"<td[^>]*>(.*?)</td>", m.group(4), re.S)
            if len(celle) < 2:
                continue
            codice = _testo(celle[0])
            titolo = _testo(celle[1])
            if not codice:  # riga di modulo: il codice è all'inizio del titolo
                mm = re.match(r"([0-9A-Z]\d{4})\s+(.*)", titolo)
                if not mm:
                    continue
                codice, titolo = mm.groups()
            if re.fullmatch(r"[0-9A-Z]\d{4}", codice) and anno:
                # se un codice compare sia obbligatorio sia a scelta, vince "obbligatorio"
                if voci.get(codice, (None,))[0] != OBBLIGATORIO:
                    voci[codice] = (sezione, anno, titolo)
    return voci


def offerta_elettivi(pagina, anno_di_corso):
    """Attività "a scelta dello studente" indicate per un anno di corso nel piano:
    [{codice, nome, periodo, cfu, moduli: [{codice, nome}]}]."""
    offerta, corrente = [], None
    anno, sezione = None, ALTRO
    for m in re.finditer(r"<h3[^>]*>(.*?)</h3>|<h4[^>]*>(.*?)</h4>|<tr\b([^>]*)>(.*?)</tr>", pagina, re.S):
        if m.group(1) is not None:
            t = _testo(m.group(1)).lower()
            if "anno di corso" in t:
                anno = next((i for i, p in enumerate(
                    ["primo", "secondo", "terzo", "quarto", "quinto", "sesto"], 1) if t.startswith(p)), None)
                sezione, corrente = ALTRO, None
            continue
        if m.group(2) is not None:
            t = _testo(m.group(2)).lower()
            sezione = ELETTIVO if "a scelta dello studente" in t else ALTRO
            corrente = None
            continue
        if sezione != ELETTIVO or anno != anno_di_corso:
            continue
        celle = [_testo(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", m.group(4), re.S)]
        if len(celle) < 2:
            continue
        celle += [""] * (6 - len(celle))
        if celle[0]:
            corrente = {"codice": celle[0], "nome": celle[1], "periodo": celle[2],
                        "cfu": celle[5], "moduli": []}
            offerta.append(corrente)
        elif corrente is not None:
            mm = re.match(r"([0-9A-Z]\d{4})\s+(.*)", celle[1])
            if mm:
                corrente["moduli"].append({"codice": mm.group(1), "nome": mm.group(2), "cfu": celle[5]})
    for o in offerta:
        if not o["cfu"] and o["moduli"]:
            try:
                o["cfu"] = str(sum(int(x["cfu"] or 0) for x in o["moduli"]))
            except ValueError:
                pass
    return offerta


def carica_piani(corso_url, anno_accademico, anni, log=print):
    """Per la coorte che frequenta ciascun anno: ({anno: {codice: tipo}}, offerta di elettivi).
    L'offerta è l'unione delle attività "a scelta" indicate per l'anno che ogni coorte frequenta."""
    base = corso_url.rsplit("/orario-lezioni", 1)[0]
    codici = codici_corso(base)
    risultato, offerta = {}, {}
    for anno in anni:
        coorte = anno_accademico - int(anno) + 1
        for cod in codici:
            pagina = _get(f"{base}/insegnamenti/piano/{anno_accademico}/{cod}/000/000/{coorte}")
            if pagina and f"immatricolati nell'a.a. {coorte}" in html.unescape(pagina):
                voci = analizza(pagina)
                if voci:
                    risultato[anno] = {c: v[0] for c, v in voci.items()}
                    for o in offerta_elettivi(pagina, int(anno)):
                        e = offerta.setdefault(o["codice"], dict(o, anni=[]))
                        if anno not in e["anni"]:
                            e["anni"].append(anno)
                    n_el = sum(1 for v in voci.values() if v[0] == ELETTIVO)
                    log(f"piano {anno}° anno: immatricolati {coorte}, corso {cod}, "
                        f"{len(voci)} codici ({n_el} a scelta)")
                    break
        else:
            log(f"piano {anno}° anno (immatricolati {coorte}) non trovato: uso il criterio dei canali")
    log(f"offerta di attività a scelta: {len(offerta)}")
    return risultato, list(offerta.values())


def codice_lezione(lez):
    return (lez.get("cod_modulo") or lez.get("cod_sdoppiamento") or "").split("_")[0].strip()
