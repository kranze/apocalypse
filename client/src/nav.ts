// Begehbarkeit und Wegfindung (Port von proto/worldgen/nav.py, Issue #67).
// Reines TypeScript ohne Phaser/DOM-Abhaengigkeit, damit scripts/navcheck.mjs es direkt testen kann.
//
// Karten sind flache Uint8Array (Index y*n+x). Die Figur belegt 2x2 Kacheln (0,5 m) und wird fuer
// Pfade durch ihren Anker (obere linke Kachel) beschrieben; ihr Mittelpunkt liegt bei (ax+1, ay+1).
// Begehbar sind Kacheln, deren Struktur-Code leer ('') oder 'door' ist (Waende, Fenster, Zaeune,
// Hecken, Baeume, Pfosten blockieren) und die nicht unter einem Objekt mit blocks=true liegen.
// Die Bodenschicht blockiert nie (die Legende kennt kein Wasser o. ae.).
import type { WorldJson } from './world';

export const FIG = 2; // Figurengroesse in Kacheln
export const NB8: ReadonlyArray<readonly [number, number]> = [
  [1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1],
];
const SQRT2 = Math.SQRT2;
/** Struktur-Namen, die begehbar bleiben (wie nav.py). */
const WALKABLE_STRUCT = new Set(['', 'door']);

export function b64(s: string): Uint8Array {
  const bin = atob(s);
  const a = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i);
  return a;
}

export interface NavMap {
  n: number; // Breite (= Zeilenlaenge) des Rasters; Welt: n x n
  h: number; // Hoehe (Zeilen); Frames sind nicht quadratisch
  walk: Uint8Array; // 1 = Kachel begehbar
  clear: Uint8Array; // 1 = Anker, an dem die 2x2-Figur komplett frei steht
  base?: Uint8Array; // Begehbarkeit ohne dynamische Sperren (applyBlocks)
}

/** Begehbarkeits-Karte aus Struktur-Ebene (base64), Legende und blockierenden Objekten (gleiches Raster). */
export function walkFrom(
  structB64: string,
  names: string[],
  objects: ReadonlyArray<{ x: number; y: number; w: number; h: number; blocks: boolean }>,
  n: number,
  h: number,
): Uint8Array {
  const struct = b64(structB64);
  const ok = new Uint8Array(256);
  names.forEach((nm, i) => (ok[i] = WALKABLE_STRUCT.has(nm) ? 1 : 0));
  const walk = new Uint8Array(n * h);
  for (let i = 0; i < walk.length; i++) walk[i] = ok[struct[i]];
  for (const o of objects) {
    if (!o.blocks) continue;
    for (let y = o.y; y < o.y + o.h; y++) walk.fill(0, y * n + o.x, y * n + o.x + o.w);
  }
  return walk;
}

/** Begehbarkeits-Karte (1 = begehbar) aus den Weltdaten (Objekte in Frames zaehlen hier nicht). */
export function walkMap(json: WorldJson): Uint8Array {
  return walkFrom(json.struct, json.legend.struct, json.objects.filter((o) => o.frame == null), json.width, json.width);
}

/** Anker-Karte: 1 wenn alle vier Kacheln der 2x2-Figur begehbar sind (Rand = 0). */
export function clearance(walk: Uint8Array, n: number, h: number = n): Uint8Array {
  const out = new Uint8Array(n * h);
  for (let y = 0; y < h - 1; y++) {
    for (let x = 0; x < n - 1; x++) {
      const i = y * n + x;
      out[i] = walk[i] & walk[i + 1] & walk[i + n] & walk[i + n + 1];
    }
  }
  return out;
}

/** Dynamische Sperren (#95: verschlossene/verbarrikadierte Tueren aus dem Sim-Zustand): setzt die Kacheln der
 *  Rechtecke [x, y, w, h] auf unbegehbar; ``[]`` hebt alle Sperren wieder auf. Aendert nav in place. */
export function applyBlocks(nav: NavMap, rects: ReadonlyArray<readonly [number, number, number, number]>): void {
  if (!nav.base && !rects.length) return;
  nav.base ??= nav.walk.slice();
  nav.walk.set(nav.base);
  for (const [x, y, w, h] of rects) {
    for (let j = Math.max(0, y); j < Math.min(nav.h, y + h); j++) {
      nav.walk.fill(0, j * nav.n + Math.max(0, x), j * nav.n + Math.min(nav.n, x + w));
    }
  }
  nav.clear.set(clearance(nav.walk, nav.n, nav.h));
}

