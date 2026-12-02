"""Charakterprofil der Spielfigur (#68): Dialog mit festen Auswahlmoeglichkeiten -> ``Profile``.

Das Profil ist reine Daten + Ableitungen (keine Zufaelle ausserhalb des Seeds, kein LLM). Nur der
Sim-Kern legt daraus Zustand an (Leichen der Familie, Start-Gegenstaende ueber den Ledger,
Ueberlebenden-Dichte). Der Dialog schlaegt nichts vor, was nicht in den Tabellen steht.

API (fuer #69 Verwesung, #70 Haustiere):
    Profile.household   -> [Member(name, age, relation, group, room)]   (room = Raumtyp-Hinweis)
    Profile.pets        -> [Pet(species, name)]
    Profile.skills      -> {"elektrik": 0..1, "mechanik", "medizin", "handwerk", "kochen",
                            "landwirtschaft", "it"}
    Profile.body        -> {"tragkraft_kg", "ausdauer", "erholung"}
    Profile.wohnort     -> "dorf" | "kleinstadt" | "grossstadt"
    Profile.to_dict() / Profile.from_dict(d) / Profile.compact(known_members=...)
    random_profile(seed) / build_profile(seed, answers) / dialog(inp, out, seed)
"""
from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).with_name("data")

SEXES = ("weiblich", "maennlich", "divers")
AGE_RANGES = ((18, 25), (26, 40), (41, 60), (61, 75))
WOHNORTE = ("dorf", "kleinstadt", "grossstadt")
FAMILIENSTAENDE = ("ledig", "partnerschaft", "verheiratet", "verwitwet", "geschieden")
KIND_GROUPS = {"kleinkind": (1, 5), "schulkind": (6, 12), "jugendlich": (13, 17)}
PET_CHOICES = {"keine": [], "hund": ["hund"], "katze": ["katze"],
               "hund_katze": ["hund", "katze"], "kleintier": ["kleintier"]}
AUSBILDUNGEN = ("schulabschluss", "lehre", "meister", "studium")
MAX_MOTHER_AGE = 45            # Mutter war bei der Geburt hoechstens so alt (#108)
MIN_AUSBILDUNG_AGE = {"schulabschluss": 18, "lehre": 18, "meister": 25, "studium": 24}
MIN_PARENT_AGE = 18            # Elternteil war bei der Geburt mindestens so alt
MAX_KIDS = 3
SKILLS = ("elektrik", "mechanik", "medizin", "handwerk", "kochen", "landwirtschaft", "it")

# Beruf -> (Anzeigename, Faehigkeiten, erlaubte Ausbildungen, Mindest-/Hoechstalter)
BERUFE = {
    "pflege": ("Pflegekraft", {"medizin": .6, "kochen": .1}, ("lehre", "studium"), 18, 75),
    "arzt": ("Ärztin/Arzt", {"medizin": .9, "it": .1}, ("studium",), 26, 75),
    "elektriker": ("Elektriker/in", {"elektrik": .8, "handwerk": .4, "mechanik": .2},
                   ("lehre", "meister"), 18, 75),
    "kfz": ("Kfz-Mechaniker/in", {"mechanik": .8, "handwerk": .4, "elektrik": .2},
            ("lehre", "meister"), 18, 75),
    "schreiner": ("Schreiner/in", {"handwerk": .8, "mechanik": .2}, ("lehre", "meister"), 18, 75),
    "landwirt": ("Landwirt/in", {"landwirtschaft": .8, "mechanik": .4, "handwerk": .3},
                 ("lehre", "meister", "studium"), 18, 75),
    "koch": ("Koch/Köchin", {"kochen": .8, "handwerk": .1}, ("lehre", "meister"), 18, 75),
    "lehrer": ("Lehrer/in", {"it": .2, "kochen": .1}, ("studium",), 26, 75),
    "it": ("IT", {"it": .8, "elektrik": .3}, ("lehre", "studium"), 18, 75),
    "verwaltung": ("Verwaltung", {"it": .3}, ("schulabschluss", "lehre", "studium"), 18, 75),
    "verkauf": ("Verkäufer/in", {"kochen": .1}, ("schulabschluss", "lehre"), 18, 75),
    "handwerk": ("Handwerk allgemein", {"handwerk": .7, "mechanik": .3, "elektrik": .2},
                 ("lehre", "meister"), 18, 75),
    "student": ("Student/in", {"it": .2}, ("schulabschluss", "studium"), 18, 30),
    "rentner": ("Rentner/in", {"handwerk": .2, "kochen": .2}, AUSBILDUNGEN, 61, 75),
    "arbeitslos": ("arbeitslos", {}, AUSBILDUNGEN, 18, 75),
}
AUSBILDUNG_FACTOR = {"schulabschluss": 0.8, "lehre": 1.0, "meister": 1.15, "studium": 1.05}

