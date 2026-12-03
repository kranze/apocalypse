"""Sim-Kern des Haus-Bot-Tests: Zustand + Grundbausteine (move/open/take/drop/force/consume/
wait/sleep). NUR diese Funktionen aendern den Zustand (Eisernes Prinzip); nach jeder Aktion
laeuft die Erhaltungspruefung (``audit``). Inhalte entstehen lazy beim ersten Oeffnen.

Zahlen aus v1 (app/sim/constants.py, hier gelesen oder mit Quelle kopiert):
  Hunger/Durst/Schlaf-Raten, Aktivitaets-Durst, Sterbemodell (DEATH_K, CRIT_PERFORMANCE),
  Strom-/Wasser-Ausfallfenster (INFRA_*), SPOILAGE_WARM_FACTOR, SPOIL_THRESHOLD.
"""
from __future__ import annotations

import copy
import math
import random
from collections import Counter

from app.sim import constants as C
from . import bodies as BODIES
from . import water as WATERQ
from . import nature as NATURE
from . import pets as PETS
from . import pv as PV
from . import dead as DEAD
from . import windows as WIN
from . import items as IT
from . import catalog as CAT
from . import travel as TR
from . import drive as DRIVE
from . import contacts as CON
from . import construct as CONS
from .names import de, de_text
from .world import LOCKS, SPEED_M_MIN, build

TICK = float(C.TICK_MINUTES)          # 10 Spielminuten
DAY = float(C.MINUTES_PER_DAY)
DAYS_TOTAL = C.DAYS_TOTAL             # 7
# --- Biologie (v1)
HUNGER_LOSS_PER_DAY = C.HUNGER_LOSS_PER_DAY
THIRST_LOSS_PER_DAY = C.THIRST_LOSS_PER_DAY
SLEEP_LOSS_PER_DAY = C.SLEEP_LOSS_PER_DAY
SLEEP_RECOVERY_PER_DAY = C.SLEEP_RECOVERY_PER_DAY
SLEEP_TARGET = C.SLEEP_TARGET
THIRST_ACTIVITY_PER_KM = C.THIRST_ACTIVITY_PER_KM
PERF_COMFORT = C.PERF_COMFORT_HUNGER   # 0,5: darunter sinkt die Leistung linear
CRIT_PERF = C.CRIT_PERFORMANCE
DEATH_K = C.DEATH_K
SPOIL_THRESHOLD = C.SPOIL_THRESHOLD
# --- Infrastruktur (v1: INFRA_*; Zeit in Tagen seit Kollaps)
POWER_OFF_MIN, POWER_OFF_MAX = C.INFRA_POWER_OFF_DAY_MIN, C.INFRA_POWER_OFF_DAY_MAX
POWER_FALL = C.INFRA_POWER_FALL_DAYS
WATER_HOLD = C.INFRA_WATER_HOLD_DAY
WATER_OFF_MIN, WATER_OFF_MAX = C.INFRA_WATER_OFF_DAY_MIN, C.INFRA_WATER_OFF_DAY_MAX
POWER_WARM_BELOW = C.INFRA_REFRIGERATION_WARM_BELOW
WATER_TAP_MIN = C.WATER_TAP_MIN
# --- Prototyp-eigene Parameter (nicht aus v1, siehe docs/HOUSESIM_RESULT.md)
CARRY_BASE_KG = 15.0
LOAD_SLOWDOWN = 0.5          # Gehtempo sinkt um bis zu 50 % bei voller Last
# Stockwerke (#83): Treppe kostet mit Last deutlich mehr (aufwaerts voll, abwaerts 40 %), dazu
# Anstrengung (Durst wie ``STAIRS_KM_PER_LEVEL`` km Gehweg je Stockwerk); Keller: Verderb langsamer
STAIRS_LOAD_SLOWDOWN = 1.5
STAIRS_DOWN_K = 0.4
STAIRS_KM_PER_LEVEL = 0.05
CELLAR_DECAY_K = 0.6
HP_REGEN_PER_DAY = 0.05
NOISE_HALF_MIN = 120.0       # Laerm halbiert sich alle 2 h
# Friedliche Welt (#62): Begegnungen schaden nie. Laerm erhoeht nur "heard_by_survivors"
# (gezaehltes Signal; Hook fuer spaetere Funkschuld/Begegnungen mit anderen Ueberlebenden).
LOOT_MAX_SHARE = 0.9
BAG_CONTACT_K = 0.5          # Tasche einer Leiche durchsuchen: schwaecherer Kontakt (#94)
# --- Aktions-Framework (#60), prototyp-eigene Parameter
MOOD_HALF_MIN = 480.0        # Stimmung klingt in 8 h auf die Haelfte ab
MOOD_SLEEP_K = 0.05          # schwache Wirkung: zusaetzlicher Schlafverlust/Tag bei mood = -1
HEAVY_OTYPES = ("wardrobe", "kids_wardrobe", "kitchen_cabinet", "tv_stand", "living_room_shelf",
                "hallway_cabinet", "cellar_shelf", "garage_shelf", "workbench", "tool_chest",
                "fridge", "shelf")
CORPSE_RTYPES = ("schlafzimmer", "kinderzimmer", "wohnzimmer", "kueche")
INJURY_HP = 0.2
# --- Spielerwissen (#63, wie v1 #54): Festlegungen im eigenen Haus, hart begrenzt
DECLARE_MAX_PIECES = 10      # Stueckzahl insgesamt
DECLARE_MAX_KG = 12.0        # Gesamtmasse insgesamt
DECLARE_MAX_STRONG = 1       # hoechstens ein starkes Werkzeug (force >= 2.5)
DECLARE_MAX_HEAL = 0.6       # Heilwert insgesamt (Erste-Hilfe-Set, Verband)
GLOVES_INJURY_K = 0.5        # Arbeitshandschuhe halbieren das Verletzungsrisiko beim Aufbrechen


class LedgerError(AssertionError):
    pass


class Result:
    def __init__(self, ok, minutes=0.0, reason="", **info):
        self.ok, self.minutes, self.reason, self.info = ok, minutes, reason, info

    def __repr__(self):
        return f"Result(ok={self.ok}, min={self.minutes:.1f}, reason={self.reason!r}, {self.info})"


_WORLD_CACHE = {}
_ROTATE_START_DEG = 0.0     # Starthaus-Grundstueck gedreht (Frame, #76); 0 = wie bisher


def set_start_rotation(deg):
    """Drehung des Starthaus-Grundstuecks fuer alle folgenden ``get_world``-Aufrufe (Prototyp)."""
    global _ROTATE_START_DEG
    _ROTATE_START_DEG = float(deg)


_WORLD_FILE = None          # vorgefertigter Welt-Export (z. B. OSM-Ort, #81); None = Generator


def set_world_file(path):
    """Welt aus einer exportierten JSON-Datei (``--source osm``) statt aus dem Generator."""
    global _WORLD_FILE
    _WORLD_FILE = str(path) if path else None


_CELL_WORLD = None          # Hex-Welt (#88): hexworld.cells.CellWorld; None = Einzel-Ausschnitt


def set_cell_world(cw):
    """Hex-Welt (#88) statt Einzel-Ausschnitt: Starthaus aus der Startzelle, Orte aus der Menge
    angelegter Zellen. ``None`` schaltet zurueck."""
    global _CELL_WORLD
    _CELL_WORLD = cw
    _WORLD_CACHE.clear()


def get_cell_world():
    return _CELL_WORLD


def get_world(seed):
    if _CELL_WORLD is not None:
        key = ("cells", id(_CELL_WORLD), seed)
        if key not in _WORLD_CACHE:
            _WORLD_CACHE[key] = build(seed, cells=_CELL_WORLD)
        return _WORLD_CACHE[key]
    if _WORLD_FILE:
        key = ("file", _WORLD_FILE, seed)
        if key not in _WORLD_CACHE:
            import json
            with open(_WORLD_FILE, encoding="utf-8") as f:
                _WORLD_CACHE[key] = build(seed, json.load(f))
        return _WORLD_CACHE[key]
    key = (seed, _ROTATE_START_DEG) if _ROTATE_START_DEG else seed
    if key not in _WORLD_CACHE:
        if _ROTATE_START_DEG:
            from proto.worldgen import generate
            _WORLD_CACHE[key] = build(seed, generate(seed, _ROTATE_START_DEG))
        else:
            _WORLD_CACHE[key] = build(seed)
    return _WORLD_CACHE[key]


class LockMap(dict):
    """Schlosszustaende (id -> locked|open|broken). Neue Schloesser der Welt (Gebaeude neu angelegter
    Hex-Zellen, #92) werden beim naechsten Zugriff mit ihrem Anfangszustand uebernommen."""

    def __init__(self, world):
        super().__init__(world.locks_init)
        self._w, self._n = world, len(world.locks_init)

    def __deepcopy__(self, memo):               # Snapshots kopieren die Welt nicht mit
        m = LockMap.__new__(LockMap)
        dict.update(m, dict(dict.items(self)))
        m._w, m._n = self._w, self._n
        return m

    def _pull(self):
        if len(self._w.locks_init) != self._n:
            for k, v in self._w.locks_init.items():
                dict.setdefault(self, k, v)
            self._n = len(self._w.locks_init)

    def get(self, k, d=None):
        self._pull()
        return dict.get(self, k, d)

    def __getitem__(self, k):
        self._pull()
        return dict.__getitem__(self, k)

    def __contains__(self, k):
        self._pull()
        return dict.__contains__(self, k)

    def items(self):
        self._pull()
        return dict.items(self)

    def __iter__(self):
        self._pull()
        return dict.__iter__(self)

    def __len__(self):
        self._pull()
        return dict.__len__(self)


