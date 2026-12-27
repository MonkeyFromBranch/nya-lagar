#!/usr/bin/env python3
"""Hämtar underlag om nya svenska lagar och EU-regler från officiella öppna källor.

python3 hamta.py fyll                    lägger in alla regler som saknas i regler.json och skriver underlag.txt
python3 hamta.py skriv svar.json         för in egna texter i regler.json, se UPPDATERA.md
python3 hamta.py beslut 2026-12-17       riksdagens beslut sedan datumet, med riksdagens sammanfattning
python3 hamta.py text sfs-2026-2236      en svensk författning i fulltext
python3 hamta.py text 32026R2704         en EU-rättsakt i fulltext på svenska (CELEX-nummer)

Avslutas med felkod 1 om någon källa inte svarar.
"""
import csv
import datetime as dt
import difflib
import html
import io
import json
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

RIKSDAGEN = "https://data.riksdagen.se"
EU = "https://publications.europa.eu"
TYPER = '"REG","REG_IMPL","REG_DEL","DIR","DIR_DEL","DIR_IMPL"'
# EU:s servrar är inte i takt: samma fråga gav 122 rättsakter ena gången och 142 nästa.
# Därför ställs den många gånger och svaren slås ihop.
EU_FRAGOR = 14
FIL = "regler.json"
UNDERLAG = "underlag.txt"
# Listan omfattar så här många dagar. Appen visar högst 30.
SPARA_DAGAR = 45
MANADER_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December"]
MANADER = ["januari", "februari", "mars", "april", "maj", "juni", "juli", "augusti", "september", "oktober",
           "november", "december"]


