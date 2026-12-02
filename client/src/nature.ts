// Zeit & Natur im Client (#96): Tageslicht-Toenung nach Sonnenhoehe, Regen/Schnee-Partikel, Nebel,
// Nass-/Schneedecke und echte Schatten (Gebaeude als Polygone, Baeume als Ellipsen).
// Reine Anzeige: alle Werte kommen aus dem Sim-Kern (`state.sun`, `state.weather`, `state.light`, `state.ground`).
import Phaser from 'phaser';
import type { State } from './api';
import type { CellLayer } from './celllayer';
import { shadowPolygon, treeShadow, type Pt } from './shadows';

type Sun = NonNullable<State['sun']>;
type Weather = NonNullable<State['weather']>;

const T = 8; // Weltpixel pro Kachel
const SUN_AZ_STEP = 2; // Schatten neu berechnen, wenn die Sonne sich um mehr als das (Grad) bewegt hat
const SUN_EL_STEP = 1.5;
const TREE_MAX_VIEW_M = 90; // Baumschatten nur bis zu dieser Sichtbreite (weiter weg zu klein, zu viele)
const TREE_MAX = 5000;
const TREE_H_M = 7;
const TREE_R_M = 0.9;

// Tageslicht-Stuetzstellen: Sonnenhoehe (Grad) -> Multiplikator-Farbe (r, g, b in 0..1)
const STOPS: Array<[number, [number, number, number]]> = [
  [-10, [0.15, 0.2, 0.4]], // Nacht: dunkles Blau
  [-4, [0.3, 0.32, 0.52]],
  [0, [0.95, 0.58, 0.4]], // Daemmerung: orange
  [5, [1.0, 0.76, 0.58]],
  [11, [1.0, 0.93, 0.84]],
  [18, [1, 1, 1]],
];

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

export function daylightColor(el: number): [number, number, number] {
  if (el <= STOPS[0][0]) return STOPS[0][1];
  for (let i = 1; i < STOPS.length; i++) {
    const [e1, c1] = STOPS[i];
    if (el <= e1) {
      const [e0, c0] = STOPS[i - 1];
      const t = (el - e0) / (e1 - e0);
      return [lerp(c0[0], c1[0], t), lerp(c0[1], c1[1], t), lerp(c0[2], c1[2], t)];
    }
  }
  return [1, 1, 1];
}

interface CellShadow {
  g: Phaser.GameObjects.Graphics;
  az: number;
  el: number;
  cloud: number;
  trees: Pt[] | null; // Baummitten in Zellpixeln (einmal ermittelt)
  treeKey: string;
  snowG: Phaser.GameObjects.Graphics; // Schneedecke auf dem Boden der Zelle
  snowB: number; // Schnee-Stufe, fuer die snowG zuletzt gezeichnet wurde
}

// Schneedecke: Stufe nach Hoehe (cm) -> Deckkraft auf Wiese/Hof; Strassen/Gehwege bleiben teils frei
const SNOW_LEVEL_CM = [0.5, 2, 5, 10, 20];
const SNOW_ALPHA = [0, 0.34, 0.52, 0.68, 0.8, 0.9];
const SNOW_ROAD_K: Record<string, number> = { asphalt: 0.3, sidewalk: 0.5, driveway: 0.55, lot: 0.5, path: 0.8 };
const SNOW_SKIP = new Set(['void', 'floor', 'canopy', 'carport']);
const SNOW_COLOR = 0xf1f5fb;

export function snowLevel(cm: number): number {
  let l = 0;
  for (const t of SNOW_LEVEL_CM) if (cm >= t) l++;
  return l;
}

export class NatureView {
  private sun: Sun | null = null;
  private wx: Weather | null = null;
  private light: { outdoor: number; here: number } | null = null;
  private ground: { snow_cm: number; wet: number } | null = null;
  private tint: Phaser.GameObjects.Rectangle;
  private fog: Phaser.GameObjects.Rectangle;
  private wetRect: Phaser.GameObjects.Rectangle;
  private precip: Phaser.GameObjects.Graphics;
  private parts: Array<{ x: number; y: number; v: number; s: number }> = [];
  private shadows = new Map<string, CellShadow>();
  private roofAcc = 0;
  private roofLevel = -1;