export function navFromWalk(walk: Uint8Array, n: number, h: number): NavMap {
  return { n, h, walk, clear: clearance(walk, n, h) };
}

export function buildNav(json: WorldJson): NavMap {
  return navFromWalk(walkMap(json), json.width, json.width);
}

/** Darf man von Anker (x,y) nach (x+dx,y+dy) (8er-Nachbar)? Kein Eckenschneiden. */
function canStep(clear: Uint8Array, n: number, h: number, x: number, y: number, dx: number, dy: number): boolean {
  const nx = x + dx, ny = y + dy;
  if (nx < 0 || ny < 0 || nx >= n - 1 || ny >= h - 1 || !clear[ny * n + nx]) return false;
  if (dx && dy && !(clear[y * n + nx] && clear[ny * n + x])) return false;
  return true;
}

function octile(x: number, y: number, gx: number, gy: number): number {
  const dx = Math.abs(x - gx), dy = Math.abs(y - gy);
  return dx + dy + (SQRT2 - 2) * Math.min(dx, dy);
}

/** A* (8er-Nachbarschaft, Octile-Heuristik) auf der Clearance-Karte. Liefert Ankerliste oder null. */
export function findPath(
  nav: NavMap,
  start: readonly [number, number],
  goal: readonly [number, number],
): Array<[number, number]> | null {
  const { n, h, clear } = nav;
  const si = start[1] * n + start[0], gi = goal[1] * n + goal[0];
  if (!clear[si] || !clear[gi]) return null;
  const g = new Float32Array(n * h).fill(Infinity);
  const prev = new Int32Array(n * h).fill(-1);
  const closed = new Uint8Array(n * h);
  // Binaerer Min-Heap aus (f, index)
  const hf: number[] = [], hi: number[] = [];
  const push = (f: number, i: number) => {
    let k = hf.length;
    hf.push(f);
    hi.push(i);
    while (k > 0) {
      const p = (k - 1) >> 1;
      if (hf[p] <= f) break;
      hf[k] = hf[p];
      hi[k] = hi[p];
      k = p;
    }
    hf[k] = f;
    hi[k] = i;
  };
  const pop = (): number => {
    const top = hi[0];
    const lf = hf.pop()!, li = hi.pop()!;
    const len = hf.length;
    if (len > 0) {
      let k = 0;
      for (;;) {
        let c = 2 * k + 1;
        if (c >= len) break;
        if (c + 1 < len && hf[c + 1] < hf[c]) c++;
        if (hf[c] >= lf) break;
        hf[k] = hf[c];
        hi[k] = hi[c];
        k = c;
      }
      hf[k] = lf;
      hi[k] = li;
    }
    return top;
  };
  g[si] = 0;
  push(octile(start[0], start[1], goal[0], goal[1]), si);
  while (hf.length) {
    const cur = pop();
    if (closed[cur]) continue;
    closed[cur] = 1;
    if (cur === gi) {
      const path: Array<[number, number]> = [];
      for (let c = cur; c !== -1; c = prev[c]) path.push([c % n, Math.floor(c / n)]);
      return path.reverse();
    }
    const x = cur % n, y = Math.floor(cur / n);
    for (const [dx, dy] of NB8) {
      if (!canStep(clear, n, h, x, y, dx, dy)) continue;
      const j = (y + dy) * n + x + dx;
      const ng = g[cur] + (dx && dy ? SQRT2 : 1);
      if (ng < g[j]) {
        g[j] = ng;
        prev[j] = cur;
        push(ng + octile(x + dx, y + dy, goal[0], goal[1]), j);
      }
    }
  }
  return null;
}

/** Naechster freier Anker zu (ax,ay) im Umkreis r (Chebyshev), sonst null. */
export function nearestClear(nav: NavMap, ax: number, ay: number, r: number): [number, number] | null {
  const { n, h, clear } = nav;
  let best: [number, number] | null = null;
  let bd = Infinity;
  for (let y = Math.max(0, ay - r); y <= Math.min(h - 2, ay + r); y++) {
    for (let x = Math.max(0, ax - r); x <= Math.min(n - 2, ax + r); x++) {
      if (!clear[y * n + x]) continue;
      const d = (x - ax) ** 2 + (y - ay) ** 2;
      if (d < bd) { bd = d; best = [x, y]; }
    }
  }
  return best;
}

