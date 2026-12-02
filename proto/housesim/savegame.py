"""Spielstand (#91): die laufende Partie automatisch speichern und nach einem Neustart fortsetzen.

Eisernes Prinzip: Dieses Modul ist reine Persistenz. Es liest den Sim-Zustand (Sim-Kern bleibt die
einzige Quelle der Wahrheit) und stellt ihn beim Laden unveraendert wieder her; es erzeugt nichts
und das LLM kommt nicht vor. Was gespeichert wird, ist *ausschliesslich* Sim-Zustand (plus
Darstellungsposition der Figur und Chronik).

Format (``FORMAT_VERSION``): komprimierter Pickle eines Dicts ``{"sim", "game", "chron",
"session"}``. ``sim`` ist der gesamte veraenderliche Zustand von ``Sim`` ohne die statische Welt
(Zeit, Position, Beduerfnisse, Inventar mit Zustaenden, Behaelter samt gezogener Lazy-Inhalte,
Schloesser, Leichen/Tiere samt Spawn-/Entdeckungsstand und Verfall, Handy, Ueberlebende, Reisen,
Ledger, Zufallsgeneratoren ...). Die Welt selbst wird nie gespeichert: Verweise darauf werden als
persistente ID abgelegt und beim Laden durch die aus dem Zell-Spielstand/Seed neu gebaute Welt
ersetzt (angelegte Zellen liegen schon in der ``--cells``-SQLite, #88). Entpackt wird nur mit
Positivliste (kein beliebiger Code). Unbekannte/alte Versionen werden sauber abgelehnt
(``SaveError``) und der Server startet dann ein neues Spiel.

Atomar: SQLite-Transaktion (Tabelle ``game`` im Zell-Spielstand) bzw. Datei ``*.tmp`` + ``fsync`` +
``os.replace`` (Einzel-Ausschnitt-Modus). Ein Absturz mitten im Schreiben laesst den letzten
vollstaendigen Stand intakt.
"""
from __future__ import annotations

import collections
import hashlib
import io
import json
import os
import pickle
import random
import sqlite3
import threading
import zlib
from datetime import datetime
from pathlib import Path

FORMAT_VERSION = 1
MAGIC = "housesim-save"
DEFAULT_SLOT = "auto"
SAVES_DIR = Path(__file__).resolve().parents[2] / "local" / "saves"

_SIM_SKIP = {"world"}
_CHRON_SKIP = {"summarizer"}
_GAME_FIELDS = ("turn", "notes", "gaps", "cost", "pending_clarify", "decisions", "ended")
_SESSION_FIELDS = ("seed", "tile", "frame", "cell", "level", "node")


class SaveError(Exception):
    """Spielstand unbrauchbar (alte/unbekannte Version, beschaedigt, passt nicht zur Welt)."""


# ------------------------------------------------------------------ Zustand sammeln
def state_dict(sess):
    """Der gesamte zu speichernde Zustand einer ``server.Session`` (ohne Welt, ohne Callbacks)."""
    g, sim = sess.game, sess.sim
    return {
        "sim": {k: v for k, v in sim.__dict__.items() if k not in _SIM_SKIP},
        "game": {k: getattr(g, k) for k in _GAME_FIELDS},
        "chron": {k: v for k, v in g.chron.__dict__.items() if k not in _CHRON_SKIP},
        "session": {**{k: getattr(sess, k) for k in _SESSION_FIELDS},
                    "layout_cache": dict(sess.layout.cache)},
    }


def _cells_of(world):
    cw = getattr(world, "cells", None)
    return sorted(cw.materialized()) if cw is not None else []


class _Pickler(pickle.Pickler):
    def __init__(self, f, world):
        super().__init__(f, protocol=pickle.HIGHEST_PROTOCOL)
        self._world = world

    def persistent_id(self, obj):
        return "world" if obj is self._world else None


_SAFE_BUILTINS = frozenset(("set", "frozenset", "dict", "list", "tuple", "int", "float", "str",
                            "bytes", "bytearray", "bool", "complex", "slice", "range"))


class _Unpickler(pickle.Unpickler):
    def __init__(self, f, world):
        super().__init__(f)
        self._world = world

    def persistent_load(self, pid):
        if pid == "world":
            return self._world
        raise SaveError(f"unbekannte persistente ID {pid!r}")

    def find_class(self, module, name):
        if (module == "builtins" and name in _SAFE_BUILTINS) or \
                module in ("collections", "random", "datetime", "copyreg") or \
                module.startswith("proto.housesim."):
            return super().find_class(module, name)
        raise SaveError(f"nicht erlaubte Klasse im Spielstand: {module}.{name}")


def dumps(sess):
    """(Kopf, Blob) des aktuellen Zustands. Kopf: Version/Seed/Zeit; Blob: komprimierter Pickle."""
    world = sess.sim.world
    payload = {"format": FORMAT_VERSION, "seed": sess.seed, "cells": _cells_of(world),
               "state": state_dict(sess)}
    buf = io.BytesIO()
    _Pickler(buf, world).dump(payload)
    head = {"magic": MAGIC, "version": FORMAT_VERSION, "seed": sess.seed,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "t": round(float(sess.sim.t), 3), "alive": bool(sess.sim.alive)}
    return head, zlib.compress(buf.getvalue(), 1)