  constructor(private scene: Phaser.Scene) {
    const mk = (depth: number, color: number) =>
      scene.add.rectangle(0, 0, 10, 10, color).setOrigin(0, 0).setScrollFactor(0).setDepth(depth).setVisible(false);
    this.wetRect = mk(4.7, 0x20304a);
    this.fog = mk(880, 0xcfd6dd);
    this.tint = mk(900, 0xffffff).setBlendMode(Phaser.BlendModes.MULTIPLY);
    this.precip = scene.add.graphics().setDepth(890); // Weltkoordinaten, aus Bildschirmpunkten umgerechnet (Zoom!)
    scene.events.once('destroy', () => this.destroy());
  }

  /** Neue Natur-Werte vom Server (nach jeder Aktion). */
  set(st: Pick<State, 'sun' | 'weather' | 'light' | 'ground'>): void {
    this.sun = st.sun ?? null;
    this.wx = st.weather ?? null;
    this.light = st.light ?? null;
    this.ground = st.ground ?? null;
  }

  /** Pro Bild: Toenung/Partikel anpassen und die Schatten der Zellen bei Bedarf neu bauen. */
  update(dtMs: number, cam: Phaser.Cameras.Scene2D.Camera, layers: Iterable<CellLayer>, visibleM: number, overview: boolean): void {
    const w = cam.width, h = cam.height;
    const sun = this.sun, wx = this.wx;
    // scrollFactor-0-Objekte werden mit dem Kamerazoom um die Bildmitte skaliert: Flaeche so waehlen, dass der Schirm voll bedeckt ist
    const z = cam.zoom;
    for (const r of [this.wetRect, this.fog, this.tint]) {
      r.setSize((w / z) * 1.05, (h / z) * 1.05).setPosition(w / 2 - (w / z) * 0.525, h / 2 - (h / z) * 0.525);
    }
    if (!sun) {
      for (const r of [this.wetRect, this.fog, this.tint]) r.setVisible(false);
      this.precip.clear();
      this.dropShadows();
      return;
    }
    // Tageslicht (Multiplikation): Sonnenhoehe, Bewoelkung dunkelt leicht ab, Innenraum mit Strom hellt auf
    const col = daylightColor(sun.el);
    const dim = 1 - 0.16 * (wx?.cloud ?? 0) * Math.max(0, Math.min(1, (sun.el + 4) / 14));
    let [r, g, b] = col.map((c) => c * dim);
    const lamp = this.light ? Math.max(0, this.light.here - this.light.outdoor) : 0;
    if (lamp > 0) {
      const k = Math.min(1, lamp * 1.2);
      r = lerp(r, 0.95, k);
      g = lerp(g, 0.88, k);
      b = lerp(b, 0.72, k);
    }
    const hex = (Math.round(r * 255) << 16) | (Math.round(g * 255) << 8) | Math.round(b * 255);
    this.tint.setFillStyle(hex, 1).setVisible(hex !== 0xffffff);

    const lvl = snowLevel(this.ground?.snow_cm ?? 0);
    const wet = this.ground?.wet ?? 0;
    // Naesse: dunklere, leicht bläuliche Tönung (unter Schnee kaum sichtbar)
    const wetA = 0.24 * wet * (lvl >= 2 ? 0.25 : 1);
    this.wetRect.setFillStyle(0x1a2a44, wetA).setVisible(wetA > 0.01);
    this.updateRoofSnow(dtMs, lvl);
    this.fog.setFillStyle(0xcfd6dd, wx?.kind === 'fog' ? 0.42 : 0).setVisible(wx?.kind === 'fog');
    this.drawPrecip(dtMs, cam, wx);

    // Schneedecke (immer) und Schatten (nicht in der Uebersicht)
    const cloud = wx?.cloud ?? 0;
    const seen = new Set<string>();
    for (const L of layers) {
      const id = L.id ?? 'w';
      seen.add(id);
      let s = this.shadows.get(id);
      if (!s) {
        s = {
          g: this.scene.add.graphics().setDepth(4.9), az: -999, el: -999, cloud: -1, trees: null, treeKey: '',
          snowG: this.scene.add.graphics().setDepth(4.6), snowB: -1, // ueber Boden (0.5), unter Schatten (4.9) und Objekten (10)
        };
        this.shadows.set(id, s);
      }
      s.g.setPosition(L.off.x, L.off.y);
      s.snowG.setPosition(L.off.x, L.off.y);
      if (s.snowB !== lvl) this.buildSnow(L, s, lvl);
      if (overview) { s.g.setVisible(false); continue; }
      const treesOn = visibleM <= TREE_MAX_VIEW_M;
      const moved = Math.abs(sun.az - s.az) > SUN_AZ_STEP || Math.abs(sun.el - s.el) > SUN_EL_STEP;
      const treeKey = treesOn ? '1' : '0';
      if (moved || Math.abs(cloud - s.cloud) > 0.1 || treeKey !== s.treeKey) this.buildShadows(L, s, sun, cloud, treesOn);
      s.g.setVisible(sun.el > 0.5);
    }
    for (const [id, s] of this.shadows) {
      if (seen.has(id)) continue;
      s.g.destroy();
      s.snowG.destroy();
      this.shadows.delete(id);
    }
  }

