// Hex-Welt (#88): Detail je Zelle nachladen (docs/CLIENT_API.md, Abschnitt "Hex-Welt").
// Jede Zelle ist ein normaler Export (start_area-Format) im eigenen Raster; globale Kachel =
// lokale Kachel + cell.origin_tile. Der Server legt Zellen bei Bedarf an und laedt beim Gehen
// Nachbarn im Hintergrund vor.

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
 * Welt-JSON der Startansicht. Zellmodus (Server mit --cells, GET /api/world -> mode "cells"): Detail der
 * Zelle der laufenden Sitzung (state.player.cell), sonst der Startzelle; Zellen ohne Startgebaeude
 * haben kein player_start - der Server liefert dann die Rastermitte. Sonst data/start_area.json
 * (Einzel-Ausschnitt). null = keine Weltdaten.
 */
export async function loadWorldJson(base: string): Promise<{ json: unknown; cell: string | null } | null> {
  const wi = await getJson<WorldInfo>('/api/world');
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
