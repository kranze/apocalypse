// Uebersichtskarte (#90): selbst gezeichnete Vektorkarte im ruhigen Papierkarten-Stil (Canvas 2D), nie OSM-Kacheln.
// Daten: GET /api/overview (Strassen, Gebaeude, Flaechen, Orte, H3-Zellen je Sichtbereich und Zoomstufe), siehe
// docs/CLIENT_API.md. Koordinaten = globale Meter (x Ost, y Sued) wie im Spiel. Reine Anzeige: Anlegen und Reisen
// laufen ueber die Server-Endpunkte (Sim-Kern entscheidet).

import { animateRoute, DRIVE_MODES, fmtMeters, fmtMinutes, type DriveHooks, type DriveMode, type DriveModePlan, type DrivePlan } from './drive';

export interface OvRoadSet { [cls: string]: number[][] }
export interface OvBuilding { id: string; t: string; a: number; p: number[] }
export interface OvPoi { id: string; t: string; x: number; y: number; b?: string }
export interface OvCell { id: string; p: number[] }
export interface OvTile {
  z: number;
  u: number;
  res: number;
  bbox: [number, number, number, number];
  roads: OvRoadSet;
  buildings: OvBuilding[];
  areas: { [kind: string]: number[][] };
  pois: OvPoi[];
  cells?: OvCell[];
}
export interface OvState {
  player: { x: number; y: number; cell: string } | null;
  start_cell: string;
  cells: string[];
  c9: string[];
  c8: string[];
  pending: string[];
}
export interface OvInfo {
  standalone?: boolean; // einzelner POI ohne Gebaeude: Anlegen per poi
  id: string;
  res?: number;
  type: string;
  group?: string;
  center: [number, number];
  dist_m: number;
  materialized?: boolean;
  materialized_count?: number;
  children_total?: number;
  area_m2?: number;
  counts?: { buildings: number; roads: number; pois: Record<string, number> };
  cells?: string[];
  poi_types?: string[];
}
export interface TravelMode {
  mode: string;
  available: boolean;
  reason?: string | null;
  distance_m?: number;
  minutes?: number;
  costs?: { hunger?: number; thirst?: number; sleep?: number; fuel_l?: number };
  warnings?: string[];
}
export interface TravelPlan {
  available?: boolean;
  reason?: string | null;
  air_m?: number;
  recommended?: string | null;
  modes?: Record<string, TravelMode>;
}
export interface TravelGo {
  ok: boolean;
  available?: boolean;
  reason?: string | null;
  narration?: string;
  state?: unknown;
}
/** 404 vom Server (Endpunkt fehlt) = "noch nicht verfuegbar". */
export class NotAvailable extends Error {}

export interface OverviewSource {
  tile(z: number, bbox: [number, number, number, number]): Promise<OvTile>;
  state(): Promise<OvState>;
  cell(id: string): Promise<OvInfo>;
  building(id: string): Promise<OvInfo>;
  materialize(body: { cells?: string[]; building?: string; poi?: string }): Promise<void>;
  plan(target: { place?: string; cell?: string }): Promise<TravelPlan>;
  go(target: { place?: string; cell?: string }, mode: string): Promise<TravelGo>;
}

async function jget<T>(url: string): Promise<T> {
  const r = await fetch(url);
  const t = await r.text();
  if (!r.ok || t.trimStart().startsWith('<')) throw new Error(`HTTP ${r.status}`);
  return JSON.parse(t) as T;
}
async function jpost<T>(url: string, body: unknown): Promise<T> {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const t = await r.text();
  if (r.status === 404 && url.startsWith('/api/travel')) throw new NotAvailable();
  if (!r.ok || t.trimStart().startsWith('<')) {
    let msg = `HTTP ${r.status}`;
    try {
      msg = (JSON.parse(t) as { error?: string }).error ?? msg;
    } catch {
      /* kein JSON */
    }
    throw new Error(msg);
  }
  return JSON.parse(t) as T;
}

export const realOverview: OverviewSource = {
  tile: (z, b) => jget(`/api/overview?x0=${b[0]}&y0=${b[1]}&x1=${b[2]}&y1=${b[3]}&z=${z}`),
  state: () => jget('/api/overview/state'),
  cell: (id) => jget(`/api/overview/cell/${encodeURIComponent(id)}`),
  building: (id) => jget(`/api/overview/building/${encodeURIComponent(id)}`),
  materialize: async (body) => void (await jpost('/api/cells/materialize', body)),
  plan: (t) => jpost('/api/travel/plan', t),
  go: (t, mode) => jpost('/api/travel/go', { ...t, mode }),
};

// ---- Darstellung -----------------------------------------------------------------------------------