  /** Bodenschicht der Zelle weiss tönen (Stufe nach Schneehöhe); Strassen/Gehwege nur teilweise. */
  private buildSnow(L: CellLayer, s: CellShadow, lvl: number): void {
    s.snowB = lvl;
    const g = s.snowG;
    g.clear();
    if (lvl <= 0) return;
    const w = L.world, n = w.n, gl = w.json.legend.ground;
    const base = SNOW_ALPHA[lvl];
    const kOf = gl.map((name) => (SNOW_SKIP.has(name) ? 0 : (SNOW_ROAD_K[name] ?? 1)));
    for (let y = 0; y < n; y++) {
      let x = 0;
      while (x < n) {
        const k = kOf[w.ground[y * n + x]] ?? 0;
        let x2 = x + 1;
        while (x2 < n && (kOf[w.ground[y * n + x2]] ?? 0) === k) x2++;
        if (k > 0) {
          g.fillStyle(SNOW_COLOR, base * k);
          g.fillRect(x * T, y * T, (x2 - x) * T, T);
        }
        x = x2;
      }
    }
  }

  /** Daecher weiss aufhellen (Bildschirm-Mischung), solange Schnee liegt; gedrosselt, da Daecher lazy entstehen. */
  private updateRoofSnow(dtMs: number, lvl: number): void {
    if (lvl === 0 && this.roofLevel === 0) return;
    this.roofAcc += dtMs;
    if (this.roofAcc < 400 && lvl === this.roofLevel) return;
    this.roofAcc = 0;
    this.roofLevel = lvl;
    const v = Math.round(255 * [0, 0.45, 0.62, 0.74, 0.84, 0.9][lvl]);
    const tint = (v << 16) | (v << 8) | v;
    for (const o of this.scene.children.list) {
      const im = o as Phaser.GameObjects.Image;
      const key = im.texture?.key;
      if (!key || !key.startsWith('roof:')) continue;
      if (lvl > 0) im.setTint(tint).setTintMode(Phaser.TintModes.SCREEN);
      else if (im.tintMode !== Phaser.TintModes.MULTIPLY) im.clearTint();
    }
  }

  private drawPrecip(dtMs: number, cam: Phaser.Cameras.Scene2D.Camera, wx: Weather | null): void {
    const w = cam.width, h = cam.height, z = cam.zoom;
    const g = this.precip;
    g.clear();
    const p = wx && wx.precip_mm_h > 0 ? wx.precip_mm_h : 0;
    const snow = wx?.precip_kind === 'snow';
    const want = p > 0 ? Math.round(Math.min(snow ? 380 : 650, (snow ? 70 : 90) + p * (snow ? 160 : 70))) : 0;
    while (this.parts.length < want) this.parts.push({ x: Math.random() * w, y: Math.random() * h, v: 0.8 + Math.random() * 0.5, s: Math.random() });
    this.parts.length = Math.min(this.parts.length, want);
    if (!want || !wx) return;
    const dt = Math.min(dtMs, 80) / 1000;
    // Wind weht aus wind_dir: Drift in Gegenrichtung (West-Wind -> nach Osten = +x)
    const drift = -Math.sin((wx.wind_dir * Math.PI) / 180) * Math.min(14, wx.wind_ms) * 16;
    const fall = snow ? 70 : 760;
    const ox = cam.scrollX + w / 2, oy = cam.scrollY + h / 2;
    const sx = (x: number) => ox + (x - w / 2) / z; // Bildschirm -> Welt
    const sy = (y: number) => oy + (y - h / 2) / z;
    const ds = 2 / z;
    if (snow) g.fillStyle(0xffffff, 0.85);
    else g.lineStyle(1 / z, 0xb9cdee, 0.55);
    for (const q of this.parts) {
      q.y += fall * q.v * dt;
      q.x += (drift + (snow ? Math.sin((q.y + q.s * 40) / 22) * 18 : 0)) * q.v * dt;
      if (q.y > h) { q.y -= h + 10; q.x = Math.random() * w; }
      if (q.x > w) q.x -= w; else if (q.x < 0) q.x += w;
      if (snow) g.fillRect(sx(q.x), sy(q.y), ds, ds);
      else g.lineBetween(sx(q.x), sy(q.y), sx(q.x + drift * 0.03), sy(q.y + 9 + p));
    }
  }