def _check_head(head, seed):
    if not isinstance(head, dict) or head.get("magic") != MAGIC:
        raise SaveError("kein Spielstand dieses Spiels")
    if head.get("version") != FORMAT_VERSION:
        raise SaveError(f"Spielstand-Version {head.get('version')} wird nicht unterstuetzt "
                        f"(erwartet {FORMAT_VERSION})")
    if seed is not None and head.get("seed") != seed:
        raise SaveError(f"Spielstand gehoert zu Seed {head.get('seed')}, Server laeuft mit {seed}")


def loads(head, blob, world, seed=None):
    """Blob -> Payload-Dict (``state`` mit sim/game/chron/session). Wirft ``SaveError``."""
    _check_head(head, seed)
    try:
        payload = _Unpickler(io.BytesIO(zlib.decompress(blob)), world).load()
    except SaveError:
        raise
    except Exception as e:  # noqa: BLE001 - beschaedigter Blob
        raise SaveError(f"Spielstand beschaedigt: {type(e).__name__}: {e}") from e
    if not isinstance(payload, dict) or payload.get("format") != FORMAT_VERSION or \
            not isinstance(payload.get("state"), dict):
        raise SaveError("Spielstand hat unerwartetes Format")
    return payload


def _prune_orphans(sim):
    """Nach Welt-Neuaufbau (#106): Inhalte/Bodenstapel verschwundener Behaelter bzw. Knoten
    entfernen und als Senke 'world_regen' buchen (Bilanz bleibt gruen). Aktueller Knoten bleibt."""
    world = sim.world
    for cid in [c for c in sim.contents if c not in world.containers]:
        for s in sim.contents.pop(cid):
            sim.ledger["sink"][("world_regen", s["item"])] += s["qty"]
    for nid in [n for n in sim.floors if n not in world.nodes and n != sim.pos]:
        for s in sim.floors.pop(nid):
            sim.ledger["sink"][("world_regen", s["item"])] += s["qty"]
    from .world import LOCKS            # Schloesser verschwundener Gebaeude (Zellen neu erzeugt)
    for lid in [k for k in dict.keys(sim.locks) if k not in LOCKS]:
        dict.pop(sim.locks, lid)


def apply(sess, payload):
    """Zustand in eine frisch gebaute ``server.Session`` einspielen (Welt vorher synchronisieren)."""
    st = payload["state"]
    world = sess.sim.world
    cw = getattr(world, "cells", None)
    if cw is not None:
        have = set(cw.materialized())
        missing = [c for c in payload.get("cells", []) if c not in have]
        if missing:
            raise SaveError(f"Zellen des Spielstands fehlen im Zell-Spielstand: {missing[:3]}")
        world.sync_cells()
    sim_state = st["sim"]
    if sim_state.get("pos") not in world.nodes:
        raise SaveError("Position des Spielstands liegt nicht in der Welt")
    sim = sess.sim
    for k in [k for k in sim.__dict__ if k not in _SIM_SKIP]:
        del sim.__dict__[k]
    sim.__dict__.update(sim_state)
    g = sess.game
    for k, v in st["game"].items():
        setattr(g, k, v)
    for k, v in st["chron"].items():
        setattr(g.chron, k, v)
    for k, v in st["session"].items():
        if k == "layout_cache":
            sess.layout.cache = dict(v)
        else:
            setattr(sess, k, v)
    sess.idea_cache = {}
    if cw is not None:                  # bewegte Fahrzeuge (#97): Behaelter an ihre neuen Orte
        from . import drive as DRIVE
        DRIVE.reapply(sim)
    from . import construct as CONS    # Bauen (#99): Standardwerte fuer aeltere Staende, Sperren, Zell-Diffs
    CONS.reapply(sim)
    _prune_orphans(sim)                # erst nach reapply: Fahrzeug-Behaelter (#97) existieren dann (#106)


# ------------------------------------------------------------------ kanonischer Hash (Tests)
def _canon(o, seen, world):
    if o is world:
        return "<world>"
    if o is None or isinstance(o, (bool, int, str)):
        return o
    if isinstance(o, float):
        return "f:" + repr(o)
    if isinstance(o, (bytes, bytearray)):
        return "b:" + bytes(o).hex()
    oid = id(o)
    if oid in seen:
        return "<cycle>"
    seen = seen | {oid}
    if isinstance(o, random.Random):
        return ["rng", _canon(o.getstate(), seen, world)]
    if isinstance(o, (list, tuple, collections.deque)):
        return [_canon(x, seen, world) for x in o]
    if isinstance(o, (set, frozenset)):
        return {"set": sorted(json.dumps(_canon(x, seen, world), sort_keys=True) for x in o)}
    if isinstance(o, dict):
        items = [(json.dumps(_canon(k, seen, world), sort_keys=True), _canon(v, seen, world))
                 for k, v in dict.items(o)]
        return {"dict": sorted(items, key=lambda kv: kv[0])}
    if hasattr(o, "__dict__"):
        return {"obj": type(o).__name__,
                "d": _canon({k: v for k, v in o.__dict__.items() if not callable(v)}, seen, world)}
    return "r:" + repr(o)


