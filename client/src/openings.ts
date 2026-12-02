// Tueren und Fenster mit Zustand zeichnen (#95). Reine Darstellung der Sim-Daten aus /api/objects
// (`door.state` / `window.state`): der Client entscheidet nichts. Die Formen sind bewusst einfach und bei
// Spielzoom gut lesbar:
//   Tuer:   zu = Blatt in der Oeffnung | offen = Blatt im 90-Grad-Winkel aufgeschwenkt | verschlossen = rot
//           getoent + Schloss-Symbol | aufgebrochen = Splitter in der Oeffnung | verbarrikadiert = Bretter
//   Fenster: zu = Scheibe | offen = zwei Fluegel aufgeschwenkt | eingeschlagen = Scherben + Risse |
//           verbarrikadiert = Bretter vor der Scheibe
// Alle Formen entstehen im lokalen Kachelraster des Ziels (achsenparallel) und werden ueber `map` in
// Weltpixel abgebildet (Frame-Drehung, Zellversatz). Reines TypeScript ohne Phaser-Import (nur Typen).
import type Phaser from 'phaser';
import type { DoorState, WindowState, WorldObject } from './api';

export type MapFn = (x: number, y: number) => [number, number];
type Pt = [number, number];

const T = 8; // Weltpixel je Kachel (wie scene.ts)
const WOOD = 0x8a5a2b;
const WOOD_DARK = 0x3b2410;
const PLANK = 0xb08a5a;
const LOCK = 0xf1c40f;
const RED = 0xc0392b;
const GLASS = 0x9fd6ff;
const FRAME = 0xf4f8fb;
const SHARD = 0xdff2ff;
const HOLE = 0x1b140d;

function path(g: Phaser.GameObjects.Graphics, q: Pt[]): void {
  g.beginPath().moveTo(q[0][0], q[0][1]);
  for (const p of q.slice(1)) g.lineTo(p[0], p[1]);
  g.closePath();
}

function poly(g: Phaser.GameObjects.Graphics, map: MapFn, pts: Pt[], fill: number, alpha: number, stroke?: number, sw = 1): void {
  const q = pts.map(([x, y]) => map(x, y));
  g.fillStyle(fill, alpha);
  path(g, q);
  g.fillPath();
  if (stroke !== undefined) {
    g.lineStyle(sw, stroke, Math.min(1, alpha + 0.2));
    path(g, q);
    g.strokePath();
  }
}

/** Balken von a nach b mit Breite w (Kacheln) als Polygon. */
function bar(a: Pt, b: Pt, w: number): Pt[] {
  const dx = b[0] - a[0], dy = b[1] - a[1], l = Math.hypot(dx, dy) || 1;
  const nx = (-dy / l) * (w / 2), ny = (dx / l) * (w / 2);
  return [[a[0] + nx, a[1] + ny], [b[0] + nx, b[1] + ny], [b[0] - nx, b[1] - ny], [a[0] - nx, a[1] - ny]];
}

function rectPts(x: number, y: number, w: number, h: number): Pt[] {
  return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]];
}

function zig(g: Phaser.GameObjects.Graphics, map: MapFn, a: Pt, b: Pt, amp: number, n: number, color: number, w: number, alpha = 0.95): void {
  const dx = b[0] - a[0], dy = b[1] - a[1], l = Math.hypot(dx, dy) || 1;
  const nx = -dy / l, ny = dx / l;
  g.lineStyle(w, color, alpha).beginPath();
  for (let i = 0; i <= n; i++) {
    const t = i / n, o = i === 0 || i === n ? 0 : (i % 2 ? amp : -amp);
    const [px, py] = map(a[0] + dx * t + nx * o, a[1] + dy * t + ny * o);
    if (i === 0) g.moveTo(px, py);
    else g.lineTo(px, py);
  }
  g.strokePath();
}

function dot(g: Phaser.GameObjects.Graphics, map: MapFn, p: Pt, r: number, color: number): void {
  const [x, y] = map(p[0], p[1]);
  g.fillStyle(color, 0.95).fillCircle(x, y, r);
}

