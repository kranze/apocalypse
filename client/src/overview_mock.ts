// Synthetische Uebersichtsdaten fuer den Mock-Modus (?mock=1): ein erfundenes Stadtchen aus Raster-Strassen,
// Haeusern, See, Park und Wald plus Hexraster. Keine echten Daten.
import type { OvInfo, OvState, OvTile, OverviewSource, TravelGo, TravelPlan } from './overview';
import { NotAvailable } from './overview';

const EDGE = [66, 174, 461, 461]; // Hex-Kantenlaenge (m) je Zoomstufe (Stufe 10, 9, 8, 8)
const RES = [10, 9, 8, 8];
const SQ3 = Math.sqrt(3);

function hash(a: number, b: number): number {
  let h = (a * 374761393 + b * 668265263) | 0;
  h = (h ^ (h >> 13)) * 1274126177;
  return ((h ^ (h >> 16)) >>> 0) / 4294967296;
}

/** Hexzelle (spitzen nach oben) mit Achsenkoordinaten (q, r) der Kantenlaenge e. */
function hexCenter(q: number, r: number, e: number): [number, number] {
  return [e * SQ3 * (q + r / 2), e * 1.5 * r];
}
function hexAt(x: number, y: number, e: number): [number, number] {
  const q = ((SQ3 / 3) * x - y / 3) / e, r = ((2 / 3) * y) / e;
  let rx = Math.round(q), rz = Math.round(r), ry = Math.round(-q - r);
  const dx = Math.abs(rx - q), dy = Math.abs(ry - (-q - r)), dz = Math.abs(rz - r);
  if (dx > dy && dx > dz) rx = -ry - rz;
  else if (dy > dz) ry = -rx - rz;
  else rz = -rx - ry;
  return [rx, rz];
}
const hexId = (res: number, q: number, r: number) => `mock${res}_${q}_${r}`;
function parseId(id: string): { res: number; q: number; r: number } | null {
  const m = /^mock(\d+)_(-?\d+)_(-?\d+)$/.exec(id);
  return m ? { res: +m[1], q: +m[2], r: +m[3] } : null;
}
function hexPoly(c: [number, number], e: number): number[] {
  const out: number[] = [];
  for (let k = 0; k < 6; k++) {
    const a = (Math.PI / 180) * (60 * k - 30);
    out.push(Math.round(c[0] + e * Math.cos(a)), Math.round(c[1] + e * Math.sin(a)));
  }
  return out;
}

const LAKE: [number, number, number] = [-260, 180, 120]; // Mittelpunkt x, y, Radius
const PARK: [number, number, number, number] = [60, -260, 200, 140];

