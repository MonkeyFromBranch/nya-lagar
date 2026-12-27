#!/usr/bin/env python3
"""Kontrollerar regler.json innan den laddas upp. Appen läser filen direkt från main.

python3 kolla.py            kontrollerar filen och jämför med den senaste incheckade versionen
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
from urllib.parse import urlparse

FIL = "regler.json"
AMNEN = {
    "Beredskap och försvar", "Boende och byggande", "Miljö och energi", "Företag och arbete",
    "Handel och sanktioner", "Hälsa och läkemedel", "Konsument och resor", "Livsmedel och kemikalier",
    "Rätt och trygghet", "Skatt och ekonomi",
}
# Appen har en engelsk översättning av varje typ och ämne. En ny kräver en ny version av appen.
TYPER = {
    "Ny lag", "Lagändring", "Upphävd lag", "Ny förordning", "Ändrad förordning", "Upphävd förordning",
    "Riksdagsbeslut", "EU-förordning", "Genomförandeförordning", "Delegerad förordning", "EU-direktiv",
    "Delegerat direktiv", "Genomförandedirektiv", "EU-förordning och direktiv",
}
SAJTER = {"www.riksdagen.se", "www.regeringen.se", "eur-lex.europa.eu", "www.foretagarna.se"}
# Längsta tillåtna längd. Längre texter får inte plats i appen.
KORT, TITEL, TEXT, BEROR, GALLER = 32, 90, 560, 110, 80
STATUS = {"veckaRubrik": 90, "veckaText": 420, "manadRubrik": 90, "manadText": 420}
SPARA_DAGAR = 45
# Appen läser högst 2 miljoner byte.
MAX_BYTE = 1_800_000
# En officiell titel som ingen har skrivit om.
OSKRIVEN = re.compile(r"(Kommissionens|Rådets|Europaparlamentets|Ändring i (Lag|Förordning) \(|.*\(EU\) (nr )?\d)")


def datum(varde):
    try:
        return dt.date.fromisoformat(varde) if re.fullmatch(r"\d{4}-\d\d-\d\d", varde) else None
    except (TypeError, ValueError):
        return None


def nummer(sfs):
    return tuple(int(x) for x in sfs.split(":"))


def kontrollera(data, gammal=None, idag=None):
    """Returnerar en lista med fel. Tom lista betyder att filen är bra."""
    idag = idag or dt.date.today()
    fel = []
    if data.get("schema") != 1:
        fel.append("schema ska vara 1")
    status, regler, grupper = data.get("status") or {}, data.get("regler") or [], data.get("grupper") or {}

    def text(vad, v, langst, kravs=True):
        if not isinstance(v, str) or (kravs and not v.strip()):
            fel.append(f"{vad} saknas")
        elif len(v) > langst:
            fel.append(f"{vad} är {len(v)} tecken, högst {langst}")
        elif re.search(r"[<>]|https?://", v):
            fel.append(f"{vad} får inte innehålla html eller länkar")

    def bada(vad, post, falt, langst, kravs=True):
        """Samma fält på svenska och engelska. Finns det ena ska det andra också finnas."""
        engelska = post.get("en") or {}
        text(f"{vad}: {falt}", post.get(falt), langst, kravs)
        # Engelskan får bli lite längre än svenskan.
        text(f"{vad}: en.{falt}", engelska.get(falt), langst if falt == "kort" else round(langst * 1.25), kravs)
        if bool(post.get(falt)) != bool(engelska.get(falt)):
            fel.append(f"{vad}: {falt} finns bara på ett av språken")

    for falt, langst in STATUS.items():
        bada("status", status, falt, langst)
    uppdaterad = datum(status.get("uppdaterad"))
    if not uppdaterad or uppdaterad > idag + dt.timedelta(days=1):
        fel.append("status: uppdaterad är inget giltigt datum")
        return fel
    for falt in ("euAntalVecka", "euAntalManad"):
        if not isinstance(status.get(falt), int) or status[falt] < 0:
            fel.append(f"status: {falt} ska vara ett heltal")

    for nyckel, grupp in grupper.items():
        if not re.fullmatch(r"[a-z0-9-]{3,40}", nyckel):
            fel.append(f"grupp {nyckel}: ogiltig nyckel")
        bada(f"grupp {nyckel}", grupp, "titel", 70)
        bada(f"grupp {nyckel}", grupp, "text", 200, kravs=False)

    if not 1 <= len(regler) <= 1500:
        fel.append(f"{len(regler)} regler, ska vara 1 till 1500")
    sedda = set()
    for r in regler:
        vad = str(r.get("id"))
        if not re.fullmatch(r"(se|sfs|eu)-[a-z0-9-]{3,40}", vad):
            fel.append(f"{vad}: ogiltigt id")
        if vad in sedda:
            fel.append(f"{vad}: finns två gånger")
        sedda.add(vad)
        smal = r.get("vikt") == 1
        bada(vad, r, "titel", 130 if smal else TITEL)
        bada(vad, r, "text", TEXT, kravs=not smal)
        bada(vad, r, "beror", BEROR, kravs=not smal)
        bada(vad, r, "gallerText", GALLER)
        text(f"{vad}: kort", r.get("kort"), KORT)
        if not smal or r.get("beror"):
            bada(vad, r, "kort", KORT)
        text(f"{vad}: officiell", r.get("officiell"), 1500)
        if OSKRIVEN.match(r.get("titel") or ""):
            fel.append(f"{vad}: skriv en enklare titel än den officiella")
        if r.get("land") not in ("SE", "EU"):
            fel.append(f"{vad}: land ska vara SE eller EU")
        if r.get("slag") not in ("ny", "andring"):
            fel.append(f"{vad}: slag ska vara ny eller andring")
        if r.get("typ") not in TYPER:
            fel.append(f"{vad}: okänd typ {r.get('typ')}")
        if r.get("amne") not in AMNEN:
            fel.append(f"{vad}: okänt ämne {r.get('amne')}")
        if r.get("vikt") not in (1, 2, 3):
            fel.append(f"{vad}: vikt ska vara 1, 2 eller 3")
        if r.get("grupp") != "" and r.get("grupp") not in grupper:
            fel.append(f"{vad}: gruppen {r.get('grupp')} finns inte i grupper")
        for falt in ("datum", "publ"):
            dag = datum(r.get(falt))
            if not dag or dag > uppdaterad:
                fel.append(f"{vad}: {falt} saknas eller är senare än uppdaterad")
        if r.get("galler") != "" and not datum(r.get("galler")):
            fel.append(f"{vad}: galler ska vara ett datum eller tomt")
        lankar = r.get("lankar") or []
        if not 1 <= len(lankar) <= 3:
            fel.append(f"{vad}: ska ha 1 till 3 länkar")
        for lank in lankar:
            url = urlparse(lank.get("url") or "")
            if url.scheme != "https" or url.netloc not in SAJTER or not (lank.get("namn") or "").strip():
                fel.append(f"{vad}: länken är inte tillåten: {lank}")

    # SFS-numren löper utan luckor. Varje lucka ska vara redovisad, så att appen kan visa den.
    try:
        fran, till = nummer(status["sfsFran"]), nummer(status["sfsTill"])
        har = {nummer(i[4:].replace("-", ":")) for i in sedda if re.fullmatch(r"sfs-\d{4}-\d+", i)}
        luckor = set()
        for ar in range(fran[0], till[0] + 1):
            sista = max((n for a, n in har if a == ar), default=0)
            luckor |= {(ar, n) for n in range(fran[1] if ar == fran[0] else 1, sista + 1)} - har
        if max(har) != till:
            fel.append(f"status: sfsTill är {status['sfsTill']} men det högsta numret i listan är {max(har)}")
        if luckor != {nummer(s) for s in status["sfsSaknas"]}:
            fel.append(f"status: sfsSaknas stämmer inte, luckorna är {sorted(luckor)}")
    except (KeyError, ValueError, AttributeError) as e:
        fel.append(f"status: sfsFran, sfsTill och sfsSaknas ska finnas ({e})")
    grans = (uppdaterad - dt.timedelta(days=30)).isoformat()
    antal = sum(r.get("land") == "EU" and str(r.get("publ")) >= grans for r in regler)
    if isinstance(status.get("euAntalManad"), int) and antal < status["euAntalManad"]:
        fel.append(f"{antal} EU-regler den senaste månaden, men EU har publicerat {status['euAntalManad']}")

    if gammal:
        fore = datum(gammal["status"]["uppdaterad"])
        if uppdaterad < fore:
            fel.append(f"uppdaterad har gått bakåt från {fore}")
        grans = (uppdaterad - dt.timedelta(days=SPARA_DAGAR)).isoformat()
        for r in gammal["regler"]:
            if r["id"] not in sedda and (r.get("publ") or r["datum"]) >= grans:
                fel.append(f"{r['id']}: borttagen, men yngre än {SPARA_DAGAR} dagar")
    return fel


def incheckad():
    svar = subprocess.run(["git", "show", f"HEAD:{FIL}"], capture_output=True, text=True, encoding="utf-8")
    return json.loads(svar.stdout) if svar.returncode == 0 else None


def main():
    with open(FIL, encoding="utf-8") as f:
        data = json.load(f)
    gammal = incheckad()
    fel = kontrollera(data, gammal)
    if os.path.getsize(FIL) > MAX_BYTE:
        fel.append(f"filen är {os.path.getsize(FIL)} byte, högst {MAX_BYTE}")
    if fel:
        print("\n".join(fel))
        sys.exit(f"{len(fel)} fel. Ladda inte upp filen.")
    fanns = {r["id"] for r in gammal["regler"]} if gammal else set()
    nya = [r["id"] for r in data["regler"] if r["id"] not in fanns]
    saknas = data["status"]["sfsSaknas"]
    print(f"Filen är bra. {len(data['regler'])} regler, {len(nya)} nya.")
    print(f"SFS-nummer som riksdagen inte har än: {', '.join(saknas) or 'inga'}")


if __name__ == "__main__":
    main()
