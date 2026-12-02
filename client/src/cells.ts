// Hex-Welt (#88): Detail je Zelle nachladen (docs/CLIENT_API.md, Abschnitt "Hex-Welt").
// Jede Zelle ist ein normaler Export (start_area-Format) im eigenen Raster; globale Kachel =
// lokale Kachel + cell.origin_tile. Der Server legt Zellen bei Bedarf an und laedt beim Gehen
// Nachbarn im Hintergrund vor.

import type { WorldScene } from './scene';
import { World, type WorldJson } from './world';

export interface WorldInfo {
  mode: 'area' | 'cells';
  start_cell?: string;
  cells?: string[];
  pending?: string[];
  tile_m?: number;
  size?: number;
}

/** Marker in sessionStorage: nach einem Zellwechsel (Seite neu) ohne Dialog weiterspielen. */
export const RESUME_KEY = 'hexworld.resume';

async function getJson<T>(url: string): Promise<T | null> {
  try {
    const r = await fetch(url);
    if (!r.ok) return null;
    const t = await r.text();
    if (t.trimStart().startsWith('<')) return null;
    return JSON.parse(t) as T;
  } catch {
    return null;
  }
}

/**
 * GET /api/world mit Wiederholung: Startet der Server gerade (Spielstand/Zellen laden), antwortet er mit
 * 5xx bzw. der Proxy mit einem Fehler. Dann nicht still auf den alten Einzel-Ausschnitt zurueckfallen
 * (Server-Koordinaten passen nicht dazu), sondern bis zu 90 s warten. null = Server ohne Weltinfo (404)
 * oder dauerhaft nicht erreichbar.
 */
async function worldInfo(): Promise<WorldInfo | null> {
  const hud = document.getElementById('hud');
  for (let i = 0; i < 90; i++) {
    try {
      const r = await fetch('/api/world');
      if (r.ok) {
        const t = await r.text();
        if (!t.trimStart().startsWith('<')) return JSON.parse(t) as WorldInfo;
        return null; // kein API-Server hinter dem Pfad (statische Auslieferung)
      }
      if (r.status === 404) return null;
    } catch {
      /* Netzfehler: wie 5xx weiter warten */
    }
    if (hud) hud.textContent = `Server startet noch … (${i + 1} s)`;
    await new Promise((res) => setTimeout(res, 1000));
  }
  return null;
}

/**
 * Welt-JSON der Startansicht. Zellmodus (Server mit --cells, GET /api/world -> mode "cells"): Detail der
 * Zelle der laufenden Sitzung (state.player.cell), sonst der Startzelle; Zellen ohne Startgebaeude
 * haben kein player_start - der Server liefert dann die Rastermitte. Sonst data/start_area.json
 * (Einzel-Ausschnitt). null = keine Weltdaten.
 */
export async function loadWorldJson(base: string, offline = false): Promise<{ json: unknown; cell: string | null } | null> {
  const wi = offline ? null : await worldInfo(); // Mock-Modus: kein Server, immer der Einzel-Ausschnitt
  if (wi && wi.mode === 'cells' && wi.start_cell) {
    let id = wi.start_cell;
    const st = await getJson<{ player?: { cell?: string | null } }>('/api/state');
    if (st?.player?.cell) id = st.player.cell;
    const json = await getJson<unknown>(`/api/cell/${id}?create=1`);
    if (json) return { json, cell: id };
  }
  const res = await fetch(`${base}data/start_area.json`);
  const text = await res.text();
  if (!res.ok || text.trimStart().startsWith('<')) return null;
  return { json: JSON.parse(text), cell: null };
}

// ---- Mehrzellen-Ansicht (#90) ------------------------------------------------------------------

interface CellSummary {
  id: string;
  origin_tile: [number, number];
  center_m: [number, number];
}

const LOAD_M = 350; // Zellen, deren Mitte naeher als das an der Figur liegt, werden mitgezeichnet (Sicht bis 300 m)
const UNLOAD_M = 600; // weiter entfernte Nachbarzellen werden wieder verworfen

/**
 * Haelt die angelegten Zellen in der Naehe der Figur geladen und zeichnet sie ueber `scene.addCell` mit.
 * Es werden nur schon angelegte Zellen geladen (der Server legt Nachbarn beim Gehen im Hintergrund an,
 * `state.world.cells` meldet sie); `ensure(id, true)` legt bei Bedarf an (Reise, Zellwechsel durch den Server).
 */
export class CellLoader {
  private known = new Map<string, CellSummary>();
  private loading = new Map<string, Promise<boolean>>();
  private knownKey = '';
  private busy = false;

  constructor(private scene: WorldScene) {}

  /** Zellliste des Servers abgleichen (nur wenn sich die Menge geaendert hat). */
  async refresh(ids?: string[]): Promise<void> {
    const key = (ids ?? []).slice().sort().join(',');
    if (this.known.size && (!ids || key === this.knownKey)) return;
    const r = await getJson<{ cells: CellSummary[] }>('/api/cells');
    if (!r) return;
    this.known = new Map(r.cells.map((c) => [c.id, c]));
    this.knownKey = ids ? key : [...this.known.keys()].sort().join(',');
  }

  /** Detail einer Zelle holen und der Szene hinzufuegen; true = geladen. */
  ensure(id: string, create = false): Promise<boolean> {
    if (this.scene.hasCell(id)) return Promise.resolve(true);
    let p = this.loading.get(id);
    if (!p) {
      p = (async () => {
        const json = await getJson<WorldJson>(`/api/cell/${id}${create ? '?create=1' : ''}`);
        if (!json || !json.cell) return false;
        this.scene.addCell(new World(json));
        return true;
      })().finally(() => this.loading.delete(id));
      this.loading.set(id, p);
    }
    return p;
  }

  /** Nachbarn in der Naehe laden, ferne verwerfen. Mehrfachaufrufe laufen nicht parallel. */
  async update(ids?: string[]): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      await this.refresh(ids);
      const [mx, my] = this.scene.figureMeters();
      for (const c of this.known.values()) {
        const d = Math.hypot(c.center_m[0] - mx, c.center_m[1] - my);
        if (d < LOAD_M && !this.scene.hasCell(c.id)) await this.ensure(c.id);
        else if (d > UNLOAD_M && this.scene.hasCell(c.id)) this.scene.removeCell(c.id);
      }
    } finally {
      this.busy = false;
    }
  }

  /** Nach dem Anlegen neuer Zellen: Liste neu holen und nachladen. */
  async reload(): Promise<void> {
    this.knownKey = '';
    this.known.clear();
    await this.update();
  }
}