export function makeMockOverview(): OverviewSource {
  const mat = new Set<string>(['mock10_0_0']);
  let player = { x: 12, y: 8 };

  const circle = (cx: number, cy: number, r: number, n = 20) => {
    const p: number[] = [];
    for (let i = 0; i < n; i++) p.push(Math.round(cx + r * Math.cos((i / n) * 2 * Math.PI)), Math.round(cy + r * Math.sin((i / n) * 2 * Math.PI)));
    return p;
  };

  const tile = async (z: number, b: [number, number, number, number]): Promise<OvTile> => {
    const [x0, y0, x1, y1] = b;
    const t: OvTile = { z, u: 1, res: RES[z], bbox: b, roads: {}, buildings: [], areas: {}, pois: [] };
    const addRoad = (cls: string, pts: number[]) => ((t.roads[cls] ??= []).push(pts));
    const grid = z === 0 ? 40 : z === 1 ? 80 : z === 2 ? 400 : 1600;
    for (let x = Math.ceil(x0 / grid) * grid; x < x1; x += grid) {
      const cls = x % 400 === 0 ? 'secondary' : 'minor';
      if (z >= 2 && cls === 'minor') continue;
      addRoad(cls, [x, y0, x, y1]);
    }
    for (let y = Math.ceil(y0 / grid) * grid; y < y1; y += grid) {
      const cls = y % 400 === 0 ? 'secondary' : 'minor';
      if (z >= 2 && cls === 'minor') continue;
      addRoad(cls, [x0, y, x1, y]);
    }
    if (z === 0) addRoad('path', [x0, y0 + (y1 - y0) / 3, x1, y0 + (y1 - y0) / 2]);
    addRoad('primary', [x0, x0 * 0.2, x1, x1 * 0.2]);
    // Flaechen
    (t.areas.water ??= []).push(circle(LAKE[0], LAKE[1], LAKE[2]));
    (t.areas.park ??= []).push([PARK[0], PARK[1], PARK[0] + PARK[2], PARK[1], PARK[0] + PARK[2], PARK[1] + PARK[3], PARK[0], PARK[1] + PARK[3]]);
    (t.areas.wood ??= []).push(circle(-700, -500, 380, 24), circle(900, 600, 300, 24));
    (t.areas.farmland ??= []).push([800, -800, 1600, -800, 1600, -100, 800, -100]);
    (t.areas.residential ??= []).push([-420, -420, 420, -420, 420, 420, -420, 420]);
    (t.areas.stream ??= []).push([LAKE[0], LAKE[1], -600, 600, -900, 650]);
    // Gebaeude und Orte (Zeilen entlang der Strassen)
    if (z <= 1) {
      const step = 40;
      for (let gx = Math.floor(x0 / step) * step; gx < x1; gx += step) {
        for (let gy = Math.floor(y0 / step) * step; gy < y1; gy += step) {
          if (Math.abs(gx) > 400 || Math.abs(gy) > 400) continue;
          const h = hash(gx, gy);
          if (h < 0.25) continue;
          if (Math.hypot(gx + 20 - LAKE[0], gy + 20 - LAKE[1]) < LAKE[2] + 10) continue;
          const w = 9 + Math.floor(h * 8), d = 8 + Math.floor(hash(gy, gx) * 6);
          const ox = gx + 8, oy = gy + 8;
          const big = h > 0.97;
          const area = big ? 900 : w * d;
          if (z === 1 && area < 40) continue;
          const id = `w${Math.abs(gx * 1000 + gy)}`;
          t.buildings.push({ id, t: big ? 'retail' : h > 0.9 ? 'apartments' : 'house', a: area, p: big ? [ox, oy, ox + 40, oy, ox + 40, oy + 22, ox, oy + 22] : [ox, oy, ox + w, oy, ox + w, oy + d, ox, oy + d] });
          if (big) t.pois.push({ id, t: 'shop:supermarket', x: ox + 20, y: oy + 11 });
        }
      }
      if (x0 <= 90 && x1 >= 90 && y0 <= 50 && y1 >= 50) t.pois.push({ id: 'n1', t: 'amenity:pharmacy', x: 90, y: 50 });
      if (x0 <= -200 && x1 >= -200 && y0 <= -90 && y1 >= -90) t.pois.push({ id: 'n2', t: 'water:drinking_water', x: -200, y: -90 });
    }
    // Hexraster
    const e = EDGE[z];
    const cells: { id: string; p: number[] }[] = [];
    const [q0] = hexAt(x0 - e * 2, y0, e);
    const span = Math.ceil((x1 - x0) / (e * SQ3)) + 4, rows = Math.ceil((y1 - y0) / (e * 1.5)) + 4;
    const [, r0] = hexAt(x0, y0 - e * 2, e);
    for (let r = r0 - 1; r < r0 + rows; r++) {
      for (let q = q0 - 2 - Math.floor(r / 2); q < q0 + span; q++) {
        const c = hexCenter(q, r, e);
        if (c[0] < x0 - e || c[0] > x1 + e || c[1] < y0 - e || c[1] > y1 + e) continue;
        cells.push({ id: hexId(RES[z], q, r), p: hexPoly(c, e) });
      }
    }
    if (cells.length <= 2500) t.cells = cells;
    return t;
  };

  const flags = () => {
    const c9 = new Set<string>(), c8 = new Set<string>();
    for (const id of mat) {
      const p = parseId(id)!;
      const c = hexCenter(p.q, p.r, EDGE[0]);
      c9.add(hexId(9, ...hexAt(c[0], c[1], EDGE[1])));
      c8.add(hexId(8, ...hexAt(c[0], c[1], EDGE[2])));
    }
    return { c9: [...c9], c8: [...c8] };
  };

  const dist = (x: number, y: number) => Math.hypot(x - player.x, y - player.y);

  return {
    tile,
    async state(): Promise<OvState> {
      return { player: { ...player, cell: 'mock10_0_0' }, start_cell: 'mock10_0_0', cells: [...mat], pending: [], ...flags() };
    },
    async cell(id): Promise<OvInfo> {
      const p = parseId(id)!;
      const c = hexCenter(p.q, p.r, EDGE[RES.indexOf(p.res)]);
      const inTown = Math.abs(c[0]) < 400 && Math.abs(c[1]) < 400;
      const type = Math.hypot(c[0] - LAKE[0], c[1] - LAKE[1]) < LAKE[2] ? 'water' : inTown ? 'house' : 'wood';
      const base: OvInfo = { id, res: p.res, type, center: c, dist_m: dist(c[0], c[1]), counts: { buildings: inTown ? 40 : 0, roads: inTown ? 12 : 1, pois: {} } };
      if (p.res === 10) return { ...base, materialized: mat.has(id) };
      return { ...base, materialized_count: p.res === 9 ? [...mat].length : [...mat].length, children_total: p.res === 9 ? 7 : 49 };
    },
    async building(id): Promise<OvInfo> {
      const n = parseInt(id.slice(1), 10) || 0;
      const x = Math.round(n / 1000), y = n % 1000;
      const c = hexAt(x, y, EDGE[0]);
      return { id, type: hash(n, 1) > 0.9 ? 'supermarket' : 'house', center: [x, y], dist_m: dist(x, y), area_m2: 100, materialized: mat.has(hexId(10, c[0], c[1])), cells: [hexId(10, c[0], c[1])] };
    },
    async materialize(body) {
      for (const c of body.cells ?? []) mat.add(c);
      if (body.building) {
        const n = parseInt(body.building.slice(1), 10) || 0;
        const h = hexAt(Math.round(n / 1000), n % 1000, EDGE[0]);
        mat.add(hexId(10, h[0], h[1]));
      }
    },
    async plan(): Promise<TravelPlan> {
      throw new NotAvailable();
    },
    async go(): Promise<TravelGo> {
      throw new NotAvailable();
    },
  };
}
