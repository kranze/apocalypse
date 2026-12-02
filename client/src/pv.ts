// Photovoltaik im Client (#84): dunkelblaue Modulraster auf Dachflaechen und Modulreihen der Freiflaechenanlagen.
// Reine Anzeige: Geometrie kommt aus dem Zell-Export (`pv`), Schnee/Sonne/Wolken aus dem Sim-Kern (`state.ground`,
// `state.sun`, `state.weather`). Je Dach/Feld ein Graphics-Objekt, das nur bei Aenderung (Schneebucket, Glanz,
// Linien an/aus) neu gezeichnet wird; ausserhalb des Bildes und in der Uebersicht wird es ausgeblendet.
import Phaser from 'phaser';
import type { State } from './api';
import type { CellLayer } from './celllayer';

const T = 8; // Weltpixel pro Kachel
const DEPTH = 50.5; // ueber den Dachbildern (50), unter Figur/Oberflaeche
const SNOW_FULL_CM = 2; // wie proto/housesim/pv.py
const MAX_VIEW_M = 1200; // weiter weg: nicht zeichnen
const LINES_MIN_ZOOM = 0.18; // Modulfugen erst ab diesem Zoom (sonst nur Flaeche + Rahmen)

export interface PvArray { x: number; y: number; ang: number; w: number; h: number; cols: number; rows: number }
export interface PvRoof { osm: string | null; building: number | null; kwp: number; source: string; tilt: number; az: number; arrays: PvArray[] }
export interface PvField { id: string; kwp: number; tilt: number; az: number; arrays: PvArray[] }
export interface PvExport { roofs: PvRoof[]; fields: PvField[] }

interface Item {
  g: Phaser.GameObjects.Graphics;
  arrays: PvArray[];
  tilt: number;
  az: number;
  bid: number | null; // Gebaeude-ID (Dachanlage); die Anlage folgt dem Dach (blendet mit ihm aus)
  bbox: [number, number, number, number]; // Weltpixel in der Zelle
  key: string; // Zeichenzustand (Schnee|Glanz|Linien)
}
interface LayerPv { items: Item[] }

/** Winkel zwischen Spiegelrichtung der Sonne und Senkrechter (Draufsicht): Glanz 0..1. */
export function glint(el: number, saz: number, tilt: number, az: number): number {
  if (el <= 4) return 0;
  const d = Math.PI / 180;
  const t = tilt * d, a = az * d, e = el * d, s = saz * d;
  const n = [Math.sin(t) * Math.sin(a), -Math.sin(t) * Math.cos(a), Math.cos(t)];
  const v = [Math.cos(e) * Math.sin(s), -Math.cos(e) * Math.cos(s), Math.sin(e)];
  const nv = n[0] * v[0] + n[1] * v[1] + n[2] * v[2];
  const rz = 2 * nv * n[2] - v[2];
  return rz > 0 ? Math.pow(rz, 40) : 0;
}

export function snowCover(snowCm: number): number {
  return Math.max(0, Math.min(1, snowCm / SNOW_FULL_CM));
}

function corners(a: PvArray): Array<[number, number]> {
  const r = (a.ang * Math.PI) / 180, c = Math.cos(r), s = Math.sin(r);
  const hw = a.w / 2, hh = a.h / 2;
  return ([[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]] as Array<[number, number]>).map(([u, v]): [number, number] => [
    (a.x + c * u - s * v) * T,
    (a.y + s * u + c * v) * T,
  ]);
}

export class PvView {
  private layers = new Map<string, LayerPv>();
  private sun: State['sun'] | null = null;
  private cloud = 0;
  private snow = 0;

  constructor(private scene: Phaser.Scene) {
    scene.events.once('destroy', () => this.destroy());
  }

  set(st: Pick<State, 'sun' | 'weather' | 'ground'>): void {
    this.sun = st.sun ?? null;
    this.cloud = st.weather?.cloud ?? 0;
    this.snow = snowCover(st.ground?.snow_cm ?? 0);
  }