def hamta(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "nya-lagar/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=90) as svar:
        return svar.read().decode("utf-8", "replace")


def ren(text):
    text = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def riksdagslista(sort="datum", **fragor):
    """Dokumenten i en lista, de nyaste först."""
    sida = 1
    while True:
        fraga = urllib.parse.urlencode(
            {**fragor, "sort": sort, "sortorder": "desc", "utformat": "json", "sz": 200, "p": sida})
        lista = json.loads(hamta(f"{RIKSDAGEN}/dokumentlista/?{fraga}"))["dokumentlista"]
        dokument = lista.get("dokument") or []
        yield from dokument
        if not dokument or sida >= int(lista.get("@sidor") or 1):
            return
        sida += 1


def riksmote(dag):
    start = dag.year if dag.month >= 9 else dag.year - 1
    return f"{start}/{(start + 1) % 100:02d}"


def riksdagsbeslut(fran):
    """Utskottsförslag som riksdagen har beslutat om, med riksdagens egen sammanfattning."""
    # Ett betänkande kan vara skrivet flera veckor före beslutet.
    tidigast = fran - dt.timedelta(days=60)
    for d in riksdagslista(doktyp="bet", rm=riksmote(dt.date.today()), **{"from": tidigast.isoformat()}):
        beslut = (d.get("beslutsdag") or "")[:10]
        if fran.isoformat() <= beslut <= dt.date.today().isoformat():
            yield f"{beslut} | {d['beteckning']} | {d['titel']} | {ren(d.get('notis'))[:900]}"


SFS = re.compile(r"(\d{4}):(\d+)")
# Så märker riksdagen en paragraf som har ändrats: "... Lag (2026:1964)." eller "Har upphävts genom lag (2026:1964)."
MARKE = re.compile(r"(?:\b(?:Lag|Förordning|Kungörelse|Tillkännagivande)|genom\s+(?:lag|förordning))\s+\((\d{4}:\d+)\)")
PARAGRAF = re.compile(r"(?m)^(?:(?:\d+ kap\. )?\d+(?: [a-z])? §(?=\s+[A-ZÅÄÖ/])|Bilaga(?: \d+)?(?=\s*(?:/|$)))")


def nummer(sfs):
    return tuple(int(x) for x in sfs.split(":"))


def datum_i_ord(iso, manader=MANADER):
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {manader[d.month - 1]} {d.year}"


def ikraft(text):
    """Alla datum som nämns efter "träder i kraft", i ordning."""
    ut = []
    for m in re.finditer(r"träder i\s+kraft((?:(?!\n\n|\. ).){0,200})", text, re.S):
        for dag, manad, ar in re.findall(r"(\d{1,2})\s+(\w+)\s+(\d{4})", m.group(1)):
            if manad in MANADER:
                ut.append(dt.date(int(ar), MANADER.index(manad) + 1, int(dag)).isoformat())
    return sorted(set(ut))


def i_paragraf(text):
    """Datum ur märken som /Träder i kraft I:2027-01-01/ och /Upphör att gälla U:2027-01-01/."""
    return sorted(set(re.findall(r"I:(\d{4}-\d\d-\d\d)", text) or re.findall(r"U:(\d{4}-\d\d-\d\d)", text)))


def galler_text(datum, idag, ur_marken=False):
    """När regeln börjar gälla, på svenska och engelska."""
    if not datum:
        return "Datum framgår av lagtexten", "The date is in the legal text"
    # Ändras samma paragraf två gånger samma dag flyttar riksdagen den ena till dagen efter. Därför går det
    # inte att veta om ett märke med 2 eller 3 januari i själva verket är den 1 januari.
    if ur_marken:
        datum = [d for d in datum if not re.search(r"-01-0[23]$", d) or f"{d[:4]}-01-01" not in datum]
    if ur_marken and re.search(r"-01-0[23]$", datum[0]) and datum[0] > idag:
        return f"Från början av januari {datum[0][:4]}", f"From early January {datum[0][:4]}"
    sv, en = datum_i_ord(datum[0]), datum_i_ord(datum[0], MANADER_EN)
    if datum[0] <= idag:
        sv, en = f"Gäller sedan {sv}", f"In force since {en}"
    else:
        sv, en = f"Från {sv}", f"From {en}"
    if len(datum) > 1:
        sv += f", vissa delar från {datum_i_ord(datum[-1])}"
        en += f", some parts from {datum_i_ord(datum[-1], MANADER_EN)}"
    return sv, en


def skillnad(gammal, ny):
    """Orden som skiljer två lydelser åt."""
    gammal, ny = gammal.split(), ny.split()
    ut = []
    for vad, a, b, c, d in difflib.SequenceMatcher(None, gammal, ny, autojunk=False).get_opcodes():
        if vad != "equal":
            bort, till = " ".join(gammal[a:b]), " ".join(ny[c:d])
            ut.append(f"{' '.join(ny[max(0, c - 3):c])} [-{klipp(bort, 90)}-][+{klipp(till, 160)}+]")
    return " … ".join(ut)


def andrat(text, sfs):
    """De paragrafer som en ändring rör. Finns den gamla lydelsen kvar visas bara skillnaden."""
    text = text.split("\nÖvergångsbestämmelser\n")[0]
    starter = [m.start() for m in PARAGRAF.finditer(text)] + [len(text)]
    bitar = [text[a:b] for a, b in zip(starter, starter[1:])]
    ut, fore = [], ""
    for bit in bitar:
        namn = PARAGRAF.match(bit).group(0)
        if f"({sfs})" in bit:
            ny = bit[:bit.index(f"({sfs})")]
            datum = " ".join(re.findall(r"[IU]:\d{4}-\d\d-\d\d", ny))
            rent = [re.sub(r"\s+", " ", re.sub(r"/[^/]*\d{4}-\d\d-\d\d[^/]*/", "", x)) for x in (fore, ny)]
            if fore.startswith(namn) and "U:" in fore:
                ut.append(f"{namn} {datum} ÄNDRAT {skillnad(re.sub(MARKE, '', rent[0]), rent[1])}")
            else:
                ut.append(f"{datum} {rent[1]}")
        fore = bit
    return ut


def svenska(fran):
    """Alla nya författningar och alla ändringar i gamla som har kommit in hos riksdagen sedan datumet.

    En ändring har ingen egen post hos riksdagen. Den syns på att den gamla lagen är uppdaterad och har fått
    ett nytt SFS-nummer i texten.
    """
    dokument = []
    for d in riksdagslista(sort="systemdatum", doktyp="sfs"):
        if d["systemdatum"][:10] < fran.isoformat():
            break
        dokument.append(d)
    with ThreadPoolExecutor(5) as pool:
        texter = list(pool.map(lambda d: hamta(f"{RIKSDAGEN}/dokument/{d['id']}.text"), dokument))
    nya = {d["beteckning"]: d for d in dokument if SFS.fullmatch(d["beteckning"])}
    # Beslutsdagen finns bara för nya författningar. Numren delas ut i ordning, så de ger dagen för resten.
    dagar = sorted((nummer(s), d["datum"][:10]) for s, d in nya.items()
                   if d["datum"][:10] >= (fran - dt.timedelta(days=30)).isoformat())
    if not dagar:
        raise ValueError("riksdagen gav inga nya författningar")

    def beslutad(sfs):
        fore = [dag for n, dag in dagar if n <= nummer(sfs)]
        efter = [dag for n, dag in dagar if n >= nummer(sfs)]
        return (fore or efter)[-1 if fore else 0], bool(fore and efter and fore[-1] == efter[0])

    idag, ut = dt.date.today().isoformat(), {}
    for d, text in zip(dokument, texter):
        egen, inkom = d["beteckning"], d["systemdatum"][:10]
        # En lag som byter namn har båda namnen i titeln, med märken om när bytet sker.
        titel = re.sub(r"/[^/]*/", "", ren(d["titel"]).split("/Rubriken träder i kraft")[-1].split("/")[-1]).strip()
        upphavd = re.search(r"(?m)^Upphävd:\s*(\d{4}-\d\d-\d\d)", text[:3000])
        lank = f"https://www.riksdagen.se/sv/dokument-och-lagar/dokument/svensk-forfattningssamling/_{d['id'].lower()}/"
        slut = re.split(r"\nÖvergångsbestämmelser\n", text)[-1]
        delar = re.split(r"(?m)^(\d{4}:\d+)\s*$", slut)
        over = dict(zip(delar[1::2], delar[2::2]))
        if d["datum"][:10] >= fran.isoformat() or (SFS.fullmatch(egen) and nummer(egen) >= dagar[0][0]):
            datum = ikraft(over.get(egen) or delar[0]) or i_paragraf(text)[:1]
            ut[egen] = {
                "id": f"sfs-{egen.replace(':', '-').lower()}", "land": "SE", "slag": "ny",
                "typ": "Ny lag" if re.match(r"(?i)lag\b|\w*(lag|balk) \(", titel) else "Ny förordning",
                "datum": d["datum"][:10], "publ": inkom, "ikraft": datum, "officiell": titel,
                "lankar": [{"namn": f"SFS {egen}", "url": lank}],
                "underlag": re.sub(r"\s+", " ", text.split("Lagrummet", 1)[-1])[:900],
            }
        senast = SFS.search(d.get("undertitel") or "")
        marken = set(MARKE.findall(text)) | set(over)
        for sfs in marken | ({senast.group(0)} if senast else set()):
            if sfs == egen or sfs in nya or nummer(sfs) < dagar[0][0]:
                continue
            dag, saker = beslutad(sfs)
            bitar = andrat(text, sfs)
            datum = ikraft(over.get(sfs, ""))
            ur_marken = not datum
            datum = datum or i_paragraf(" ".join(bitar))
            # Allra sist: det enda datum som är på gång i lagen. Det kan höra till en annan ändring.
            pa_gang = [x for x in i_paragraf(text) if x >= dag]
            troligt = not datum and len(pa_gang) == 1
            datum = datum or (pa_gang if troligt else [])
            hel = upphavd and re.search(rf"/Upphör att gälla[^/]*\({sfs}\)", text)
            lag = not re.match(r"(?i)(\w*förordning|\w*instruktion|.*föreskrifter|.*kungörelse)\b", titel)
            ut[sfs] = {
                "id": f"sfs-{sfs.replace(':', '-')}", "land": "SE", "slag": "andring",
                "typ": ("Upphävd " + ("lag" if lag else "förordning")) if hel else "Lagändring" if lag else "Ändrad förordning",
                "datum": dag, "datumSakert": saker, "publ": inkom if senast and senast.group(0) == sfs else "",
                "ikraft": [upphavd.group(1)] if hel else datum, "troligt": troligt and not hel,
                "urMarken": ur_marken and not hel,
                "officiell": f"{'Upphävande av' if hel else 'Ändring i'} {titel}",
                "lankar": [{"namn": f"SFS {sfs}", "url": lank}],
                "underlag": f"[{len(bitar)} §] " + " // ".join(
                    b[:330] for b in bitar[:3]) + " ÖVERGÅNG: " + re.sub(r"\s+", " ", over.get(sfs, ""))[:200],
            }
    # Har lagen ändrats flera gånger syns bara den senaste dagen. Ta då dagen från närmaste nummer.
    kanda = [(nummer(s), p["publ"]) for s, p in ut.items() if p["publ"] and SFS.fullmatch(s)]
    for s, p in ut.items():
        if not p["publ"]:
            p["publ"] = min(kanda, key=lambda k: abs((k[0][0] - nummer(s)[0]) * 10000 + k[0][1] - nummer(s)[1]))[1]
        sv, en = galler_text(p["ikraft"], idag, p.pop("urMarken", False))
        if p.pop("troligt", False):
            sv = "Troligen från " + datum_i_ord(p["ikraft"][0])
            en = "Probably from " + datum_i_ord(p["ikraft"][0], MANADER_EN)
        p["gallerText"], p["en"] = sv, {"gallerText": en}
        p["galler"] = p.pop("ikraft")[0] if p["ikraft"] else ""
    return ut


def eu_rader(fran, till=None):
    slut = f'&& ?d <= "{till.isoformat()}"^^xsd:date' if till else ""
    fraga = f"""
PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?d ?celex ?t ?title ?titleEn (GROUP_CONCAT(DISTINCT ?ef; separator=" ") AS ?ikraft) WHERE {{
 ?w cdm:official-journal-act_date_publication ?d ; cdm:work_has_resource-type ?type ; cdm:resource_legal_id_celex ?celex .
 FILTER(?d >= "{fran.isoformat()}"^^xsd:date {slut})
 BIND(STRAFTER(STR(?type),"resource-type/") AS ?t)
 FILTER(?t IN ({TYPER}))
 OPTIONAL {{ ?w cdm:resource_legal_date_entry-into-force ?ef }}
 OPTIONAL {{ ?e cdm:expression_belongs_to_work ?w ;
   cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/SWE> ; cdm:expression_title ?title }}
 OPTIONAL {{ ?e2 cdm:expression_belongs_to_work ?w ;
   cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> ; cdm:expression_title ?titleEn }}
}} GROUP BY ?d ?celex ?t ?title ?titleEn ORDER BY DESC(?d)"""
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


def europeiska(fran):
    typer = {"REG": ("EU-förordning", "reg"), "REG_IMPL": ("Genomförandeförordning", "reg_impl"),
             "REG_DEL": ("Delegerad förordning", "reg_del"), "DIR": ("EU-direktiv", "dir"),
             "DIR_DEL": ("Delegerat direktiv", "dir_del"), "DIR_IMPL": ("Genomförandedirektiv", "dir_impl")}
    idag, ut = dt.date.today().isoformat(), {}
    for r in eu_rader(fran):
        ar, nr = r["celex"][1:5], int(r["celex"][6:])
        typ, eli = typer[r["t"]]
        datum = sorted(x for x in (r["ikraft"] or "").split() if x > "1900")
        text, en = galler_text(datum[:1], idag)
        if len(datum) > 1:
            text = f"I kraft {datum_i_ord(datum[0])}, börjar användas senast {datum_i_ord(datum[-1])}"
            en = (f"In force {datum_i_ord(datum[0], MANADER_EN)}, "
                  f"applies by {datum_i_ord(datum[-1], MANADER_EN)} at the latest")
        titel = ren(r["title"]) or f"{typ} (EU) {ar}/{nr}, titeln finns inte på svenska än"
        ut[r["celex"]] = {
            "id": f"eu-{ar}-{nr}", "land": "EU", "typ": typ,
            "slag": "andring" if re.search(r"(?i)om (?:\w+ )?(?:ändring|rättelse|upphävande)|ändring(?:ar)? av", titel) else "ny",
            "datum": r["d"], "publ": r["d"], "officiell": titel, "gallerText": text,
            "en": {"gallerText": en, "officiell": ren(r["titleEn"]) or titel},
            "galler": "" if r["t"].startswith("DIR") or not datum else datum[0],
            "lankar": [{"namn": f"(EU) {ar}/{nr}", "url": f"https://eur-lex.europa.eu/eli/{eli}/{ar}/{nr}/oj/swe"}],
            "underlag": "",
        }
    return ut


AMNEN = [
    ("Handel och sanktioner", r"restriktiva åtgärder|tull|dumpning|import av|handelspolit|subvention|sanktion"),
    ("Hälsa och läkemedel", r"läkemedel|hälso|sjukvård|patient|apotek|medicintekn|smitt|tandvård|abort"),
    ("Livsmedel och kemikalier", r"livsmed|foder|växtskydd|verksamma ämne|biocid|kemikal|djursjukdom|djurhälso|svinpest|fågelinfluensa|"
                                 r"fisk|jordbruk|geografisk|vin\b|skadegörare|bekämpningsmedel|resthalt"),
    ("Miljö och energi", r"miljö|klimat|energi|utsläpp|avfall|naturvård|vatten|strålsäker|\bel(nät|stöd|marknad)|gas"),
    ("Beredskap och försvar", r"beredskap|försvar|totalförsvar|militär|krig|säkerhetsskydd|cybersäker|underrättelse"),
    ("Boende och byggande", r"plan- och bygg|bostad|hyres|fastighet|byggn|lantmäteri"),
    ("Konsument och resor", r"konsument|väg|trafik|körkort|fordon|luftfart|järnväg|sjöfart|transport|resenär|flyg|fartyg"),
    ("Skatt och ekonomi", r"skatt|avgift|bidrag|ränta|bank|värdepapper|försäkring|kredit|budget|finans|pension|penning"),
    ("Företag och arbete", r"bolag|arbet|revis|företag|förening|redovisning|varumärke|patent|anställ"),
]


def amne(titel):
    return next((a for a, m in AMNEN if re.search(m, titel, re.I)), "Rätt och trygghet")


def enkel_titel(officiell):
    """'Ändring i Förordning (2009:907) om miljöledning' blir 'Ändring i förordningen om miljöledning'."""
    m = re.match(r"(Ändring i|Upphävande av) (.+)", officiell)
    if not m:
        return officiell
    namn, *resten = re.split(r"\s*\(\d{4}:[\d s.]+\)", m.group(2), maxsplit=1)
    ord_, sen = (namn, "") if resten and re.search(r"(?i)(lag|balk|ordning|kungörelse)$", namn) else (namn + " ").split(" ", 1)
    if re.search(r"(?i)(lag|balk|ordning)$", ord_):
        ord_ += "en"
    elif ord_.lower().endswith("kungörelse"):
        ord_ += "n"
    helt = re.sub(r"\s+", " ", f"{ord_} {sen} {' '.join(resten)}").strip()
    if m.group(1) == "Ändring i":
        return f"Ändring i {helt[0].lower()}{helt[1:]}"
    return f"{helt} upphävs"


def klipp(text, langst):
    return text if len(text) <= langst else text[:langst - 1].rsplit(" ", 1)[0] + "…"


def las():
    with open(FIL, encoding="utf-8") as f:
        return json.load(f)


def spara(data):
    data["regler"].sort(key=lambda r: (r.get("publ") or r["datum"], r["id"]), reverse=True)
    with open(FIL, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def fyll():
    """Lägger in allt som saknas, med den officiella titeln tills någon har skrivit en enklare."""
    data, idag = las(), dt.date.today()
    fran = idag - dt.timedelta(days=SPARA_DAGAR)
    status, regler = data["status"], {r["id"]: r for r in data["regler"]}
    svenskt, eu = svenska(fran), europeiska(fran)
    borjan = nummer(status["sfsFran"])
    nya = {}
    for sfs, p in svenskt.items():
        if (SFS.fullmatch(sfs) and (nummer(sfs) >= borjan or sfs in status.get("sfsSaknas", []))) or (not SFS.fullmatch(sfs) and p["datum"] >= status["euFran"]):
            nya[p["id"]] = p
    nya.update({p["id"]: p for p in eu.values() if p["publ"] >= status["euFran"]})

    underlag = []
    for i, p in nya.items():
        text = p.pop("underlag")
        if i in regler:
            for falt in ("slag", "publ", "officiell"):
                regler[i].setdefault(falt, p[falt])
            if p["land"] == "EU":
                regler[i].setdefault("en", {}).setdefault("officiell", p["en"]["officiell"])
            continue
        if p.pop("datumSakert", True) is False:
            p["ungefar"] = True
        titel = klipp(enkel_titel(p["officiell"]), 130)
        regler[i] = {**p, "amne": amne(p["officiell"]), "vikt": 1, "grupp": "", "kort": klipp(titel, 32),
                     "titel": titel, "text": "", "beror": "",
                     "en": {"titel": "", "text": "", "beror": "", **p["en"]}}
        underlag.append(f"{i} | {regler[i]['amne']} | {p['gallerText']} | {p['officiell']}\n  {text}".rstrip())

    grans = fran.isoformat()
    kvar = [r for r in regler.values() if (r.get("publ") or r["datum"]) >= grans]
    # SFS-numren löper utan luckor. Ett nummer som saknas är alltså en författning som inte har hittats.
    sfsnr = {nummer(r["id"][4:].replace("-", ":")): r for r in regler.values() if re.fullmatch(r"sfs-\d{4}-\d+", r["id"])}
    gamla = [n for n, r in sfsnr.items() if r not in kvar]
    if gamla:
        # Det som är för gammalt lämnar listan, och räkningen börjar efter det.
        borjan = max(borjan, (max(gamla)[0], max(gamla)[1] + 1))
        status["sfsFran"] = ":".join(map(str, borjan))
    har = {n for n in sfsnr if n >= borjan}
    if not har:
        sys.exit("Inga svenska författningar i listan. Något är fel med källan.")
    hogst = {ar: max(n for a, n in har if a == ar) for ar, _ in har}
    status["sfsSaknas"] = [
        f"{ar}:{n}" for ar in sorted(hogst) for n in range(borjan[1] if ar == borjan[0] else 1, hogst[ar] + 1)
        if (ar, n) not in har]
    status["sfsTill"] = ":".join(map(str, max(har)))
    vecka, manad = ((idag - dt.timedelta(days=n)).isoformat() for n in (7, 30))
    status["euAntalVecka"] = sum(p["publ"] >= vecka for p in eu.values())
    status["euAntalManad"] = sum(p["publ"] >= manad for p in eu.values())
    status["uppdaterad"] = idag.isoformat()
    data["regler"] = kvar
    data["grupper"] = {k: v for k, v in data.get("grupper", {}).items() if any(r.get("grupp") == k for r in kvar)}
    spara(data)
    with open(UNDERLAG, "w", encoding="utf-8") as f:
        f.write("\n".join(underlag) + "\n")
    print(f"{len(underlag)} nya poster, {len(kvar)} totalt. Underlaget ligger i {UNDERLAG}.")
    print(f"SFS {status['sfsFran']} till {status['sfsTill']}, saknas: {', '.join(status['sfsSaknas']) or 'inga'}")


def skriv(fil):
    """För in texter: {"regler": {id: {fält}}, "grupper": {nyckel: {...}}, "status": {...}}. Fältet en slås ihop."""
    data = las()
    regler = {r["id"]: r for r in data["regler"]}
    with open(fil, encoding="utf-8") as f:
        svar = json.load(f)
    if set(svar) - {"regler", "grupper", "status"}:
        sys.exit("svaret ska bara ha regler, grupper och status överst")

    def slaihop(mal, falt):
        mal["en"] = {**mal.get("en", {}), **falt.get("en", {})}
        mal.update({k: v for k, v in falt.items() if k != "en"})

    for i, falt in svar.get("regler", {}).items():
        if i not in regler:
            if not i.startswith("se-"):
                sys.exit(f"{i}: finns inte i listan")
            # Ett riksdagsbeslut utan SFS-nummer. Ingen källa ger det, så det skrivs för hand.
            regler[i] = {"id": i, "land": "SE", "grupp": ""}
            data["regler"].append(regler[i])
        slaihop(regler[i], falt)
        if "titel" in falt and "kort" not in falt:
            regler[i]["kort"] = klipp(falt["titel"], 32)
    for nyckel, falt in svar.get("grupper", {}).items():
        slaihop(data.setdefault("grupper", {}).setdefault(nyckel, {}), falt)
    slaihop(data["status"], svar.get("status", {}))
    spara(data)
    print(f"{len(svar.get('regler', {}))} poster uppdaterade")


def text(nummer):
    if nummer.startswith("sfs-"):
        return hamta(f"{RIKSDAGEN}/dokument/{nummer}.text")
    return ren(hamta(
        f"{EU}/resource/celex/{nummer}",
        headers={"Accept": "application/xhtml+xml", "Accept-Language": "swe"},
    ))


def main():
    val = sys.argv[1:]
    if val == ["fyll"]:
        fyll()
    elif len(val) == 2 and val[0] == "skriv":
        skriv(val[1])
    elif len(val) == 2 and val[0] == "text":
        print(text(val[1]))
    elif len(val) == 2 and val[0] == "beslut":
        print("\n".join(riksdagsbeslut(dt.date.fromisoformat(val[1]))))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
