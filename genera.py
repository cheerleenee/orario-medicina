#!/usr/bin/env python3
"""
Genera in docs/:
- un calendario .ics per ogni anno di corso e canale (da aggiungere alle app calendario)
- un file .json con gli stessi eventi, usato dal calendario visibile sulla pagina
- index.html: calendario consultabile + link ai feed
Usato da GitHub Actions. Riusa orario.py (stessa cartella).
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time

os.environ.setdefault("OUT_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orario  # noqa: E402
import esami  # noqa: E402
import avvisi  # noqa: E402
import piani  # noqa: E402
import tirocini  # noqa: E402
import semestre  # noqa: E402
import hashlib  # noqa: E402

ANNI = [a.strip() for a in os.environ.get("ANNI", "1,2,3,4,5,6").split(",") if a.strip()]
CANALI = [c.strip().upper() for c in os.environ.get("CANALI", "AK,LZ").split(",") if c.strip()]
OUT = orario.OUT_DIR


def scrivi(path, testo):
    with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(testo)
    os.replace(path + ".tmp", path)


def evento_json(lez, corso=None):
    aule = lez.get("aule") or []
    luogo = "; ".join(
        ", ".join(x for x in (a.get("des_risorsa"), a.get("des_ubicazione"), a.get("des_indirizzo")) if x)
        for a in aule
    )
    return {
        "title": orario.titolo_breve(lez),
        "start": lez["start"],
        "end": lez["end"],
        "extendedProps": {
            "completo": lez.get("title") or "",
            "docente": lez.get("docente") or "",
            "luogo": luogo,
            "aula": (aule[0].get("des_risorsa") if aule else "") or "",
            "note": lez.get("note") or "",
            "teams": lez.get("teams") or "",
            **({"corso": corso} if corso else {}),
        },
    }


# ------------------------------------------------------------------ elettivi

FILE_CLASSIF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "classificazione.json")


def carica_classificazione():
    try:
        with open(FILE_CLASSIF, encoding="utf-8") as f:
            c = json.load(f)
    except FileNotFoundError:
        c = {}
    return {k: [esami.norm(x) for x in c.get(k, [])] for k in ("obbligatori", "elettivi")}


def corso_di(lez):
    return esami.norm((lez.get("title") or "").split(" / ")[0])


def nomi_elettivi(lezioni, regole, piano=None):
    """Corsi elettivi dell'anno. Ordine di decisione per ciascun corso:
    1) eccezioni in classificazione.json;
    2) piano didattico della coorte: codici "a scelta dello studente" contro "obbligatori";
    3) se il piano non dice nulla: elettivo se nessuna lezione è divisa per canale."""
    corsi = {}
    for l in lezioni:
        c = corsi.setdefault(corso_di(l), {"canali": set(), "tipi": set()})
        c["canali"].add(orario.canale_di(l))
        if piano:
            t = piano.get(piani.codice_lezione(l))
            if t:
                c["tipi"].add(t)
    el = set()
    for nome, c in corsi.items():
        if any(r and r in nome for r in regole["elettivi"]):
            el.add(nome)
        elif any(r and r in nome for r in regole["obbligatori"]):
            continue
        elif piani.OBBLIGATORIO in c["tipi"]:
            continue
        elif piani.ELETTIVO in c["tipi"]:
            el.add(nome)
        elif c["canali"] == {None}:
            el.add(nome)
    return el


def slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", esami.norm(s).lower()).strip("-")
    return s[:50].rstrip("-")


def calendario(nome, righe_eventi):
    testa = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//orario-unibo-ics//IT", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{orario.esc(nome)}", "X-WR-TIMEZONE:Europe/Rome",
             "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H", orario.VTIMEZONE]
    righe = [r for b in testa for r in b.split("\n")]
    testo = "".join(orario.piega(r) + "\r\n" for r in righe)
    return testo + righe_eventi + "END:VCALENDAR\r\n"


PERIODI = {"1": "1° semestre", "3": "1° semestre", "4": "1° semestre", "6": "1° semestre",
           "2": "2° semestre", "7": "2° semestre", "5": "annuale", "A": "annuale", "B": "febbraio-settembre",
           "CT1": "competenze trasversali, 1° semestre", "CT2": "competenze trasversali, 2° semestre"}


def pulisci_nome(nome):
    nome = re.sub(r"\s*\(\s*(C\.\s?I\.?|CI|I\.C\.)\s*\)\s*$|\s*(C\.\s?I\.?|I\.C\.)\s*-?\s*$", "", nome.strip())
    return nome.strip(" -")


def scrivi_elettivi(lezioni, appelli, offerta):
    """Catalogo di tutte le attività a scelta (dai piani didattici, anche senza lezioni in orario),
    con le lezioni e gli appelli di ciascuna; un .ics per attività e uno con tutte."""
    adesso = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cat, mod2ci, nome2ci = {}, {}, {}
    for o in offerta:
        v = cat[o["codice"]] = {
            "id": o["codice"], "codice": o["codice"], "nome": esami.bel_nome(pulisci_nome(o["nome"])),
            "anni": sorted(o["anni"]), "periodo": PERIODI.get(o["periodo"], o["periodo"]),
            "cfu": o.get("cfu") or "", "trasversale": o["periodo"].startswith("CT"),
            "moduli": [esami.bel_nome(m["nome"]) for m in o["moduli"]], "lez": [], "nomi": {esami.norm(o["nome"])}}
        for m in o["moduli"]:
            mod2ci[m["codice"]] = o["codice"]
            v["nomi"].add(esami.norm(m["nome"]))
        nome2ci[esami.norm(o["nome"])] = o["codice"]
    for l in sorted(lezioni, key=lambda x: x["start"]):
        cod = piani.codice_lezione(l)
        k = mod2ci.get(cod) or (cod if cod in cat else None) or nome2ci.get(corso_di(l))
        if not k:  # elettivo riconosciuto dall'orario ma assente dai piani letti
            k = "X" + slug(corso_di(l))[:30]
            if k not in cat:
                n = l["title"].split(" / ")[0]
                cat[k] = {"id": k, "codice": "", "nome": esami.bel_nome(pulisci_nome(n)), "anni": sorted(l["anni"]),
                          "periodo": "", "cfu": "", "trasversale": False, "moduli": [], "lez": [],
                          "nomi": {esami.norm(n)}}
        cat[k]["lez"].append(l)

    elenco, tutti_ics, tutti_json = [], "", []
    for k, v in cat.items():
        app = [a for a in (appelli or []) if a["codice"] == v["codice"] or esami.norm(a["nome"]) in v["nomi"]]
        unici = {}
        for a in app:
            unici.setdefault((a["inizio"], a["campi"].get("Luogo")), a)
        app = sorted(unici.values(), key=lambda a: a["inizio"])
        righe = "".join(orario.piega(r) + "\r\n" for l in v["lez"] for r in orario.evento(l, adesso))
        righe += eventi_esami_ics(app)
        scrivi(os.path.join(OUT, f"elettivo-{k.lower()}.ics"), calendario(f"Elettivo: {v['nome']}", righe))
        tutti_ics += righe
        for l in v["lez"]:
            e = evento_json(l)
            e["classNames"] = ["elettivo"]
            e["extendedProps"]["elettivo"] = k
            tutti_json.append(e)
        for a in app:
            e = esame_json(a)
            e["extendedProps"]["elettivo"] = k
            tutti_json.append(e)
        ls = v["lez"]
        elenco.append({"id": k, "codice": v["codice"], "nome": v["nome"], "anni": v["anni"],
                       "periodo": v["periodo"], "cfu": v["cfu"], "trasversale": v["trasversale"],
                       "moduli": v["moduli"], "lezioni": len(ls),
                       "dal": ls[0]["start"][:10] if ls else "", "al": ls[-1]["start"][:10] if ls else "",
                       "docenti": sorted({l.get("docente") for l in ls if l.get("docente")}),
                       "appelli": len(app)})
    elenco.sort(key=lambda x: (x["trasversale"], x["anni"][0] if x["anni"] else "9", x["nome"]))
    attuali = {f"elettivo-{e['id'].lower()}.ics" for e in elenco}
    for f in os.listdir(OUT):
        if f.startswith("elettivo-") and f.endswith(".ics") and f not in attuali:
            os.remove(os.path.join(OUT, f))
    scrivi(os.path.join(OUT, "elettivi.ics"), calendario("Medicina – attività elettive", tutti_ics))
    scrivi(os.path.join(OUT, "elettivi.json"), json.dumps({"elenco": elenco, "eventi": tutti_json}, ensure_ascii=False))
    con_lez = sum(1 for e in elenco if e["lezioni"])
    orario.log(f"elettivi: {len(elenco)} attività in offerta, {con_lez} con lezioni in orario")

def scrivi_semestre(dati):
    """Semestre aperto: un calendario 'online' e uno per aula, più i dati per la pagina."""
    file_ok = set()
    for quale, nome_file, etichetta in [("online", "semestre-aperto-online.ics", "online")] + [
            (a, f"semestre-aperto-{semestre.slug(a)}.ics", f"aula {a}") for a in dati["aule"]]:
        righe = semestre.eventi_ics(dati, quale, orario.esc, orario.piega)
        scrivi(os.path.join(OUT, nome_file), calendario(f"Semestre aperto – {etichetta}", righe))
        file_ok.add(nome_file)
    for f in os.listdir(OUT):
        if f.startswith("semestre-aperto-") and f.endswith(".ics") and f not in file_ok:
            os.remove(os.path.join(OUT, f))
    scrivi(os.path.join(OUT, "semestre.json"), json.dumps(
        {"aule": [{"nome": a, "file": f"semestre-aperto-{semestre.slug(a)}.ics"} for a in dati["aule"]],
         "esami": dati["esami"], "link": dati["link"], "eventi": semestre.eventi_json(dati)}, ensure_ascii=False))


# ------------------------------------------------------------------ corsi singoli

CORSI = {}  # id corso -> voce dell'elenco


def raccogli_corsi(per_corso, anno, canale):
    """Un .ics per corso obbligatorio e canale (lezioni + appelli), e la voce per l'elenco."""
    adesso = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for k, v in per_corso.items():
        nome = esami.bel_nome(pulisci_nome(v["nome"]))
        righe = "".join(orario.piega(r) + "\r\n" for l in v["lez"] for r in orario.evento(l, adesso))
        righe += eventi_esami_ics(v["app"])
        scrivi(os.path.join(OUT, f"corso-{k}-{canale.lower()}.ics"),
               calendario(f"{nome} – {anno}° anno, canale {canale[0]}-{canale[1]}", righe))
        voce = CORSI.setdefault(k, {"id": k, "nome": nome, "anno": anno, "canali": {}, "docenti": set()})
        voce["canali"][canale.lower()] = {"lezioni": len(v["lez"]), "appelli": len(v["app"]),
                                          "dal": v["lez"][0]["start"][:10], "al": v["lez"][-1]["start"][:10]}
        voce["docenti"].update(l.get("docente") for l in v["lez"] if l.get("docente"))