const TILE_M = [400, 1600, 6400, 25600]; // Kachelgroesse je Zoomstufe (m)
const SPAN_MAX = [700, 3000, 12000, Infinity]; // sichtbare Breite (m) bis zu dieser Stufe
const PAPER = '#efe8d6';
const AREA_STYLE: Record<string, { fill: string; z: number }> = {
  farmland: { fill: '#ece5c6', z: 0 }, residential: { fill: '#e9dfcb', z: 1 }, industrial: { fill: '#e0dcd5', z: 1 },
  scrub: { fill: '#d6e0bb', z: 2 }, grass: { fill: '#dfe7c9', z: 2 }, park: { fill: '#d3e2bb', z: 3 }, pitch: { fill: '#cddcb0', z: 3 },
  wood: { fill: '#c6d8ae', z: 4 }, water: { fill: '#bfd6df', z: 5 },
};
const ROAD_ORDER = ['path', 'service', 'minor', 'tertiary', 'secondary', 'primary', 'trunk', 'motorway'];
const ROAD_W: Record<string, [number, number, string, string]> = {
  // Breite m, Mindest-px, Fuellung, Rand
  path: [1.2, 0.8, '#b79d7a', '#b79d7a'], service: [3, 1, '#fbf8ef', '#cbbfa6'], minor: [5.5, 1.5, '#fffdf6', '#c9bda4'],
  tertiary: [7, 2, '#fffdf6', '#bfb299'], secondary: [8, 2.4, '#f7e7b4', '#b8a36a'], primary: [9, 2.8, '#f2d79a', '#b39055'],
  trunk: [10, 3, '#eec489', '#a98048'], motorway: [12, 3.4, '#e8b27a', '#9c6c3c'],
};
export const BUILDING_LABEL: Record<string, string> = {
  house: 'Wohnhaus', apartments: 'Mehrfamilienhaus', garage: 'Garage', shed: 'Schuppen', retail: 'Laden', industrial: 'Gewerbe/Industrie',
  public: 'Öffentliches Gebäude', farm: 'Hof/Scheune', roof: 'Überdachung', other: 'Gebäude', supermarket: 'Supermarkt', pharmacy: 'Apotheke',
  hardware_store: 'Baumarkt', water: 'Wasser', road: 'Straße', open: 'Freifläche', wood: 'Wald', grass: 'Wiese', farmland: 'Acker',
  residential: 'Wohngebiet', industrial_area: 'Gewerbegebiet', park: 'Park', pitch: 'Sportplatz', scrub: 'Gebüsch', stream: 'Bach', river: 'Fluss',
  gas_station: 'Tankstelle', school: 'Schule', hospital: 'Klinik', restaurant: 'Gaststätte', church: 'Kirche',
};
const label = (t: string) => BUILDING_LABEL[t] ?? t.replace(/_/g, ' ');

interface PoiStyle { name: string; ch: string; color: string }
function poiStyle(t: string): PoiStyle {
  const has = (...k: string[]) => k.some((s) => t.includes(s));
  if (has('pharmacy', 'chemist')) return { name: 'Apotheke', ch: 'A', color: '#c0504a' };
  if (has('fuel')) return { name: 'Tankstelle', ch: 'T', color: '#7a6aa8' };
  if (has('hardware', 'doityourself', 'garden_centre')) return { name: 'Baumarkt', ch: 'B', color: '#b07a3a' };
  if (has('supermarket', 'mall', 'department', 'convenience', 'bakery', 'butcher', 'greengrocer', 'kiosk')) return { name: 'Lebensmittel', ch: 'L', color: '#c0792a' };
  if (has('hospital', 'clinic', 'doctor', 'dentist')) return { name: 'Arzt/Klinik', ch: '+', color: '#c0504a' };
  if (has('fire_hydrant')) return { name: 'Hydrant', ch: 'H', color: '#c0504a' };
  if (has('water_tower')) return { name: 'Wasserturm', ch: 'T', color: '#3f6f8f' };
  if (has('pumping_station', 'water_works', 'reservoir_covered')) return { name: 'Wasserwerk', ch: 'P', color: '#3f6f8f' };
  if (has('water_well')) return { name: 'Brunnen', ch: 'B', color: '#4f86a6' };
  if (has('spring')) return { name: 'Quelle', ch: 'Q', color: '#4f86a6' };
  if (has('drinking_water', 'water_point', 'water_tap')) return { name: 'Trinkwasser', ch: 'W', color: '#2f78a8' };
  if (has('fountain')) return { name: 'Zierbrunnen', ch: 'F', color: '#6f98b0' };
  if (t.startsWith('water')) return { name: 'Wasser', ch: 'W', color: '#4f86a6' };
  if (has('school', 'kindergarten')) return { name: 'Schule', ch: 'S', color: '#6a8a5a' };
  if (has('restaurant', 'cafe', 'fast_food', 'pub', 'bar')) return { name: 'Gastro', ch: 'G', color: '#a0705a' };
  if (t.startsWith('shop')) return { name: 'Geschäft', ch: 'G', color: '#b0873a' };
  return { name: 'Ort', ch: '•', color: '#8a8070' };
}

interface Loaded {
  tile: OvTile;
  areas: Array<{ kind: string; path: Path2D }>;
  roads: Array<{ cls: string; path: Path2D }>;
  bpath: Path2D;
  cellPaths: Array<{ id: string; path: Path2D; pts: number[] }>;
}

function mkLoaded(t: OvTile): Loaded {
  const u = t.u;
  const line = (p: Path2D, a: number[], close: boolean) => {
    if (a.length < 4) return;
    p.moveTo(a[0] * u, a[1] * u);
    for (let i = 2; i < a.length; i += 2) p.lineTo(a[i] * u, a[i + 1] * u);
    if (close) p.closePath();
  };
  const areas = Object.entries(t.areas).map(([kind, rings]) => {
    const path = new Path2D();
    const open = kind === 'river' || kind === 'stream';
    for (const r of rings) line(path, r, !open);
    return { kind, path };
  });
  const roads = Object.entries(t.roads).map(([cls, ls]) => {
    const path = new Path2D();
    for (const l of ls) line(path, l, false);
    return { cls, path };
  });
  const bpath = new Path2D();
  for (const b of t.buildings) line(bpath, b.p, true);
  const cellPaths = (t.cells ?? []).map((c) => {
    const path = new Path2D();
    line(path, c.p, true);
    return { id: c.id, path, pts: c.p.map((v) => v * u) };
  });
  return { tile: t, areas, roads, bpath, cellPaths };
}

function inPoly(p: number[], u: number, x: number, y: number): boolean {
  let c = false;
  const n = p.length / 2;
  for (let i = 0, j = n - 1; i < n; j = i++) {
    const xi = p[2 * i] * u, yi = p[2 * i + 1] * u, xj = p[2 * j] * u, yj = p[2 * j + 1] * u;
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c;
  }
  return c;
}