  /** Pro Bild. `roofAlpha(layer, bid)`: aktuelle Deckkraft des Dachbildes (Innenansicht blendet es aus). */
  update(
    cam: Phaser.Cameras.Scene2D.Camera,
    layers: Iterable<CellLayer>,
    visibleM: number,
    overview: boolean,
    roofAlpha: (L: CellLayer, bid: number) => number,
  ): void {
    const seen = new Set<string>();
    const view = cam.worldView;
    const lines = cam.zoom >= LINES_MIN_ZOOM;
    const off = overview || visibleM > MAX_VIEW_M;
    for (const L of layers) {
      const id = L.id ?? 'w';
      seen.add(id);
      let lp = this.layers.get(id);
      if (!lp) {
        lp = this.build(L);
        this.layers.set(id, lp);
      }
      for (const it of lp.items) {
        const x0 = it.bbox[0] + L.off.x, y0 = it.bbox[1] + L.off.y, x1 = it.bbox[2] + L.off.x, y1 = it.bbox[3] + L.off.y;
        const outside = x1 < view.x || x0 > view.right || y1 < view.y || y0 > view.bottom;
        const a = it.bid != null ? roofAlpha(L, it.bid) : 1;
        if (off || outside || a <= 0.01) {
          it.g.setVisible(false);
          continue;
        }
        it.g.setPosition(L.off.x, L.off.y).setAlpha(a).setVisible(true);
        this.redraw(it, lines);
      }
    }
    for (const [id, lp] of this.layers) {
      if (seen.has(id)) continue;
      for (const it of lp.items) it.g.destroy();
      this.layers.delete(id);
    }
  }

  private build(L: CellLayer): LayerPv {
    const pv = (L.world.json as { pv?: PvExport }).pv;
    const items: Item[] = [];
    const add = (arrays: PvArray[], tilt: number, az: number, bid: number | null): void => {
      if (!arrays.length) return;
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const a of arrays) for (const [x, y] of corners(a)) {
        x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
      }
      const g = this.scene.add.graphics().setDepth(DEPTH).setVisible(false);
      items.push({ g, arrays, tilt, az, bid, bbox: [x0, y0, x1, y1], key: '' });
    };
    for (const r of pv?.roofs ?? []) add(r.arrays, r.tilt, r.az, r.building);
    for (const f of pv?.fields ?? []) add(f.arrays, f.tilt, f.az, null);
    return { items };
  }

  private redraw(it: Item, lines: boolean): void {
    const sun = this.sun;
    const gl = sun && this.cloud < 0.6 ? glint(sun.el, sun.az, it.tilt, it.az) * (1 - this.cloud) : 0;
    const key = `${Math.round(this.snow * 10)}|${Math.round(gl * 8)}|${lines ? 1 : 0}`;
    if (key === it.key) return;
    it.key = key;
    const g = it.g;
    g.clear();
    for (const a of it.arrays) {
      const c = corners(a);
      g.fillStyle(0x1a2747, 0.96);
      poly(g, c);
      g.fillPath();
      if (gl > 0.03) {
        g.fillStyle(0xcfe0ff, Math.min(0.55, gl * 0.55));
        poly(g, c);
        g.fillPath();
      }
      if (lines) {
        g.lineStyle(0.45, 0x7f8fb0, 0.55);
        const lerp = (p: [number, number], q: [number, number], k: number): [number, number] => [p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k];
        for (let i = 1; i < a.cols; i++) {
          const p = lerp(c[0], c[1], i / a.cols), q = lerp(c[3], c[2], i / a.cols);
          g.lineBetween(p[0], p[1], q[0], q[1]);
        }
        for (let j = 1; j < a.rows; j++) {
          const p = lerp(c[0], c[3], j / a.rows), q = lerp(c[1], c[2], j / a.rows);
          g.lineBetween(p[0], p[1], q[0], q[1]);
        }
      }
      g.lineStyle(0.9, 0xaab6cf, 0.85);
      poly(g, c);
      g.strokePath();
      if (this.snow > 0.02) {
        g.fillStyle(0xf4f8ff, 0.93 * this.snow);
        poly(g, c);
        g.fillPath();
      }
    }
  }

  private destroy(): void {
    for (const lp of this.layers.values()) for (const it of lp.items) it.g.destroy();
    this.layers.clear();
  }
}

function poly(g: Phaser.GameObjects.Graphics, c: Array<[number, number]>): void {
  g.beginPath();
  g.moveTo(c[0][0], c[0][1]);
  for (let i = 1; i < c.length; i++) g.lineTo(c[i][0], c[i][1]);
  g.closePath();
}