def scrivi_corsi(pulisci=True):
    elenco = []
    for v in sorted(CORSI.values(), key=lambda x: (x["anno"], x["nome"])):
        elenco.append(dict(v, docenti=sorted(v["docenti"])))
    if pulisci:
        attuali = {f"corso-{e['id']}-{c}.ics" for e in elenco for c in e["canali"]}
        for f in os.listdir(OUT):
            if f.startswith("corso-") and f.endswith(".ics") and f not in attuali:
                os.remove(os.path.join(OUT, f))
    scrivi(os.path.join(OUT, "corsi.json"), json.dumps({"elenco": elenco}, ensure_ascii=False))
    orario.log(f"corsi singoli: {len(elenco)} corsi obbligatori con calendario proprio")


def eventi_esami_ics(appelli):
    adesso = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    righe = []
    for a in appelli:
        fine = a["inizio"] + dt.timedelta(hours=esami.DURATA_ORE)
        uid = hashlib.sha1(f"esame|{a['codice']}|{a['docente']}|{a['inizio']}".encode()).hexdigest()
        righe += [
            "BEGIN:VEVENT",
            f"UID:{uid}@orario-unibo",
            f"DTSTAMP:{adesso}",
            f"DTSTART;TZID=Europe/Rome:{a['inizio']:%Y%m%dT%H%M%S}",
            f"DTEND;TZID=Europe/Rome:{fine:%Y%m%dT%H%M%S}",
            f"SUMMARY:{orario.esc(esami.titolo(a))}",
            f"DESCRIPTION:{orario.esc(esami.descrizione(a))}",
            "CATEGORIES:Esame",
        ]
        if a["campi"].get("Luogo"):
            righe.append(f"LOCATION:{orario.esc(a['campi']['Luogo'])}")
        righe.append("END:VEVENT")
    return "".join(orario.piega(r) + "\r\n" for r in righe)


def esame_json(a, corso=None):
    c = a["campi"]
    return {
        "title": esami.titolo(a),
        "start": a["inizio"].isoformat(),
        "end": (a["inizio"] + dt.timedelta(hours=esami.DURATA_ORE)).isoformat(),
        "classNames": ["esame"],
        "extendedProps": {
            "esame": True,
            "completo": f"{a['codice']} {a['nome']}",
            "docente": a["docente"].title(),
            "luogo": c.get("Luogo", ""),
            "aula": c.get("Luogo", ""),
            "iscrizioni": c.get("Lista iscrizioni", ""),
            "note": " · ".join(x for x in (c.get("Componente"), c.get("Note")) if x),
            "teams": "",
            **({"corso": corso} if corso else {}),
        },
    }