class Sim:
    def __init__(self, seed, world=None, profile=None, legacy_only=None):
        self.seed = seed
        # Objekt-DB (#74): True = Behaelter nur mit den festen Loot-Tabellen (Bots/Regression)
        self.legacy_only = IT.LEGACY_ONLY if legacy_only is None else bool(legacy_only)
        self.profile = profile            # Charakterprofil (#68) oder None = Altverhalten
        self.wohnort = profile.wohnort if profile else "kleinstadt"
        if profile is not None and str(getattr(profile, "name", "") or "").strip():
            CON.SURV.avoid_first_name(seed, profile.name.split()[0])      # #110
        else:
            CON.SURV.avoid_first_name(seed, "")
        self.profile_pending = {}        # cid -> [(item, qty)] Start-Gegenstaende (#68)
        self.world = world or get_world(seed)
        r = random.Random(f"{seed}|infra")
        self.power_off_day = POWER_OFF_MIN + r.random() * (POWER_OFF_MAX - POWER_OFF_MIN)
        self.water_off_day = WATER_OFF_MIN + r.random() * (WATER_OFF_MAX - WATER_OFF_MIN)
        self.cold_end_min = (self.power_off_day - POWER_FALL * POWER_WARM_BELOW) * DAY
        self.rng_death = random.Random(f"{seed}|death")
        self.rng_force = random.Random(f"{seed}|force")
        self.t = 0.0
        w = self.world
        bed = [i for i in w.home_rooms if w.nodes[i].rtype.startswith("schlaf")]
        self.pos = w.start_node or (bed or w.home_rooms)[0]
        self.hunger, self.thirst, self.sleep_need, self.hp = 0.95, 1.0, 0.9, 1.0
        self.alive, self.cause = True, ""
        self.inv = []                    # Stacks: dict(item, qty, q, t, cold)
        self.personal = []               # am Koerper (Handy, Schluesselbund, Geldbeutel, Kleidung)
        self.floors = {}                 # node -> [stacks]
        self.contents = {}               # cid -> [stacks] (nur geoeffnete)
        self.locks = LockMap(w)          # id -> locked|open|broken
        self.noise = 0.0
        self.noise_total = 0.0
        self.heard_by_survivors = 0.0    # Signal "bemerkt werden" (nur gezaehlt, ohne Folge)
        self.home_insecure = False
        self.minutes_by = Counter()
        self.log = []                    # (t, primitive, args, ok)
        self.ledger = {"source": Counter(), "sink": Counter()}   # (kind,item) -> Menge
        self.stats = Counter()
        self.stats_f = Counter()
        self.visited = set()
        self.declared = []               # Festlegungen (Spielerwissen): dict(item, qty, cid, t)
        self.declared_pending = {}       # cid -> [(item, qty)] (Behaelter noch nicht durchsucht)
        self.max_t = DAYS_TOTAL * DAY
        # --- Aktions-Framework (#60)
        self.rng_act = random.Random(f"{seed}|act")      # Ausgaenge/Risiken von Aktionen
        self.mood = 0.0                                  # -1 (Schock) .. +1 (gefasst)
        self.devices = {"phone": {"battery": C.DEVICE_START_CHARGE}}
        self.phone_seen = set()                          # gelesene Telefon-Nachrichten
        self.news_read = set()                           # gelesene Nachrichten-Fragmente
        self.calls = []                                  # gefuehrte Anrufe (t, ziel, ausgang)
        # --- Ueberlebende im Netz (#64): nur was DER SPIELER tut/liest steht im Zustand; alles
        #     andere ist eine reine Funktion davon (survivors.simulate)
        self.my_posts = []                               # dict(idx, t, kind)
        self.my_answers = []                             # dict(idx, t, sid, kind, text)
        self.social_seen = set()                         # gelesene Feed-Eintraege (ids)
        self.social_last_t = None                        # letzter Feed-Blick
        self.reads = []                                  # Wortlaut des Gelesenen (Gedaechtnis)
        self.discovered = {"corpses": [], "neighbours": []}   # was die Figur schon WEISS (#64)
        self.objects = {}                                # id -> dict(klasse, node)
        self.obj_state = {}                              # id -> {"zustand": ...}
        self.action_log = []                             # (t, action_id, outcome)
        # Kraft fuers Tragen/Begraben (#69): Profil-Tragkraft relativ zur Basis (1.0 = Durchschnitt)
        self.strength = (self.profile.body["tragkraft_kg"] / CARRY_BASE_KG
                         if self.profile else 1.0)
        self._init_personal()
        self._init_objects()
        self.pets = PETS.create(self)                    # Haustiere (#70), eingesperrt/eigene
        PETS.stock_food(self)

    def _init_personal(self):
        """Am Koerper: Handy (Akku), Schluesselbund, Geldbeutel, Kleidung. Das Handy liegt je
        Seed alternativ auf dem Nachttisch (= Boden des Schlafzimmers). Quelle 'start'."""
        on_stand = random.Random(f"{self.seed}|phone").random() < 0.35
        for item in ("key_ring", "wallet", "clothes", "phone"):
            st = self._stack(item, 1)
            if item == "key_ring" and self.world.key_container is None:
                st["keys"] = ("garage", "cellar", "car")    # eigener Haus-Schluessel: am Bund
            if item == "phone" and on_stand:
                self.floors.setdefault(self.pos, []).append(st)
            else:
                self.personal.append(st)
            self.ledger["source"][("start", item)] += 1

    def _init_objects(self):
        """Leichen der Familie in Wohnraeumen, Zustand 'unberuehrt'. Ohne Profil je Seed 1-2
        (Altverhalten); mit Profil genau die Haushaltsmitglieder (#68), Partner im Schlafzimmer,
        Kinder im Kinderzimmer (#82), sonst zweites Schlafzimmer bzw. Wohnzimmer. Objekt-IDs bleiben ``corpse:N``."""
        w = self.world
        if self.profile is None:
            r = random.Random(f"{self.seed}|corpses")
            cands = sorted(i for i in w.home_rooms if w.nodes[i].rtype in CORPSE_RTYPES)
            n = min(len(cands), 1 + (r.random() < 0.4))
            for k, nid in enumerate(sorted(r.sample(cands, n)) if cands else []):
                oid = f"corpse:{k + 1}"
                self.objects[oid] = {"klasse": "corpse", "node": nid}
                self.obj_state[oid] = {"zustand": "unberuehrt"}
            return
        beds = [i for i in w.home_rooms if w.nodes[i].rtype.startswith("schlaf")]
        wohn = [i for i in w.home_rooms if w.nodes[i].rtype == "wohnzimmer"]
        parent_room = self.pos
        # Kinder (#82): bevorzugt Kinderzimmer (ein Kind je Zimmer, Geschwister notfalls zusammen),
        # sonst wie bisher zweites Schlafzimmer, Wohnzimmer, zuletzt das Elternschlafzimmer
        kinder = [i for i in w.home_rooms if w.nodes[i].rtype == "kinderzimmer"]
        kid_rooms = (kinder or [b for b in beds if b != parent_room] or wohn or [parent_room])
        ki = 0
        for k, m in enumerate(self.profile.household):
            if m.relation == "partner":
                nid = parent_room
            else:
                nid = kid_rooms[ki % len(kid_rooms)]
                ki += 1
            oid = f"corpse:{k + 1}"
            self.objects[oid] = {"klasse": "corpse", "node": nid, "member": k}
            self.obj_state[oid] = {"zustand": "unberuehrt"}
        self._init_profile_items()

    def _init_profile_items(self):
        """Start-Gegenstaende des Berufs: werden beim ersten Durchsuchen des passenden Behaelters
        im EIGENEN Haus ueber den regulaeren Generierungspfad angelegt (Ledger-Quelle 'profile')."""
        w = self.world
        place = {"werkzeug": ("tool_box", "workbench", "tool_chest", "garage_shelf", "cellar_crate"),
                 "medizin": ("bathroom_cabinet",),
                 "kueche": ("kitchen_cabinet", "kitchen_counter"),
                 "wohnzimmer": ("living_room_shelf", "tv_stand")}
        for ort, item, qty in self.profile.start_items():
            cid = next((c.id for ot in place[ort]
                        for c in sorted(w.containers.values(), key=lambda c: c.id)
                        if c.otype == ot and (c.node in w.home_rooms or c.node in ("cellar", "garage"))),
                       None)
            if cid is None:
                continue
            self.profile_pending.setdefault(cid, []).append((item, qty))

    def corpse_member(self, oid):
        """Haushaltsmitglied (``profile.Member``) hinter einer Leiche, sonst None."""
        o = self.objects.get(oid)
        if self.profile is None or not o or "member" not in o:
            return None
        return self.profile.household[o["member"]]

    def known_members(self):
        """Indizes der Haushaltsmitglieder, deren Tod die Figur entdeckt hat. Bleibt auch nach dem
        Begraben bekannt (das Objekt ist dann weg, ``discovered`` und die ID ``corpse:N`` bleiben)."""
        if self.profile is None:
            return set()
        out = set()
        for oid in self.discovered["corpses"]:
            o = self.objects.get(oid)
            if o and o.get("wid"):                    # Fremde Tote (#94) sind keine Familie
                continue
            k = o["member"] if o and "member" in o else int(oid.split(":")[1]) - 1
            if 0 <= k < len(self.profile.household):
                out.add(k)
        return out

    def init_corpse_state(self, oid, died_at=None, indoor=None):
        """Verwesungszustand einer Leiche anlegen (#69); fuer jede Leiche aufrufbar."""
        return BODIES.init_corpse_state(self, oid, died_at, indoor)

    # ------------------------------------------------------------------ Haustiere (#70)
    def feed_pet(self, pid, portions=1):
        """Tier fuettern (Ledger-Senke 'pet') - Kernfunktion, Logik in pets.py."""
        return PETS.feed(self, pid, portions)

    def water_pet(self, pid):
        return PETS.water(self, pid)

    def free_pet(self, pid):
        return PETS.free(self, pid)

    def take_pet(self, pid):
        return PETS.take(self, pid)

    def stroke_pet(self, pid):
        return PETS.stroke(self, pid)

    def carry_body(self, oid, to):
        """Leiche tragen (#69) - Kernfunktion, Logik in bodies.py."""
        return BODIES.carry(self, oid, to)

    def bury_body(self, oid):
        """Leiche im Garten begraben (#69) - Kernfunktion, Logik in bodies.py."""
        return BODIES.bury(self, oid)

    # ------------------------------------------------------------------ Objekte/Tueren
    @staticmethod
    def door_id(a, b):
        return "door:" + "|".join(sorted((a, b)))

    def doors_here(self):
        """Tueren am aktuellen Knoten (Kanten innerhalb des Hauses, keine Strassenwege)."""
        w = self.world
        return [self.door_id(self.pos, nb) for nb in w.adj[self.pos]
                if (not w.edges[(self.pos, nb)]["outside"]
                    or tuple(sorted((self.pos, nb))) in w.bdoors)       # Grobknoten-Haustuer (#95)
                and not w.edges[(self.pos, nb)].get("vertical")]

    def door_state(self, a, b):
        return self.obj_state.get(self.door_id(a, b), {}).get("zustand", "zu")

    def objects_here(self, klasse=None):
        """Objekt-IDs (door:/corpse:/window:) am aktuellen Knoten, sortiert."""
        out = []
        DEAD.ensure_near(self)
        if klasse in (None, "door"):
            out += self.doors_here()
        if klasse in (None, "corpse"):
            out += [o for o, d in self.objects.items()
                    if d["klasse"] == "corpse" and d["node"] == self.pos]
        if klasse in (None, "pet"):
            out += PETS.here(self)
        if klasse in (None, "wasserstelle"):
            out += [f"water:{sid}" for sid in WATERQ.here(self)]
        if klasse in (None, "window"):
            from .sources import has_window
            if has_window(self):
                out.append(f"window:{self.pos}")
            out += WIN.here(self)                       # Fenster der Hex-Welt (#95)
        return sorted(out)

    def obj_get(self, oid, key="zustand"):
        if oid.startswith("pet:"):
            return PETS.state_word(self, oid)
        if oid.startswith("window:") and oid[7:] in self.world.windows:
            return WIN.get(self, oid[7:]) if key == "zustand" else self.obj_state.get(oid, {}).get(key)
        default = {"door": "zu", "window": "zu", "corpse": "unberuehrt"}.get(oid.split(":")[0])
        return self.obj_state.get(oid, {}).get(key, default)

    def heavy_furniture_here(self):
        return [c for c in self.world.nodes[self.pos].containers
                if self.world.containers[c].otype in HEAVY_OTYPES]

    def has_key_for(self, lid):
        for s in self.personal:
            ks = s.get("keys") or IT.info(s["item"]).get("keys")
            if ks and lid in ks:
                return True
        return False

    def _inside_exit(self, lid):
        """Steht die Figur auf der Innenseite einer fremden Haustuer (Raum hinter dem Schloss mit direkter
        Kante nach draussen)? Solche Tueren oeffnen sich von innen ohne Schluessel (Fenster-Einstieg)."""
        if lid in ("cellar", "garage") or not self._guarded(lid, self.pos):
            return False
        return any(e["lock"] == lid for (a, _b), e in self.world.edges.items() if a == self.pos)

    def can_unlock(self, lid):
        """Schluessel fuer das Schloss in Reichweite (Bund oder Einzelschluessel)? Von innen: immer."""
        if self._inside_exit(lid):
            return True
        key = {"cellar": "cellar_key", "garage": "house_key"}.get(lid)
        return self.has_key_for(lid) or bool(key and self.count(key))

    # ------------------------------------------------------------------ Bekanntes/Sichtbares (#63)
    def _behind_lock(self, nid):
        return any(self.locks.get(lid) == "locked" and self._guarded(lid, nid)
                   for lid in LOCKS)

    def known_containers(self, nid):
        """EINE Quelle fuer 'welche Behaelter kennt der Spieler an diesem Knoten' - Zustandsauszug
        und options() benutzen genau diese Liste. Am eigenen Ort/besuchten Orten immer; sonst
        nur, wenn der Raum nicht hinter einem verschlossenen Schloss liegt (Laeden: Regale sind
        von aussen bekannt, Nachbarhaeuser erst von innen)."""
        n = self.world.nodes[nid]
        if nid == self.pos or nid in self.visited or n.zone == "home":
            return list(n.containers)     # eigenes Haus (Keller, Garage): man weiss, was dort steht
        if n.kind == "coarse" and not n.public:
            return []
        if self._behind_lock(nid) and not n.public:
            return []
        return list(n.containers)

    def home_knowledge(self):
        """Grobes Wissen der Figur ueber das EIGENE Haus (Schluessel, Werkzeug, Vorraete):
        reine Sim-Daten (Behaelter-IDs), nie Inhalte."""
        w = self.world
        own = [cid for cid, c in w.containers.items() if w.nodes[c.node].zone == "home"]
        tool = [c for c in own if w.containers[c].tag in ("tool_box", "workbench", "tool_chest")]
        supply = [c for c in own if w.containers[c].tag in
                  ("fridge", "kitchen_cabinet", "cellar_shelf", "cellar_crate", "garage_shelf")]
        return {"cellar_key": w.key_container if w.key_container else "am Schluesselbund",
                "tools": sorted(tool), "supplies": sorted(supply)}

    # ------------------------------------------------------------------ Infrastruktur
    def day(self, t=None):
        return (self.t if t is None else t) / DAY

    def power(self, t=None):
        d = self.day(t)
        if d <= self.power_off_day - POWER_FALL:
            return 1.0
        if d >= self.power_off_day:
            return 0.0
        return (self.power_off_day - d) / POWER_FALL

    def water_pressure(self, t=None):
        d = self.day(t)
        if d <= WATER_HOLD:
            return 1.0
        if d >= self.water_off_day:
            return 0.0
        return (self.water_off_day - d) / (self.water_off_day - WATER_HOLD)

    def tap_ok(self):
        n = self.world.nodes[self.pos]
        return bool(n.tap) and self.water_pressure() > WATER_TAP_MIN

    def power_ok(self):
        if self.power() >= POWER_WARM_BELOW:
            return True
        return PV.home_supply(self)          # Inselbetrieb der eigenen Solaranlage (#84)

    @property
    def done(self):
        return (not self.alive) or self.t >= self.max_t

    # ------------------------------------------------------------------ Inventar-Sicht
    def capacity(self, pos=None):
        flat = self.world.nodes[pos or self.pos].cart_ok
        base = self.profile.body["tragkraft_kg"] if self.profile else CARRY_BASE_KG
        return base + sum(IT.info(s["item"]).get("cap", 0.0) * s["qty"]
                                   for s in self.inv
                                   if flat or not IT.info(s["item"]).get("cart"))

    def load(self):
        return sum(IT.info(s["item"])["mass"] * s["qty"] for s in self.inv)

    def count(self, item):
        return sum(s["qty"] for s in self.inv + self.personal if s["item"] == item)

    def inv_counts(self):
        c = Counter()
        for s in self.inv:
            c[s["item"]] += s["qty"]
        return dict(sorted(c.items()))

    def quality(self, stack):
        self._decay_stack(stack)
        return stack["q"]

    def best_tool(self):
        best = None
        for s in self.inv:
            f = IT.info(s["item"]).get("force")
            if f and (best is None or f > best[0] or (f == best[0] and s["item"] < best[1])):
                best = (f, s["item"])
        return best[1] if best else None

    def visible_here(self):
        """Geoeffnete Behaelter + Boden des aktuellen Knotens: Liste (quelle, stack)."""
        out = [("floor", s) for s in self.floors.get(self.pos, [])]
        for cid in self.world.nodes[self.pos].containers:
            if cid in self.contents:
                out += [(cid, s) for s in self.contents[cid]]
        return out

    # ------------------------------------------------------------------ Verfall (lazy)
    def _decay_stack(self, s, node=None):
        t1 = self.t
        t0 = s["t"]
        if t1 <= t0:
            return
        hl = IT.info(s["item"]).get("hl")
        if hl:
            if s["cold"]:
                tc = min(t1, max(t0, self.cold_end_min))
                dcold, dwarm = tc - t0, t1 - tc
            else:
                dcold, dwarm = 0.0, t1 - t0
            expo = (dcold / DAY) / (hl * IT.COLD_FACTOR) + (dwarm / DAY) / hl
            if node is not None and not s["cold"]:      # Fliegen (#69): offenes Essen verdirbt schneller
                expo *= BODIES.decay_factor(self, node)
                if self.world.nodes[node].level < 0:     # Keller (#83): kuehl, Ware haelt laenger
                    expo *= CELLAR_DECAY_K
            s["q"] *= 0.5 ** expo
        s["t"] = t1

    def _sweep(self):
        """Verfall bis jetzt anwenden; Verdorbenes verlaesst die Welt (Senke 'spoiled')."""
        def clean(lst, node=None):
            keep = []
            for s in lst:
                self._decay_stack(s, node)
                if s["q"] < SPOIL_THRESHOLD and IT.info(s["item"]).get("hl"):
                    self.ledger["sink"][("spoiled", s["item"])] += s["qty"]
                    self.stats_f["spoiled_kcal"] += s["qty"] * IT.info(s["item"]).get("kcal", 0.0)
                else:
                    keep.append(s)
            lst[:] = keep
        clean(self.inv)
        for nid, lst in self.floors.items():
            clean(lst, nid)
        for cid, lst in self.contents.items():
            c = self.world.containers.get(cid)
            clean(lst, c.node if c is not None else None)

    # ------------------------------------------------------------------ Zeit/Biologie
    def _perf(self):
        return min(1.0, self.hunger / PERF_COMFORT, self.thirst / PERF_COMFORT,
                   self.sleep_need / PERF_COMFORT)

    def _advance(self, minutes, act, km=0.0):
        done = 0.0
        remaining = float(minutes)
        while remaining > 1e-9 and self.alive:
            dt = min(TICK, remaining)
            self._tick(dt, act, km * dt / minutes if minutes else 0.0)
            remaining -= dt
            done += dt
        self.minutes_by[act] += done
        return done

    def _tick(self, dt, act, km):
        # 1. Physik/Welt: Zeit, Laerm
        self.t += dt
        self.noise *= 0.5 ** (dt / NOISE_HALF_MIN)
        BODIES.tick_world(self, dt)          # Verwesung (Temperatur-Tage), #69
        # 3. Biologie
        f = dt / DAY
        self.hunger -= HUNGER_LOSS_PER_DAY * f
        self.thirst -= THIRST_LOSS_PER_DAY * f + THIRST_ACTIVITY_PER_KM * km
        if act == "sleep":
            self.sleep_need += SLEEP_RECOVERY_PER_DAY * f
        else:
            self.sleep_need -= SLEEP_LOSS_PER_DAY * f
        self.hunger = min(1.0, max(0.0, self.hunger))
        if self.mood < 0:            # Schock/Trauer: schwacher Zusatzverlust an Erholung
            self.sleep_need -= MOOD_SLEEP_K * (-self.mood) * f
        self.mood *= 0.5 ** (dt / MOOD_HALF_MIN)
        ph = self.devices["phone"]
        rate = (C.DEVICE_DRAIN_ONLINE_PER_H["smartphone"] if act == "phone"
                else C.DEVICE_DRAIN_IDLE_PER_H["smartphone"])
        ph["battery"] = max(0.0, ph["battery"] - rate * dt / 60.0)
        self.thirst = min(1.0, max(0.0, self.thirst))
        self.sleep_need = min(1.0, max(0.0, self.sleep_need))
        BODIES.tick_bio(self, dt, act)       # Geruch, Trauer, Krankheit (#69)
        PETS.tick(self, dt)                  # Haustiere: Beduerfnisse, Stimmung (#70)
        if self.hunger > 0.3 and self.thirst > 0.3:
            self.hp = min(1.0, self.hp + HP_REGEN_PER_DAY * f * (
                self.profile.body["erholung"] if self.profile else 1.0))
        # 4. Agenten/Kontakte (#98): Verabredungen nach Welt und Biologie fortschreiben
        if "contacts" in self.__dict__:
            CON.update(self)
        # Sterbe-Check
        if self.hp <= 0:
            self._die("injury")
            return
        perf = self._perf()
        if perf < CRIT_PERF:
            p_day = 1.0 - math.exp(-DEATH_K * (CRIT_PERF - perf))
            p_tick = 1.0 - (1.0 - p_day) ** (dt / DAY)
            if self.rng_death.random() < p_tick:
                need = min((self.thirst, "thirst"), (self.hunger, "hunger"),
                           (self.sleep_need, "exhaustion"))[1]
                self._die(need)

    def _die(self, cause):
        self.alive = False
        self.cause = cause
        self.death_t = self.t

    def _make_noise(self, amount):
        """Laerm: wird nur als Signal gezaehlt (andere Ueberlebende koennten es bemerken) -
        keine Gefahr, kein Gesundheitsverlust (#62)."""
        self.noise += amount
        self.noise_total += amount
        if amount > 0:
            self.heard_by_survivors += amount
            self.stats["noise_events"] += 1

    # ------------------------------------------------------------------ Hilfen
    def _fail(self, prim, args, reason):
        self.log.append((self.t, prim, args, False))
        self.stats["rejected"] += 1
        return Result(False, 0.0, reason)

    def _ok(self, prim, args, minutes, **info):
        PETS.sync(self)
        self._sweep()
        self.audit()
        self.log.append((self.t, prim, args, True))
        return Result(True, minutes, "", **info)

    def _stack(self, item, qty, q=1.0, t=None, cold=False):
        return {"item": item, "qty": int(qty), "q": q, "t": self.t if t is None else t,
                "cold": cold}

    def _add_inv(self, st):
        self.inv.append(st)

    def _take_from(self, lst, item, qty, eat_order=False):
        """Entnimmt qty Stueck item aus Stack-Liste; Rueckgabe Stacks. Standard: beste Qualitaet
        zuerst; eat_order: aelteste noch genussfaehige (q >= 0,5) zuerst, Verdorbenes zuletzt."""
        taken = []
        need = qty
        key = (lambda s: (s["q"] < 0.5, s["q"])) if eat_order else (lambda s: -s["q"])
        for s in sorted([s for s in lst if s["item"] == item], key=key):
            if need <= 0:
                break
            n = min(need, s["qty"])
            part = dict(s)
            part["qty"] = n
            if "state" in part:
                part["state"] = dict(part["state"])
            taken.append(part)
            s["qty"] -= n
            need -= n
        lst[:] = [s for s in lst if s["qty"] > 0]
        return taken

    # ------------------------------------------------------------------ Grundbaustein: move
    def move(self, target):
        args = (target,)
        if not self.alive:
            return self._fail("move", args, "tot")
        e = self.world.edges.get((self.pos, target))
        if e is None:
            return self._fail("move", args, f"{de_text(self.world.nodes[target].name)} ist von hier "
                                            "nicht direkt erreichbar")
        vert = e.get("vertical")
        if vert == "elevator" and not self.power_ok():
            return self._fail("move", args, "der Aufzug steht - ohne Strom faehrt er nicht "
                                            "(nimm die Treppe)")
        lk = e["lock"]
        if lk and self.locks.get(lk) == "locked":
            return self._fail("move", args, f"{de_text(LOCKS[lk]['name'])} ist verschlossen")
        if any(IT.info(s["item"]).get("cart") for s in self.inv)                 and not self.world.nodes[target].cart_ok:
            return self._fail("move", args, "der Einkaufswagen passt nicht hinein - lass ihn "
                                            "draussen stehen")
        if not e["outside"] and not vert:
            ds = self.door_state(self.pos, target)
            if ds == "verbarrikadiert":
                return self._fail("move", args, "die Tuer ist verbarrikadiert (erst wegraeumen)")
            if ds == "verschlossen" and not self.has_key_for("garage"):
                return self._fail("move", args, "die Tuer ist abgeschlossen")
        minutes, km = self.edge_cost(self.pos, target)
        self._advance(minutes, "walk", km)
        if not self.alive:
            return self._ok("move", args, minutes, died=True)
        self.pos = target
        self.visited.add(target)
        if e["outside"]:
            self.stats["street_trips"] += 1
        DEAD.ensure_near(self)                       # Tote der Hex-Welt am neuen Ort (#94)
        return self._ok("move", args, minutes)

    def edge_cost(self, a, b):
        """(Minuten, km-Aequivalent fuer Durst) fuer den Hop a -> b inkl. Last. Treppe: Last wirkt
        stark (abwaerts schwach), dazu Anstrengung je Stockwerk; Aufzug: Warten + Fahrt, keine Last."""
        e = self.world.edges[(a, b)]
        frac = min(1.0, self.load() / max(1.0, self.capacity()))
        vert = e.get("vertical")
        if vert == "stairs":
            up = self.world.nodes[b].level > self.world.nodes[a].level
            k = STAIRS_LOAD_SLOWDOWN * (1.0 if up else STAIRS_DOWN_K)
            km = STAIRS_KM_PER_LEVEL * e["levels"] * (1.0 if up else STAIRS_DOWN_K) * (1.0 + frac)
            return e["minutes"] * (1.0 + k * frac), km
        if vert == "elevator":
            return e["minutes"], 0.0
        slow = 1.0 + LOAD_SLOWDOWN * frac
        if e["outside"]:
            slow *= NATURE.walk_factor(self, self.t)       # Schnee bremst (#96)
        return e["minutes"] * slow, e["minutes"] * SPEED_M_MIN / 1000.0 * (1.0 if e["outside"] else 0.0)

    # ------------------------------------------------------------------ Grundbaustein: open
    def _looted(self, cid):
        n = self.world.nodes[self.world.containers[cid].node]
        p = min(LOOT_MAX_SHARE, n.looted_base + n.looted_per_day * self.day())
        if n.looted_base == 0 and n.looted_per_day == 0:
            return False
        return random.Random(f"{self.seed}|{cid}|looted").random() < p

    def _generate(self, cid):
        """Lazy: Inhalt deterministisch aus Seed + Behaelter-ID; Verfall bis jetzt."""
        c = self.world.containers[cid]
        r = random.Random(f"{self.seed}|{cid}|contents")
        out = []
        tag = c.tag
        if tag not in IT.LOOT and tag.endswith("_stock"):
            tag = tag[:-6] + "_shelf"      # Lagerware wie Regalware (wie worldgen.gen_contents)
        for (item, lo, hi, p) in IT.LOOT.get(tag, IT.DEFAULT_LOOT):
            if r.random() < p:
                out.append((item, r.randint(lo, hi)))
        veh = CAT.is_vehicle_tag(c.tag)              # Fahrzeug: kleine Fundstelle mit Kappen (#95)
        if veh:
            if tag in ("car", "car_electric"):      # Pkw: Mischung je Fahrzeug, nur die eigene Tabelle (#109)
                r.shuffle(out)
            out = [(i, min(n, CAT.VEH_MAX_QTY)) for i, n in out][:CAT.VEH_TOTAL_STACKS]
        if cid == self.world.key_container:
            out.append(("cellar_key", 1))
        if self._looted(cid):
            out = []
            self.stats["looted_containers"] += 1
        db = []
        if not self.legacy_only and not self._looted(cid) and tag not in ("car", "car_electric"):
            # Objekt-DB (#74) ergaenzt den Grundstock (Pkw nicht: sonst Werkstatt-Beute, #109)
            db = CAT.contents_for(self.seed, self.world, cid)
            if veh:
                db = [(i, min(n, CAT.VEH_MAX_QTY), st)
                      for i, n, st in db][:max(0, CAT.VEH_TOTAL_STACKS - len(out))]
        stacks = []
        for item, n in out:
            stacks.append(self._stack(item, n, 1.0, 0.0, c.fridge))
            self.ledger["source"][("lazy", item)] += n
        for item, n, state in db:
            st = self._stack(item, n, 1.0, 0.0, c.fridge)
            if state:
                st["state"] = state
            stacks.append(st)
            self.ledger["source"][("catalog", item)] += n
            self.stats["catalog_items"] += n
        for item, n in self.declared_pending.pop(cid, []):     # Spielerwissen (#63)
            stacks.append(self._stack(item, n, 1.0, 0.0, c.fridge))
            self.ledger["source"][("player_declared", item)] += n
        for item, n in self.profile_pending.pop(cid, []):      # Beruf des Profils (#68)
            stacks.append(self._stack(item, n, 1.0, 0.0, c.fridge))
            self.ledger["source"][("profile", item)] += n
        for st in DRIVE.pending_stacks(self, cid):             # Fahrzeugschluessel (#97)
            stacks.append(st)
            self.ledger["source"][("vehicle_key", st["item"])] += st["qty"]
        for s in stacks:
            self._decay_stack(s)
        return stacks

    def open(self, target):
        args = (target,)
        if not self.alive:
            return self._fail("open", args, "tot")
        if target.startswith("lock:"):
            lid = target[5:]
            if self.locks.get(lid) != "locked":
                return self._fail("open", args, "nicht verschlossen")
            inside = self._inside_exit(lid)             # von innen ohne Schluessel (Riegel/Drehknauf)
            key = LOCKS[lid].get("key") or {"cellar": "cellar_key", "garage": "house_key"}.get(lid)
            if not inside and (not key or (self.count(key) < 1 and not self.has_key_for(lid))):
                return self._fail("open", args, "dafuer fehlt der Schluessel")
            if not inside and not self._at_lock(lid):
                return self._fail("open", args, "du bist nicht an dieser Tuer")
            self._advance(0.5, "work")
            self.locks[lid] = "open"
            return self._ok("open", args, 0.5)
        c = self.world.containers.get(target)
        if c is None:
            return self._fail("open", args, "unbekannter Behaelter")
        if c.node != self.pos:
            return self._fail("open", args, "Behaelter ist nicht hier")
        if target in self.contents:
            return self._fail("open", args, "bereits geoeffnet")
        if DRIVE.vehicle_locked(self, target):          # verschlossenes Fahrzeug (#109)
            return self._fail("open", args, "das Fahrzeug ist verschlossen: erst aufbrechen "
                                            "oder mit dem Schluessel aufschliessen")
        minutes = float(IT.OPEN_MIN.get(c.otype, IT.DEFAULT_OPEN_MIN))
        self._advance(minutes, "search")
        if not self.alive:
            return self._ok("open", args, minutes, died=True)
        self.contents[target] = self._generate(target)
        self.stats["opened"] += 1
        extra = {}
        boid = self.world.dead_bags.get(target)         # Tasche/Geldbeutel einer Leiche (#94)
        if boid and boid in self.objects:
            extra = {"body": boid, **BODIES.handle_contact(self, boid, BAG_CONTACT_K)}
        return self._ok("open", args, minutes,
                        contents=[(s["item"], s["qty"], round(s["q"], 2))
                                  for s in self.contents[target]], **extra)

    # ------------------------------------------------------------------ Grundbaustein: take
    def take(self, item, qty=1, src=None):
        args = (item, qty, src)
        if not self.alive:
            return self._fail("take", args, "tot")
        if qty < 1:
            return self._fail("take", args, "Menge muss >= 1 sein")
        if item == "tap_water":
            return self._take_tap(qty)
        self._sweep()
        pools = []
        if src in (None, "floor"):
            pools.append(self.floors.setdefault(self.pos, []))
        for cid in self.world.nodes[self.pos].containers:
            if cid in self.contents and src in (None, cid):
                pools.append(self.contents[cid])
        avail = sum(s["qty"] for p in pools for s in p if s["item"] == item)
        if avail < 1:
            return self._fail("take", args, f"{de(item)} ist hier nicht (geoeffnet) vorhanden")
        if qty > avail:
            return self._fail("take", args, f"nur {avail}x {de(item)} vorhanden")
        inf = IT.info(item)
        flat = self.world.nodes[self.pos].cart_ok
        newcap = self.capacity() + (inf.get("cap", 0.0) * qty
                                    if (flat or not inf.get("cart")) else 0.0)
        cm = IT.carry_mass(item)
        if cm and self.load() + cm * qty > newcap + 1e-9:
            fit = int(max(0.0, (newcap - self.load()) // cm))
            return self._fail("take", args,
                              f"zu schwer: Traglast {self.load():.1f}/{newcap:.1f} kg, "
                              f"hoechstens {fit}x moeglich")
        need = qty
        for p in pools:
            if need <= 0:
                break
            n = min(need, sum(s["qty"] for s in p if s["item"] == item))
            if n <= 0:
                continue
            for s in self._take_from(p, item, n):
                s["cold"] = False
                (self.personal if IT.personal(item) else self.inv).append(s)
            need -= n
        minutes = 0.3 + 0.05 * qty
        self._advance(minutes, "search")
        return self._ok("take", args, minutes, mass=round(inf["mass"] * qty, 2))

    def vessels(self):
        """Gefaesse im Gepaeck fuers Wasserholen (#74): jeder Gegenstand mit Faehigkeit
        ``contain_liquid`` (dicht, 0,9-2,5 l; abgeleitet aus der Objekt-DB). Leere Flaschen zuerst."""
        out = Counter()
        for s in self.inv:
            if IT.info(s["item"]).get("contain_liquid", 0) >= CAT.VESSEL_MIN_STRENGTH:
                out[s["item"]] += s["qty"]
        return sorted(out.items(), key=lambda kv: (kv[0] != "empty_bottle", kv[0]))

    def _take_tap(self, qty):
        args = ("tap_water", qty, None)
        if not self.world.nodes[self.pos].tap:
            return self._fail("take", args, "hier ist kein Wasserhahn")
        if self.water_pressure() <= WATER_TAP_MIN:
            return self._fail("take", args, "Leitungswasser ist ausgefallen")
        use, need = [], qty
        for it, n in self.vessels():
            k = min(n, need)
            if k > 0:
                use.append((it, k))
                need -= k
        if need > 0:
            return self._fail("take", args, "dafuer fehlen leere Flaschen")
        inf = IT.info("tap_water_bottle")
        freed = sum(IT.info(it)["mass"] * k for it, k in use)
        if self.load() - freed + inf["mass"] * qty > self.capacity() + 1e-9:
            return self._fail("take", args, "zu schwer")
        minutes = 1.0 * qty
        self._advance(minutes, "work")
        if not self.alive:
            return self._ok("take", args, minutes, died=True)
        for it, k in use:
            self._take_from(self.inv, it, k)
            self.ledger["sink"][("converted", it)] += k
        self._add_inv(self._stack("tap_water_bottle", qty))
        self.ledger["source"][("tap", "tap_water_bottle")] += qty
        self.stats["tap_filled"] += qty
        return self._ok("take", args, minutes)

    # ------------------------------------------------------------------ Grundbaustein: drop
    def drop(self, item, qty=1):
        args = (item, qty)
        if not self.alive:
            return self._fail("drop", args, "tot")
        if IT.personal(item) and self.count(item) >= 1:
            return self._fail("drop", args, f"{de(item)} traegst du am Koerper")
        if self.count(item) < qty or qty < 1:
            return self._fail("drop", args, f"nicht genug {de(item)} im Gepaeck")
        self._sweep()
        for s in self._take_from(self.inv, item, qty):
            self.floors.setdefault(self.pos, []).append(s)
        minutes = 0.1 + 0.02 * qty
        self._advance(minutes, "work")
        return self._ok("drop", args, minutes)

    # ------------------------------------------------------------------ Grundbaustein: force
    def _lock_nodes(self, lid):
        return sorted({b for (a, b), e in self.world.edges.items() if e["lock"] == lid
                       and self._guarded(lid, b)})

    GUARD_NODE = {"cellar": "cellar", "garage": "garage", "n1_door": "n1", "n2_door": "n2",
                  "super_door": "super", "pharm_door": "pharm"}

    def _guard_node(self, lid):
        """Der Raum hinter dem Schloss (das Schloss 'gehoert' dem Zielknoten); Wohnungstueren
        (#83) stehen in ``world.guard``."""
        return self.GUARD_NODE.get(lid) or self.world.guard[lid]

    def _guarded(self, lid, node):
        g = self.GUARD_NODE.get(lid) or self.world.guard.get(lid)
        return node == g or node in self.world.guard_all.get(lid, ())

    def _at_lock(self, lid):
        if self._inside_exit(lid):
            return True
        tgt = self._lock_nodes(lid)
        if not tgt:
            return False
        return any((self.pos, t) in self.world.edges for t in tgt)

    def force(self, access, tool=None):
        args = (access, tool)
        if not self.alive:
            return self._fail("force", args, "tot")
        if str(access).startswith("veh:"):             # Fahrzeug aufbrechen (#109)
            return DRIVE.force_vehicle(self, access[4:], tool)
        lk = LOCKS.get(access)
        if lk is None or access not in self.locks:
            return self._fail("force", args, "unbekannter Zugang")
        if self.locks[access] != "locked":
            return self._fail("force", args, "nicht verschlossen")
        if not self._at_lock(access):
            return self._fail("force", args, "du bist nicht an dieser Tuer")
        if tool is None:
            if not lk["bare"]:
                return self._fail("force", args, "ohne Werkzeug nicht aufzubrechen")
            minutes, noise, inj = lk["min_bare"], lk["noise_bare"], lk["injury_bare"]
        else:
            power = IT.info(tool).get("force", 0.0)
            if self.count(tool) < 1 or power <= 0:
                return self._fail("force", args, f"{de(tool)} hast du nicht dabei oder es ist "
                                  "kein Werkzeug")
            if power < lk["difficulty"]:
                return self._fail("force", args, f"{de(tool)} ist dafuer zu schwach")
            minutes, noise, inj = lk["min_tool"], lk["noise_tool"], 0.0
        self._advance(minutes, "work")
        if not self.alive:
            return self._ok("force", args, minutes, died=True)
        self.locks[access] = "broken"
        self._make_noise(noise)
        self.stats["forced"] += 1
        if tool is None:
            self.stats["forced_bare"] += 1
        injured = False
        if inj and any(x["item"] == "work_gloves" and x.get("worn") for x in self.personal):
            inj *= GLOVES_INJURY_K
        if inj and self.rng_force.random() < inj:
            self.hp -= 0.2
            injured = True
            self.stats["injuries"] += 1
            if self.hp <= 0:
                self._die("injury")
        if lk["home"]:
            self.home_insecure = True
        return self._ok("force", args, minutes, noise=noise, injured=injured)

    # ------------------------------------------------------------------ Grundbaustein: consume
    def _can_cook(self):
        if self.world.nodes[self.pos].rtype == "kueche" and self.power_ok():
            return "stove"
        if self.count("camping_stove") and self.count("gas_cartridge"):
            return "camping"
        return None

    def consume(self, item, qty=1, allow_sated=False):
        args = (item, qty)
        if not self.alive:
            return self._fail("consume", args, "tot")
        if qty < 1:
            return self._fail("consume", args, "Menge muss >= 1 sein")
        if item == "tap_water":
            if not self.tap_ok():
                return self._fail("consume", args, "kein funktionierender Wasserhahn hier")
            if self.thirst >= 0.95 and not allow_sated:
                return self._fail("consume", args, "kein Durst")
            minutes = 1.0 * qty
            self._advance(minutes, "rest")
            if self.alive:
                self.thirst = min(1.0, self.thirst + qty * IT.THIRST_PER_LITER)
                self.ledger["source"][("tap", "tap_water")] += qty
                self.ledger["sink"][("consumed", "tap_water")] += qty
            return self._ok("consume", args, minutes)
        self._sweep()
        inf = IT.info(item)
        food = inf.get("kcal", 0) > 0
        drink = inf.get("water", 0) > 0
        heal = inf.get("heal", 0) > 0
        if not (food or drink or heal):
            return self._fail("consume", args, f"{de(item)} ist nicht verbrauchbar")
        if self.count(item) < qty:
            return self._fail("consume", args, f"nicht genug {de(item)} im Gepaeck")
        if not heal:
            wants = (food and self.hunger < 0.95) or (drink and self.thirst < 0.95)
            if not wants and not (allow_sated and drink and not food):
                return self._fail("consume", args, "kein Bedarf (satt/nicht durstig)")
        gas = None
        if inf.get("cook"):
            gas = self._can_cook()
            if gas is None:
                return self._fail("consume", args, "kein Herd/Strom: roh nicht essbar")
        minutes = (4.0 + 2.0 * qty) if food else (1.0 + qty if drink else 2.0)
        self._advance(minutes, "rest")
        if not self.alive:
            return self._ok("consume", args, minutes, died=True)
        taken = self._take_from(self.inv, item, qty, eat_order=True)
        for s in taken:
            q = s["q"]
            n = s["qty"]
            self.hunger = min(1.0, self.hunger + n * inf.get("kcal", 0) * (0.5 + 0.5 * q)
                              / IT.KCAL_PER_HUNGER * BODIES.appetite_factor(self))
            self.thirst = min(1.0, self.thirst + n * inf.get("water", 0) * IT.THIRST_PER_LITER)
            if q < 0.5 and (food or drink):
                self.hp -= (0.5 - q) * 0.4 * n
                self.stats["sick_meals"] += n
            self.hp = min(1.0, self.hp + n * inf.get("heal", 0))
        self.ledger["sink"][("consumed", item)] += qty
        BODIES.on_consume(self, item)
        WATERQ.on_drink(self, item, qty)
        if inf.get("by"):
            self._add_inv(self._stack(inf["by"], qty))
            self.ledger["source"][("byproduct", inf["by"])] += qty
        if gas == "camping":
            self._take_from(self.inv, "gas_cartridge", 1)
            self.ledger["sink"][("consumed", "gas_cartridge")] += 1
        if self.hp <= 0:
            self._die("sickness")
        return self._ok("consume", args, minutes)

    # ------------------------------------------------------------------ Grundbaustein: wait/sleep
    def wait(self, minutes):
        args = (minutes,)
        if not self.alive:
            return self._fail("wait", args, "tot")
        if not (1 <= minutes <= C.WAIT_MAX_MINUTES):
            return self._fail("wait", args, f"Wartezeit muss 1..{C.WAIT_MAX_MINUTES} min sein")
        self._advance(minutes, "wait")
        return self._ok("wait", args, minutes)

    def sleep(self):
        args = ()
        if not self.alive:
            return self._fail("sleep", args, "tot")
        if self.sleep_need >= 0.9:
            return self._fail("sleep", args, "nicht muede genug")
        minutes = min(float(C.SLEEP_MAX_MINUTES),
                      (SLEEP_TARGET - self.sleep_need) / SLEEP_RECOVERY_PER_DAY * DAY)
        self._advance(minutes, "sleep")
        return self._ok("sleep", args, minutes)

    # ------------------------------------------------------------------ Kern fuer Wirkungen (#60)
    def pass_time(self, minutes, act="rest"):
        args = (minutes, act)
        if not self.alive:
            return self._fail("time", args, "tot")
        if not minutes > 0:
            return self._fail("time", args, "Zeit muss > 0 sein")
        self._advance(minutes, act)
        return self._ok("time", args, minutes)

    def phone_reachable(self):
        return self.count("phone") > 0

    def phone_use(self, minutes):
        """Zeit mit dem Handy in der Hand (Online-Akkurate laut v1)."""
        args = (minutes,)
        if not self.alive:
            return self._fail("phone", args, "tot")
        if not self.phone_reachable():
            return self._fail("phone", args, "das Handy ist nicht bei dir")
        if self.devices["phone"]["battery"] < C.DEVICE_MIN_CHARGE:
            return self._fail("phone", args, "der Akku des Handys ist leer")
        if minutes > 0:
            self._advance(minutes, "phone")
        return self._ok("phone", args, minutes)

    # ------------------------------------------------------------------ Ueberlebende im Netz (#64)
    def _social_ready(self, prim, args):
        """Gemeinsame Voraussetzungen fuer Posten/Antworten: Handy, Akku, Internet. Rueckgabe
        Result (Fehler) oder None."""
        from . import sources as SRC
        if not self.alive:
            return self._fail(prim, args, "tot")
        if not self.phone_reachable():
            return self._fail(prim, args, "das Handy ist nicht bei dir")
        if self.devices["phone"]["battery"] < C.DEVICE_MIN_CHARGE:
            return self._fail(prim, args, "der Akku des Handys ist leer")
        if not SRC.network(self)["online"]:
            return self._fail(prim, args, "keine Internetverbindung")
        return None

    def note_read(self, ident, src, von, text, **extra):
        """Wortlaut des Gelesenen festhalten (einmal je id) - Gedaechtnis fuer Fragen/Chronik."""
        if any(r["id"] == ident for r in self.reads):
            return
        self.reads.append(dict(id=ident, t=round(self.t, 2), src=src, von=von, text=text, **extra))

    def post_social(self, message):
        """Beitrag des Spielers (WORTLAUT oder uebersetzt, nie um Behauptungen ergaenzt) in einen
        oder mehrere Kanaele. ``message`` kommt aus ``survivors.normalize_message`` (Schema + Guard).
        Zeit: 3 min + 1 min je weiterem Kanal. Antworten entstehen rein aus survivors.simulate."""
        from . import survivors as SURV
        msg, why = SURV.normalize_message(message)
        args = (tuple(msg["channels"]) if msg else (),)
        if msg is None:
            return self._fail("post", args, "keine gueltige Nachricht")
        bad = self._social_ready("post", args)
        if bad:
            return bad
        if len(self.my_posts) >= SURV.MAX_PLAYER_POSTS:
            return self._fail("post", args, "du hast schon genug geschrieben; warte auf Antworten")
        minutes = 3.0 + (len(msg["channels"]) - 1)
        r = self.phone_use(minutes)
        if not r.ok:
            return r
        post = dict(msg, idx=len(self.my_posts), t=round(self.t, 2), kind=SURV.derive_kind(msg))
        self.my_posts.append(post)
        return self._ok("post", args, minutes, text=msg["text"], post=post, message=msg)

    def reply_social(self, sid, kind, message=None):
        """Antwort an einen bereits gelesenen Ueberlebenden (Text des Spielers; ohne Text bei
        ``auskunft`` der echte Stand). ``kind``: zusagen | auskunft | ablehnen | nachricht."""
        from . import survivors as SURV
        args = (sid, kind)
        s = SURV.by_id(self.seed, sid, self.wohnort)
        if s is None or kind not in SURV.ANSWERS:
            return self._fail("reply", args, "unbekannter Empfaenger oder Antwortart")
        bad = self._social_ready("reply", args)
        if bad:
            return bad
        if s not in SURV.seen_survivors(self):
            return self._fail("reply", args, f"von {s['name']} hast du noch nichts gelesen")
        if len(self.my_answers) >= SURV.MAX_PLAYER_ANSWERS:
            return self._fail("reply", args, "du hast schon viele Nachrichten geschrieben")
        msg = None
        if message is not None:
            msg, _ = SURV.normalize_message(message)
            if msg is None:
                return self._fail("reply", args, "keine gueltige Nachricht")
        r = self.phone_use(3.0)
        if not r.ok:
            return r
        text = msg["text"] if msg else SURV.answer_text(kind, self, s)
        ans = {"idx": len(self.my_answers), "t": round(self.t, 2), "sid": sid, "kind": kind,
               "text": text}
        self.my_answers.append(ans)
        return self._ok("reply", args, 3.0, text=text, answer=ans, name=s["name"])

    # ------------------------------------------------------------------ Kontakte (#98)
    def contact_talk(self, sid, channel, mode="talk", offer="none", direction="open", message=None):
        """Gespraechszug mit einem Kontakt (Verhandlung, wer zu wem zieht). Der Sim-Kern bucht Zeit
        (Handy/Funk), bewertet in ``contacts.talk`` und entscheidet allein; Texte der Gegenseite
        sind nur Vorschlaege (``contacts.PROPOSER``) und haben keine Wirkung auf das Ergebnis."""
        from . import contacts as CON
        args = (sid, channel, mode)
        if not self.alive:
            return self._fail("contact", args, "tot")
        if mode == "scan":
            if channel not in ("cb", "ham"):
                return self._fail("contact", args, "Abhören geht nur per Funk")
            ok, why = CON.radio_status(self)[channel]["available"], CON.radio_status(self)[channel]["why"]
            if not ok:
                return self._fail("contact", args, why)
            self._advance(CON.RADIO_MIN, "wait")
            r = CON.scan(self, channel)
            return self._ok("contact", args, CON.RADIO_MIN, scan=True, found=r["found"], channel=channel)
        if mode == "cancel":
            why = CON.precheck(self, sid, mode)
            if why:
                return self._fail("contact", args, why)
            res = CON.talk(self, sid, channel, mode)
            if not res["ok"]:
                return self._fail("contact", args, res["reason"])
            return self._ok("contact", args, 0.0, name=CON.name(self, sid), **{"result": res})
        why = CON.precheck(self, sid, mode)
        if why:
            return self._fail("contact", args, why)
        ok, why = CON.channel_ok(self, sid, channel)
        if not ok:
            return self._fail("contact", args, why)
        minutes = {"messenger": CON.MESSAGE_MIN, "call": CON.CALL_MIN}.get(channel, CON.RADIO_MIN)
        if channel in ("messenger", "call"):
            r = self.phone_use(minutes)
            if not r.ok:
                return r
        else:
            self._advance(minutes, "wait")
        res = CON.talk(self, sid, channel, mode, offer, direction, message)
        if not res["ok"]:
            return self._fail("contact", args, res["reason"])
        return self._ok("contact", args, minutes, name=CON.name(self, sid), result=res, channel=channel)

    # ------------------------------------------------------------------ Entdeckungen (#64)
    def discover(self, nodes):
        """Die Figur weiss beim Aufwachen NICHTS: dass Familie/Nachbarn tot sind, entdeckt sie erst
        hier (Raum mit Leichen betreten/ansehen, Nachbarhaus betreten). Rueckgabe: neu Entdecktes
        als Liste von (art, id, knoten). ``nodes`` = Knoten, in denen die Figur war. Schreibt nur
        ``self.discovered``."""
        new = []
        DEAD.ensure_near(self)
        for oid, o in sorted(self.objects.items()):
            if o["klasse"] == "corpse" and o["node"] in nodes and oid not in self.discovered["corpses"]:
                self.discovered["corpses"].append(oid)
                BODIES.on_discover(self, oid)        # Trauer (#69)
                new.append(("corpse", oid, o["node"]))
        for n in ("n1", "n2"):
            if n in nodes and n not in self.discovered["neighbours"]:
                self.discovered["neighbours"].append(n)
                new.append(("neighbour", n, n))
        return new

    def charge_phone(self, minutes):
        args = (minutes,)
        if not self.alive:
            return self._fail("charge", args, "tot")
        if not self.phone_reachable():
            return self._fail("charge", args, "das Handy ist nicht bei dir")
        if self.pos not in self.world.home_rooms:
            return self._fail("charge", args, "hier gibt es keine Steckdose")
        if self.power() < C.CHARGE_POWER_MIN:
            return self._fail("charge", args, "kein Strom")
        self._advance(minutes, "rest")
        ph = self.devices["phone"]
        ph["battery"] = min(1.0, ph["battery"] + C.DEVICE_CHARGE_PER_H["smartphone"]
                            * minutes / 60.0)
        return self._ok("charge", args, minutes)

    def drain(self, resource, amount):
        args = (resource, amount)
        if not self.alive:
            return self._fail("drain", args, "tot")
        if not amount > 0:
            return self._fail("drain", args, "Betrag muss > 0 sein")
        if resource == "phone_battery":
            ph = self.devices["phone"]
            ph["battery"] = max(0.0, ph["battery"] - amount)
        elif resource == "hunger":
            self.hunger = max(0.0, self.hunger - amount)
        elif resource == "thirst":
            self.thirst = max(0.0, self.thirst - amount)
        elif resource == "sleep":
            self.sleep_need = max(0.0, self.sleep_need - amount)
        else:
            return self._fail("drain", args, f"unbekannte Ressource {resource}")
        return self._ok("drain", args, 0.0)

    def add_risk(self, kind, magnitude):
        args = (kind, magnitude)
        if not self.alive:
            return self._fail("risk", args, "tot")
        injured = False
        if kind == "noise":
            self._make_noise(magnitude)
        elif kind == "injury":
            if self.rng_act.random() < magnitude:
                self.hp -= INJURY_HP
                injured = True
                self.stats["injuries"] += 1
                if self.hp <= 0:
                    self._die("injury")
        else:
            return self._fail("risk", args, f"unbekannte Risikoart {kind}")
        return self._ok("risk", args, 0.0, injured=injured)

    def add_mood(self, delta):
        args = (delta,)
        if not self.alive:
            return self._fail("mood", args, "tot")
        self.mood = max(-1.0, min(1.0, self.mood + delta))
        return self._ok("mood", args, 0.0, mood=round(self.mood, 3))

    def set_obj_state(self, oid, key, value):
        args = (oid, key, value)
        if not self.alive:
            return self._fail("set_state", args, "tot")
        self.obj_state.setdefault(oid, {})[key] = value
        return self._ok("set_state", args, 0.0)

    def transform(self, inputs, outputs, tool=None):
        """Eingaben (item, qty) aus dem Gepaeck -> Ausgaben (item, qty) ins Gepaeck. Die
        Erhaltungsregeln (Masse/Energie/Wasser/Heilwert, Katalog, Werkzeug) prueft effects;
        hier wird nur gebucht: Senke 'converted', Quelle 'crafted' - Bilanz bleibt gleich."""
        args = (tuple(inputs), tuple(outputs), tool)
        if not self.alive:
            return self._fail("transform", args, "tot")
        self._sweep()
        for it, n in inputs:
            if self.count(it) < n:
                return self._fail("transform", args, f"nicht genug {de(it)} im Gepaeck")
        qmin = 1.0
        for it, n in inputs:
            for s in self.inv:
                if s["item"] == it:
                    qmin = min(qmin, self.quality(s))
        for it, n in inputs:
            self._take_from(self.inv, it, n)
            self.ledger["sink"][("converted", it)] += n
        for it, n in outputs:
            self._add_inv(self._stack(it, n, q=qmin))
            self.ledger["source"][("crafted", it)] += n
        self._advance(1.0, "work")
        return self._ok("transform", args, 1.0)

    # ------------------------------------------------------------------ Spielerwissen (#63)
    def declare(self, item, qty, cid):
        """Festlegung im EIGENEN Haus ("in der Garage steht mein Brecheisen"). Einzige
        kontrollierte Ausnahme vom 'die Suche erfindet nichts' (wie v1 #54): das LLM beurteilt
        nur Plausibilitaet und schlaegt Gegenstand/Menge/Ort vor; HIER wird geklemmt (Katalog,
        Ortsklasse, Stueckzahl-/Massen-/Heilwert-Budget) und mit der Quelle ``player_declared``
        gebucht (bei geoeffnetem Behaelter sofort, sonst beim ersten Oeffnen)."""
        args = (item, qty, cid)
        if not self.alive:
            return self._fail("declare", args, "tot")
        c = self.world.containers.get(cid)
        if c is None or self.world.nodes[c.node].zone != "home":
            return self._fail("declare", args, "Festlegen kannst du nur etwas in deinem eigenen "
                                               "Haus (samt Keller und Garage)")
        spec = IT.DECLARABLE.get(item)
        if spec is None:
            return self._fail("declare", args, f"{de(item)}: so etwas wuerdest du in deinem "
                                               "Haus nicht erwarten (nicht plausibel)")
        if spec["cls"] not in IT.CONTAINER_CLASSES.get(c.tag, ()):
            return self._fail("declare", args, f"{de(item)} passt nicht in "
                                               f"{de_text(self.world.container_name(cid))}")
        if any(d["item"] == item and d["cid"] == cid for d in self.declared):
            return self._fail("declare", args, f"{de(item)} hast du dort schon festgelegt")
        inf = IT.info(item)
        n = max(1, min(int(qty or 1), spec["max"]))
        pieces = sum(d["qty"] for d in self.declared)
        mass = sum(d["qty"] * IT.info(d["item"])["mass"] for d in self.declared)
        strong = sum(d["qty"] for d in self.declared if IT.info(d["item"]).get("force", 0) >= 2.5)
        heal = sum(d["qty"] * IT.info(d["item"]).get("heal", 0.0) for d in self.declared)
        n = min(n, DECLARE_MAX_PIECES - pieces)
        if inf["mass"] > 0:
            n = min(n, int((DECLARE_MAX_KG - mass + 1e-9) // inf["mass"]))
        if inf.get("force", 0) >= 2.5:
            n = min(n, DECLARE_MAX_STRONG - strong)
        if inf.get("heal"):
            n = min(n, int((DECLARE_MAX_HEAL - heal + 1e-9) // inf["heal"]))
        if n < 1:
            return self._fail("declare", args, "so viel hast du nicht zu Hause - das Budget "
                                               "deiner Festlegungen ist aufgebraucht")
        rec = dict(item=item, qty=n, cid=cid, t=self.t)
        self.declared.append(rec)
        if cid in self.contents:
            self.contents[cid].append(self._stack(item, n, 1.0, self.t, c.fridge))
            self.ledger["source"][("player_declared", item)] += n
        else:
            self.declared_pending.setdefault(cid, []).append((item, n))
        self.stats["declared"] += n
        return self._ok("declare", args, 0.0, qty=n, clamped=(n != (qty or 1)), cid=cid)

    def wear(self, item):
        """Anziehen: Gegenstand aus dem Gepaeck an den Koerper (zaehlt nicht zur Traglast)."""
        args = (item,)
        if not self.alive:
            return self._fail("wear", args, "tot")
        if not IT.info(item).get("wearable"):
            return self._fail("wear", args, f"{de(item)} kann man nicht anziehen")
        if not any(s["item"] == item for s in self.inv):
            if any(s["item"] == item and s.get("worn") for s in self.personal):
                return self._fail("wear", args, f"{de(item)} traegst du schon")
            return self._fail("wear", args, f"{de(item)} hast du nicht dabei")
        self._advance(1.0, "work")
        part = self._take_from(self.inv, item, 1)[0]
        part["worn"] = True
        self.personal.append(part)
        return self._ok("wear", args, 1.0)

    # ------------------------------------------------------------------ atomare Ketten (#63)
    def snapshot(self):
        """Privater Zustandsabzug (alles Veraenderliche, ohne die statische Welt)."""
        return copy.deepcopy({k: v for k, v in self.__dict__.items() if k != "world"})

    def restore(self, snap):
        """Zustand exakt auf ``snapshot()`` zuruecksetzen (commit-or-rollback)."""
        for k in [k for k in self.__dict__ if k != "world"]:
            del self.__dict__[k]
        self.__dict__.update(copy.deepcopy(snap))

    # ------------------------------------------------------------------ Erhaltung
    def _counts(self):
        c = Counter()
        for s in self.inv + self.personal:
            c[s["item"]] += s["qty"]
        for lst in self.floors.values():
            for s in lst:
                c[s["item"]] += s["qty"]
        for lst in self.contents.values():
            for s in lst:
                c[s["item"]] += s["qty"]
        for it, n in CONS.stored_counts(self).items():       # Holzlager u. a. (#99)
            c[it] += n
        return c

    def audit(self):
        """Bilanz: Bestand == Quellen - Senken je Gegenstand; Werte im gueltigen Bereich."""
        have = self._counts()
        items = set(have) | {k[1] for k in self.ledger["source"]} | \
            {k[1] for k in self.ledger["sink"]}
        for it in sorted(items):
            if it in ("tap_water",):
                continue
            src = sum(v for (k, i), v in self.ledger["source"].items() if i == it)
            snk = sum(v for (k, i), v in self.ledger["sink"].items() if i == it)
            if have.get(it, 0) != src - snk:
                raise LedgerError(f"Bilanz verletzt fuer {it}: Bestand {have.get(it, 0)} "
                                  f"!= Quellen {src} - Senken {snk}")
        for s in self.inv:
            if s["qty"] < 1:
                raise LedgerError("leerer Stack im Inventar")
        for s in self.inv + self.personal + [x for l in self.floors.values() for x in l] +                 [x for l in self.contents.values() for x in l]:
            for k, v in (s.get("state") or {}).items():
                if not (-1e-9 <= v <= 1 + 1e-9):
                    raise LedgerError(f"Zustand {k} von {s['item']} ausserhalb 0..1")
        if self.load() > self.capacity() + 1e-6:
            raise LedgerError(f"Traglast {self.load():.2f} > {self.capacity():.2f}")
        for v in (self.hunger, self.thirst, self.sleep_need, self.devices["phone"]["battery"]):
            if not (-1e-9 <= v <= 1 + 1e-9):
                raise LedgerError("Beduerfniswert/Akku ausserhalb 0..1")
        if not (-1 - 1e-9 <= self.mood <= 1 + 1e-9):
            raise LedgerError("Stimmung ausserhalb -1..1")
        if sum(d["qty"] for d in self.declared) > DECLARE_MAX_PIECES or \
                sum(d["qty"] * IT.info(d["item"])["mass"] for d in self.declared) \
                > DECLARE_MAX_KG + 1e-6:
            raise LedgerError("Festlegungen ueber dem Budget")
        BODIES.audit(self)
        DRIVE.audit(self)                  # Treibstoffbilanz der Fahrzeuge (#97)
        PETS.audit(self)
        TR.audit(self)
        CONS.audit(self)                   # Erdbilanz, Wasserstaende der Bauten (#99)
        return True

    # ------------------------------------------------------------------ options
    def options(self):
        """Moegliche Grundbausteine mit vorhergesagten Kosten/Folgen (ohne etwas zu aendern)."""
        out = []
        if not self.alive:
            return out
        w = self.world
        for nb in w.adj[self.pos]:
            e = w.edges[(self.pos, nb)]
            lk = e["lock"]
            if lk and self.locks.get(lk) == "locked":
                continue
            if e.get("vertical") == "elevator" and not self.power_ok():
                continue
            out.append(dict(prim="move", args=(nb,), minutes=round(self.edge_cost(self.pos, nb)[0], 2),
                            note=f"nach {de_text(w.nodes[nb].name)}"))
        for cid in self.known_containers(self.pos):
            if cid not in self.contents:
                c = w.containers[cid]
                out.append(dict(prim="open", args=(cid,),
                                minutes=float(IT.OPEN_MIN.get(c.otype, IT.DEFAULT_OPEN_MIN)),
                                note=f"{de_text(c.name)} durchsuchen"))
        seen = {}
        for src, s in self.visible_here():
            seen.setdefault(s["item"], 0)
            seen[s["item"]] += s["qty"]
        for it, n in sorted(seen.items()):
            m = IT.info(it)["mass"]
            fits = self.load() + m <= self.capacity() + IT.info(it).get("cap", 0.0) + 1e-9
            out.append(dict(prim="take", args=(it, 1), minutes=0.35,
                            note=f"{n}x {de(it)} hier, {m} kg je Stueck"
                                 + ("" if fits else " (zu schwer)")))
        if w.nodes[self.pos].tap and self.water_pressure() > WATER_TAP_MIN:
            out.append(dict(prim="consume", args=("tap_water", 1), minutes=1.0,
                            note="trinken (Leitungswasser, noch verfuegbar)"))
            if self.vessels():
                out.append(dict(prim="take", args=("tap_water", 1), minutes=1.0,
                                note="leere Flasche am Hahn fuellen"))
        for it in sorted({s["item"] for s in self.inv}):
            inf = IT.info(it)
            if inf.get("kcal") or inf.get("water") or inf.get("heal"):
                eff = []
                if inf.get("kcal"):
                    eff.append(f"+{inf['kcal'] / IT.KCAL_PER_HUNGER:.2f} Hunger")
                if inf.get("water"):
                    eff.append(f"+{inf['water'] * IT.THIRST_PER_LITER:.2f} Durst")
                if inf.get("heal"):
                    eff.append(f"+{inf['heal']:.2f} HP")
                note = ", ".join(eff) + (" (braucht Herd)" if inf.get("cook") else "")
                out.append(dict(prim="consume", args=(it, 1), minutes=6.0, note=note))
            if not IT.personal(it):
                out.append(dict(prim="drop", args=(it, 1), minutes=0.12,
                                note=f"{de(it)} ablegen ({inf['mass']} kg)"))
        for lid, st in sorted(self.locks.items()):
            if st != "locked" or not self._at_lock(lid):
                continue
            lk = LOCKS[lid]
            if self.can_unlock(lid):
                out.append(dict(prim="open", args=("lock:" + lid,), minutes=0.5,
                                note=f"{lk['name']} " + ("von innen oeffnen" if self._inside_exit(lid)
                                                         else "aufschliessen")))
            if self._inside_exit(lid):
                continue                                 # von innen bricht niemand die eigene Tuer auf
            tool = self.best_tool()
            if tool and IT.info(tool)["force"] >= lk["difficulty"]:
                out.append(dict(prim="force", args=(lid, tool), minutes=lk["min_tool"],
                                note=f"{lk['name']} mit {de(tool)} aufbrechen, Laerm {lk['noise_tool']}"
                                     + (", Tuer danach kaputt" if lk["home"] else "")))
            if lk["bare"]:
                out.append(dict(prim="force", args=(lid, None), minutes=lk["min_bare"],
                                note=f"{lk['name']} aufbrechen ohne Werkzeug, Laerm "
                                     f"{lk['noise_bare']}, {lk['injury_bare']:.0%} Verletzung"
                                     + (", Tuer danach kaputt" if lk["home"] else "")))
        out.append(dict(prim="wait", args=(60,), minutes=60, note="eine Stunde warten"))
        if self.sleep_need < 0.9:
            mins = (SLEEP_TARGET - self.sleep_need) / SLEEP_RECOVERY_PER_DAY * DAY
            out.append(dict(prim="sleep", args=(), minutes=round(min(mins, 720), 0),
                            note="schlafen"))
        return out

    # ------------------------------------------------------------------ Auswertung
    def reserve_days(self):
        """Tage, die Vorrat im Gepaeck + aktuelle Saettigung reichen (min aus Essen/Trinken)."""
        food = self.hunger * IT.KCAL_PER_HUNGER
        water = 0.0
        for s in self.inv:
            inf = IT.info(s["item"])
            food += s["qty"] * inf.get("kcal", 0.0) * (0.5 + 0.5 * s["q"])
            water += s["qty"] * inf.get("water", 0.0)
        food_days = food / 2000.0
        water_days = self.thirst / THIRST_LOSS_PER_DAY + water / 2.45
        return max(0.0, min(food_days, water_days))

    def summary(self):
        days = min(self.t, self.max_t) / DAY if self.alive else self.death_t / DAY
        return dict(seed=self.seed, alive=self.alive, days=min(days, float(DAYS_TOTAL)),
                    cause=self.cause or "-", opened=self.stats["opened"],
                    active_min=self.minutes_by["walk"] + self.minutes_by["search"]
                    + self.minutes_by["work"],
                    minutes=dict(self.minutes_by), noise=round(self.noise_total, 1), heard=round(self.heard_by_survivors, 1),
                    reserve=round(self.reserve_days(), 2), hp=round(max(0.0, self.hp), 2),
                    stats=dict(self.stats), t=self.t,
                    declared=[(d["item"], d["qty"], d["cid"]) for d in self.declared])