  private footprint(L: CellLayer, b: CellLayer['world']['json']['buildings'][number]): Pt[] {
    const [x, y, bw, bh] = b.rect;
    const c: Pt[] = [[x, y], [x + bw, y], [x + bw, y + bh], [x, y + bh]];
    const fr = b.frame != null ? L.world.frames[b.frame] : null;
    const tm = L.world.tileM;
    return c.map((p): Pt => {
      const [wx, wy] = fr ? fr.toWorld(p[0], p[1]) : p;
      return [wx * tm, wy * tm]; // Meter in Zellkoordinaten
    });
  }

  private buildShadows(L: CellLayer, s: CellShadow, sun: Sun, cloud: number, treesOn: boolean): void {
    s.az = sun.az;
    s.el = sun.el;
    s.cloud = cloud;
    s.treeKey = treesOn ? '1' : '0';
    const g = s.g;
    g.clear();
    if (sun.el <= 0.5) return;
    const tm = L.world.tileM;
    const px = T / tm; // Weltpixel je Meter
    const alpha = 0.34 * Math.min(1, sun.el / 12) * (1 - 0.8 * cloud);
    if (alpha < 0.02) return;
    g.fillStyle(0x0a0f1c, alpha);
    const draw = (poly: Pt[] | null) => {
      if (!poly || poly.length < 3) return;
      g.beginPath();
      g.moveTo(poly[0][0] * px, poly[0][1] * px);
      for (let i = 1; i < poly.length; i++) g.lineTo(poly[i][0] * px, poly[i][1] * px);
      g.closePath();
      g.fillPath();
    };
    for (const b of L.world.json.buildings) {
      const hM = b.height_m ?? (b.levels ?? 1) * 3;
      draw(shadowPolygon(this.footprint(L, b), hM, sun.az, sun.el));
    }
    if (!treesOn) return;
    const trees = (s.trees ??= this.findTrees(L));
    const step = Math.max(1, Math.ceil(trees.length / TREE_MAX));
    for (let i = 0; i < trees.length; i += step) {
      draw(treeShadow(trees[i][0], trees[i][1], TREE_H_M, TREE_R_M, sun.az, sun.el));
    }
  }

  /** Baumkacheln (Struktur "tree") der Zelle (Welt-Raster und Frames) als Mittelpunkte in Metern. */
  private findTrees(L: CellLayer): Pt[] {
    const w = L.world, tm = w.tileM;
    const code = w.json.legend.struct.indexOf('tree');
    const out: Pt[] = [];
    if (code < 0) return out;
    const n = w.n;
    for (let i = 0; i < w.struct.length; i++) if (w.struct[i] === code) out.push([((i % n) + 0.5) * tm, (Math.floor(i / n) + 0.5) * tm]);
    for (const fr of w.frames) {
      for (let i = 0; i < fr.struct.length; i++) {
        if (fr.struct[i] !== code) continue;
        const [wx, wy] = fr.toWorld((i % fr.w) + 0.5, Math.floor(i / fr.w) + 0.5);
        out.push([wx * tm, wy * tm]);
      }
    }
    return out;
  }

  private dropShadows(): void {
    for (const s of this.shadows.values()) { s.g.destroy(); s.snowG.destroy(); }
    this.shadows.clear();
  }

  destroy(): void {
    this.dropShadows();
    for (const o of [this.tint, this.fog, this.wetRect, this.precip]) o.destroy();
  }
}
