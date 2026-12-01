// Gedrehte Grundstuecke ("Frames", #76): eigenes Kachelraster je Frame, Welt <-> Lokal, Portale, Routen.
// Reines TypeScript ohne Phaser/DOM-Abhaengigkeit. Die Transformation ist dieselbe wie in
// proto/worldgen/frames.py:   welt = origin + R(angle) * lokal   (Kachel-Koordinaten, Gleitkomma),
// R(angle) = [[cos, -sin], [sin, cos]], positiver Winkel = im Uhrzeigersinn (y zeigt nach unten).
// Positionen im Frame-Wechsel nutzen NUR die exportierten Portal-Anker (kein eigenes Nachrechnen).
import { b64, findPath, nearestReachable, navFromWalk, walkFrom, type NavMap } from './nav';
import type { FrameJson, PortalJson, WorldJson } from './world';

/** Raster-ID: null = Welt, sonst Frame-ID. */
export type FrameId = number | null;

/** Ein Schritt einer Route: Mittelpunkt (Kachel-Koordinaten) im Raster `f`. `hop`: Wechsel ueber ein Portal. */
export interface Step {
  f: FrameId;
  x: number;
  y: number;
  hop?: boolean;
}

const rnd = (v: number) => Math.round(v * 1e12) / 1e12; // wie rot_cs in frames.py

export class FrameData {
  readonly id: number;
  readonly angle: number; // Grad
  readonly rad: number;
  readonly cos: number;
  readonly sin: number;
  readonly origin: [number, number];
  readonly w: number;
  readonly h: number;
  readonly ground: Uint8Array;
  readonly struct: Uint8Array;
  readonly bld: Int16Array;
  readonly room: Int16Array;
  readonly obj: Int32Array;
  readonly nav: NavMap;
  readonly portals: PortalJson[];

  constructor(readonly json: FrameJson, world: WorldJson) {
    this.id = json.id;
    this.angle = json.angle;
    this.rad = (json.angle * Math.PI) / 180;
    this.cos = rnd(Math.cos(this.rad));
    this.sin = rnd(Math.sin(this.rad));
    this.origin = json.origin;
    this.w = json.width;
    this.h = json.height;
    this.ground = b64(json.ground);
    this.struct = b64(json.struct);
    this.portals = json.portals;
    const n = this.w, h = this.h;
    this.bld = new Int16Array(n * h).fill(-1);
    this.room = new Int16Array(n * h).fill(-1);
    this.obj = new Int32Array(n * h).fill(-1);
    const fill = (a: Int16Array | Int32Array, x: number, y: number, rw: number, rh: number, v: number) => {
      for (let j = y; j < y + rh; j++) a.fill(v, j * n + x, j * n + x + rw);
    };
    const mine = <T extends { frame?: number | null }>(l: T[]) => l.filter((e) => e.frame === this.id);
    mine(world.buildings).forEach((b) => fill(this.bld, b.rect[0], b.rect[1], b.rect[2], b.rect[3], b.id));
    mine(world.rooms).forEach((r) => r.rects.forEach((q) => fill(this.room, q[0], q[1], q[2], q[3], r.id)));
    const objs = mine(world.objects);
    objs.forEach((o) => fill(this.obj, o.x, o.y, o.w, o.h, o.id));
    this.nav = navFromWalk(walkFrom(json.struct, world.legend.struct, objs, n, h), n, h);
  }

  /** Lokal (Ecken-Koordinate, Kacheln) -> Welt. */
  toWorld(lx: number, ly: number): [number, number] {
    return [this.origin[0] + this.cos * lx - this.sin * ly, this.origin[1] + this.sin * lx + this.cos * ly];
  }

  /** Welt -> Lokal. */
  toLocal(wx: number, wy: number): [number, number] {
    const dx = wx - this.origin[0], dy = wy - this.origin[1];
    return [this.cos * dx + this.sin * dy, -this.sin * dx + this.cos * dy];
  }

  /** Liegt der Weltpunkt (Kacheln, float) im gedrehten Rechteck? */
  contains(wx: number, wy: number): boolean {
    const [u, v] = this.toLocal(wx, wy);
    return u >= 0 && v >= 0 && u < this.w && v < this.h;
  }

  /** Richtungsvektor lokal -> Welt (ohne Verschiebung). */
  dirToWorld(dx: number, dy: number): [number, number] {
    return [this.cos * dx - this.sin * dy, this.sin * dx + this.cos * dy];
  }

  dirToLocal(dx: number, dy: number): [number, number] {
    return [this.cos * dx + this.sin * dy, -this.sin * dx + this.cos * dy];
  }
}

/** Alle Raster (Welt + Frames): Navigation, Koordinaten-Umrechnung fuer Darstellung, Portal-Routen. */
export class Grids {
  constructor(
    readonly worldNav: NavMap,
    readonly frames: FrameData[],
  ) {}

  /** Navigationskarte einer Ebene != 0 (Stockwerke, #83) im Host-Raster `levelFrame`; null = Ebene 0. */
  levelNav: NavMap | null = null;
  levelFrame: FrameId = null;