function lockIcon(g: Phaser.GameObjects.Graphics, map: MapFn, c: Pt, s: number): void {
  const body = rectPts(c[0] - s / 2, c[1] - s * 0.1, s, s * 0.75);
  const sh: Pt[] = [[c[0] - s * 0.3, c[1] - s * 0.1], [c[0] - s * 0.3, c[1] - s * 0.45], [c[0], c[1] - s * 0.62], [c[0] + s * 0.3, c[1] - s * 0.45], [c[0] + s * 0.3, c[1] - s * 0.1]];
  const q = sh.map(([x, y]) => map(x, y));
  g.lineStyle(Math.max(1.2, s * 0.22 * T), 0x2b2b2b, 0.95).beginPath().moveTo(q[0][0], q[0][1]);
  for (const p of q.slice(1)) g.lineTo(p[0], p[1]);
  g.strokePath();
  g.lineStyle(Math.max(0.8, s * 0.12 * T), LOCK, 1).beginPath().moveTo(q[0][0], q[0][1]);
  for (const p of q.slice(1)) g.lineTo(p[0], p[1]);
  g.strokePath();
  poly(g, map, body, LOCK, 1, 0x2b2b2b, 1);
  dot(g, map, [c[0], c[1] + s * 0.25], Math.max(0.8, s * 0.1 * T), 0x2b2b2b);
}

/** Tuer zeichnen. rect = [x, y, w, h] in Kacheln (lokales Raster). */
export function drawDoor(g: Phaser.GameObjects.Graphics, map: MapFn, rect: [number, number, number, number], state: DoorState): void {
  const [x, y, w, h] = rect;
  const vertical = w <= h; // Tuer in senkrechter Wand: Oeffnung laeuft entlang y
  const L = vertical ? h : w, th = Math.max(0.7, vertical ? w : h);
  const cx = x + w / 2, cy = y + h / 2;
  const at = (u: number, v: number): Pt => (vertical ? [cx + v, y + u] : [x + u, cy + v]); // u entlang, v quer zur Oeffnung
  const full = [at(0, -th / 2), at(L, -th / 2), at(L, th / 2), at(0, th / 2)];
  switch (state) {
    case 'open': {
      poly(g, map, full, HOLE, 0.55);
      poly(g, map, bar(at(0, 0), at(0, L * 0.95), 0.55), WOOD, 1, WOOD_DARK, 1); // Blatt senkrecht zur Oeffnung, am Scharnier aufgeschwenkt
      dot(g, map, at(0, 0), 1.6, WOOD_DARK);
      break;
    }
    case 'locked': {
      poly(g, map, full, WOOD, 1, WOOD_DARK, 1.2);
      poly(g, map, full, RED, 0.42);
      lockIcon(g, map, at(L / 2, 0), Math.min(2.4, Math.max(1.4, L * 0.55)));
      break;
    }
    case 'broken': {
      poly(g, map, full, HOLE, 0.5);
      zig(g, map, at(0, 0), at(L, 0), th * 0.4, 7, 0xc9a06a, 2.2);
      zig(g, map, at(0, th * 0.25), at(L, -th * 0.25), th * 0.3, 5, WOOD, 1.6, 0.8);
      for (const u of [0.15, 0.5, 0.85]) {
        const p = at(L * u, (u === 0.5 ? 1 : -1) * th * 0.7);
        poly(g, map, [[p[0], p[1]], [p[0] + 0.5, p[1] + 0.15], [p[0] + 0.1, p[1] + 0.6]], 0xc9a06a, 0.95);
      }
      break;
    }
    case 'barricaded': {
      poly(g, map, full, WOOD, 0.85, WOOD_DARK, 1.2);
      for (const [a, b] of [[0.05, 0.9], [0.0, 0.55], [0.45, 1.0]] as Array<[number, number]>) {
        poly(g, map, bar(at(L * a, -th * 0.9), at(L * b, th * 0.9), 0.75), PLANK, 1, WOOD_DARK, 1);
      }
      for (const u of [0.15, 0.5, 0.85]) dot(g, map, at(L * u, 0), 1.1, 0x333333);
      break;
    }
    default: // closed
      poly(g, map, full, WOOD, 1, WOOD_DARK, 1.2);
      dot(g, map, at(L * 0.82, 0), 1.2, 0xe0d4a8); // Klinke
  }
}

