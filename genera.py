#!/usr/bin/env python3
"""
Genera in docs/ un calendario .ics per ogni anno di corso e canale,
più una pagina index.html con i link. Usato da GitHub Actions.
Riusa orario.py (stessa cartella).
"""
import datetime as dt
import html
import os
import sys

os.environ.setdefault("OUT_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orario  # noqa: E402

ANNI = [a.strip() for a in os.environ.get("ANNI", "1,2,3,4,5,6").split(",") if a.strip()]
CANALI = [c.strip().upper() for c in os.environ.get("CANALI", "AK,LZ").split(",") if c.strip()]
OUT = orario.OUT_DIR


def main():
    os.makedirs(OUT, exist_ok=True)
    inizio, fine = orario.intervallo_date()
    risultati, errori = {}, []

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
        for canale in CANALI:
            orario.CANALE = canale
            tenute = [l for l in tutte if orario.da_tenere(l)]
            path = os.path.join(OUT, orario.nome_file(anno))
            with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
                f.write(orario.genera_ics(anno, tenute))
            os.replace(path + ".tmp", path)
            risultati[(anno, canale)] = len(tenute)
            orario.log(f"anno {anno} canale {canale}: {len(tenute)} lezioni")

    scrivi_indice(risultati, errori)
    if errori and not risultati:
        sys.exit(1)


def scrivi_indice(risultati, errori):
    adesso = dt.datetime.now(orario.TZ).strftime("%d/%m/%Y alle %H:%M")
    righe = []
    for anno in ANNI:
        celle = []
        for canale in CANALI:
            nome = f"medicina-anno{anno}-{canale.lower()}.ics"
            if os.path.exists(os.path.join(OUT, nome)):
                n = risultati.get((anno, canale))
                info = f"{n} lezioni" if n is not None else "non aggiornato"
                celle.append(
                    f"<td><button onclick=\"copia('{nome}')\">{canale[0]}-{canale[1]}</button>"
                    f"<br><small>{info}</small></td>"
                )
            else:
                celle.append("<td><small>non disponibile</small></td>")
        righe.append(f"<tr><th>{anno}° anno</th>{''.join(celle)}</tr>")
    avvisi = "".join(f"<p class='err'>⚠ {html.escape(e)}</p>" for e in errori)

    pagina = f"""<!doctype html>
<html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Orario lezioni Medicina e Chirurgia UniBo – calendari</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:42em;margin:2em auto;padding:0 1em;line-height:1.5;color:#222}}
table{{border-collapse:collapse;margin:1em 0}} th,td{{padding:.5em 1em;border-bottom:1px solid #ddd;text-align:center}}
th{{text-align:left}} button{{font-size:1em;padding:.3em 1em;cursor:pointer}}
#url{{width:100%;font-family:monospace;padding:.4em;margin-top:.5em}} .err{{color:#a00}}
small{{color:#666}} h3{{margin-top:2em}}
</style></head><body>
<h2>Orario lezioni – Medicina e Chirurgia (UniBo)</h2>
<p>Calendari da aggiungere al telefono o a Google Calendar, con tutte le lezioni del semestre
filtrate per canale. Si aggiornano due volte al giorno dall'orario ufficiale.</p>
<p>Clicca sul tuo anno e canale per copiare l'indirizzo:</p>
<table><tr><th></th>{''.join(f'<th>Canale {c[0]}-{c[1]}</th>' for c in CANALI)}</tr>{''.join(righe)}</table>
<input id="url" readonly placeholder="l'indirizzo copiato apparirà qui">
{avvisi}
<h3>Come aggiungerlo</h3>
<ul>
<li><b>Google Calendar (dal computer)</b>: <i>Altri calendari</i> → <b>+</b> → <i>Da URL</i> → incolla l'indirizzo.
Compare poi anche nell'app sul telefono (Google aggiorna questi calendari ogni qualche ora).</li>
<li><b>Android</b>: in alternativa installa <i>ICSx⁵</i> e aggiungi l'indirizzo (aggiornamenti più rapidi).</li>
<li><b>iPhone</b>: Impostazioni → Calendario → Account → Aggiungi account → Altro → <i>Aggiungi calendario sottoscritto</i>.</li>
</ul>
<p><small>Le lezioni divise in gruppi riportano "(fraz. X)" nel titolo. Le lezioni comuni a entrambi i canali sono
incluse in tutti e due. In caso di dubbio fa fede l'<a href="{html.escape(orario.CORSO_URL)}">orario ufficiale</a>.
Ultimo aggiornamento: {adesso}. Strumento non ufficiale, non collegato all'Università di Bologna.</small></p>
<script>
function copia(n){{const u=new URL(n,location.href).href;const i=document.getElementById('url');i.value=u;i.select();
try{{navigator.clipboard.writeText(u)}}catch(e){{}}}}
</script>
</body></html>
"""
    with open(os.path.join(OUT, "index.html"), "w", encoding="utf-8") as f:
        f.write(pagina)


if __name__ == "__main__":
    main()