# Start-Gegenstaende je Beruf: (Ort im eigenen Haus, Gegenstand, Menge). Nur Katalog-Gegenstaende.
START_ITEMS = {
    "pflege": [("medizin", "first_aid_kit", 1), ("medizin", "bandages", 2)],
    "arzt": [("medizin", "first_aid_kit", 1), ("medizin", "antibiotics", 1),
             ("medizin", "disinfectant", 1)],
    "elektriker": [("werkzeug", "screwdriver", 1), ("werkzeug", "pliers", 1),
                   ("werkzeug", "flashlight", 1), ("werkzeug", "batteries", 2)],
    "kfz": [("werkzeug", "wrench", 1), ("werkzeug", "pliers", 1), ("werkzeug", "crowbar", 1)],
    "schreiner": [("werkzeug", "hammer", 1), ("werkzeug", "axe", 1), ("werkzeug", "work_gloves", 1)],
    "landwirt": [("werkzeug", "shovel", 1), ("werkzeug", "axe", 1), ("werkzeug", "rope", 1),
                 ("werkzeug", "work_gloves", 1)],
    "koch": [("kueche", "cooking_oil", 1), ("kueche", "flour", 1), ("kueche", "rice", 1)],
    "lehrer": [("wohnzimmer", "book", 2), ("wohnzimmer", "paper", 2)],
    "it": [("werkzeug", "batteries", 2), ("werkzeug", "screwdriver", 1)],
    "verwaltung": [], "verkauf": [],
    "handwerk": [("werkzeug", "hammer", 1), ("werkzeug", "screwdriver", 1),
                 ("werkzeug", "work_gloves", 1)],
    "student": [("wohnzimmer", "book", 1)],
    "rentner": [("kueche", "canned_food", 2)],
    "arbeitslos": [],
}

# Wohnort -> Faktoren der erwarteten Ueberlebenden je Entfernungsring (survivors.json: dichte.ringe)
# und Kanalbezeichnung. Karte bleibt der Kleinstadt-Generator.
WOHNORT_DICHTE = {"dorf": (0.2, 0.4, 0.6, 0.85, 1.0),
                  "kleinstadt": (1.0, 1.0, 1.0, 1.0, 1.0),
                  "grossstadt": (3.0, 5.0, 2.5, 1.3, 1.0)}
WOHNORT_KANAL = {"dorf": {"nachbarschaft": "Dorfforum", "regional": "Gemeindeforum"},
                 "kleinstadt": {},
                 "grossstadt": {"nachbarschaft": "Viertelforum", "regional": "Stadtforum"}}
WOHNORT_LABEL = {"dorf": "Dorf", "kleinstadt": "Kleinstadt", "grossstadt": "Großstadt"}

ROOM_PARTNER = "schlafzimmer"
ROOM_KIND = "kinderzimmer"         # Kinderzimmer (#82), sonst 2. Schlafzimmer/Wohnzimmer (siehe Sim)


class ProfileError(ValueError):
    pass


@lru_cache(maxsize=1)
def _names():
    D = json.loads((DATA / "survivors.json").read_text(encoding="utf-8"))
    return D["vornamen"], D["nachnamen_initialen"]


PET_NAMES = {"hund": ["Bello", "Rex", "Luna", "Max", "Emma", "Balu", "Fritzi"],
             "katze": ["Mimi", "Felix", "Minka", "Tiger", "Susi", "Kater Karl", "Lilly"],
             "kleintier": ["Hamster Hugo", "Nuss", "Piepmatz", "Hansi", "Krümel", "Pippo"]}


def infer_sex(name):
    """Geschlecht aus der Vornamenliste (``survivors.json``), sonst "" (unbekannt)."""
    first = (name or "").split()[0] if (name or "").strip() else ""
    vor, _ini = _names()
    if first in vor["f"] and first not in vor["m"]:
        return "weiblich"
    if first in vor["m"] and first not in vor["f"]:
        return "maennlich"
    return ""