/** Fenster zeichnen. rect = [x, y, w, h] in Kacheln (lokales Raster). */
export function drawWindow(g: Phaser.GameObjects.Graphics, map: MapFn, rect: [number, number, number, number], state: WindowState): void {
  const [x, y, w, h] = rect;
  const vertical = w < h;
  const L = vertical ? h : w, th = Math.max(0.9, vertical ? w : h);
  const cx = x + w / 2, cy = y + h / 2;
  const at = (u: number, v: number): Pt => (vertical ? [cx + v, y + u] : [x + u, cy + v]);
  const full = [at(0, -th / 2), at(L, -th / 2), at(L, th / 2), at(0, th / 2)];
  switch (state) {
    case 'open': {
      poly(g, map, full, HOLE, 0.5);
      for (const [u, dir] of [[0, 1], [L, -1]] as Array<[number, number]>) {
        poly(g, map, bar(at(u, 0), at(u + dir * L * 0.1, L * 0.5), 0.5), FRAME, 1, 0x7c8c99, 1);
      }
      break;
    }
    case 'broken': {
      poly(g, map, full, GLASS, 0.22, FRAME, 1);
      zig(g, map, at(0, -th * 0.4), at(L, th * 0.4), th * 0.35, 6, SHARD, 1.3);
      zig(g, map, at(L * 0.2, th * 0.45), at(L * 0.75, -th * 0.45), th * 0.3, 4, SHARD, 1.1);
      for (const u of [0.1, 0.6]) {
        const p = at(L * u, th * 0.75);
        poly(g, map, [[p[0], p[1]], [p[0] + 0.45, p[1] + 0.1], [p[0] + 0.1, p[1] + 0.5]], SHARD, 0.95);
      }
      break;
    }
    case 'barricaded': {
      poly(g, map, full, GLASS, 0.3, FRAME, 1);
      const n = Math.max(2, Math.round(L / 1.6));
      for (let i = 0; i < n; i++) {
        const u = (L * (i + 0.5)) / n;
        poly(g, map, bar(at(u, -th * 1.1), at(u, th * 1.1), 0.7), PLANK, 1, WOOD_DARK, 1);
        dot(g, map, at(u, -th * 0.5), 0.9, 0x333333);
        dot(g, map, at(u, th * 0.5), 0.9, 0x333333);
      }
      break;
    }
    default: { // closed
      poly(g, map, full, GLASS, 0.8, FRAME, 1.2);
      const [ax, ay] = map(...at(L / 2, -th / 2));
      const [bx, by] = map(...at(L / 2, th / 2));
      g.lineStyle(1, FRAME, 0.9).beginPath().moveTo(ax, ay).lineTo(bx, by).strokePath();
    }
  }
}

/** Zeichnet Tuer/Fenster-Objekt; liefert false, wenn es keins ist oder Zustand/Rechteck fehlen. */
export function drawOpening(g: Phaser.GameObjects.Graphics, map: MapFn, o: WorldObject): boolean {
  if (!o.rect) return false;
  if (o.ref.kind === 'door' && o.door) drawDoor(g, map, o.rect, o.door.state);
  else if (o.ref.kind === 'window' && o.window) drawWindow(g, map, o.rect, o.window.state);
  else return false;
  return true;
}

/** Sperr-Rechtecke (lokale Kacheln) fuer die Navigation: verschlossene/verbarrikadierte Tueren. */
export function blockingRects(objs: ReadonlyArray<WorldObject>): WorldObject[] {
  return objs.filter((o) => o.ref.kind === 'door' && !!o.door && !o.door.passable && !!o.rect);
}