  navOf(f: FrameId): NavMap {
    if (this.levelNav && f === this.levelFrame) return this.levelNav;
    return f === null ? this.worldNav : this.frames[f].nav;
  }

  /** Position (Kachel-Koordinaten, float) im Raster f -> Weltkoordinate. */
  toWorld(f: FrameId, x: number, y: number): [number, number] {
    return f === null ? [x, y] : this.frames[f].toWorld(x, y);
  }

  /** Weltpunkt (Kacheln, float) -> Raster, in dem er liegt (Frame, sonst Welt) und die Koordinate dort. */
  locate(wx: number, wy: number): { f: FrameId; x: number; y: number } {
    for (const fr of this.frames) {
      if (!fr.contains(wx, wy)) continue;
      const [x, y] = fr.toLocal(wx, wy);
      return { f: fr.id, x, y };
    }
    return { f: null, x: wx, y: wy };
  }

  /** Mittelpunkte (Kachel-Koordinaten) der beiden Seiten eines Portals: [Frame-Seite, Welt-Seite]. */
  portalCenters(p: PortalJson): [[number, number], [number, number]] {
    return [
      [p.local[0] + 1, p.local[1] + 1],
      [p.world[0] + 1, p.world[1] + 1],
    ];
  }

  private pathIn(
    f: FrameId,
    a: readonly [number, number],
    b: readonly [number, number],
  ): Array<[number, number]> | null {
    return findPath(this.navOf(f), a, b);
  }

  private steps(f: FrameId, path: Array<[number, number]>): Step[] {
    return path.slice(1).map(([x, y]) => ({ f, x: x + 1, y: y + 1 }));
  }

  private len(path: Array<[number, number]> | null): number {
    if (!path) return Infinity;
    let s = 0;
    for (let i = 1; i < path.length; i++) s += path[i][0] !== path[i - 1][0] && path[i][1] !== path[i - 1][1] ? Math.SQRT2 : 1;
    return s;
  }

  /**
   * Route von Anker `a` (Raster `fa`) zum Ziel (tx,ty) (Anker-Koordinaten, float) im Raster `fb`.
   * Liefert Schritte (Mittelpunkte) und das angesteuerte Anker-Ziel, oder null. Gleiche Raster:
   * A*; sonst ueber Portale (Frame <-> Welt; Frame -> Frame ueber die Welt).
   */
  route(
    fa: FrameId,
    a: [number, number],
    fb: FrameId,
    tx: number,
    ty: number,
    snapMax: number,
  ): { steps: Step[]; goal: [number, number]; len: number } | null {
    if (fa === fb) {
      const goal = nearestReachable(this.navOf(fa), a, Math.round(tx), Math.round(ty), snapMax);
      const path = goal && this.pathIn(fa, a, goal);
      return path && goal ? { steps: this.steps(fa, path), goal, len: this.len(path) } : null;
    }
    let best: { steps: Step[]; goal: [number, number]; len: number } | null = null;
    if (fa !== null && fb !== null) {
      // Frame -> Frame: erst zu einem Portal von fa in die Welt, dann Welt -> fb
      for (const p of this.frames[fa].portals) {
        const first = this.route(fa, a, null, p.world[0], p.world[1], 0);
        if (!first) continue;
        const rest = this.route(null, first.goal, fb, tx, ty, snapMax);
        if (rest && (!best || first.len + rest.len < best.len))
          best = { steps: [...first.steps, ...rest.steps], goal: rest.goal, len: first.len + rest.len };
      }
      return best;
    }
    const fr = this.frames[(fa ?? fb) as number];
    for (const p of fr.portals) {
      const [lc, wc] = this.portalCenters(p);
      if (fa !== null) {
        // aus dem Frame in die Welt
        const p1 = this.pathIn(fa, a, p.local);
        if (!p1) continue;
        const goal = nearestReachable(this.worldNav, p.world, Math.round(tx), Math.round(ty), snapMax, 160);
        const p2 = goal && this.pathIn(null, p.world, goal);
        if (!goal || !p2) continue;
        const len = this.len(p1) + this.len(p2) + 2;
        if (!best || len < best.len)
          best = { steps: [...this.steps(fa, p1), { f: null, x: wc[0], y: wc[1], hop: true }, ...this.steps(null, p2)], goal, len };
      } else {
        // aus der Welt in den Frame
        const p1 = this.pathIn(null, a, p.world);
        if (!p1) continue;
        const goal = nearestReachable(fr.nav, p.local, Math.round(tx), Math.round(ty), snapMax, 160);
        const p2 = goal && this.pathIn(fb, p.local, goal);
        if (!goal || !p2) continue;
        const len = this.len(p1) + this.len(p2) + 2;
        if (!best || len < best.len)
          best = { steps: [...this.steps(null, p1), { f: fb, x: lc[0], y: lc[1], hop: true }, ...this.steps(fb, p2)], goal, len };
      }
    }
    return best;
  }
}