const fmtDist = (m: number) => (m < 950 ? `${Math.round(m / 10) * 10} m` : `${(m / 1000).toFixed(1)} km`);
const fmtMin = (m: number) => (m < 90 ? `${Math.round(m)} min` : `${(m / 60).toFixed(1)} h`);
const MODE_LABEL: Record<string, string> = { foot: 'zu Fuß', bicycle: 'mit dem Rad', car: 'mit dem Auto' };

type Pick = { kind: 'poi'; poi: OvPoi } | { kind: 'building'; b: OvBuilding } | { kind: 'cell'; id: string; res: number };

export interface OverviewHooks {
  /** Nach erfolgreicher Reise: neuer Spielzustand (State), damit der Client den Zellwechsel nachzieht. */
  onTravelled(resp: TravelGo): void;
  /** Nach dem Anlegen: der Client laedt neue Zellen (Mehrzellen-Ansicht). */
  onMaterialized(): void;
  onToggle(open: boolean): void;
  /** Fahren (#97): nur gesetzt, wenn der Server es kann; `active()` = Figur sitzt im Fahrzeug. */
  drive?: DriveHooks;
  /** Nach einer Fahrt: neuer Zustand; der Client laedt die Welt neu (bewegtes Fahrzeug). */
  onDriven?(resp: TravelGo): void;
}

export class OverviewMap {
  readonly root = document.createElement('div');
  private cv = document.createElement('canvas');
  private ctx = this.cv.getContext('2d')!;
  private card = document.createElement('div');
  private bar = document.createElement('div');
  private cx = 0;
  private cy = 0;
  private ppm = 2; // Pixel pro Meter
  private tiles = new Map<string, Loaded | 'loading' | 'error'>();
  private inflight = 0;
  private st: OvState | null = null;
  private mset = new Set<string>();
  private dirty = true;
  private raf = 0;
  private openFlag = false;
  private showHex = true;
  private hover: string | null = null;
  private selected: { pick: Pick; info?: OvInfo } | null = null;
  private drag: { x: number; y: number; moved: boolean } | null = null;
  private poll = 0;
  private route: number[][] | null = null; // Fahrroute (globale Meter) als Vorschau bzw. waehrend der Fahrt
  private car: { x: number; y: number; a: number } | null = null;
  private meetMarks: { m: [number, number]; label: string }[] = [];
  private driveMode: DriveMode = 'mixed';
  /** Letzte Zeichenzeit (ms), fuer Leistungsmessung. */
  lastDrawMs = 0;

  constructor(private src: OverviewSource, private hooks: OverviewHooks) {
    this.root.className = 'ovmap hidden';
    this.cv.className = 'ovcanvas';
    this.card.className = 'ovcard hidden';
    this.bar.className = 'ovbar';
    const btn = (txt: string, title: string, fn: () => void) => {
      const b = document.createElement('button');
      b.className = 'btn';
      b.textContent = txt;
      b.title = title;
      b.addEventListener('click', fn);
      this.bar.append(b);
      return b;
    };
    btn('Schließen (K)', 'Karte schließen', () => this.close());
    btn('+', 'Hineinzoomen', () => this.zoomBy(1.4));
    btn('−', 'Herauszoomen', () => this.zoomBy(1 / 1.4));
    btn('Ich', 'Auf die Figur zentrieren', () => this.centerPlayer());
    const lab = document.createElement('label');
    const chk = document.createElement('input');
    chk.type = 'checkbox';
    chk.checked = true;
    chk.addEventListener('change', () => {
      this.showHex = chk.checked;
      this.invalidate();
    });
    lab.append(chk, ' Hexraster');
    this.bar.append(lab);
    const info = document.createElement('span');
    info.className = 'ovinfo';
    this.bar.append(info);
    this.infoEl = info;
    this.root.append(this.cv, this.bar, this.card);
    document.body.append(this.root);
    this.cv.addEventListener('wheel', (e) => {
      e.preventDefault();
      this.zoomBy(e.deltaY < 0 ? 1.25 : 0.8, e.offsetX, e.offsetY);
    }, { passive: false });
    this.cv.addEventListener('pointerdown', (e) => {
      this.cv.setPointerCapture(e.pointerId);
      this.drag = { x: e.clientX, y: e.clientY, moved: false };
    });
    this.cv.addEventListener('pointermove', (e) => this.onMove(e));
    this.cv.addEventListener('pointerup', (e) => {
      const d = this.drag;
      this.drag = null;
      if (d && !d.moved && e.button === 0) void this.onClick(e.offsetX, e.offsetY);
    });
    window.addEventListener('resize', () => this.open && this.resize());
    window.addEventListener('keydown', (e) => {
      if (!this.openFlag) return;
      if (e.key === 'Escape' || e.key.toLowerCase() === 'k') {
        e.preventDefault();
        e.stopPropagation();
        this.close();
      }
    }, true);
  }

  private infoEl!: HTMLElement;

  get isOpen(): boolean {
    return this.openFlag;
  }
  /** Platzhalter fuer Zugriff aus Debug/Test. */
  get open(): boolean {
    return this.openFlag;
  }

  toggle(): void {
    if (this.openFlag) this.close();
    else void this.show();
  }

  async show(): Promise<void> {
    this.openFlag = true;
    this.root.classList.remove('hidden');
    this.hooks.onToggle(true);
    this.resize();
    await this.refreshState();
    if (this.st?.player) {
      this.cx = this.st.player.x;
      this.cy = this.st.player.y;
    }
    this.ppm = this.cv.clientWidth / 500;
    this.invalidate();
    this.poll = window.setInterval(() => void this.refreshState(), 4000);
    this.loop();
  }

  close(): void {
    this.openFlag = false;
    this.root.classList.add('hidden');
    window.clearInterval(this.poll);
    cancelAnimationFrame(this.raf);
    this.hooks.onToggle(false);
  }