def main():
    os.makedirs(OUT, exist_ok=True)
    inizio, fine = orario.intervallo_date()
    risultati, errori = {}, []
    try:
        appelli = esami.scarica_appelli(orario.CORSO_URL)
        orario.log(f"appelli trovati: {len(appelli)}")
    except Exception as e:  # noqa: BLE001
        appelli = None
        errori.append(f"appelli d'esame: {e}")
        orario.log(f"ERRORE appelli: {e} (calendari generati senza esami)")
    try:
        scadenze, segnalazioni, err_avv = avvisi.raccogli(log=orario.log)
        errori += [f"scadenze: {e}" for e in err_avv]
    except Exception as e:  # noqa: BLE001
        scadenze, segnalazioni = [], []
        errori.append(f"scadenze: {e}")
    scrivi(os.path.join(OUT, "avvisi.json"),
           json.dumps({"scadenze": scadenze, "da_verificare": segnalazioni}, ensure_ascii=False))
    ics_scadenze = avvisi.eventi_ics(scadenze, orario.esc, orario.piega)
    try:
        dati_tir = tirocini.scarica(orario.CORSO_URL, log=orario.log)
        scrivi(os.path.join(OUT, "tirocini.json"), json.dumps(dati_tir, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001
        dati_tir = None
        errori.append(f"calendario tirocini: {e}")
        orario.log(f"ERRORE tirocini: {e}")
    try:
        dati_sa = semestre.scarica(orario.CORSO_URL, log=orario.log)
        scrivi_semestre(dati_sa)
    except Exception as e:  # noqa: BLE001
        dati_sa = None
        errori.append(f"semestre aperto: {e}")
        orario.log(f"ERRORE semestre aperto: {e}")

    # 1) scarica le lezioni di tutti gli anni (gli anni falliti si riprovano una volta alla fine)
    per_anno, falliti = {}, []

    def scarica_anno(anno):
        tutte, viste = [], set()
        for a, b in orario.blocchi_mensili(inizio, fine):
            for lez in orario.scarica(anno, a, b):
                k = (lez.get("extCode"), lez.get("start"))
                if k not in viste:
                    viste.add(k)
                    tutte.append(lez)
        return tutte

    for giro, anni_da_fare in enumerate((ANNI, None)):
        if giro == 1:
            anni_da_fare, falliti = falliti, []
            if not anni_da_fare:
                break
            orario.log(f"riprovo gli anni non scaricati ({', '.join(anni_da_fare)}) tra 2 minuti")
            time.sleep(120)
            orario.sblocca_rete()
        for anno in anni_da_fare:
            try:
                tutte = scarica_anno(anno)
            except Exception as e:  # noqa: BLE001
                orario.log(f"ERRORE anno {anno}: {e}")
                falliti.append(anno)
                if giro == 1:
                    errori.append(f"{anno}° anno: {e}")
                continue
            if not tutte:
                orario.log(f"anno {anno}: nessuna lezione pubblicata (file precedenti mantenuti)")
                continue
            per_anno[anno] = tutte

    # 2) separa i corsi obbligatori dagli elettivi (piani didattici ufficiali, poi criterio dei canali)
    regole = carica_classificazione()
    try:
        piano, offerta = piani.carica_piani(orario.CORSO_URL, inizio.year, ANNI, log=orario.log)
    except Exception as e:  # noqa: BLE001
        piano, offerta = {}, []
        orario.log(f"piani didattici non disponibili ({e}): uso il criterio dei canali")
    elettive = {}  # (extCode, start) -> lezione, con l'elenco degli anni in cui è indicata
    for anno, tutte in per_anno.items():
        elett = nomi_elettivi(tutte, regole, piano.get(anno))
        obblig = [l for l in tutte if corso_di(l) not in elett]
        for l in tutte:
            if corso_di(l) in elett:
                k = (l.get("extCode"), l.get("start"))
                e = elettive.setdefault(k, dict(l, anni=[]))
                if anno not in e["anni"]:
                    e["anni"].append(anno)
        orario.log(f"anno {anno}: {len(obblig)} lezioni obbligatorie, {len(tutte) - len(obblig)} elettive "
                   f"({', '.join(sorted(elett)) or '-'})")

        # 3) calendari per anno e canale (solo obbligatori)
        idx = esami.indice_corsi(obblig, orario.canale_di)
        # un modulo obbligatorio può chiamarsi come un corso elettivo (es. "Cure palliative" dentro
        # Oncologia medica): gli appelli col nome dell'elettivo vanno solo tra gli elettivi
        idx = {k: v for k, v in idx.items() if k not in elett}
        # corsi singoli: id del corso (anno + nome del corso integrato) e nome di ogni modulo -> corso
        nome2corso = {}
        for l in obblig:
            for parte in l["title"].split(" / ")[:2]:
                nome2corso.setdefault(esami.norm(parte), corso_di(l))
        cid = lambda nome_corso: f"{anno}-{slug(nome_corso)}"
        for canale in CANALI:
            orario.CANALE = canale
            tenute = sorted((l for l in obblig if orario.da_tenere(l)), key=lambda x: x["start"])
            app = esami.appelli_per(appelli, idx, canale) if appelli else []
            base = os.path.join(OUT, orario.nome_file(anno))
            ics = orario.genera_ics(anno, tenute)
            ics_tir = tirocini.eventi_ics(dati_tir, anno, orario.esc, orario.piega)
            if dati_sa and anno == "1":
                ics_tir += semestre.eventi_ics(dict(dati_sa, lezioni=[]), "online", orario.esc, orario.piega)
            ics = ics.replace("END:VCALENDAR\r\n", eventi_esami_ics(app) + ics_scadenze + ics_tir + "END:VCALENDAR\r\n")
            scrivi(base, ics)
            per_corso = {}
            for l in tenute:
                per_corso.setdefault(cid(corso_di(l)), {"lez": [], "app": [], "nome": l["title"].split(" / ")[0]})["lez"].append(l)
            app_corso = []
            for a in app:
                k = nome2corso.get(esami.norm(a["nome"]))
                app_corso.append((a, cid(k) if k else None))
                if k and cid(k) in per_corso:
                    per_corso[cid(k)]["app"].append(a)
            raccogli_corsi(per_corso, anno, canale)
            eventi = ([evento_json(l, cid(corso_di(l))) for l in tenute] + [esame_json(a, c) for a, c in app_corso]
                      + tirocini.eventi_json(dati_tir, anno)
                      + ([e for e in semestre.eventi_json(dati_sa) if e["extendedProps"].get("sa_esame")]
                         if (dati_sa and anno == "1") else []))
            scrivi(base[:-4] + ".json", json.dumps(eventi, ensure_ascii=False))
            risultati[(anno, canale)] = len(tenute)
            orario.log(f"anno {anno} canale {canale}: {len(tenute)} lezioni, {len(app)} appelli")

    # corsi singoli: elenco per la pagina (se un anno è fallito si tiene l'elenco precedente)
    if not falliti or not os.path.exists(os.path.join(OUT, "corsi.json")):
        scrivi_corsi(pulisci=not falliti)

    # 4) attività elettive: un calendario con tutte + uno per ciascuna
    # (un anno senza lezioni pubblicate va bene; un anno non scaricato per errore no)
    # Se un anno non si è potuto scaricare, si tiene l'elenco precedente (per non perdere lezioni);
    # se un elenco precedente non c'è, meglio pubblicarne uno parziale che niente.
    if not falliti or not os.path.exists(os.path.join(OUT, "elettivi.json")):
        scrivi_elettivi(list(elettive.values()), appelli, offerta)
    else:
        orario.log("elettivi non aggiornati: qualche anno non è stato scaricato, tengo l'elenco precedente")

    scrivi_indice(risultati, errori)
    if errori and not risultati:
        sys.exit(1)


PAGINA = r"""<!doctype html>
<html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Orario lezioni Medicina e Chirurgia UniBo</title>
<script src="https://cdn.jsdelivr.net/npm/fullcalendar@6.1.15/index.global.min.js"></script>
<style>
:root{--blu:#1d4e89}
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,sans-serif;max-width:72em;margin:0 auto;padding:1em;line-height:1.5;color:#222}
h2{margin:.2em 0 .5em;color:var(--blu)}
.barra{display:flex;flex-wrap:wrap;gap:.6em 1.2em;align-items:center;margin-bottom:1em}
.barra label{font-weight:600}
select,button{font-size:1em;padding:.35em .7em;border:1px solid #bbb;border-radius:6px;background:#fff;cursor:pointer}
button.prim{background:var(--blu);color:#fff;border-color:var(--blu)}
#cal{min-height:30em}
#dettaglio{display:none;position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:10;align-items:center;justify-content:center;padding:1em}
#dettaglio .box{background:#fff;border-radius:10px;max-width:30em;width:100%;padding:1.2em 1.4em;box-shadow:0 8px 30px rgba(0,0,0,.25)}
#dettaglio h3{margin:0 0 .4em;color:var(--blu)}
#dettaglio p{margin:.3em 0}
#url{width:100%;font-family:monospace;padding:.4em;margin:.5em 0}
.err{color:#a00} small,.nota{color:#666}
details{margin-top:2em;border-top:1px solid #ddd;padding-top:1em}
#guida{margin:0 0 1em;padding:.5em 1em;border:1px solid #d6dbe4;border-radius:8px;background:#fafbfd}
#guida summary{font-weight:600;color:#163f73;cursor:pointer}#guida h4{margin:.9em 0 .2em;color:#163f73}#guida p,#guida li{font-size:.95em}
#dlg-link{display:none;position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:11;align-items:center;justify-content:center;padding:1em}
#dlg-link .box{background:#fff;border-radius:10px;max-width:32em;width:100%;padding:1.2em 1.4em;box-shadow:0 8px 30px rgba(0,0,0,.25)}
#dlg-link input{width:100%;font-family:monospace;padding:.4em;margin:.4em 0}#dlg-link li{margin:.3em 0;font-size:.95em}
.btn-tel{white-space:nowrap;font-size:.85em;padding:.15em .6em;border:1px solid #2e7d32;border-radius:14px;background:#fff;color:#1b5e20;cursor:pointer}
summary{cursor:pointer;font-weight:600;font-size:1.1em}
.fc .fc-event{cursor:pointer}
/* Colori: contrasto almeno 4.5:1 (WCAG AA) sia per il testo bianco sui blocchi pieni
   sia per il testo scuro nella vista elenco, dove lo sfondo è chiaro */
:root{--lez:#1f5fa8;--esa:#b3261e;--sca:#9a4f00;--ele:#2e7d32;--tir:#00695c}
.fc .fc-timegrid-event,.fc .fc-daygrid-block-event{background:var(--lez);border-color:var(--lez)}
.fc .fc-timegrid-event .fc-event-main,.fc .fc-daygrid-block-event .fc-event-main{color:#fff}
.fc .fc-daygrid-dot-event .fc-daygrid-event-dot{border-color:var(--lez)}
.fc .fc-timegrid-event.esame,.fc .fc-daygrid-block-event.esame{background:var(--esa);border-color:var(--esa)}
.fc .fc-timegrid-event.scadenza,.fc .fc-daygrid-block-event.scadenza{background:var(--sca);border-color:var(--sca)}
.fc .fc-timegrid-event.elettivo,.fc .fc-daygrid-block-event.elettivo{background:var(--ele);border-color:var(--ele)}
.fc .fc-timegrid-event.tirocinio,.fc .fc-daygrid-block-event.tirocinio{background:var(--tir);border-color:var(--tir)}
.fc .fc-daygrid-dot-event.tirocinio{color:#004d40}.fc .fc-daygrid-dot-event.tirocinio .fc-daygrid-event-dot{border-color:var(--tir)}
.fc .fc-list-event.tirocinio td{background:#e0f2f1}.fc .fc-list-event.tirocinio .fc-list-event-dot{border-color:var(--tir)}
.fc .fc-bg-event.sospensione{background:repeating-linear-gradient(45deg,#e6e6e6 0 6px,#f4f4f4 6px 12px);opacity:1}
.fc .fc-bg-event.sospensione .fc-event-title{color:#444;font-style:normal;font-size:.75em;margin:.2em}
#semestre{margin:1em 0;padding:.6em 1em;background:#eef3fb;border-left:4px solid #1f5fa8;border-radius:8px}#semestre:empty{display:none}
#semestre h3{margin:.1em 0 .3em;font-size:1.05em;color:#163f73}#semestre select{margin:0 .4em}
#tirocini{margin:1em 0;padding:.6em 1em;background:#eef7f6;border-left:4px solid #00695c;border-radius:8px}#tirocini:empty{display:none}
#tirocini h3{margin:.1em 0 .3em;font-size:1.05em;color:#004d40}#tirocini li{margin:.25em 0}#tirocini .passata{color:#555}
.fc .fc-daygrid-dot-event{color:#222}
.fc .fc-daygrid-dot-event.esame{color:#8c1d18}.fc .fc-daygrid-dot-event.esame .fc-daygrid-event-dot{border-color:var(--esa)}
.fc .fc-daygrid-dot-event.elettivo{color:#1b5e20}.fc .fc-daygrid-dot-event.elettivo .fc-daygrid-event-dot{border-color:var(--ele)}
.fc .fc-list-event td,.fc .fc-list-event a{color:#222}
.fc .fc-list-event-dot{border-color:var(--lez)}
.fc .fc-list-event.esame td{background:#fdecea}.fc .fc-list-event.esame .fc-list-event-dot{border-color:var(--esa)}
.fc .fc-list-event.scadenza td{background:#fff1dc}.fc .fc-list-event.scadenza .fc-list-event-dot{border-color:var(--sca)}
.fc .fc-list-event.elettivo td{background:#e8f5e9}.fc .fc-list-event.elettivo .fc-list-event-dot{border-color:var(--ele)}
.fc .fc-list-event:hover td{filter:brightness(.97)}
.legenda span{display:inline-block;width:.9em;height:.9em;border-radius:2px;vertical-align:-.1em;margin:0 .3em 0 .8em}
#avvisi{margin:1em 0;padding:.6em 1em;background:#fff4e0;border-left:4px solid #9a4f00;border-radius:8px}#avvisi:empty{display:none}#avvisi li{margin:.2em 0}#avvisi .verifica{color:#7a4a00}
#sez-corsi{margin:1em 0;border:1px solid #c9d6ea;border-radius:8px;padding:.6em 1em;background:#f5f8fd}
#sez-corsi h3{margin:.2em 0;font-size:1.05em;color:#163f73}.cs-switch{cursor:pointer}
#cs-miei{list-style:none;padding:0;margin:.4em 0;display:flex;flex-wrap:wrap;gap:.4em}
#cs-miei li{background:#fff;border:1px solid #9fb6da;border-radius:20px;padding:.25em .4em .25em .8em;display:flex;flex-wrap:wrap;align-items:center;gap:.3em .5em}
#cs-miei button[data-x]{border:none;background:none;padding:.1em .4em}
@media (max-width:600px){#cs-miei li{width:100%;border-radius:10px}#cs-miei li .el-nome{flex:1 1 100%}}
#cs-cerca{width:100%;font-size:1em;padding:.4em .6em;border:1px solid #bbb;border-radius:6px;margin:.5em 0}
#cs-lista h4{margin:.8em 0 .2em;color:#163f73}#cs-lista ul{list-style:none;padding:0;margin:0}#cs-lista li{padding:.45em 0;border-bottom:1px solid #e1e8f3}
.cs-ch{cursor:pointer;margin-right:.3em}.btn-blu{border-color:#1f5fa8;color:#163f73}
#cs-offerta summary{cursor:pointer;font-weight:600;color:#163f73}
#sez-elettivi{margin:1em 0;border:1px solid #cfe5d0;border-radius:8px;padding:.6em 1em;background:#f6fbf6}
#sez-elettivi h3{margin:.2em 0;font-size:1.05em;color:#1b5e20}
#el-miei{list-style:none;padding:0;margin:.4em 0;display:flex;flex-wrap:wrap;gap:.4em}
#el-miei li{background:#fff;border:1px solid #9cc79f;border-radius:20px;padding:.25em .4em .25em .8em;display:flex;flex-wrap:wrap;align-items:center;gap:.3em .5em}
@media (max-width:600px){#el-miei li{width:100%;border-radius:10px}#el-miei li .el-nome{flex:1 1 100%}}
#el-miei button{border:none;background:none;padding:.1em .4em;font-size:.95em}
#el-offerta summary{cursor:pointer;font-weight:600;color:#1b5e20;margin-top:.3em}
.el-filtri{display:flex;flex-wrap:wrap;gap:.5em 1em;align-items:center;margin:.5em 0}
#el-cerca{flex:1 1 16em;font-size:1em;padding:.4em .6em;border:1px solid #bbb;border-radius:6px}
#el-lista h4{margin:.8em 0 .2em;color:#1b5e20}
#el-lista ul{list-style:none;padding:0;margin:0}#el-lista li{padding:.45em 0;border-bottom:1px solid #e3efe3}
#el-lista label{font-weight:600;cursor:pointer}#el-lista small{color:#555}
#prossimi{margin:1em 0;padding:.6em 1em;background:#fdecea;border-radius:8px}#prossimi:empty{display:none}#prossimi li{margin:.2em 0}
.fc .fc-timegrid-event .fc-event-main{font-size:.82em;line-height:1.25}
.fc .fc-toolbar-title{font-size:1.2em;text-transform:capitalize}
@media (max-width:600px){.fc .fc-toolbar{flex-direction:column;gap:.4em}}
</style></head><body>
<h2>Orario lezioni – Medicina e Chirurgia (UniBo)</h2>
<div class="barra">
  <span><label for="anno">Anno</label> <select id="anno">__OPZIONI_ANNI__</select></span>
  <span><label for="canale">Canale</label> <select id="canale">__OPZIONI_CANALI__</select></span>
  <button class="prim" onclick="mostraLink()">📅 Aggiungi al mio calendario</button>
  <span class="legenda"><span style="background:#1f5fa8"></span>Lezioni<span style="background:#b3261e"></span>Esami<span style="background:#9a4f00"></span>Scadenze<span style="background:#2e7d32"></span>Elettivi<span style="background:#00695c"></span>Tirocini</span>
</div>
<details id="guida">
<summary>ℹ️ Come funziona questa pagina</summary>
<h4>Cosa trovi nel calendario</h4>
<ul>
<li><b>Lezioni obbligatorie</b> dell'anno e del canale scelti in alto, con gli <b>appelli d'esame</b> dei relativi corsi.</li>
<li><b>Scadenze</b> amministrative (tasse, ISEE…) e, per gli anni con tirocini, le <b>aperture delle iscrizioni ai tirocini</b>.</li>
<li><b>Attività elettive</b>: compaiono solo quelle che scegli nella sezione "I miei elettivi", in qualunque anno tu stia guardando.</li>
<li>Al 1° anno, le lezioni e gli esami del <b>semestre aperto</b>, per l'aula scelta o per chi segue online.</li>
<li>Chi deve seguire solo alcuni corsi (per esempio in Erasmus) può attivare <b>"Corsi singoli"</b>: il calendario mostra solo i corsi scelti, di qualunque anno.</li>
</ul>
<h4>Le tue scelte restano su questo dispositivo</h4>
<p>Anno, canale, elettivi e corsi singoli scelti e aula del semestre aperto vengono salvati <b>solo nel browser che stai usando</b>, su questo dispositivo:
non c'è nessun account e niente viene inviato da nessuna parte. Per questo:</p>
<ul>
<li>su un altro dispositivo (per esempio il computer invece del telefono) o in un altro browser le scelte vanno <b>rifatte</b>;</li>
<li>le scelte si perdono se cancelli i dati di navigazione del browser o se usi la navigazione privata/in incognito.</li>
</ul>
<p>Anno e canale sono anche nell'indirizzo della pagina (per esempio <code>?anno=4&amp;canale=ak</code>): salvalo nei preferiti o condividilo per ritrovare subito il tuo calendario.</p>
<h4>Calendario sul telefono (o su Google Calendar)</h4>
<p>Questa pagina mostra il calendario, ma puoi anche <b>aggiungerlo alla tua app calendario</b>, dove si aggiorna da solo:</p>
<ul>
<li><b>📅 Aggiungi al mio calendario</b> (in alto): lezioni obbligatorie, esami, scadenze e tirocini del tuo anno e canale.</li>
<li><b>📅 Aggiungi al telefono</b> accanto a ogni <b>elettivo</b> e a ogni <b>corso singolo</b>: un calendario separato per ciascuno.</li>
<li><b>📅 Link per il telefono</b> nel riquadro del semestre aperto (1° anno).</li>
</ul>
<p>I calendari aggiunti all'app sono <b>indipendenti dalle scelte fatte su questa pagina</b>: se cambi dispositivo o cancelli i dati del browser, quelli già aggiunti all'app continuano a funzionare.</p>
<h4>Aggiornamenti</h4>
<p>I dati vengono letti dai siti ufficiali dell'Università due volte al giorno (intorno alle 12:30 e alle 19:30).
Google Calendar ricarica i calendari aggiunti da indirizzo ogni qualche ora, quindi può mostrare le modifiche con un po' di ritardo.
Strumento non ufficiale: in caso di dubbio fa fede l'orario ufficiale del corso.</p>
</details>
<div id="avvisi"></div>
<div id="tirocini"></div>
<div id="semestre"></div>
<div id="prossimi"></div>
<div id="avviso" class="nota"></div>
<p id="cs-nota-barra" class="nota" style="display:none">📚 Modalità corsi singoli attiva: il calendario mostra solo i corsi scelti.</p>
<section id="sez-corsi" style="display:none">
<h3>📚 Corsi singoli <small id="cs-conto"></small></h3>
<label class="cs-switch"><input type="checkbox" id="cs-attivo"> <b>Mostra solo i corsi che scelgo</b>
<span class="nota">(per esempio per chi è in Erasmus o deve seguire solo alcuni corsi)</span></label>
<div id="cs-corpo" style="display:none">
<p class="nota">Il calendario mostra solo le lezioni e gli appelli dei corsi scelti qui, di qualunque anno, nel canale indicato;
anno e canale in alto non filtrano il calendario finché questa modalità è attiva. Anche questa scelta resta solo su questo dispositivo:
per avere i corsi sul telefono tocca <b>📅 Aggiungi al telefono</b> accanto a ciascuno.</p>
<ul id="cs-miei" class="chips"></ul>
<details id="cs-offerta" open>
<summary>Scegli i corsi</summary>
<input id="cs-cerca" type="search" placeholder="Cerca per nome del corso o docente" aria-label="Cerca corsi">
<div id="cs-lista"></div>
</details>
</div>
</section>
<section id="sez-elettivi">
<h3>🎓 I miei elettivi <small id="el-conto"></small></h3>
<p class="nota" id="el-vuoto">Non hai scelto attività elettive. Apri l'offerta qui sotto e seleziona quelle che segui:
compariranno nel calendario di questa pagina (in verde) qualunque anno tu stia guardando.</p>
<ul id="el-miei"></ul>
<p class="nota" id="el-telefono" style="display:none">Le attività scelte qui compaiono solo nel calendario di questa pagina e solo su questo dispositivo.
Per averle anche nel calendario del telefono, tocca <b>📅 Aggiungi al telefono</b> accanto a ciascuna: ogni elettivo ha il suo calendario, che si aggiorna da solo.</p>
<details id="el-offerta">
<summary>Scegli dall'offerta di attività a scelta <small id="el-tot"></small></summary>
<p class="nota">Elenco preso dai piani didattici: le attività a scelta si possono seguire anche in anni diversi da quello indicato.
Quelle senza lezioni in orario compariranno nel calendario appena l'università le pubblica.</p>
<div class="el-filtri">
  <input id="el-cerca" type="search" placeholder="Cerca per nome, modulo o docente" aria-label="Cerca attività elettive">
  <label><input type="checkbox" id="el-solo-lez"> solo con lezioni in orario</label>
  <label><input type="checkbox" id="el-ct"> mostra competenze trasversali</label>
</div>
<div id="el-lista" aria-live="polite"><p class="nota">Caricamento…</p></div>
</details>
</section>
<div id="cal"></div>

<div id="dlg-link" role="dialog" aria-modal="true" aria-labelledby="dlg-nome" onclick="if(event.target===this)chiudiLink()"><div class="box">
  <h3 id="dlg-nome" style="margin-top:0;color:#1b5e20"></h3>
  <p>Copia questo indirizzo e aggiungilo alla tua app calendario: il calendario si aggiornerà da solo.</p>
  <input id="dlg-url" readonly onclick="this.select()" aria-label="Indirizzo del calendario"> <small id="dlg-ok" class="nota"></small>
  <ul>
  <li><b>Android</b>: installa <i>ICSx⁵</i>, tocca <b>+</b> e incolla l'indirizzo; il calendario comparirà nell'app calendario (es. Google Calendar).</li>
  <li><b>iPhone</b>: Impostazioni → Calendario → Account → Aggiungi account → Altro → <i>Aggiungi calendario sottoscritto</i>.</li>
  <li><b>Google Calendar dal computer</b>: <i>Altri calendari</i> → <b>+</b> → <i>Da URL</i> → incolla l'indirizzo.</li>
  </ul>
  <button onclick="chiudiLink()">Chiudi</button>
</div></div>
<div id="dettaglio" onclick="if(event.target===this)chiudi()"><div class="box">
  <h3 id="d-titolo"></h3><p id="d-quando"></p><p id="d-luogo"></p><p id="d-docente"></p>
  <p id="d-iscr"></p><p id="d-completo" class="nota"></p><p id="d-note"></p>
  <button onclick="chiudi()">Chiudi</button>
</div></div>

<details id="sez-link">
<summary>Aggiungi il calendario al telefono o a Google Calendar</summary>
<p>Indirizzo del calendario selezionato (si aggiorna da solo due volte al giorno):</p>
<input id="url" readonly onclick="this.select()">
<button onclick="copiaUrl()">Copia indirizzo</button> <span id="copiato" class="nota"></span>
<ul>
<li><b>Google Calendar (dal computer)</b>: <i>Altri calendari</i> → <b>+</b> → <i>Da URL</i> → incolla l'indirizzo.
Compare poi anche nell'app sul telefono (Google aggiorna questi calendari ogni qualche ora).</li>
<li><b>Android</b>: in alternativa installa <i>ICSx⁵</i> e aggiungi l'indirizzo (aggiornamenti più rapidi).</li>
<li><b>iPhone</b>: Impostazioni → Calendario → Account → Aggiungi account → Altro → <i>Aggiungi calendario sottoscritto</i>.</li>
</ul>
<table><tr><th></th>__INTESTAZIONE__</tr>__RIGHE__</table>
</details>
__AVVISI__
<p><small>Le aperture delle iscrizioni ai tirocini (con promemoria il giorno prima e 15 minuti prima) sono nei calendari dell'anno corrispondente. Le attività elettive ("a scelta dello studente" nel piano didattico della coorte che frequenta ciascun anno) sono in una sezione a parte. Le scadenze (tasse, ISEE…) valgono dal 2° anno in poi: controlla sempre su Studenti Online. Gli appelli sono abbinati ad anno e canale in base al nome dell'insegnamento e al docente; l'orario di fine è indicativo e l'iscrizione si fa su AlmaEsami. Le lezioni divise in gruppi riportano "(fraz. X)" nel titolo; quelle comuni a entrambi i canali compaiono in tutti e due.
In caso di dubbio fa fede l'<a href="__CORSO_URL__">orario ufficiale</a>.
Ultimo aggiornamento: __ADESSO__. Strumento non ufficiale, non collegato all'Università di Bologna.</small></p>

<script>
const CONTEGGI = __CONTEGGI__;
const selAnno = document.getElementById('anno'), selCanale = document.getElementById('canale');
const mobile = window.matchMedia('(max-width:600px)').matches;
const nome = () => `medicina-anno${selAnno.value}-${selCanale.value}`;

function leggi(k){ try { return localStorage.getItem(k); } catch(e){ return null; } }
function salva(k,v){ try { localStorage.setItem(k,v); } catch(e){} }

// scelta iniziale: parametri nell'indirizzo (?anno=4&canale=ak), poi ultima scelta, poi default
const qs = new URLSearchParams(location.search);
const a0 = qs.get('anno') || leggi('anno'), c0 = (qs.get('canale') || leggi('canale') || '').toLowerCase();
if (a0 && [...selAnno.options].some(o => o.value === a0)) selAnno.value = a0;
if (c0 && [...selCanale.options].some(o => o.value === c0)) selCanale.value = c0;

const cal = new FullCalendar.Calendar(document.getElementById('cal'), {
  locale: 'it', firstDay: 1, timeZone: 'local', height: 'auto',
  initialView: mobile ? 'listWeek' : 'timeGridWeek',
  headerToolbar: mobile
    ? { left: 'prev,next today', center: 'title', right: 'listWeek,timeGridDay,dayGridMonth' }
    : { left: 'prev,next today', center: 'title', right: 'timeGridWeek,dayGridMonth,listWeek' },
  buttonText: { today: 'Oggi', week: 'Settimana', day: 'Giorno', month: 'Mese', list: 'Elenco' },
  allDayText: 'Avvisi', noEventsText: 'Nessuna lezione in questo periodo',
  hiddenDays: [0], slotMinTime: '08:00:00', slotMaxTime: '20:00:00', allDaySlot: true,
  slotLabelFormat: { hour: '2-digit', minute: '2-digit', hour12: false },
  eventTimeFormat: { hour: '2-digit', minute: '2-digit', hour12: false },
  nowIndicator: true, dayMaxEvents: 4,
  eventContent: info => {
    const p = info.event.extendedProps, t = info.view.type;
    if (p.scadenza) return true;
    if (t.startsWith('timeGrid'))
      return { html: `<b>${esc(info.timeText)}</b> ${esc(info.event.title)}<br><i>${esc(p.aula)}</i>` };
    if (t.startsWith('list'))
      return { html: `<b>${esc(info.event.title)}</b><br><small>${esc(p.aula)}</small>` };
    return true;  // vista mese: aspetto predefinito
  },
  eventClick: info => apri(info.event),
});
cal.render();

function esc(s){ return String(s || '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }

function carica(){
  salva('anno', selAnno.value); salva('canale', selCanale.value);
  history.replaceState(null, '', `?anno=${selAnno.value}&canale=${selCanale.value}`);
  document.getElementById('url').value = new URL(nome() + '.ics', location.href).href;
  const avviso = document.getElementById('avviso');
  cal.getEventSources().forEach(s => { if (!['scadenze', 'elettivi', 'semestre', 'corsi'].includes(s.id)) s.remove(); }); clearProssimi();
  if (csAttivo()) { avviso.textContent = ''; caricaCorsi(); return; }
  if (CONTEGGI[nome()] === undefined) { avviso.textContent = 'Orario non ancora disponibile per questo anno.'; return; }
  avviso.textContent = '';
  fetch(nome() + '.json', { cache: 'no-cache' })
    .then(r => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(ev => {
      cal.addEventSource(ev);
      prossimiEsami(ev);
      if (!ev.length) { avviso.textContent = 'Nessuna lezione pubblicata per questo anno e canale.'; return; }
      // se nel periodo visualizzato non c'è nulla, salta alla prossima lezione
      const v = cal.view, oggi = new Date();
      const inVista = ev.some(e => new Date(e.start) >= v.activeStart && new Date(e.start) < v.activeEnd);
      if (!inVista) {
        const prossima = ev.find(e => new Date(e.end) >= oggi) || ev[ev.length - 1];
        cal.gotoDate(prossima.start);
      }
    })
    .catch(() => { avviso.textContent = 'Impossibile caricare il calendario, riprova più tardi.'; });
}

// ---- corsi singoli (es. Erasmus): solo i corsi scelti, da qualunque anno, con il loro canale
let CS = null;
const csScelti = new Set(JSON.parse(leggi('corsi_scelti') || '[]'));   // "id|canale"
const csAttivo = () => leggi('cs_attivo') === '1';
const csNomeCanale = c => c === 'ak' ? 'A-K' : 'L-Z';
function caricaCorsi(){
  const src = cal.getEventSourceById('corsi'); if (src) src.remove();
  clearProssimi();
  if (!csAttivo() || !csScelti.size) { if (csAttivo()) document.getElementById('avviso').textContent = 'Modalità corsi singoli: scegli i corsi nella sezione "Corsi singoli".'; return; }
  const perFile = {};
  csScelti.forEach(k => { const [id, ch] = k.split('|'); const anno = id.split('-')[0]; (perFile[`medicina-anno${anno}-${ch}`] = perFile[`medicina-anno${anno}-${ch}`] || new Set()).add(id); });
  Promise.all(Object.entries(perFile).map(([f, ids]) => fetch(f + '.json', { cache: 'no-cache' })
      .then(r => r.ok ? r.json() : []).then(ev => ev.filter(e => ids.has(e.extendedProps && e.extendedProps.corso)))))
    .then(liste => {
      const ev = [].concat(...liste).sort((a, b) => a.start.localeCompare(b.start));
      if (!csAttivo()) return;
      cal.addEventSource({ id: 'corsi', events: ev });
      prossimiEsami(ev);
      const v = cal.view, oggi = new Date();
      if (ev.length && !ev.some(e => new Date(e.start) >= v.activeStart && new Date(e.start) < v.activeEnd)) {
        const p = ev.find(e => new Date(e.end || e.start) >= oggi) || ev[ev.length - 1]; cal.gotoDate(p.start);
      }
    }).catch(() => {});
}
function salvaCorsi(){ salva('corsi_scelti', JSON.stringify([...csScelti])); }
function disegnaMieiCorsi(){
  if (!CS) return;
  const miei = [...csScelti].map(k => { const [id, ch] = k.split('|'); const c = CS.elenco.find(x => x.id === id); return c && c.canali[ch] ? { c, ch, k } : null; }).filter(Boolean);
  document.getElementById('cs-conto').textContent = miei.length ? `(${miei.length})` : '';
  document.getElementById('cs-miei').innerHTML = miei.map(({ c, ch, k }) =>
    `<li><span class="el-nome">${esc(c.nome)} <small>(${esc(c.anno)}° anno, ${csNomeCanale(ch)})</small></span>
     <button class="btn-tel btn-blu" data-f="corso-${esc(c.id)}-${ch}.ics" data-n="${esc(c.nome + ' – ' + csNomeCanale(ch))}">📅 Aggiungi al telefono</button>
     <button data-x="${esc(k)}" aria-label="Togli ${esc(c.nome)}" title="Togli">✕</button></li>`).join('');
  document.querySelectorAll('#cs-miei [data-x]').forEach(b => b.onclick = () => { csScelti.delete(b.dataset.x); salvaCorsi(); disegnaMieiCorsi(); disegnaCorsi(); caricaCorsi(); });
  document.querySelectorAll('#cs-miei [data-f]').forEach(b => b.onclick = () => copiaLink(b.dataset.f, b.dataset.n));
}
function disegnaCorsi(){
  if (!CS) return;
  const q = document.getElementById('cs-cerca').value.trim().toLowerCase();
  const vis = CS.elenco.filter(c => !q || [c.nome, ...c.docenti].join(' ').toLowerCase().includes(q));
  const fd = x => new Date(x + 'T00:00').toLocaleDateString('it-IT', { day: 'numeric', month: 'short' });
  const gruppi = {};
  vis.forEach(c => (gruppi[c.anno] = gruppi[c.anno] || []).push(c));
  const lista = document.getElementById('cs-lista');
  lista.innerHTML = vis.length ? Object.entries(gruppi).map(([a, cs]) => `<h4>${esc(a)}° anno</h4><ul>` + cs.map(c =>
    `<li><b>${esc(c.nome)}</b><br>` + ['ak', 'lz'].filter(ch => c.canali[ch]).map(ch => { const i = c.canali[ch], k = `${c.id}|${ch}`;
      return `<label class="cs-ch"><input type="checkbox" value="${esc(k)}" ${csScelti.has(k) ? 'checked' : ''}> canale ${csNomeCanale(ch)}</label>
        <small>${i.lezioni} lezioni${i.lezioni ? ` dal ${esc(fd(i.dal))} al ${esc(fd(i.al))}` : ''}${i.appelli ? ` · ${i.appelli} appelli` : ''}</small>
        <button class="btn-tel btn-blu" data-f="corso-${esc(c.id)}-${ch}.ics" data-n="${esc(c.nome + ' – ' + csNomeCanale(ch))}">📅</button><br>`; }).join('') +
    `${c.docenti.length ? `<small>${esc(c.docenti.slice(0, 4).join(', '))}</small>` : ''}</li>`).join('') + '</ul>').join('')
    : '<p class="nota">Nessun corso corrisponde alla ricerca.</p>';
  lista.querySelectorAll('input').forEach(i => i.onchange = () => { i.checked ? csScelti.add(i.value) : csScelti.delete(i.value); salvaCorsi(); disegnaMieiCorsi(); caricaCorsi(); });
  lista.querySelectorAll('[data-f]').forEach(b => b.onclick = () => copiaLink(b.dataset.f, b.dataset.n));
}
function impostaModo(){
  const on = csAttivo();
  document.getElementById('cs-attivo').checked = on;
  document.getElementById('cs-corpo').style.display = on ? '' : 'none';
  document.getElementById('cs-nota-barra').style.display = on ? '' : 'none';
  if (!on) { const src = cal.getEventSourceById('corsi'); if (src) src.remove(); }
  carica();
}
document.getElementById('cs-attivo').onchange = ev => { salva('cs_attivo', ev.target.checked ? '1' : '0'); impostaModo(); };
document.getElementById('cs-cerca').addEventListener('input', disegnaCorsi);
fetch('corsi.json', { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).then(d => {
  if (!d || !d.elenco.length) return;
  CS = d; document.getElementById('sez-corsi').style.display = '';
  disegnaCorsi(); disegnaMieiCorsi();
}).catch(() => {});

function prossimiEsami(ev){
  const box = document.getElementById('prossimi'), oggi = new Date();
  const es = ev.filter(e => e.extendedProps && e.extendedProps.esame && new Date(e.start) >= oggi).slice(0, 6);
  box.innerHTML = '';
  if (!es.length) return;
  const f = d => new Date(d).toLocaleString('it-IT', { weekday:'short', day:'numeric', month:'short', hour:'2-digit', minute:'2-digit' });
  box.innerHTML = '<b>Prossimi appelli</b><ul>' + es.map((e, i) =>
    `<li><a href="#" data-i="${i}">${esc(f(e.start))} – ${esc(e.title.replace(/^Esame: /, ''))}</a>` +
    (e.extendedProps.iscrizioni ? ` <small>(lista iscrizioni ${esc(e.extendedProps.iscrizioni)})</small>` : '') + '</li>').join('') + '</ul>';
  box.querySelectorAll('a').forEach(a => a.onclick = ev2 => { ev2.preventDefault(); const e = es[a.dataset.i];
    cal.gotoDate(e.start); const fe = cal.getEvents().find(x => x.title === e.title && +x.start === +new Date(e.start)); if (fe) apri(fe); });
}
function clearProssimi(){ document.getElementById('prossimi').innerHTML = ''; }

function apri(e){
  const p = e.extendedProps, f = d => d.toLocaleString('it-IT', { weekday:'long', day:'numeric', month:'long', hour:'2-digit', minute:'2-digit' });
  document.getElementById('d-titolo').textContent = e.title;
  document.getElementById('d-quando').textContent = e.allDay
    ? `📅 ${e.start.toLocaleDateString('it-IT', { weekday:'long', day:'numeric', month:'long', year:'numeric' })}`
    : `🕑 ${f(e.start)} – ${e.end.toLocaleTimeString('it-IT', {hour:'2-digit', minute:'2-digit'})}`;
  document.getElementById('d-luogo').textContent = p.luogo ? `📍 ${p.luogo}` : '';
  document.getElementById('d-docente').textContent = p.docente ? `👤 ${p.docente}` : '';
  document.getElementById('d-iscr').textContent = p.iscrizioni ? `✍️ Lista iscrizioni ${p.iscrizioni} (su AlmaEsami)` : '';
  document.getElementById('d-completo').textContent = p.completo;
  const n = document.getElementById('d-note'); n.textContent = '';
  if (p.note) n.append(`📝 ${p.note} `);
  if (p.link) { const a = document.createElement('a'); a.href = p.link; a.target = '_blank'; a.textContent = 'Pagina ufficiale'; n.append(a); }
  if (p.teams) { const a = document.createElement('a'); a.href = p.teams; a.target = '_blank'; a.textContent = 'Link Teams'; n.append(a); }
  document.getElementById('dettaglio').style.display = 'flex';
}
function chiudi(){ document.getElementById('dettaglio').style.display = 'none'; }
document.addEventListener('keydown', e => { if (e.key === 'Escape') chiudi(); });

function mostraLink(){ const d = document.getElementById('sez-link'); d.open = true; d.scrollIntoView({ behavior: 'smooth' }); }
function copiaUrl(){
  const i = document.getElementById('url'); i.select();
  const ok = () => document.getElementById('copiato').textContent = 'Copiato!';
  try { navigator.clipboard.writeText(i.value).then(ok, () => { document.execCommand('copy'); ok(); }); }
  catch(e){ document.execCommand('copy'); ok(); }
}

// scadenze amministrative: uguali per tutti, caricate una volta
fetch('avvisi.json', { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).then(av => {
  if (!av) return;
  cal.addEventSource({ id: 'scadenze', events: av.scadenze.map(s => ({
    title: '⚠ ' + s.titolo, start: s.data, allDay: true, classNames: ['scadenza'],
    extendedProps: { scadenza: true, completo: s.dettaglio || '', luogo: '', docente: '', aula: '',
      note: s.ora ? `Entro le ore ${s.ora}` : '', link: s.link || '' } })) });
  const oggi = new Date(); oggi.setHours(0, 0, 0, 0);
  const prossime = av.scadenze.filter(s => new Date(s.data + 'T00:00') >= oggi).slice(0, 4);
  const giorni = d => Math.round((new Date(d + 'T00:00') - oggi) / 864e5);
  const quando = d => { const g = giorni(d); return g === 0 ? 'oggi' : g === 1 ? 'domani' : `tra ${g} giorni`; };
  const fd = d => new Date(d + 'T00:00').toLocaleDateString('it-IT', { day: 'numeric', month: 'long', year: 'numeric' });
  let h = '';
  if (prossime.length) h += '<b>⚠ Scadenze</b><ul>' + prossime.map(s =>
    `<li><b>${esc(fd(s.data))}${s.ora ? ' ore ' + esc(s.ora) : ''}</b> <small>(${quando(s.data)})</small> – ` +
    `<a href="${esc(s.link)}" target="_blank" rel="noopener">${esc(s.titolo)}</a></li>`).join('') + '</ul>';
  if (av.da_verificare && av.da_verificare.length) h += '<details class="verifica"><summary>Altre date trovate sulle pagine ufficiali (da verificare)</summary><ul>' +
    av.da_verificare.map(s => `<li><b>${esc(fd(s.data))}</b>: ${esc(s.frase)} – <a href="${esc(s.link)}" target="_blank" rel="noopener">${esc(s.fonte)}</a></li>`).join('') + '</ul></details>';
  document.getElementById('avvisi').innerHTML = h;
}).catch(() => {});

// attività elettive
let EL = null;
const elScelti = new Set(JSON.parse(leggi('elettivi2') || '[]'));
const daCodice = id => EL && EL.elenco.find(e => e.id === id);
function copiaLink(file, nome){
  const u = new URL(file, location.href).href;
  document.getElementById('dlg-nome').textContent = nome ? `Calendario: ${nome}` : 'Calendario';
  const i = document.getElementById('dlg-url'); i.value = u;
  const ok = document.getElementById('dlg-ok'); ok.textContent = '';
  document.getElementById('dlg-link').style.display = 'flex';
  i.select();
  try { navigator.clipboard.writeText(u).then(() => ok.textContent = '✓ Indirizzo copiato', () => {}); } catch(e){}
}
function chiudiLink(){ document.getElementById('dlg-link').style.display = 'none'; }
document.addEventListener('keydown', e => { if (e.key === 'Escape') chiudiLink(); });
function infoElettivo(e){
  const fd = x => new Date(x + 'T00:00').toLocaleDateString('it-IT', { day: 'numeric', month: 'short' });
  const p = [];
  if (e.anni.length) p.push(`indicata per il ${e.anni.join('°, ')}° anno`);
  if (e.periodo) p.push(e.periodo);
  if (e.cfu) p.push(`${e.cfu} CFU`);
  p.push(e.lezioni ? `${e.lezioni} ${e.lezioni === 1 ? 'lezione' : 'lezioni'} dal ${fd(e.dal)} al ${fd(e.al)}` : 'lezioni non ancora in orario');
  if (e.appelli) p.push(`${e.appelli} ${e.appelli === 1 ? 'appello' : 'appelli'}`);
  if (e.docenti.length) p.push(e.docenti.slice(0, 3).join(', '));
  return p.join(' · ');
}
function aggiornaElettivi(){
  salva('elettivi2', JSON.stringify([...elScelti]));
  const src = cal.getEventSourceById('elettivi'); if (src) src.remove();
  if (!EL) return;
  const scelti = EL.elenco.filter(e => elScelti.has(e.id));
  document.getElementById('el-conto').textContent = scelti.length ? `(${scelti.length})` : '';
  document.getElementById('el-vuoto').style.display = scelti.length ? 'none' : '';
  document.getElementById('el-telefono').style.display = scelti.length ? '' : 'none';
  document.getElementById('el-miei').innerHTML = scelti.map(e =>
    `<li title="${esc(infoElettivo(e))}"><span class="el-nome">${esc(e.nome)}${e.lezioni ? '' : ' <small>(non ancora in orario)</small>'}</span>
     <button class="btn-tel" data-l="${esc(e.id)}" aria-label="Aggiungi ${esc(e.nome)} al calendario del telefono">📅 Aggiungi al telefono</button>
     <button data-x="${esc(e.id)}" aria-label="Togli ${esc(e.nome)}" title="Togli">✕</button></li>`).join('');
  document.querySelectorAll('#el-miei [data-x]').forEach(b => b.onclick = () => { elScelti.delete(b.dataset.x); aggiornaElettivi(); disegnaOfferta(); });
  document.querySelectorAll('#el-miei [data-l]').forEach(b => b.onclick = () => { const e = daCodice(b.dataset.l); copiaLink(`elettivo-${b.dataset.l.toLowerCase()}.ics`, e ? e.nome : ''); });
  cal.addEventSource({ id: 'elettivi', events: EL.eventi.filter(e => elScelti.has(e.extendedProps.elettivo)) });
}
function disegnaOfferta(){
  if (!EL) return;
  const q = document.getElementById('el-cerca').value.trim().toLowerCase();
  const soloLez = document.getElementById('el-solo-lez').checked, ct = document.getElementById('el-ct').checked;
  const vis = EL.elenco.filter(e => (ct || !e.trasversale) && (!soloLez || e.lezioni) &&
    (!q || [e.nome, e.codice, ...e.moduli, ...e.docenti].join(' ').toLowerCase().includes(q)));
  const gruppi = {};
  vis.forEach(e => { const g = e.trasversale ? 'Competenze trasversali (offerta di Ateneo)' :
    e.anni.length ? `Indicate per il ${e.anni[0]}° anno` : 'Altre'; (gruppi[g] = gruppi[g] || []).push(e); });
  const lista = document.getElementById('el-lista');
  lista.innerHTML = vis.length ? Object.entries(gruppi).map(([g, es]) => `<h4>${esc(g)}</h4><ul>` + es.map(e =>
    `<li><label><input type="checkbox" value="${esc(e.id)}" ${elScelti.has(e.id) ? 'checked' : ''}> ${esc(e.nome)}</label><br>
     <small>${esc(infoElettivo(e))}</small>${e.moduli.length ? `<br><small>Moduli: ${esc(e.moduli.join('; '))}</small>` : ''}
     <br><button class="btn-tel" data-l="${esc(e.id)}" aria-label="Aggiungi ${esc(e.nome)} al calendario del telefono">📅 Aggiungi al telefono</button></li>`).join('') + '</ul>').join('')
    : '<p class="nota">Nessuna attività corrisponde alla ricerca.</p>';
  lista.querySelectorAll('input').forEach(c => c.onchange = () => { c.checked ? elScelti.add(c.value) : elScelti.delete(c.value); aggiornaElettivi(); });
  lista.querySelectorAll('[data-l]').forEach(b => b.onclick = () => copiaLink(`elettivo-${b.dataset.l.toLowerCase()}.ics`, b.closest('li').querySelector('label').textContent.trim()));
}
['el-cerca', 'el-solo-lez', 'el-ct'].forEach(id => document.getElementById(id).addEventListener('input', disegnaOfferta));
fetch('elettivi.json', { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).then(d => {
  if (!d || !d.elenco.length) { document.getElementById('el-lista').innerHTML = '<p class="nota">Offerta di attività a scelta non disponibile al momento.</p>'; return; }
  EL = d;
  document.getElementById('el-tot').textContent = `(${d.elenco.filter(e => !e.trasversale).length} attività)`;
  disegnaOfferta(); aggiornaElettivi();
}).catch(() => { document.getElementById('el-lista').innerHTML = '<p class="nota">Impossibile caricare l\'offerta, riprova più tardi.</p>'; });

// tirocini: aperture delle iscrizioni per l'anno scelto
let TIR = null;
function mostraTirocini(){
  const box = document.getElementById('tirocini'); box.innerHTML = '';
  if (!TIR) return;
  const righe = TIR.tirocini.filter(t => t.anno === selAnno.value && t.apertura);
  if (!righe.length) return;
  const oggi = new Date(); oggi.setHours(0, 0, 0, 0);
  const fd = d => new Date(d + 'T00:00').toLocaleDateString('it-IT', { day: 'numeric', month: 'long', year: 'numeric' });
  const fb = d => d ? new Date(d + 'T00:00').toLocaleDateString('it-IT', { day: 'numeric', month: 'short' }) : '–';
  const tra = d => { const g = Math.round((new Date(d + 'T00:00') - oggi) / 864e5); return g === 0 ? 'oggi' : g === 1 ? 'domani' : `tra ${g} giorni`; };
  righe.sort((a, b) => a.apertura.localeCompare(b.apertura));
  const future = righe.filter(t => new Date(t.apertura + 'T00:00') >= oggi), passate = righe.filter(t => !future.includes(t));
  const voce = (t, fut) => `<li class="${fut ? '' : 'passata'}"><b>${esc(t.nome.charAt(0) + t.nome.slice(1).toLowerCase())}</b>
    (${esc(t.durata)} sett.) – iscrizioni ${fut ? 'dal' : 'aperte il'} <b>${esc(fd(t.apertura))}${t.ora ? ' ore ' + esc(t.ora) : ''}</b>
    ${fut ? `<small>(${tra(t.apertura)})</small>` : ''}<br><small>periodi dal ${esc(fb(t.primo))} · ultimo dal ${esc(fb(t.inizio_ultimo))} al ${esc(fb(t.fine_ultimo))}</small></li>`;
  const sosp = TIR.sospensioni.map(s => `${fb(s.dal)} – ${fb(s.al)}`).join(', ');
  box.innerHTML = `<h3>🩺 Tirocini ${esc(selAnno.value)}° anno – iscrizioni</h3>` +
    (future.length ? '<ul>' + future.map(t => voce(t, true)).join('') + '</ul>' : '<p class="nota">Nessuna iscrizione in arrivo per quest\'anno.</p>') +
    (passate.length ? `<details><summary class="nota">Iscrizioni già aperte (${passate.length})</summary><ul>${passate.map(t => voce(t, false)).join('')}</ul></details>` : '') +
    (sosp ? `<p class="nota">Tirocini sospesi: ${esc(sosp)}.</p>` : '') +
    `<p class="nota">Iscrizione da Studenti Online (icona "Tirocinio Medicina"). Fa fede il <a href="${esc(TIR.link)}" target="_blank" rel="noopener">calendario ufficiale</a>, diviso per anno di immatricolazione.</p>`;
}
fetch('tirocini.json', { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).then(d => { TIR = d; mostraTirocini(); }).catch(() => {});

// semestre aperto (1° anno): lezioni per aula o online, ed esami
let SA = null;
function mostraSemestre(){
  const box = document.getElementById('semestre');
  const src = cal.getEventSourceById('semestre'); if (src) src.remove();
  box.innerHTML = '';
  if (!SA || selAnno.value !== '1' || (!SA.eventi.length)) return;
  const scelta = leggi('sa_aula') || 'online';
  const opz = [['online', 'Online (segue l\'aula collegata in streaming)']].concat(SA.aule.map(a => [a.nome, 'Aula ' + a.nome]));
  const file = scelta === 'online' ? 'semestre-aperto-online.ics' : ((SA.aule.find(a => a.nome === scelta) || {}).file || 'semestre-aperto-online.ics');
  const lez = SA.eventi.filter(e => !e.extendedProps.sa_esame);
  const fd = d => new Date(d + 'T00:00').toLocaleDateString('it-IT', { day: 'numeric', month: 'long', year: 'numeric' });
  const dal = lez.length ? lez.map(e => e.start).sort()[0].slice(0, 10) : '', al = lez.length ? lez.map(e => e.start).sort().pop().slice(0, 10) : '';
  box.innerHTML = `<h3>📚 Semestre aperto (Chimica, Fisica, Biologia)</h3>
    <label>Segui le lezioni <select id="sa-aula" aria-label="Aula o online">${opz.map(([v, t]) => `<option value="${esc(v)}" ${v === scelta ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></label>
    <button id="sa-link">📅 Link per il telefono</button>
    ${lez.length ? `<p class="nota">Lezioni dal ${esc(fd(dal))} al ${esc(fd(al))}, nel calendario qui sotto.</p>` : ''}
    ${SA.esami.length ? `<p><b>Esami:</b> ${SA.esami.map(e => `${esc(e.nome.toLowerCase())} ${esc(fd(e.data))}`).join(' · ')} <small>(luogo e orario di convocazione nel bando)</small></p>` : ''}
    <p class="nota">Le aule cambiano durante il semestre: "online" segue sempre l'aula collegata in streaming. Fa fede la <a href="${esc(SA.link)}" target="_blank" rel="noopener">pagina ufficiale</a>.</p>`;
  document.getElementById('sa-aula').onchange = ev => { salva('sa_aula', ev.target.value); mostraSemestre(); };
  document.getElementById('sa-link').onclick = () => copiaLink(file, 'Semestre aperto – ' + (scelta === 'online' ? 'online' : 'aula ' + scelta));
  cal.addEventSource({ id: 'semestre', events: lez.filter(e => scelta === 'online' ? e.extendedProps.sa_online : e.extendedProps.sa_aula === scelta) });
}
fetch('semestre.json', { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).then(d => { SA = d; mostraSemestre(); }).catch(() => {});

selAnno.onchange = selCanale.onchange = () => { carica(); mostraTirocini(); mostraSemestre(); };
impostaModo();
</script>
</body></html>
"""


def scrivi_indice(risultati, errori):
    adesso = dt.datetime.now(orario.TZ).strftime("%d/%m/%Y alle %H:%M")
    conteggi, righe = {}, []
    for anno in ANNI:
        celle = []
        for canale in CANALI:
            nome = f"medicina-anno{anno}-{canale.lower()}"
            if os.path.exists(os.path.join(OUT, nome + ".json")):
                n = risultati.get((anno, canale))
                conteggi[nome] = n if n is not None else -1
                celle.append(f"<td><a href='{nome}.ics'>{canale[0]}-{canale[1]}</a> "
                             f"<small>({n if n is not None else 'non aggiornato'})</small></td>")
            else:
                celle.append("<td><small>non disponibile</small></td>")
        righe.append(f"<tr><th>{anno}° anno</th>{''.join(celle)}</tr>")

    opz_anni = "".join(f"<option value='{a}'>{a}°</option>" for a in ANNI)
    opz_canali = "".join(f"<option value='{c.lower()}'>{c[0]}-{c[1]}</option>" for c in CANALI)
    intest = "".join(f"<th>Canale {c[0]}-{c[1]}</th>" for c in CANALI)
    avvisi = "".join(f"<p class='err'>⚠ {html.escape(e)}</p>" for e in errori)

    pagina = (PAGINA
              .replace("__OPZIONI_ANNI__", opz_anni)
              .replace("__OPZIONI_CANALI__", opz_canali)
              .replace("__INTESTAZIONE__", intest)
              .replace("__RIGHE__", "".join(righe))
              .replace("__AVVISI__", avvisi)
              .replace("__CORSO_URL__", html.escape(orario.CORSO_URL))
              .replace("__ADESSO__", adesso)
              .replace("__CONTEGGI__", json.dumps(conteggi)))
    scrivi(os.path.join(OUT, "index.html"), pagina)


if __name__ == "__main__":
    main()
