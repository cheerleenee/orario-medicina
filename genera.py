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
import sys

os.environ.setdefault("OUT_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orario  # noqa: E402
import esami  # noqa: E402
import avvisi  # noqa: E402
import hashlib  # noqa: E402

ANNI = [a.strip() for a in os.environ.get("ANNI", "1,2,3,4,5,6").split(",") if a.strip()]
CANALI = [c.strip().upper() for c in os.environ.get("CANALI", "AK,LZ").split(",") if c.strip()]
OUT = orario.OUT_DIR


def scrivi(path, testo):
    with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(testo)
    os.replace(path + ".tmp", path)


def evento_json(lez):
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
        },
    }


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


def esame_json(a):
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

    for anno in ANNI:
        try:
            tutte, viste = [], set()
            for a, b in orario.blocchi_mensili(inizio, fine):
                for lez in orario.scarica(anno, a, b):
                    k = (lez.get("extCode"), lez.get("start"))
                    if k not in viste:
                        viste.add(k)
                        tutte.append(lez)
        except Exception as e:  # noqa: BLE001
            errori.append(f"{anno}° anno: {e}")
            orario.log(f"ERRORE anno {anno}: {e} (file precedenti mantenuti)")
            continue
        if not tutte:
            orario.log(f"anno {anno}: nessuna lezione pubblicata (file precedenti mantenuti)")
            continue
        idx = esami.indice_corsi(tutte, orario.canale_di)
        for canale in CANALI:
            orario.CANALE = canale
            tenute = sorted((l for l in tutte if orario.da_tenere(l)), key=lambda x: x["start"])
            app = esami.appelli_per(appelli, idx, canale) if appelli else []
            base = os.path.join(OUT, orario.nome_file(anno))
            ics = orario.genera_ics(anno, tenute)
            ics = ics.replace("END:VCALENDAR\r\n", eventi_esami_ics(app) + ics_scadenze + "END:VCALENDAR\r\n")
            scrivi(base, ics)
            eventi = [evento_json(l) for l in tenute] + [esame_json(a) for a in app]
            scrivi(base[:-4] + ".json", json.dumps(eventi, ensure_ascii=False))
            risultati[(anno, canale)] = len(tenute)
            orario.log(f"anno {anno} canale {canale}: {len(tenute)} lezioni, {len(app)} appelli")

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
summary{cursor:pointer;font-weight:600;font-size:1.1em}
.fc .fc-event{cursor:pointer}
.fc .esame,.fc .esame .fc-event-main{background:#b3261e;border-color:#b3261e;color:#fff}
.fc-list .esame td{background:#fdecea}.fc-list .esame .fc-list-event-dot{border-color:#b3261e}
.fc-daygrid .esame{color:#b3261e;background:none}
.legenda span{display:inline-block;width:.9em;height:.9em;border-radius:2px;vertical-align:-.1em;margin:0 .3em 0 .8em}
#avvisi{margin:1em 0;padding:.6em 1em;background:#fff4e0;border-left:4px solid #e08600;border-radius:8px}#avvisi:empty{display:none}#avvisi li{margin:.2em 0}#avvisi .verifica{color:#7a4a00}
.fc .scadenza,.fc .scadenza .fc-event-main{background:#e08600;border-color:#e08600;color:#fff}.fc-list .scadenza td{background:#fff4e0}.fc-list .scadenza .fc-list-event-dot{border-color:#e08600}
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
  <span class="legenda"><span style="background:#3788d8"></span>Lezioni<span style="background:#b3261e"></span>Esami<span style="background:#e08600"></span>Scadenze</span>
</div>
<div id="avvisi"></div>
<div id="prossimi"></div>
<div id="avviso" class="nota"></div>
<div id="cal"></div>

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
<p><small>Le scadenze (tasse, ISEE…) valgono dal 2° anno in poi: controlla sempre su Studenti Online. Gli appelli sono abbinati ad anno e canale in base al nome dell'insegnamento e al docente; l'orario di fine è indicativo e l'iscrizione si fa su AlmaEsami. Le lezioni divise in gruppi riportano "(fraz. X)" nel titolo; quelle comuni a entrambi i canali compaiono in tutti e due.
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
  allDayText: 'Scad.', noEventsText: 'Nessuna lezione in questo periodo',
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
  cal.getEventSources().forEach(s => { if (s.id !== 'scadenze') s.remove(); }); clearProssimi();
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

selAnno.onchange = selCanale.onchange = carica;
carica();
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