@dataclass
class Member:
    name: str
    age: int
    relation: str          # "partner" | "kind"
    group: str = ""        # bei Kindern: kleinkind | schulkind | jugendlich
    room: str = ""         # Raumtyp-Hinweis: "schlafzimmer" | "kinderzimmer"
    sex: str = ""          # "weiblich" | "maennlich" | "" (unbekannt -> neutrale Formulierung)

    def __post_init__(self):
        if self.sex not in ("weiblich", "maennlich"):       # altes Profil-JSON: aus dem Namen ableiten
            self.sex = infer_sex(self.name)

    def noun(self):
        """Rollenwort ohne Possessiv: Partnerin/Partner, Tochter/Sohn."""
        if self.relation == "partner":
            return {"weiblich": "Partnerin", "maennlich": "Partner"}.get(self.sex, "Partner/in")
        return {"weiblich": "Tochter", "maennlich": "Sohn"}.get(self.sex, "Kind")

    def role(self):
        """„deine Partnerin“, „dein Sohn“ (neutral: „dein Kind“, „dein/e Partner/in“)."""
        n = self.noun()
        if self.relation == "partner" and self.sex not in ("weiblich", "maennlich"):
            return "dein/e Partner/in"
        return ("deine " if self.sex == "weiblich" else "dein ") + n

    def subj(self):
        """Subjekt am Satzanfang: Sie/Er (neutral: Die Person/Das Kind)."""
        return {"weiblich": "Sie", "maennlich": "Er"}.get(
            self.sex, "Die Person" if self.relation == "partner" else "Das Kind")

    def label(self):
        if self.relation == "partner":
            return f"{self.role()} {self.name}"
        return f"{self.role()} {self.name} ({self.age} J.)"


@dataclass
class Pet:
    species: str           # hund | katze | kleintier
    name: str


@dataclass
class Profile:
    name: str
    sex: str
    age: int
    wohnort: str
    familienstand: str
    ausbildung: str
    beruf: str
    household: list = field(default_factory=list)      # [Member]
    pets: list = field(default_factory=list)           # [Pet]
    skills: dict = field(default_factory=dict)
    body: dict = field(default_factory=dict)

    # ---- Serialisierung
    def to_dict(self):
        return asdict(self)

    @staticmethod
    def from_dict(d):
        d = dict(d)
        d["household"] = [Member(**m) for m in d.get("household", [])]
        d["pets"] = [Pet(**p) for p in d.get("pets", [])]
        p = Profile(**d)
        p.validate()
        return p

    # ---- Pruefung
    def validate(self):
        if not self.name.strip():
            raise ProfileError("Name fehlt")
        if self.sex not in SEXES:
            raise ProfileError(f"Geschlecht: {self.sex}")
        if not 18 <= self.age <= 75:
            raise ProfileError("Alter außerhalb 18-75")
        if self.wohnort not in WOHNORTE:
            raise ProfileError(f"Wohnort: {self.wohnort}")
        if self.familienstand not in FAMILIENSTAENDE:
            raise ProfileError(f"Familienstand: {self.familienstand}")
        if self.ausbildung not in AUSBILDUNGEN:
            raise ProfileError(f"Ausbildung: {self.ausbildung}")
        if self.beruf not in BERUFE:
            raise ProfileError(f"Beruf: {self.beruf}")
        partners = [m for m in self.household if m.relation == "partner"]
        kids = [m for m in self.household if m.relation == "kind"]
        if len(partners) > 1 or (partners and self.familienstand not in ("partnerschaft", "verheiratet")):
            raise ProfileError("Partner passt nicht zum Familienstand")
        if len(kids) > MAX_KIDS:
            raise ProfileError("zu viele Kinder")
        for k in kids:
            if k.age < 1 or k.age > self.age - MIN_PARENT_AGE or k.age > 17:
                raise ProfileError(f"Kind {k.name} ({k.age}) passt nicht zum Alter {self.age}")
        for pt in self.pets:
            if pt.species not in PET_NAMES:
                raise ProfileError(f"Haustier: {pt.species}")

    # ---- Ableitungen
    def start_items(self):
        """[(Ort, Gegenstand, Menge)] - der Sim-Kern legt sie ueber den Ledger an."""
        return list(START_ITEMS.get(self.beruf, []))

    def family(self):
        return list(self.household)

    def beruf_label(self):
        return BERUFE[self.beruf][0]

    def compact(self, known_members=None):
        """Kompakte Fakten fuer Chronik/Erzaehler/Uebersetzer. Haushaltsmitglieder nur, wenn ihr
        Index in ``known_members`` steht (= bereits entdeckt); sonst NIE ihre Namen."""
        known = set(known_members or ())
        out = f"Figur: {self.name}, {self.age} J., {self.beruf_label()}, {self.familienstand}, {WOHNORT_LABEL[self.wohnort]}"
        shown = [self.household[i].label() for i in sorted(known) if i < len(self.household)]
        if shown:
            out += "; entdeckt: " + ", ".join(shown)
        if self.pets:
            out += "; Haustiere: " + ", ".join(f"{p.species} {p.name}" for p in self.pets)
        return out


