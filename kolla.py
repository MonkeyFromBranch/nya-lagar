#!/usr/bin/env python3
"""Kontrollerar regler.json innan den laddas upp. Appen läser filen direkt från main.

python3 kolla.py            kontrollerar filen och jämför med den senaste incheckade versionen
"""
import datetime as dt
import json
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
SAJTER = {"www.riksdagen.se", "www.regeringen.se", "eur-lex.europa.eu", "www.foretagarna.se"}
# Längsta tillåtna längd. Längre texter får inte plats i appen.
TEXTER = {"typ": 40, "amne": 40, "kort": 32, "titel": 90, "text": 560, "beror": 110, "gallerText": 80}
STATUS = {"veckaRubrik": 90, "veckaText": 420, "manadRubrik": 90, "manadText": 420}
SPARA_DAGAR = 120


def datum(varde):
    try:
        return dt.date.fromisoformat(varde) if re.fullmatch(r"\d{4}-\d\d-\d\d", varde) else None
    except (TypeError, ValueError):
        return None


def kontrollera(data, gammal=None, idag=None):
    """Returnerar en lista med fel. Tom lista betyder att filen är bra."""
    idag = idag or dt.date.today()
    fel = []
    if data.get("schema") != 1:
        fel.append("schema ska vara 1")
    status, regler = data.get("status") or {}, data.get("regler") or []

    def texter(vad, post, granser):
        for falt, langst in granser.items():
            v = post.get(falt)
            if not isinstance(v, str) or not v.strip():
                fel.append(f"{vad}: {falt} saknas")
            elif len(v) > langst:
                fel.append(f"{vad}: {falt} är {len(v)} tecken, högst {langst}")
            elif re.search(r"[<>]|https?://", v):
                fel.append(f"{vad}: {falt} får inte innehålla html eller länkar")

    texter("status", status, STATUS)
    uppdaterad = datum(status.get("uppdaterad"))
    if not uppdaterad or uppdaterad > idag + dt.timedelta(days=1):
        fel.append("status: uppdaterad är inget giltigt datum")
        return fel
    for falt in ("euAntalVecka", "euAntalManad"):
        if not isinstance(status.get(falt), int) or status[falt] < 0:
            fel.append(f"status: {falt} ska vara ett heltal")

    if not 1 <= len(regler) <= 250:
        fel.append(f"{len(regler)} regler, ska vara 1 till 250")
    sedda = set()
    for r in regler:
        vad = str(r.get("id"))
        if not re.fullmatch(r"(se|sfs|eu)-[a-z0-9-]{3,40}", vad):
            fel.append(f"{vad}: ogiltigt id")
        if vad in sedda:
            fel.append(f"{vad}: finns två gånger")
        sedda.add(vad)
        texter(vad, r, TEXTER)
        if r.get("land") not in ("SE", "EU"):
            fel.append(f"{vad}: land ska vara SE eller EU")
        if r.get("amne") not in AMNEN:
            fel.append(f"{vad}: okänt ämne {r.get('amne')}")
        if r.get("vikt") not in (1, 2, 3):
            fel.append(f"{vad}: vikt ska vara 1, 2 eller 3")
        beslutad = datum(r.get("datum"))
        if not beslutad or beslutad > uppdaterad:
            fel.append(f"{vad}: datum saknas eller är senare än uppdaterad")
        if r.get("galler") != "" and not datum(r.get("galler")):
            fel.append(f"{vad}: galler ska vara ett datum eller tomt")
        lankar = r.get("lankar") or []
        if not 1 <= len(lankar) <= 3:
            fel.append(f"{vad}: ska ha 1 till 3 länkar")
        for lank in lankar:
            url = urlparse(lank.get("url") or "")
            if url.scheme != "https" or url.netloc not in SAJTER or not (lank.get("namn") or "").strip():
                fel.append(f"{vad}: länken är inte tillåten: {lank}")

    if gammal:
        fore = datum(gammal["status"]["uppdaterad"])
        if uppdaterad < fore:
            fel.append(f"uppdaterad har gått bakåt från {fore}")
        grans = (uppdaterad - dt.timedelta(days=SPARA_DAGAR)).isoformat()
        for r in gammal["regler"]:
            if r["id"] not in sedda and r["datum"] >= grans:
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
    if fel:
        print("\n".join(fel))
        sys.exit(f"{len(fel)} fel. Ladda inte upp filen.")
    fanns = {r["id"] for r in gammal["regler"]} if gammal else set()
    nya = [r["id"] for r in data["regler"] if r["id"] not in fanns]
    print(f"Filen är bra. {len(data['regler'])} regler, {len(nya)} nya: {', '.join(nya) or 'inga'}")


if __name__ == "__main__":
    main()
