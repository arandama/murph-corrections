"""Compile the national channel list from CISA's NIFOG (National Interoperability Field Operations Guide).

Run once per NIFOG edition:   python build_nifog.py NIFOG.pdf nifog.json
Needs pdfplumber (pip install pdfplumber). The app itself does not need it: it only reads the JSON this writes.
Only rows whose frequency parses as a number are kept, and the script stops loudly if the counts look wrong,
so a changed layout can't silently ship bad frequencies.
"""
import json
import re
import sys
from datetime import date

import pdfplumber

FREQ = re.compile(r"^\d{1,4}\.\d{3,6}$")


def c(x):
    return re.sub(r"\s+", " ", (x or "").replace("\n", " ")).strip()


def num(x):
    x = c(x)
    return float(x) if FREQ.match(x) else None


def interop(pdf):
    out, title = [], ""
    for pn, page in enumerate(pdf.pages, 1):
        if not 30 <= pn <= 80:
            continue
        for tb in page.extract_tables():
            rows = [[c(x) for x in r] for r in tb]
            if not any(len(r) == 6 and r[1].startswith("Channel Name") for r in rows):
                continue                         # only the 6-column channel tables (skips the gateway, weather and trunked-system tables)
            if rows[0][0] and not FREQ.match(rows[0][0]) and not rows[0][1]:
                title = re.sub(r"\.? *yawetaG.*", "", rows[0][0])      # one title is printed backwards in the PDF
            assign = ""
            for r in rows:
                if len(r) < 6 or not r[1]:
                    continue
                rx, tx = num(r[2]), num(r[4])
                if rx is None and tx is None:
                    continue
                if r[0]:
                    assign = r[0]
                name = r[1].replace("*", "").strip()
                rxf = rx if rx is not None else tx
                note = f"{title}. {re.sub(r'[ ,]*yawetaG.*', '', assign).replace('*', '').replace(chr(0xfffd), '').strip()}".strip(". ")
                if tx is not None and tx != rxf:
                    note += f". Mobile transmit {tx} MHz"
                tones = []
                if r[3] and r[3] != "-":
                    tones.append(f"receive {r[3]}")
                if r[5] and r[5] != "-":
                    tones.append(f"transmit {r[5]}")
                if tones:
                    note += ". CTCSS/NAC: " + ", ".join(tones)
                out.append(dict(service="National interop", name=name, freq_mhz=rxf, mode="", transmit="see notes",
                                notes=note + f" [NIFOG p.{pn}]"))
    return out


def marine(pdf):
    out = []
    for pn, page in enumerate(pdf.pages, 1):
        if not 94 <= pn <= 101:
            continue
        for tb in page.extract_tables():
            if not tb or "Ship Transmit" not in c(tb[0][1] if len(tb[0]) > 1 else ""):
                continue
            last = None
            for r in tb[1:]:
                r = [c(x) for x in r]
                if r[0]:
                    tx, rx = num(r[1]), num(r[2])
                    if tx is None and rx is None:
                        continue
                    rx_only = tx is None                 # e.g. channel 15 is receive-only
                    tx = rx if rx_only else tx
                    last = dict(service="Marine VHF", name="Ch " + r[0].replace("*", ""), freq_mhz=tx, mode="NFM", transmit="see notes",
                                notes=r[3] + (". Receive only" if rx_only else "") + (f". Ship receive {rx} MHz" if rx and rx != tx else "") + f" [NIFOG p.{pn}]")
                    out.append(last)
                elif last and r[3]:
                    last["notes"] = last["notes"].replace(f" [NIFOG p.{pn}]", "") + " " + r[3] + f" [NIFOG p.{pn}]"
    return out


def business(pdf):
    out = []
    page = pdf.pages[101]
    for tb in page.extract_tables():
        for r in tb:
            r = [c(x) for x in r]
            if len(r) >= 4 and num(r[0]) and r[2] in ("IS", "IB", "BS", "BM"):
                out.append(dict(service="Business", name=r[3] or "Business itinerant", freq_mhz=num(r[0]), mode="NFM", transmit="license required",
                                notes=f"Common business frequency, class {r[2]} [NIFOG p.103]"))
    return out


def railroad():
    out = []
    for ch in range(7, 98):
        f = round(160.2150 + (ch - 7) * 0.015, 4)
        n = "Railroad ch %03d" % ch + (" (police mutual aid)" if ch == 73 else "")
        out.append(dict(service="Railroad", name=n, freq_mhz=f, mode="NFM", transmit="railroad licensees only",
                        notes="AAR VHF road channels 160.2150-161.5650 MHz every 15 kHz [NIFOG p.97]"))
    for f in (452.325, 452.375, 452.425, 452.475, 452.775, 452.825, 452.875, 452.900):
        out.append(dict(service="Railroad", name="Railroad UHF %.4f" % f, freq_mhz=f, mode="NFM", transmit="railroad licensees only",
                        notes="UHF pair; the paired channel is 5 MHz higher [NIFOG p.97]"))
    return out


def sar():
    out = []
    for f in (155.1600, 155.1750, 155.2050, 155.2200, 155.2350, 155.2650, 155.2800, 155.2950):
        out.append(dict(service="Search and rescue", name="Land SAR %.4f" % f, freq_mhz=f, mode="NFM", transmit="license or STA required",
                        notes="Typical land SAR frequencies; use CTCSS 127.3 if required. Not solely SAR: monitor first [NIFOG p.98]"))
    return out


def main(pdf_path, out_path):
    pdf = pdfplumber.open(pdf_path)
    rows = interop(pdf) + marine(pdf) + business(pdf) + railroad() + sar()
    seen, uniq = set(), []
    for r in rows:                         # same name+frequency twice is one channel
        k = (r["service"], r["name"], r["freq_mhz"])
        if k not in seen:
            seen.add(k); uniq.append(r)
    counts = {}
    for r in uniq:
        counts[r["service"]] = counts.get(r["service"], 0) + 1
    print(counts)
    bad = [r for r in uniq if not (25.0 <= r["freq_mhz"] <= 1000.0)]
    if bad or counts.get("National interop", 0) < 150 or counts.get("Marine VHF", 0) < 45:
        sys.exit(f"Sanity check failed (the guide's layout may have changed): {bad[:3]} {counts}")
    json.dump(dict(source="CISA National Interoperability Field Operations Guide (NIFOG)", edition=pdf.metadata.get("Title", "NIFOG"),
                   built=date.today().isoformat(), channels=uniq), open(out_path, "w", encoding="utf-8"), indent=0)
    print("wrote", len(uniq), "channels")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