# ------------------------------------------------------------------ Ableitung aus Antworten
def skills_for(beruf, ausbildung, age):
    base = BERUFE[beruf][1]
    f = AUSBILDUNG_FACTOR[ausbildung]
    erfahrung = 0.7 + 0.3 * min(1.0, max(0.0, (age - 18) / 25))      # Berufserfahrung
    out = {k: 0.0 for k in SKILLS}
    for k, v in base.items():
        out[k] = round(min(1.0, v * f * erfahrung), 2)
    return out


def body_for(sex, age):
    """Tragkraft (kg, ersetzt CARRY_BASE_KG), Ausdauer und Erholung (Faktoren, 1.0 = Mittel)."""
    young = age <= 40
    tragkraft = 15.0 + (2.0 if sex == "maennlich" else -1.0 if sex == "weiblich" else 0.5)
    tragkraft -= max(0, age - 55) * 0.15
    ausdauer = 1.1 - max(0, age - 30) * 0.008 + (0.05 if young else 0.0)
    erholung = 1.15 - max(0, age - 25) * 0.012
    return {"tragkraft_kg": round(tragkraft, 1), "ausdauer": round(max(0.5, ausdauer), 2),
            "erholung": round(max(0.5, erholung), 2)}


def beruf_options(age, ausbildung):
    return [k for k, (_, _, aus, lo, hi) in BERUFE.items()
            if ausbildung in aus and lo <= age <= hi]


def kid_group_options(age):
    """Altersgruppen, die zum Elternalter plausibel sind."""
    return [g for g, (lo, _) in KIND_GROUPS.items() if lo <= age - MIN_PARENT_AGE]


def _kid_span(group, age, mother_age=None):
    """(min, max) Alter eines Kindes der Gruppe: Eltern mindestens MIN_PARENT_AGE, Mutter bei der
    Geburt hoechstens MAX_MOTHER_AGE (``mother_age`` None = Mutter unbekannt)."""
    lo, hi = KIND_GROUPS[group]
    hi = min(hi, age - MIN_PARENT_AGE)
    if mother_age is not None:
        lo = max(lo, mother_age - MAX_MOTHER_AGE)
        hi = min(hi, mother_age - MIN_PARENT_AGE)
    return lo, hi


def _name(r, sex):
    vor, ini = _names()
    pool = vor["f"] if sex == "weiblich" else vor["m"] if sex == "maennlich" else vor["f"] + vor["m"]
    return pool[r.randrange(len(pool))]


def suggest_name(seed, sex, roll=0):
    r = random.Random(f"{seed}|profile|name" + (f"|{roll}" if roll else ""))
    vor, ini = _names()
    return f"{_name(r, sex)} {ini[r.randrange(len(ini))]}."


