"""Plausibilitaetspruefung fuer LLM-erzeugte Objekt-Eintraege (Test fuer die Objekt-Datenbank).

Aufruf: python -I tools/objdb/validate.py <out.json> [<out2.json> ...]
Prueft harte Grenzen (Sim-Kern-Sicht) und gibt pro Datei Fehler, Warnungen und eine Kennzahlen-Tabelle aus.
"""
import json
import sys

DENSITY_MAX = 12000.0   # kg/m3 (Blei ~11300) - Masse/Huellvolumen darueber ist unmoeglich
DENSITY_MIN = 3.0       # kg/m3 - darunter (fast) leer, Hinweis


def check(o):
    err, warn = [], []
    s = o["size_m"]
    vol = s["w"] * s["d"] * s["h"]
    if min(s.values()) <= 0:
        err.append("Mass <= 0")
    if o["mass_kg"] <= 0:
        err.append("Masse <= 0")
    if vol > 0:
        dens = o["mass_kg"] / vol
        if dens > DENSITY_MAX:
            err.append(f"Dichte {dens:.0f} kg/m3 unmoeglich")
        elif dens < DENSITY_MIN:
            warn.append(f"Dichte {dens:.1f} kg/m3 sehr gering")
    tot = sum(m["share"] for m in o["materials"])
    if not 0.9 <= tot <= 1.1:
        warn.append(f"Materialanteile Summe {tot:.2f}")
    if o["placement"] == "container" and (sorted(s.values())[1] > 1.0 or o["mass_kg"] > 25):
        warn.append("container, aber gross/schwer")
    if o["placement"] == "placed" and max(s.values()) < 0.25 and o["mass_kg"] < 2:
        warn.append("placed, aber kleiner als eine Rasterzelle")
    e = o["electrical"]
    if e:
        if e["power_w"] < 0 or e["battery_wh"] < 0 or e["voltage_v"] < 0:
            err.append("negative E-Werte")
        if e["role"] == "storage" and e["battery_wh"] <= 0:
            err.append("Speicher ohne Wh")
        if e["battery_wh"] > 0:
            whkg = e["battery_wh"] / o["mass_kg"]
            if whkg > 300:
                err.append(f"Energiedichte {whkg:.0f} Wh/kg > Li-Ion-Grenze")
    for a in o["affordances"]:
        if not 0 <= a["strength"] <= 1:
            err.append(f"Affordance {a['verb']} ausserhalb 0..1")
    for f in o["found_in"]:
        c = f["count_per_location"]
        if c < 0:
            err.append("negative Haeufigkeit")
        elif f["location"].startswith("home_") and c > 30 and not o["stackable"]:
            warn.append(f"{c:g} Stueck je {f['location']} (Prozent statt Stueck?)")
    fu = o.get("fuel")
    if fu:
        if fu["capacity"] < 0 or fu["consumption_per_h"] < 0:
            err.append("negative Brennstoffwerte")
        dens = 0.75 if fu["unit"] == "l" else 1.0
        if fu["role"] == "burns" and fu["capacity"] * dens > o["mass_kg"] * 3 + 1:
            warn.append("Tank schwerer als das Geraet?")
        if fu["role"] == "burns" and fu["consumption_per_h"] <= 0:
            err.append("Brenner ohne Verbrauch")
        if fu["role"] == "burns" and fu["capacity"] > 0 and fu["consumption_per_h"] > 0 and                 fu["capacity"] / fu["consumption_per_h"] > 200:
            warn.append(f"Laufzeit {fu['capacity'] / fu['consumption_per_h']:.0f} h je Fuellung")
    if e and e["battery_wh"] > 0 and "charge" not in o["state"]:
        warn.append("Akku ohne Zustand charge")
    if fu and fu["role"] == "burns" and "fuel_level" not in o["state"]:
        warn.append("Tank ohne Zustand fuel_level")
    fd = o["food"]
    if fd and fd["kcal"] / max(o["mass_kg"], 1e-6) > 9000:
        err.append("mehr kcal/kg als reines Fett")
    return err, warn


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    for p in sys.argv[1:]:
        data = json.load(open(p, encoding="utf-8"))["objects"]
        ids = [o["id"] for o in data]
        print(f"\n=== {p}: {len(data)} Objekte, {len(set(ids))} eindeutige IDs")
        ne = nw = 0
        for o in data:
            err, warn = check(o)
            ne += len(err)
            nw += len(warn)
            e = o["electrical"]
            ev = f"{e['role'][:4]} {e['power_w']:.0f}W {e['battery_wh']:.0f}Wh {e['voltage_v']:.0f}V" if e else "-"
            s = o["size_m"]
            fi = ",".join(f"{f['location']}:{f['count_per_location']:g}" for f in o["found_in"][:2])
            fu = o.get("fuel")
            if fu:
                ev += f" {fu['fuel_type'][:6]} {fu['capacity']:g}{fu['unit']} {fu['consumption_per_h']:g}/h"
            if o.get("consumes"):
                ev += " +" + ",".join(c["item"] for c in o["consumes"])[:30]
            print(f"{o['id'][:26]:26} {o['parent'][:16]:16} {o['placement'][:5]:5} {s['w']:.2f}x{s['d']:.2f}x{s['h']:.2f} "
                  f"{o['mass_kg']:6.1f}kg {ev:24} {fi[:44]:44} {'; '.join(err + warn)}")
        print(f"Fehler: {ne}, Warnungen: {nw}")


if __name__ == "__main__":
    main()