def state_hash(sess):
    """SHA-256 ueber den kanonisch serialisierten Zustand (unabhaengig von Set-/Dict-Reihenfolge,
    Prozess und Hash-Seed)."""
    c = _canon(state_dict(sess), frozenset(), sess.sim.world)
    return hashlib.sha256(json.dumps(c, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


# ------------------------------------------------------------------ Ablage
class SqliteStore:
    """Tabelle ``game`` in einer bestehenden SQLite-Verbindung (Zell-Spielstand). Jedes Speichern
    ist eine Transaktion: ganz oder gar nicht."""

    def __init__(self, con, lock=None):
        self.con, self.lock = con, lock or threading.RLock()
        with self.lock:
            self.con.execute("CREATE TABLE IF NOT EXISTS game(slot TEXT PRIMARY KEY, version INTEGER,"
                             " seed INTEGER, saved_at TEXT, head TEXT, data BLOB)")
            self.con.commit()

    def save(self, head, blob, slot=DEFAULT_SLOT):
        with self.lock:
            try:
                self.con.execute("INSERT OR REPLACE INTO game VALUES(?,?,?,?,?,?)",
                                 (slot, head["version"], head["seed"], head["saved_at"],
                                  json.dumps(head), blob))
                self.con.commit()
            except Exception:
                self.con.rollback()
                raise

    def load(self, slot=DEFAULT_SLOT):
        with self.lock:
            r = self.con.execute("SELECT head, data FROM game WHERE slot=?", (slot,)).fetchone()
        if r is None:
            return None
        try:
            return json.loads(r[0]), bytes(r[1])
        except ValueError as e:
            raise SaveError(f"Spielstand-Kopf beschaedigt: {e}") from e

    def delete(self, slot=DEFAULT_SLOT):
        with self.lock:
            self.con.execute("DELETE FROM game WHERE slot=?", (slot,))
            self.con.commit()

    def slots(self):
        with self.lock:
            return [r[0] for r in self.con.execute("SELECT slot FROM game ORDER BY slot")]


class FileStore:
    """Eine Datei je Slot unter ``directory`` (Einzel-Ausschnitt-Modus): Kopfzeile (JSON) + Blob.
    Schreiben ueber ``*.tmp`` + fsync + ``os.replace`` (atomar)."""

    def __init__(self, directory=SAVES_DIR, name="haus"):
        self.dir, self.name = Path(directory), name

    def _path(self, slot):
        return self.dir / f"{self.name}_{slot}.sav"

    def save(self, head, blob, slot=DEFAULT_SLOT):
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self._path(slot)
        tmp = p.with_suffix(".tmp")
        try:
            with open(tmp, "wb") as f:
                f.write(json.dumps(head).encode("utf-8") + b"\n" + blob)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def load(self, slot=DEFAULT_SLOT):
        p = self._path(slot)
        if not p.exists():
            return None
        raw = p.read_bytes()
        head_raw, sep, blob = raw.partition(b"\n")
        try:
            if not sep:
                raise ValueError("Kopfzeile fehlt")
            return json.loads(head_raw.decode("utf-8")), blob
        except ValueError as e:
            raise SaveError(f"Spielstand-Kopf beschaedigt: {e}") from e

    def delete(self, slot=DEFAULT_SLOT):
        try:
            self._path(slot).unlink()
        except OSError:
            pass

    def slots(self):
        pre = f"{self.name}_"
        return sorted(p.stem[len(pre):] for p in self.dir.glob(f"{pre}*.sav"))


def store_for(world, directory=None):
    """Hex-Welt: Tabelle im Zell-Spielstand; sonst Datei unter ``local/saves/``."""
    cw = getattr(world, "cells", None)
    if cw is not None:
        return SqliteStore(cw.store.con, cw.store.lock)
    return FileStore(directory or SAVES_DIR)


def save(sess, store, slot=DEFAULT_SLOT):
    head, blob = dumps(sess)
    store.save(head, blob, slot)
    return head


def load_into(sess, store, slot=DEFAULT_SLOT):
    """Vorhandenen Stand in ``sess`` einspielen; ``False`` wenn keiner existiert, sonst ``True``.
    Wirft ``SaveError`` bei unbrauchbarem Stand (``sess`` bleibt dann unveraendert)."""
    row = store.load(slot)
    if row is None:
        return False
    head, blob = row
    payload = loads(head, blob, sess.sim.world, sess.seed)
    apply(sess, payload)
    return True


def peek_profile(store, world, slot=DEFAULT_SLOT, seed=None):
    """Profil aus einem Stand lesen (um die Sitzung mit demselben Profil zu bauen); ``None`` wenn
    kein Stand da ist. Wirft ``SaveError``."""
    row = store.load(slot)
    if row is None:
        return None
    payload = loads(row[0], row[1], world, seed)
    return payload["state"]["sim"].get("profile")