  /** Karte auf einen Punkt (globale Meter) setzen. */
  centerOn(x: number, y: number): void {
    this.cx = x;
    this.cy = y;
    this.invalidate();
  }

  private centerPlayer(): void {
    if (this.st?.player) this.centerOn(this.st.player.x, this.st.player.y);
  }

  async refreshState(): Promise<void> {
    try {
      this.st = await this.src.state();
      this.mset = new Set([...this.st.cells, ...this.st.c9, ...this.st.c8]);
      this.invalidate();
    } catch {
      /* ohne Zustand: keine Hervorhebung */
    }
  }

  private resize(): void {
    const dpr = window.devicePixelRatio || 1;
    const w = this.root.clientWidth, h = this.root.clientHeight;
    this.cv.width = Math.round(w * dpr);
    this.cv.height = Math.round(h * dpr);
    this.cv.style.width = `${w}px`;
    this.cv.style.height = `${h}px`;
    this.invalidate();
  }

  private zoomBy(k: number, ax?: number, ay?: number): void {
    const W = this.cv.clientWidth, H = this.cv.clientHeight;
    const px = ax ?? W / 2, py = ay ?? H / 2;
    const wx = this.cx + (px - W / 2) / this.ppm, wy = this.cy + (py - H / 2) / this.ppm;
    this.ppm = Math.min(14, Math.max(W / 52000, this.ppm * k));
    this.cx = wx - (px - W / 2) / this.ppm;
    this.cy = wy - (py - H / 2) / this.ppm;
    this.invalidate();
  }

  private zLevel(): number {
    const span = this.cv.clientWidth / this.ppm;
    return SPAN_MAX.findIndex((s) => span <= s);
  }

  private toWorld(px: number, py: number): [number, number] {
    return [this.cx + (px - this.cv.clientWidth / 2) / this.ppm, this.cy + (py - this.cv.clientHeight / 2) / this.ppm];
  }

  private onMove(e: PointerEvent): void {
    const d = this.drag;
    if (d) {
      const dx = e.clientX - d.x, dy = e.clientY - d.y;
      if (!d.moved && Math.hypot(dx, dy) > 4) d.moved = true;
      if (d.moved) {
        this.cx -= dx / this.ppm;
        this.cy -= dy / this.ppm;
        d.x = e.clientX;
        d.y = e.clientY;
        this.invalidate();
      }
      return;
    }
    const pk = this.pick(e.offsetX, e.offsetY);
    const h = pk?.kind === 'cell' ? pk.id : null;
    if (h !== this.hover) {
      this.hover = h;
      this.invalidate();
    }
    this.cv.style.cursor = pk ? 'pointer' : 'grab';
  }

  private invalidate(): void {
    this.dirty = true;
  }

  private loop = (): void => {
    if (!this.openFlag) return;
    if (this.dirty) {
      this.dirty = false;
      const t0 = performance.now();
      this.draw();
      this.lastDrawMs = performance.now() - t0;
    }
    this.raf = requestAnimationFrame(this.loop);
  };

  // ---- Kacheln laden ----
  private wantTiles(z: number, margin = 0.15): Array<[number, number]> {
    const W = this.cv.clientWidth / this.ppm, H = this.cv.clientHeight / this.ppm;
    const s = TILE_M[z];
    const x0 = Math.floor((this.cx - W / 2 * (1 + margin)) / s), x1 = Math.floor((this.cx + W / 2 * (1 + margin)) / s);
    const y0 = Math.floor((this.cy - H / 2 * (1 + margin)) / s), y1 = Math.floor((this.cy + H / 2 * (1 + margin)) / s);
    const out: Array<[number, number]> = [];
    for (let ty = y0; ty <= y1; ty++) for (let tx = x0; tx <= x1; tx++) out.push([tx, ty]);
    out.sort((a, b) => Math.hypot((a[0] + 0.5) * s - this.cx, (a[1] + 0.5) * s - this.cy) - Math.hypot((b[0] + 0.5) * s - this.cx, (b[1] + 0.5) * s - this.cy));
    return out.slice(0, 40);
  }

  private fetchMissing(z: number, want: Array<[number, number]>): void {
    for (const [tx, ty] of want) {
      if (this.inflight >= 4) return;
      const k = `${z}:${tx}:${ty}`;
      if (this.tiles.has(k)) continue;
      this.tiles.set(k, 'loading');
      this.inflight++;
      const s = TILE_M[z];
      void this.src
        .tile(z, [tx * s, ty * s, (tx + 1) * s, (ty + 1) * s])
        .then((t) => this.tiles.set(k, mkLoaded(t)))
        .catch(() => this.tiles.set(k, 'error'))
        .finally(() => {
          this.inflight--;
          this.invalidate();
        });
    }
    // Speicher begrenzen: weit entfernte Kacheln vergessen
    if (this.tiles.size > 160) {
      for (const k of [...this.tiles.keys()].slice(0, 60)) this.tiles.delete(k);
    }
  }

  private loadedAt(z: number, tx: number, ty: number): Loaded | null {
    const t = this.tiles.get(`${z}:${tx}:${ty}`);
    return t && typeof t !== 'string' ? t : null;
  }

  private visibleLoaded(z: number): Loaded[] {
    return this.wantTiles(z, 0).map(([x, y]) => this.loadedAt(z, x, y)).filter((t): t is Loaded => !!t);
  }

