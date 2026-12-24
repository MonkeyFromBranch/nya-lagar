#!/usr/bin/env python3
"""Hämtar underlag om nya svenska lagar och EU-regler från officiella öppna källor.

python3 hamta.py nya 2026-12-17          allt nytt sedan datumet, en rad per post
python3 hamta.py text sfs-2026-2236      en svensk författning i fulltext
python3 hamta.py text 32026R2704         en EU-rättsakt i fulltext på svenska (CELEX-nummer)
python3 hamta.py antal 2026-12-24        antal EU-förordningar och direktiv för veckan och månaden

Avslutas med felkod 1 om någon källa inte svarar.
"""
import csv
import datetime as dt
import html
import io
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

RIKSDAGEN = "https://data.riksdagen.se"
REGERINGEN = "https://www.regeringen.se/regeringsarenden"
EU = "https://publications.europa.eu"
TYPER = '"REG","REG_IMPL","REG_DEL","DIR","DIR_DEL","DIR_IMPL"'
# EU:s servrar är inte i takt: samma fråga gav 122 rättsakter ena gången och 142 nästa.
# Därför ställs den många gånger och svaren slås ihop.
EU_FRAGOR = 14


def hamta(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "nya-lagar/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=90) as svar:
        return svar.read().decode("utf-8", "replace")


def ren(text):
    text = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def riksdagslista(**fragor):
    """Alla sidor i en dokumentlista."""
    ut, sida = [], 1
    while True:
        fraga = urllib.parse.urlencode({**fragor, "sort": "datum", "sortorder": "desc", "utformat": "json", "p": sida})
        lista = json.loads(hamta(f"{RIKSDAGEN}/dokumentlista/?{fraga}"))["dokumentlista"]
        dokument = lista.get("dokument") or []
        ut += dokument
        if not dokument or sida >= int(lista.get("@sidor") or 1):
            return ut
        sida += 1


def riksmote(dag):
    start = dag.year if dag.month >= 9 else dag.year - 1
    return f"{start}/{(start + 1) % 100:02d}"


def forfattningar(fran):
    for d in riksdagslista(doktyp="sfs", **{"from": fran.isoformat(), "tom": dt.date.today().isoformat()}):
        yield f"{d['datum'][:10]} | sfs-{d['beteckning'].replace(':', '-')} | {d['titel']}"


def riksdagsbeslut(fran):
    """Utskottsförslag som riksdagen har beslutat om, med riksdagens egen sammanfattning."""
    # Ett betänkande kan vara skrivet flera veckor före beslutet.
    tidigast = fran - dt.timedelta(days=60)
    for d in riksdagslista(doktyp="bet", rm=riksmote(dt.date.today()), **{"from": tidigast.isoformat()}):
        beslut = (d.get("beslutsdag") or "")[:10]
        if fran.isoformat() <= beslut <= dt.date.today().isoformat():
            yield f"{beslut} | {d['beteckning']} | {d['titel']} | {ren(d.get('notis'))[:900]}"


def regeringsbeslut(fran):
    """Regeringens beslutslistor. Här syns ändringar i gamla lagar, som sfs-listan saknar."""
    idag, dag, veckor = dt.date.today(), fran, []
    while dag <= idag + dt.timedelta(days=6):
        ar, vecka, _ = dag.isocalendar()
        if (ar, vecka) not in veckor and dt.date.fromisocalendar(ar, vecka, 1) <= idag:
            veckor.append((ar, vecka))
        dag += dt.timedelta(days=1)
    for ar, vecka in veckor:
        url = f"{REGERINGEN}/regeringsarenden-vecka-{vecka}-{ar}/"
        try:
            text = ren(hamta(url))
        except urllib.error.HTTPError as fel:
            if fel.code != 404:
                raise
            yield f"vecka {vecka} {ar}: listan finns inte än ({url})"
            continue
        yield f"vecka {vecka} {ar}: {url}"
        for m in re.finditer(r"Utfärdande av (?:lag|förordning).{0,600}?(?=Regeringsärendenummer)", text):
            yield "  " + m.group(0).strip()


def eu_rader(fran, till=None):
    slut = f'&& ?d <= "{till.isoformat()}"^^xsd:date' if till else ""
    fraga = f"""
PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?d ?celex ?t ?title (GROUP_CONCAT(DISTINCT ?ef; separator=" ") AS ?ikraft) WHERE {{
 ?w cdm:official-journal-act_date_publication ?d ; cdm:work_has_resource-type ?type ; cdm:resource_legal_id_celex ?celex .
 FILTER(?d >= "{fran.isoformat()}"^^xsd:date {slut})
 BIND(STRAFTER(STR(?type),"resource-type/") AS ?t)
 FILTER(?t IN ({TYPER}))
 OPTIONAL {{ ?w cdm:resource_legal_date_entry-into-force ?ef }}
 OPTIONAL {{ ?e cdm:expression_belongs_to_work ?w ;
   cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/SWE> ; cdm:expression_title ?title }}
}} GROUP BY ?d ?celex ?t ?title ORDER BY DESC(?d)"""
    data = urllib.parse.urlencode({"query": fraga, "format": "text/csv"}).encode()

    def fraga_en_gang(_):
        try:
            return list(csv.DictReader(io.StringIO(hamta(f"{EU}/webapi/rdf/sparql", data=data))))
        except OSError as fel:
            return fel

    with ThreadPoolExecutor(3) as pool:
        svar = list(pool.map(fraga_en_gang, range(EU_FRAGOR)))
    lyckade = [s for s in svar if isinstance(s, list)]
    if len(lyckade) < EU_FRAGOR * 2 / 3:
        raise next(s for s in svar if not isinstance(s, list))
    # R(04) sist i numret betyder rättelse av en äldre rättsakt.
    alla = {r["celex"]: r for s in lyckade for r in s if "(" not in r["celex"]}
    return sorted(alla.values(), key=lambda r: (r["d"], r["celex"]), reverse=True)


def eu(fran):
    for r in eu_rader(fran):
        yield f"{r['d']} | {r['celex']} | {r['t']} | ikraft {r['ikraft'] or '?'} | {r['title']}"


def nya(fran):
    fel = 0
    for namn, kalla in [
        ("SVENSKA FÖRFATTNINGAR (bara nya, inte ändringar)", forfattningar),
        ("RIKSDAGENS BESLUT", riksdagsbeslut),
        ("REGERINGENS BESLUTSLISTOR", regeringsbeslut),
        ("EU:S OFFICIELLA TIDNING", eu),
    ]:
        try:
            rader = list(kalla(fran))
        except Exception as e:  # en källa ska inte stoppa kontrollen av de andra
            fel += 1
            print(f"\n## {namn}: FEL {type(e).__name__}: {e}")
            continue
        print(f"\n## {namn}: {len(rader)} rader")
        print("\n".join(rader))
    return fel


def text(nummer):
    if nummer.startswith("sfs-"):
        return hamta(f"{RIKSDAGEN}/dokument/{nummer}.text")
    return ren(hamta(
        f"{EU}/resource/celex/{nummer}",
        headers={"Accept": "application/xhtml+xml", "Accept-Language": "swe"},
    ))


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("nya", "text", "antal"):
        sys.exit(__doc__)
    if sys.argv[1] == "text":
        print(text(sys.argv[2]))
        return
    dag = dt.date.fromisoformat(sys.argv[2])
    if sys.argv[1] == "nya":
        sys.exit(1 if nya(dag) else 0)
    rader = eu_rader(dag - dt.timedelta(days=30), dag)
    vecka = (dag - dt.timedelta(days=7)).isoformat()
    print(f"euAntalVecka {len({r['celex'] for r in rader if r['d'] >= vecka})}")
    print(f"euAntalManad {len({r['celex'] for r in rader})}")


if __name__ == "__main__":
    main()