/**
 * Von `start` aus erreichbarer Anker, der dem Ziel (tx,ty) am naechsten liegt (BFS in einem
 * Kasten um Start und Ziel, 8er-Nachbarschaft ohne Eckenschneiden). Ist das Ziel selbst
 * erreichbar, ist es das Ergebnis. maxDist (Kacheln) begrenzt, wie weit daneben noch ok ist.
 */
export function nearestReachable(
  nav: NavMap,
  start: readonly [number, number],
  tx: number,
  ty: number,
  maxDist = 12,
  margin = 120,
): [number, number] | null {
  const { n, h, clear } = nav;
  const x0 = Math.max(0, Math.min(start[0], tx) - margin), x1 = Math.min(n - 2, Math.max(start[0], tx) + margin);
  const y0 = Math.max(0, Math.min(start[1], ty) - margin), y1 = Math.min(h - 2, Math.max(start[1], ty) + margin);
  const seen = new Uint8Array(n * h);
  const q: number[] = [start[1] * n + start[0]];
  seen[q[0]] = 1;
  let best = -1, bd = Infinity;
  for (let qi = 0; qi < q.length; qi++) {
    const i = q[qi];
    const x = i % n, y = Math.floor(i / n);
    const d = (x - tx) ** 2 + (y - ty) ** 2;
    if (d < bd) { bd = d; best = i; if (d === 0) break; }
    for (const [dx, dy] of NB8) {
      const nx = x + dx, ny = y + dy;
      if (nx < x0 || nx > x1 || ny < y0 || ny > y1) continue;
      const j = ny * n + nx;
      if (seen[j] || !canStep(clear, n, h, x, y, dx, dy)) continue;
      seen[j] = 1;
      q.push(j);
    }
  }
  if (best < 0 || bd > maxDist * maxDist) return null;
  return [best % n, Math.floor(best / n)];
}

/** Steht die Figur mit Mittelpunkt (cx,cy) (Kachel-Koordinaten, Gleitkomma) komplett auf begehbaren Kacheln? */
export function boxFree(nav: NavMap, cx: number, cy: number): boolean {
  const { n, h, walk } = nav;
  const e = 1e-6;
  const x0 = Math.floor(cx - 1 + e), x1 = Math.ceil(cx + 1 - e) - 1;
  const y0 = Math.floor(cy - 1 + e), y1 = Math.ceil(cy + 1 - e) - 1;
  if (x0 < 0 || y0 < 0 || x1 >= n || y1 >= h) return false;
  for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) if (!walk[y * n + x]) return false;
  return true;
}

/** Eine Achsenbewegung mit Einrast-Hilfe: laeuft die Figur gegen eine Kante, wird sie bis 0,5 Kacheln
 *  quer verschoben, um z. B. durch eine genau 2 Kacheln breite Tuer zu passen. */
function axisMove(nav: NavMap, x: number, y: number, dx: number, dy: number): [number, number] | null {
  if (boxFree(nav, x + dx, y + dy)) return [x + dx, y + dy];
  const step = Math.abs(dx || dy);
  for (let s = 0.05; s <= 0.5001; s += 0.05) {
    for (const sg of [1, -1]) {
      const px = dx ? 0 : sg * s, py = dx ? sg * s : 0;
      if (!boxFree(nav, x + dx + px, y + dy + py)) continue;
      const nx = x + dx + (dx ? 0 : sg * Math.min(s, step));
      const ny = y + dy + (dx ? sg * Math.min(s, step) : 0);
      if (boxFree(nav, nx, ny)) return [nx, ny];
    }
  }
  return null;
}

/** Freie Bewegung (WASD): Verschiebung (dx,dy) in Kacheln, gleitet an Waenden entlang. */
export function stepMove(nav: NavMap, x: number, y: number, dx: number, dy: number): [number, number] {
  if (dx && dy && boxFree(nav, x + dx, y + dy)) return [x + dx, y + dy];
  let cx = x, cy = y;
  if (dx) { const r = axisMove(nav, cx, cy, dx, 0); if (r) [cx, cy] = r; }
  if (dy) { const r = axisMove(nav, cx, cy, 0, dy); if (r) [cx, cy] = r; }
  return [cx, cy];
}