  // ---- Zeichnen ----
  private draw(): void {
    const ctx = this.ctx;
    const dpr = window.devicePixelRatio || 1;
    const W = this.cv.clientWidth, H = this.cv.clientHeight, ppm = this.ppm;
    const z = this.zLevel();
    const want = this.wantTiles(z);
    this.fetchMissing(z, want);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = PAPER;
    ctx.fillRect(0, 0, W, H);
    ctx.setTransform(ppm * dpr, 0, 0, ppm * dpr, (W / 2 - this.cx * ppm) * dpr, (H / 2 - this.cy * ppm) * dpr);
    const s = TILE_M[z];
    const visible: Loaded[] = [];
    let missing = 0;
    for (const [tx, ty] of this.wantTiles(z, 0)) {
      const own = this.loadedAt(z, tx, ty);
      ctx.save();
      ctx.beginPath();
      ctx.rect(tx * s, ty * s, s, s);
      ctx.clip();
      if (own) {
        this.drawTile(own, z);
        visible.push(own);
      } else {
        missing++;
        // Platzhalter: groeberes Bild (Stufe z+1 .. 3), falls vorhanden, sonst nur Papier
        for (let zz = z + 1; zz <= 3; zz++) {
          const c = this.loadedAt(zz, Math.floor(((tx + 0.5) * s) / TILE_M[zz]), Math.floor(((ty + 0.5) * s) / TILE_M[zz]));
          if (c) {
            this.drawTile(c, zz);
            break;
          }
        }
      }
      ctx.restore();
    }
    // Hexraster-Overlay (Stufe je Zoom), angelegte Zellen hervorgehoben
    if (this.showHex) this.drawHex(visible);
    this.drawPois(visible, z);
    this.drawRoute();
    this.drawMeetings();
    this.drawPlayer();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.drawScale(W, H);
    this.infoEl.textContent = missing ? 'lädt …' : '';
  }

  private drawTile(L: Loaded, z: number): void {
    const ctx = this.ctx, ppm = this.ppm;
    const lw = (px: number) => px / ppm;
    for (const a of [...L.areas].sort((p, q) => (AREA_STYLE[p.kind]?.z ?? 9) - (AREA_STYLE[q.kind]?.z ?? 9))) {
      if (a.kind === 'river' || a.kind === 'stream') {
        ctx.strokeStyle = '#a9c7d4';
        ctx.lineWidth = lw(a.kind === 'river' ? Math.max(2, 8 * ppm) : Math.max(1, 2 * ppm));
        ctx.lineJoin = 'round';
        ctx.stroke(a.path);
      } else {
        const st = AREA_STYLE[a.kind];
        if (!st) continue;
        ctx.fillStyle = st.fill;
        ctx.fill(a.path);
        if (a.kind === 'water') {
          ctx.strokeStyle = '#a3c2cf';
          ctx.lineWidth = lw(1);
          ctx.stroke(a.path);
        }
      }
    }
    // Strassen: erst alle Raender, dann alle Fuellungen (saubere Kreuzungen)
    const roads = [...L.roads].sort((p, q) => ROAD_ORDER.indexOf(p.cls) - ROAD_ORDER.indexOf(q.cls));
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    for (const pass of [0, 1]) {
      for (const r of roads) {
        const w = ROAD_W[r.cls];
        if (!w) continue;
        const px = Math.max(w[1], w[0] * ppm);
        if (r.cls === 'path') {
          if (pass === 1) continue;
          ctx.setLineDash([lw(4), lw(3)]);
          ctx.strokeStyle = w[3];
          ctx.lineWidth = lw(px);
          ctx.stroke(r.path);
          ctx.setLineDash([]);
          continue;
        }
        ctx.strokeStyle = pass === 0 ? w[3] : w[2];
        ctx.lineWidth = lw(pass === 0 ? px + 1.6 : px);
        ctx.stroke(r.path);
      }
    }
    if (L.tile.buildings.length) {
      ctx.fillStyle = '#d3c7b0';
      ctx.fill(L.bpath);
      ctx.strokeStyle = '#a99d86';
      ctx.lineWidth = lw(0.8);
      ctx.stroke(L.bpath);
    }
    void z;
  }

  private cellMaterialized(id: string): boolean {
    return this.mset.has(id);
  }

  private drawHex(tiles: Loaded[]): void {
    const ctx = this.ctx, ppm = this.ppm;
    const seen = new Set<string>();
    for (const L of tiles) {
      for (const c of L.cellPaths) {
        if (seen.has(c.id)) continue;
        seen.add(c.id);
        const m = this.cellMaterialized(c.id);
        const sel = this.selected?.pick.kind === 'cell' && this.selected.pick.id === c.id;
        if (m) {
          ctx.fillStyle = 'rgba(217,166,90,0.26)';
          ctx.fill(c.path);
        }
        if (c.id === this.hover || sel) {
          ctx.fillStyle = sel ? 'rgba(80,120,160,0.22)' : 'rgba(80,120,160,0.12)';
          ctx.fill(c.path);
        }
        ctx.strokeStyle = m ? 'rgba(170,110,40,0.9)' : 'rgba(120,100,70,0.35)';
        ctx.lineWidth = (m || sel ? 2 : 1) / ppm;
        ctx.stroke(c.path);
      }
    }
    // gewaehltes Gebaeude
    const sp = this.selected?.pick;
    if (sp?.kind === 'building') {
      const p = new Path2D();
      const u = this.findBuildingU(sp.b);
      p.moveTo(sp.b.p[0] * u, sp.b.p[1] * u);
      for (let i = 2; i < sp.b.p.length; i += 2) p.lineTo(sp.b.p[i] * u, sp.b.p[i + 1] * u);
      p.closePath();
      ctx.fillStyle = 'rgba(80,120,160,0.35)';
      ctx.fill(p);
      ctx.strokeStyle = '#3f6f95';
      ctx.lineWidth = 2 / ppm;
      ctx.stroke(p);
    }
  }

  private findBuildingU(b: OvBuilding): number {
    for (const t of this.tiles.values()) if (typeof t !== 'string' && t.tile.buildings.includes(b)) return t.tile.u;
    return 1;
  }