def build_profile(seed, answers):
    """Profil aus Antworten (fehlende = Zufall per Seed). Unplausibles wird sanft korrigiert.
    ``answers``: name, sex, age_range (Index) | age, wohnort, familienstand, kinder (Anzahl),
    kind_groups (Liste, None = Zufall), haustiere (Schluessel), ausbildung, beruf."""
    a = dict(answers or {})
    roll = a.get("reroll") if isinstance(a.get("reroll"), int) else 0     # Zufall neu wuerfeln
    r = random.Random(f"{seed}|profile" + (f"|{roll}" if roll else ""))

    def pick(key, options):
        v = a.get(key)
        return v if v in options else options[r.randrange(len(options))]
    sex = pick("sex", SEXES)
    if isinstance(a.get("age"), int):
        age = max(18, min(75, a["age"]))
    else:
        lo, hi = AGE_RANGES[a["age_range"]] if a.get("age_range") in range(4) \
            else AGE_RANGES[r.randrange(4)]
        age = r.randint(lo, hi)
    wohnort = pick("wohnort", WOHNORTE)
    stand = pick("familienstand", FAMILIENSTAENDE)
    plausible = [x for x in AUSBILDUNGEN if age >= MIN_AUSBILDUNG_AGE[x]]    # Alter passt (#108)
    ausbildung = a["ausbildung"] if a.get("ausbildung") in AUSBILDUNGEN else         plausible[r.randrange(len(plausible))]
    opts = beruf_options(age, ausbildung)
    if a.get("beruf") not in opts:
        if a.get("beruf") in BERUFE and ausbildung not in BERUFE[a["beruf"]][2]:
            ausbildung = BERUFE[a["beruf"]][2][0] if age >= BERUFE[a["beruf"]][3] else ausbildung
            opts = beruf_options(age, ausbildung)
    if a.get("beruf") in opts:
        beruf = a["beruf"]
    else:                                  # Zufall: Arbeitslosigkeit selten, nie kurz vor/in der Rente
        pool = [k for k in opts if k != "arbeitslos"] if (age >= 50 or r.random() < 0.85) else opts
        beruf = (pool or opts)[r.randrange(len(pool or opts))]
    name = (a.get("name") or "").strip() or suggest_name(seed, sex, roll)
    # Haushalt
    household = []
    mother_age = age if sex == "weiblich" else None
    used = {name.split()[0]}
    if stand in ("partnerschaft", "verheiratet"):
        psex = {"weiblich": "maennlich", "maennlich": "weiblich"}.get(sex, r.choice(SEXES[:2]))
        pn = _name(r, psex)
        while pn in used:
            pn = _name(r, psex)
        used.add(pn)
        page = max(18, min(80, age + r.randint(-5, 5)))
        household.append(Member(pn, page, "partner", room=ROOM_PARTNER, sex=psex))
        if psex == "weiblich":
            mother_age = page
    n_kids = a.get("kinder", None)
    if n_kids not in range(MAX_KIDS + 1):
        n_kids = r.randint(0, MAX_KIDS) if stand != "ledig" or r.random() < 0.15 else 0
    groups = list(a.get("kind_groups") or [])
    avail = kid_group_options(age)
    if mother_age is not None:             # juengstes Kind: Mutter bei Geburt <= MAX_MOTHER_AGE
        avail = [g for g in avail if _kid_span(g, age, mother_age)[0] <= _kid_span(g, age, mother_age)[1]]
    if not avail:
        n_kids = 0
    for i in range(n_kids):
        g = groups[i] if i < len(groups) and groups[i] in KIND_GROUPS else None
        if g not in avail:                       # unplausibel/unbestimmt -> sanft korrigieren
            g = avail[r.randrange(len(avail))]
        lo, hi = _kid_span(g, age, mother_age)
        ksex = r.choice(SEXES[:2])
        kn = _name(r, ksex)
        while kn in used:
            kn = _name(r, ksex)
        used.add(kn)
        household.append(Member(kn, r.randint(lo, hi), "kind", group=g, room="kinderzimmer",
                                sex=ksex))
    pk = a.get("haustiere")
    if pk not in PET_CHOICES:
        pk = list(PET_CHOICES)[r.randrange(len(PET_CHOICES))]
    pets = []
    for sp in PET_CHOICES[pk]:
        pets.append(Pet(sp, PET_NAMES[sp][r.randrange(len(PET_NAMES[sp]))]))
    p = Profile(name=name, sex=sex, age=age, wohnort=wohnort, familienstand=stand,
                ausbildung=ausbildung, beruf=beruf, household=household, pets=pets,
                skills=skills_for(beruf, ausbildung, age), body=body_for(sex, age))
    p.validate()
    return p


def random_profile(seed):
    """Deterministischer Standard fuer Bots, Tests und Replay."""
    return build_profile(seed, {})


# ------------------------------------------------------------------ Dialog
def _ask_choice(inp, out, title, options, labels):
    """Nummerierte Auswahl + 0 = Zufall. Rueckgabe Schluessel oder None (Zufall)."""
    out(f"\n{title}")
    for i, k in enumerate(options, 1):
        out(f"  {i}) {labels[k] if isinstance(labels, dict) else k}")
    out("  0) Zufall")
    while True:
        s = inp("> ").strip().lower()
        if s in ("0", "z", "zufall", ""):
            return None
        if s.isdigit() and 1 <= int(s) <= len(options):
            return options[int(s) - 1]
        out("Bitte eine der Nummern eingeben.")