  private drawPois(tiles: Loaded[], z: number): void {
    const ctx = this.ctx, ppm = this.ppm;
    ctx.save();
    const dpr = window.devicePixelRatio || 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const W = this.cv.clientWidth, H = this.cv.clientHeight;
    const seen = new Set<string>();
    const r = z <= 1 ? 7 : 5;
    ctx.font = `600 ${r + 3}px system-ui, sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (const L of tiles) {
      for (const p of L.tile.pois) {
        if (seen.has(p.id)) continue;
        seen.add(p.id);
        const sx = W / 2 + (p.x - this.cx) * ppm, sy = H / 2 + (p.y - this.cy) * ppm;
        if (sx < -10 || sy < -10 || sx > W + 10 || sy > H + 10) continue;
        const st = poiStyle(p.t);
        if (st.ch === '•' && (ppm < 4 || p.t.startsWith('entrance'))) continue; // unwichtige Orte erst beim Hineinzoomen
        ctx.beginPath();
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
        ctx.fillStyle = st.color;
        ctx.fill();
        ctx.strokeStyle = '#fffdf6';
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.fillStyle = '#fffdf6';
        ctx.fillText(st.ch, sx, sy + 0.5);
      }
    }
    ctx.restore();
  }

  /** Vereinbarte Treffpunkte mit Kontakten (#98): kommen aus state.meetings. */
  setMeetings(list: { m: [number, number]; label: string }[]): void {
    this.meetMarks = list;
    this.dirty = true;
  }

  private drawMeetings(): void {
    if (!this.meetMarks.length) return;
    const ctx = this.ctx, ppm = this.ppm, dpr = window.devicePixelRatio || 1;
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = '600 11px system-ui';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    for (const k of this.meetMarks) {
      const x = this.cv.clientWidth / 2 + (k.m[0] - this.cx) * ppm, y = this.cv.clientHeight / 2 + (k.m[1] - this.cy) * ppm;
      ctx.fillStyle = '#2f7d4f';
      ctx.strokeStyle = '#fffdf6';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(x, y, 7, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = '#1e4d31';
      ctx.fillText(`Treffpunkt: ${k.label}`, x + 11, y);
    }
    ctx.restore();
  }

  /** Fahrroute (Vorschau oder laufende Fahrt) und Fahrzeugmarke. */
  private drawRoute(): void {
    const r = this.route;
    const ctx = this.ctx, ppm = this.ppm;
    if (r && r.length > 1) {
      ctx.save();
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.strokeStyle = 'rgba(198,98,24,0.85)';
      ctx.lineWidth = 4 / ppm;
      ctx.setLineDash([10 / ppm, 6 / ppm]);
      ctx.beginPath();
      ctx.moveTo(r[0][0], r[0][1]);
      for (let i = 1; i < r.length; i++) ctx.lineTo(r[i][0], r[i][1]);
      ctx.stroke();
      ctx.restore();
    }
    const c = this.car;
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.translate(this.cv.clientWidth / 2 + (c.x - this.cx) * ppm, this.cv.clientHeight / 2 + (c.y - this.cy) * ppm);
    ctx.rotate((c.a * Math.PI) / 180);
    ctx.fillStyle = '#c66218';
    ctx.strokeStyle = '#fffdf6';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(0, -11);
    ctx.lineTo(7, 8);
    ctx.lineTo(0, 4);
    ctx.lineTo(-7, 8);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  private drawPlayer(): void {
    const p = this.st?.player;
    if (!p) return;
    const ctx = this.ctx, ppm = this.ppm;
    const dpr = window.devicePixelRatio || 1;
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const sx = this.cv.clientWidth / 2 + (p.x - this.cx) * ppm, sy = this.cv.clientHeight / 2 + (p.y - this.cy) * ppm;
    ctx.beginPath();
    ctx.arc(sx, sy, 9, 0, Math.PI * 2);
    ctx.strokeStyle = '#0a8fa8';
    ctx.lineWidth = 3;
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(sx, sy, 3.5, 0, Math.PI * 2);
    ctx.fillStyle = '#0a8fa8';
    ctx.fill();
    ctx.restore();
  }

  private drawScale(W: number, H: number): void {
    const ctx = this.ctx;
    const steps = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000];
    const m = steps.find((q) => q * this.ppm >= 80) ?? 20000;
    const px = m * this.ppm;
    ctx.strokeStyle = '#5a5040';
    ctx.fillStyle = '#5a5040';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(14, H - 18);
    ctx.lineTo(14 + px, H - 18);
    ctx.moveTo(14, H - 23);
    ctx.lineTo(14, H - 13);
    ctx.moveTo(14 + px, H - 23);
    ctx.lineTo(14 + px, H - 13);
    ctx.stroke();
    ctx.font = '12px system-ui, sans-serif';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'bottom';
    ctx.fillText(fmtDist(m), 14, H - 26);
    void W;
  }

  // ---- Auswahl ----
  private pick(px: number, py: number): Pick | null {
    const z = this.zLevel();
    const [wx, wy] = this.toWorld(px, py);
    const tiles = this.visibleLoaded(z);
    let best: { p: OvPoi; d: number } | null = null;
    for (const L of tiles) {
      for (const p of L.tile.pois) {
        if (poiStyle(p.t).ch === '•' && (this.ppm < 4 || p.t.startsWith('entrance'))) continue;
        const d = Math.hypot((p.x - wx) * this.ppm, (p.y - wy) * this.ppm);
        if (d < 11 && (!best || d < best.d)) best = { p, d };
      }
    }
    if (best) return { kind: 'poi', poi: best.p };
    for (const L of tiles) {
      for (const b of L.tile.buildings) {
        if (inPoly(b.p, L.tile.u, wx, wy)) return { kind: 'building', b };
      }
    }
    for (const L of tiles) {
      for (const c of L.cellPaths) {
        if (inPoly(c.pts, 1, wx, wy)) return { kind: 'cell', id: c.id, res: L.tile.res };
      }
    }
    return null;
  }

  private async onClick(px: number, py: number): Promise<void> {
    const pk = this.pick(px, py);
    if (!pk) {
      this.selected = null;
      this.card.classList.add('hidden');
      this.invalidate();
      return;
    }
    // POIs im Gebaeude: das Gebaeude ist der Ort (POI-IDs von Gebaeuden sind Gebaeude-IDs)
    this.selected = { pick: pk };
    this.invalidate();
    this.renderCard('lädt …');
    try {
      const info =
        pk.kind === 'cell' ? await this.src.cell(pk.id) : pk.kind === 'building' ? await this.src.building(pk.b.id)
          : pk.poi.b ? await this.src.building(pk.poi.b) // POI in einem Gebaeude (#86): das Gebaeude ist der Ort
          // POI ohne Gebaeude (Knoten oder Flaeche, z. B. PV-Feld): Anlegen ueber den POI selbst
          : ({ id: pk.poi.id, type: pk.poi.t, center: [pk.poi.x, pk.poi.y], dist_m: this.distTo(pk.poi.x, pk.poi.y), standalone: true } as OvInfo);
      if (this.selected?.pick !== pk) return;
      this.selected.info = info;
      this.renderCard();
    } catch (e) {
      this.renderCard(`Keine Info (${(e as Error).message})`);
    }
  }

  private distTo(x: number, y: number): number {
    const p = this.st?.player;
    return p ? Math.hypot(p.x - x, p.y - y) : 0;
  }

  private renderCard(msg?: string): void {
    const c = this.card;
    c.classList.remove('hidden');
    c.textContent = '';
    const sel = this.selected;
    if (!sel) return;
    const h = document.createElement('h3');
    const info = sel.info;
    const pk = sel.pick;
    if (pk.kind === 'cell') h.textContent = `Hexfeld (Stufe ${pk.res})${info ? ` – ${label(info.type)}` : ''}`;
    else if (pk.kind === 'building') h.textContent = info ? label(info.type) : 'Gebäude';
    else h.textContent = poiStyle(pk.poi.t).name;
    c.append(h);
    if (msg || !info) {
      const p = document.createElement('p');
      p.textContent = msg ?? '';
      c.append(p);
      return;
    }
    const rows: string[] = [`Entfernung: ${fmtDist(info.dist_m)}`];
    const mat = info.materialized ?? (info.materialized_count ? info.materialized_count > 0 : false);
    if (pk.kind === 'cell' && (info.res ?? pk.res) !== 10) rows.push(`Angelegt: ${info.materialized_count ?? 0} von ${info.children_total ?? '?'} Feldern`);
    else rows.push(`Angelegt: ${mat ? 'ja' : 'nein'}`);
    if (info.area_m2) rows.push(`Grundfläche: ${Math.round(info.area_m2)} m²`);
    if (info.counts) rows.push(`${info.counts.buildings} Gebäude, ${info.counts.roads} Wege`);
    for (const r of rows) {
      const p = document.createElement('p');
      p.textContent = r;
      c.append(p);
    }
    const acts = document.createElement('div');
    acts.className = 'ovacts';
    const res = pk.kind === 'cell' ? info.res ?? pk.res : 10;
    const target = pk.kind === 'cell' ? (res === 10 ? { cell: info.id } : null) : { place: info.id };
    const mk = (txt: string, fn: () => void, off = false, title = '') => {
      const b = document.createElement('button');
      b.className = 'btn primary';
      b.textContent = txt;
      b.disabled = off;
      b.title = title;
      b.addEventListener('click', fn);
      acts.append(b);
    };
    if (pk.kind === 'cell' && res !== 10) {
      mk('Hineinzoomen', () => {
        this.centerOn(info.center[0], info.center[1]);
        this.ppm = Math.max(this.ppm, this.cv.clientWidth / 450);
        this.invalidate();
      });
    } else {
      mk('Anlegen', () => void this.doMaterialize(pk, info), mat, mat ? 'schon angelegt' : 'Detail dieses Ortes erzeugen');
    }
    if (target) mk('Hinreisen', () => void this.doPlan(target), false, 'Reiseplan mit Dauer und Kosten');
    if (target && this.hooks.drive?.active()) {
      mk('Fahren', () => void this.doDrivePlan(target), false, 'Mit dem Fahrzeug hinfahren: Straße, Gelände oder gemischt');
    }
    c.append(acts);
    const out = document.createElement('div');
    out.className = 'ovout';
    c.append(out);
    this.out = out;
  }

  private out: HTMLElement | null = null;
  private say(t: string): void {
    if (this.out) this.out.textContent = t;
  }

  private async doMaterialize(pk: Pick, info: OvInfo): Promise<void> {
    this.say('Wird angelegt …');
    try {
      await this.src.materialize(pk.kind === 'cell' ? { cells: [info.id] } : info.standalone ? { poi: info.id } : { building: info.id });
      await this.refreshState();
      this.hooks.onMaterialized();
      if (this.selected) {
        const again = pk.kind === 'cell' ? await this.src.cell(info.id)
          : info.standalone ? { ...info, materialized: true } : await this.src.building(info.id);
        this.selected.info = again;
        this.renderCard();
        this.say('Angelegt.');
      }
    } catch (e) {
      this.say(`Anlegen fehlgeschlagen: ${(e as Error).message}`);
    }
  }

  private async doPlan(target: { place?: string; cell?: string }): Promise<void> {
    this.say('Plane Route …');
    let plan: TravelPlan;
    try {
      plan = await this.src.plan(target);
    } catch (e) {
      this.say(e instanceof NotAvailable ? 'Reisen: noch nicht verfügbar' : `Reiseplan fehlgeschlagen: ${(e as Error).message}`);
      return;
    }
    const out = this.out;
    if (!out) return;
    out.textContent = '';
    if (plan.available === false) {
      out.textContent = `Reisen nicht möglich: ${plan.reason ?? 'nicht verfügbar'}`;
      return;
    }
    for (const m of Object.values(plan.modes ?? {})) {
      const row = document.createElement('div');
      row.className = 'ovmode';
      const t = document.createElement('span');
      const costs = m.costs ? ` · Durst −${Math.round((m.costs.thirst ?? 0) * 100)} %, Hunger −${Math.round((m.costs.hunger ?? 0) * 100)} %${m.costs.fuel_l ? `, ${m.costs.fuel_l.toFixed(1)} l` : ''}` : '';
      t.textContent = m.available
        ? `${MODE_LABEL[m.mode] ?? m.mode}: ${fmtMin(m.minutes ?? 0)}, ${fmtDist(m.distance_m ?? 0)}${costs}${m.mode === plan.recommended ? ' (empfohlen)' : ''}`
        : `${MODE_LABEL[m.mode] ?? m.mode}: ${m.reason ?? 'nicht möglich'}`;
      row.append(t);
      if (m.available) {
        const b = document.createElement('button');
        b.className = 'btn';
        b.textContent = 'Los';
        b.addEventListener('click', () => void this.doGo(target, m.mode));
        row.append(b);
      }
      out.append(row);
    }
  }

  // ---- Fahren (#97) ----
  private async doDrivePlan(target: { place?: string; cell?: string }): Promise<void> {
    const drive = this.hooks.drive;
    const out = this.out;
    if (!drive || !out) return;
    this.say('Plane Fahrt …');
    let plan: DrivePlan;
    try {
      plan = await drive.plan(target, this.driveMode);
    } catch (e) {
      this.say(`Fahrplan fehlgeschlagen: ${(e as Error).message}`);
      return;
    }
    const show = (): void => {
      out.textContent = '';
      if (!plan.available) {
        out.textContent = `Fahren nicht möglich: ${plan.reason ?? 'nicht verfügbar'}`;
        return;
      }
      const tg = document.createElement('div');
      tg.className = 'ovmode ovtoggle';
      for (const m of DRIVE_MODES) {
        const b = document.createElement('button');
        b.className = `btn${m.id === this.driveMode ? ' on' : ''}`;
        b.textContent = m.label;
        b.title = m.hint;
        b.addEventListener('click', () => {
          this.driveMode = m.id;
          show();
        });
        tg.append(b);
      }
      out.append(tg);
      const mp: DriveModePlan | undefined = plan.modes[this.driveMode];
      this.route = mp?.polyline_m ?? null;
      this.invalidate();
      const info = document.createElement('div');
      if (!mp) info.textContent = 'Kein Plan für diesen Modus';
      else if (!mp.available) info.textContent = `${mp.label}: ${mp.reason ?? 'nicht möglich'}`;
      else {
        const f = mp.fuel;
        const parts = [
          `${fmtMinutes(mp.minutes ?? 0)}, ${fmtMeters(mp.distance_m ?? 0)}`,
          f ? `Verbrauch ${f.need.toFixed(1)} ${f.unit === 'l' ? 'l' : 'kWh'} (Vorrat ${f.have.toFixed(f.unit === 'l' ? 0 : 1)})` : '',
          `Lärm: ${mp.noise ?? '?'}`,
          mp.stuck_p ? `Festfahren: ${Math.round(mp.stuck_p * 100)} %` : '',
        ].filter(Boolean);
        info.textContent = parts.join(' · ');
        for (const w of mp.warnings ?? []) {
          const p = document.createElement('div');
          p.textContent = `⚠ ${w}`;
          info.append(p);
        }
      }
      out.append(info);
      if (plan.ready === false) {
        const p = document.createElement('div');
        p.textContent = `Noch nicht startklar: ${plan.ready_reason ?? ''}`;
        out.append(p);
      }
      if (mp?.available && plan.ready !== false) {
        const go = document.createElement('button');
        go.className = 'btn';
        go.textContent = 'Losfahren';
        go.addEventListener('click', () => void this.doDriveGo(target, this.driveMode));
        out.append(go);
      }
    };
    show();
  }

  private async doDriveGo(target: { place?: string; cell?: string }, mode: DriveMode): Promise<void> {
    const drive = this.hooks.drive;
    if (!drive) return;
    this.say('Unterwegs …');
    try {
      const r = await drive.go(target, mode);
      if (!r.ok) {
        this.say(`Fahrt nicht möglich: ${r.reason ?? ''}`);
        return;
      }
      const pts = r.result?.polyline_m ?? [];
      this.route = pts.length > 1 ? pts : null;
      const ms = Math.max(2500, Math.min(7000, (r.result?.distance_m ?? 1000) * 2));
      await animateRoute(pts, ms, (x, y, a) => {
        this.car = { x, y, a };
        this.cx = x; // Kamera folgt dem Fahrzeug
        this.cy = y;
        this.invalidate();
      });
      this.car = null;
      this.route = null;
      if (this.hooks.onDriven) this.hooks.onDriven(r as unknown as TravelGo);
      else this.hooks.onTravelled(r as unknown as TravelGo);
      this.close();
    } catch (e) {
      this.say(`Fahrt fehlgeschlagen: ${(e as Error).message}`);
    }
  }

  private async doGo(target: { place?: string; cell?: string }, mode: string): Promise<void> {
    this.say('Unterwegs …');
    try {
      const r = await this.src.go(target, mode);
      if (!r.ok) {
        this.say(`Reise nicht möglich: ${r.reason ?? ''}`);
        return;
      }
      this.hooks.onTravelled(r);
      this.close();
    } catch (e) {
      this.say(e instanceof NotAvailable ? 'Reisen: noch nicht verfügbar' : `Reise fehlgeschlagen: ${(e as Error).message}`);
    }
  }
}