L_SEX = {"weiblich": "weiblich", "maennlich": "männlich", "divers": "divers"}
L_STAND = {"ledig": "ledig", "partnerschaft": "in Partnerschaft", "verheiratet": "verheiratet",
           "verwitwet": "verwitwet", "geschieden": "geschieden"}
L_PETS = {"keine": "keine", "hund": "Hund", "katze": "Katze", "hund_katze": "Hund und Katze",
          "kleintier": "Kleintier (Hamster/Vogel)"}
L_AUS = {"schulabschluss": "Schulabschluss", "lehre": "Lehre", "meister": "Meister",
         "studium": "Studium"}
L_GROUP = {"kleinkind": "Kleinkind (1-5)", "schulkind": "Schulkind (6-12)",
           "jugendlich": "Jugendlich (13-17)"}


def summary_rows(p):
    """Lesbare Zusammenfassung als [(Beschriftung, Text)] - einzige Quelle fuer CLI und GUI."""
    kids = [m for m in p.household if m.relation == "kind"]
    partner = [m for m in p.household if m.relation == "partner"]
    fam = []
    if partner:
        fam.append(f"{partner[0].noun()} {partner[0].name} ({partner[0].age})")
    fam += [f"{k.noun()} {k.name} ({k.age})" for k in kids]
    return [("Name", p.name), ("Alter", f"{p.age} Jahre, {L_SEX[p.sex]}"),
            ("Wohnort", WOHNORT_LABEL[p.wohnort]),
            ("Familie", f"{L_STAND[p.familienstand]}" + (", " + ", ".join(fam) if fam else "")),
            ("Haustiere", ", ".join(f"{x.name} ({L_SPECIES.get(x.species, x.species)})"
                                    for x in p.pets) or "keine"),
            ("Beruf", f"{p.beruf_label()} ({L_AUS[p.ausbildung]})")]


L_SPECIES = {"hund": "Hund", "katze": "Katze", "kleintier": "Kleintier"}


def summary(p):
    return "\n".join(f"{k}: {v}" for k, v in summary_rows(p))


def dialog(inp=input, out=print, seed=42):
    """Interaktive Charaktererstellung. Rueckgabe: ``Profile`` (Antworten ohne Eingabe = Zufall
    per Seed). Am Ende Zusammenfassung; 'Ändern' startet den Dialog neu (Antworten bleiben)."""
    out("=== Charaktererstellung ===")
    a = {}
    while True:
        sex = _ask_choice(inp, out, "Geschlecht?", SEXES, L_SEX)
        a["sex"] = sex
        out(f"\nName? (Enter = Vorschlag: {suggest_name(seed, sex or 'divers')})")
        nm = inp("> ").strip()
        a["name"] = nm if nm.lower() not in ("", "0", "z") else None
        rng = _ask_choice(inp, out, "Alter?", list(range(4)),
                          {i: f"{lo}-{hi}" for i, (lo, hi) in enumerate(AGE_RANGES)})
        a["age_range"] = rng
        a["wohnort"] = _ask_choice(inp, out, "Wohnort?", WOHNORTE, WOHNORT_LABEL)
        a["familienstand"] = _ask_choice(inp, out, "Familienstand?", FAMILIENSTAENDE, L_STAND)
        k = _ask_choice(inp, out, "Kinder?", [0, 1, 2, 3], {0: "keine", 1: "1", 2: "2", 3: "3"})
        a["kinder"] = k
        a["kind_groups"] = []
        if k:
            age_hint = AGE_RANGES[rng][1] if rng is not None else 40
            avail = kid_group_options(age_hint) or list(KIND_GROUPS)
            for i in range(k):
                a["kind_groups"].append(_ask_choice(inp, out, f"Kind {i + 1}: Altersgruppe?",
                                                    avail, L_GROUP))
        a["haustiere"] = _ask_choice(inp, out, "Haustiere?", list(PET_CHOICES), L_PETS)
        a["ausbildung"] = _ask_choice(inp, out, "Ausbildung?", AUSBILDUNGEN, L_AUS)
        age_ref = AGE_RANGES[rng][0] if rng is not None else 30
        opts = beruf_options(age_ref, a["ausbildung"] or "lehre") or list(BERUFE)
        a["beruf"] = _ask_choice(inp, out, "Beruf?", opts, {k: BERUFE[k][0] for k in BERUFE})
        p = build_profile(seed, a)
        out("\n--- Zusammenfassung ---\n" + summary(p))
        out("\nPasst? (j = Passt / ä = Ändern)")
        if inp("> ").strip().lower() not in ("ä", "ae", "a", "n", "nein", "ändern", "aendern"):
            return p


# ------------------------------------------------------------------ Optionen als Daten (#71)
def _choices(values, labels):
    return [{"value": v, "label": labels[v] if isinstance(labels, dict) else str(v)}
            for v in values]


def options(seed=42):
    """Fragen der Charaktererstellung als Daten: eine Quelle fuer CLI-Dialog und GUI (der Dialog
    nutzt dieselben Konstanten und Labels). Abhaengigkeiten beschreibt der Server, der Client
    rendert nur: ``kinder.group_choices`` (je Alters-Index), ``beruf.valid_for`` (je Ausbildung und
    Alters-Index = untere Grenze des Bereichs, wie im Dialog)."""
    age_labels = {i: f"{lo}-{hi}" for i, (lo, hi) in enumerate(AGE_RANGES)}
    group_choices = {str(i): [{"value": g, "label": L_GROUP[g]}
                              for g in (kid_group_options(hi) or list(KIND_GROUPS))]
                     for i, (_lo, hi) in enumerate(AGE_RANGES)}
    beruf_labels = {k: BERUFE[k][0] for k in BERUFE}
    valid = {aus: {str(i): beruf_options(lo, aus) for i, (lo, _hi) in enumerate(AGE_RANGES)}
             for aus in AUSBILDUNGEN}
    return {"questions": [
        {"key": "sex", "label": "Geschlecht", "kind": "choice", "allow_random": True,
         "choices": _choices(SEXES, L_SEX)},
        {"key": "name", "label": "Name", "kind": "text", "allow_random": True,
         "suggestion": suggest_name(seed, "divers"),
         "suggestions": {s: suggest_name(seed, s) for s in SEXES}},
        {"key": "age_range", "label": "Alter", "kind": "choice", "allow_random": True,
         "choices": _choices(range(len(AGE_RANGES)), age_labels)},
        {"key": "wohnort", "label": "Wohnort", "kind": "choice", "allow_random": True,
         "choices": _choices(WOHNORTE, WOHNORT_LABEL)},
        {"key": "familienstand", "label": "Familienstand", "kind": "choice",
         "allow_random": True, "choices": _choices(FAMILIENSTAENDE, L_STAND)},
        {"key": "kinder", "label": "Kinder", "kind": "children", "allow_random": True,
         "choices": _choices(range(MAX_KIDS + 1), {0: "keine", 1: "1", 2: "2", 3: "3"}),
         "group_key": "kind_groups", "group_label": "Altersgruppe",
         "group_choices": group_choices},
        {"key": "haustiere", "label": "Haustiere", "kind": "choice", "allow_random": True,
         "choices": _choices(PET_CHOICES, L_PETS)},
        {"key": "ausbildung", "label": "Ausbildung", "kind": "choice", "allow_random": True,
         "choices": _choices(AUSBILDUNGEN, L_AUS)},
        {"key": "beruf", "label": "Beruf", "kind": "choice", "allow_random": True,
         "choices": _choices(list(BERUFE), beruf_labels), "depends_on": ["ausbildung", "age_range"],
         "valid_for": valid},
    ]}


def preview(seed, answers):
    """Fertiges Profil (inkl. sanfter Korrekturen) fuer die Zusammenfassung; keine Sitzung."""
    p = build_profile(seed, answers)
    d = p.to_dict()
    d["beruf_label"] = p.beruf_label()
    d["summary"] = summary(p)
    keys = [["sex", "name"], ["age_range"], ["wohnort"], ["familienstand", "kinder"],
            ["haustiere"], ["ausbildung", "beruf"]]     # Fragen hinter jeder Zeile ("Aendern")
    rows = summary_rows(p)
    d["summary_rows"] = [{"label": k, "text": v, "keys": ks} for (k, v), ks in zip(rows, keys)]
    return d
