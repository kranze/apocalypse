// Bauen und Graben (#99): Bauplan-Liste mit Materialbedarf, Geister-Vorschau am Zeiger (gruen/rot nach
// Kollisionspruefung des Servers, drehbar), Grab-Modus fuer Gelaende (Spaten, Bagger), Darstellung des
// veraenderten Bodens (Grube, Graben, Grab, Massengrab, Erdwall, Teich) und der Bauten (prozedurale
// Platzhalter, siehe art/ASSETLIST.md). Reine Darstellung: Der Server (POST /api/build/*) prueft, rechnet
// und bucht; hier wird nichts berechnet. Siehe docs/CLIENT_API.md, Abschnitt "Bauen und Graben".
import Phaser from 'phaser';
import type { GameEvent, State, WorldObject } from './api';
import type { WorldScene } from './scene';

const TILE_W = 8; // Weltpixel je Kachel (wie scene.ts)
const TILE_M = 0.25;

export interface BuildMat { item: string; name: string; need: number; have: number }
export interface BuildPlan {
  id: string; name: string; w: number; h: number; mats: BuildMat[]; tools: Array<{ item: string; name: string; have: boolean }>;
  minutes: number; people: number; blocks: boolean; info: string; ground: string; fn: string; affordable: boolean;
}
export interface StructView {
  id: string; type: string; name: string; x: number; y: number; w: number; h: number; rot: number; blocks: boolean; open: boolean;
  fill_l?: number; capacity_l?: number; store?: Record<string, number>; uses?: number;
}
export interface GraveView { id: string; kind: string; x: number; y: number; w: number; h: number; slots: number; bodies: string[]; closed: boolean; free: number }
export interface TerrainView {
  cell: string; g: Array<[number, number, number, number, number]>; b: StructView[]; graves: GraveView[]; pool_m3?: number; codes: Record<string, number>;
}
export interface DigKind { name: string; depth_m: number; min_side: number; min_area: number; max_area: number; max_side?: number }
export interface BuildStatus {
  available: boolean; reason?: string; cell?: string; plans: BuildPlan[]; terrain: TerrainView | null; helpers: number;
  dig: { hand_m3_h: number; tool: boolean; machine: { id: string; type: string; m3_h: number; l_h: number; kinds: string[] } | null; kinds: Record<string, DigKind> };
  effects: { greenhouse: boolean; season_days: number; frost_protect_c: number; water_storage_l: number; animal_housing: Record<string, number> };
}
export interface BuildCheck { ok: boolean; reason: string | null; rect?: number[] | null; m3?: number; minutes?: number; fuel_l?: number; machine?: { id: string; type: string } | null }
export interface BuildResult {
  ok: boolean; reason?: string | null; narration?: string | null; events?: GameEvent[]; state?: State; build?: BuildStatus;
  result?: Record<string, unknown>;
}

async function jreq<T>(url: string, body?: unknown): Promise<T> {
  const r = await fetch(url, body === undefined ? undefined : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const t = await r.text();
  if (t.trimStart().startsWith('<')) throw new Error(`HTTP ${r.status}`);
  const j = JSON.parse(t) as T & { error?: string };
  if (!r.ok) throw new Error(j.error ?? `HTTP ${r.status}`);
  return j;
}

export const buildApi = {
  status: () => jreq<BuildStatus>('/api/build'),
  check: (b: Record<string, unknown>) => jreq<BuildCheck>('/api/build/check', b),
  place: (plan: string, x: number, y: number, rot: number) => jreq<BuildResult>('/api/build/place', { plan, x, y, rot }),
  demolish: (id: string) => jreq<BuildResult>('/api/build/demolish', { id }),
  dig: (kind: string, rect: number[], machine: boolean) => jreq<BuildResult>('/api/build/dig', { kind, rect, machine }),
  fill: (rect: number[], machine: boolean) => jreq<BuildResult>('/api/build/fill', { rect, machine }),
  bury: (corpse: string, id?: string) => jreq<BuildResult>('/api/build/bury', { corpse, id }),
  act: (what: string, id: string, extra: Record<string, unknown> = {}) => jreq<BuildResult>('/api/build/act', { what, id, ...extra }),
};

const fmtMin = (m: number): string => (m < 1 ? '< 1 min' : m < 60 ? `${Math.round(m)} min` : `${(m / 60).toFixed(1).replace('.', ',')} h`);

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

// ---- Darstellung ----------------------------------------------------------------------------------------

const GROUND_STYLE: Record<string, { fill: number; edge: number; a: number }> = {
  pit: { fill: 0x3b2a1a, edge: 0x1d140b, a: 0.92 },
  trench: { fill: 0x2e2114, edge: 0x140d07, a: 0.95 },
  grave: { fill: 0x2a1d12, edge: 0x120b05, a: 0.95 },
  mass_grave: { fill: 0x241810, edge: 0x0e0804, a: 0.96 },
  wall: { fill: 0x8a6b45, edge: 0x5f4629, a: 0.95 },
  pond: { fill: 0x3f7f9e, edge: 0x25566d, a: 0.9 },
  mound: { fill: 0x7a5c3a, edge: 0x55401f, a: 0.9 },
};

/** Zeichnet das Gelaende-Diff und die Bauten einer Zelle in eine Phaser-Graphics (Platzhalter ohne Bilddateien). */
export class BuildLayer {
  readonly g: Phaser.GameObjects.Graphics;
  private names: Record<number, string> = {};

  constructor(scene: Phaser.Scene) {
    this.g = scene.add.graphics().setDepth(5.6);
  }

  draw(t: TerrainView | null): void {
    const g = this.g.clear();
    if (!t) return;
    this.names = Object.fromEntries(Object.entries(t.codes).map(([k, v]) => [v, k]));
    for (const [x, y, w, h, code] of t.g) {
      const st = GROUND_STYLE[this.names[code] ?? 'pit'];
      g.fillStyle(st.fill, st.a).fillRect(x * TILE_W, y * TILE_W, w * TILE_W, h * TILE_W);
      g.lineStyle(1.2, st.edge, 0.9).strokeRect(x * TILE_W, y * TILE_W, w * TILE_W, h * TILE_W);
      if (this.names[code] === 'pond') {
        g.lineStyle(1, 0xcfe9f5, 0.5).strokeEllipse((x + w / 2) * TILE_W, (y + h / 2) * TILE_W, w * TILE_W * 0.6, h * TILE_W * 0.5);
      }
    }
    for (const gr of t.graves) {
      const cx = (gr.x + gr.w / 2) * TILE_W, cy = (gr.y + gr.h / 2) * TILE_W;
      if (gr.closed) g.lineStyle(1.5, 0xe9dcc2, 0.9).lineBetween(cx, cy - gr.h * 2, cx, cy + gr.h * 2).lineBetween(cx - gr.w * 1.5, cy - gr.h, cx + gr.w * 1.5, cy - gr.h);
    }
    for (const b of t.b) this.struct(g, b);
  }

  private struct(g: Phaser.GameObjects.Graphics, b: StructView): void {
    const x = b.x * TILE_W, y = b.y * TILE_W, w = b.w * TILE_W, h = b.h * TILE_W;
    const wood = 0x9c7048, dark = 0x5e4126;
    switch (b.type) {
      case 'greenhouse':
        g.fillStyle(0xbfe3ea, 0.45).fillRect(x, y, w, h);
        g.lineStyle(2, 0xeaf6f8, 0.95).strokeRect(x, y, w, h);
        g.lineStyle(1, 0xeaf6f8, 0.8);
        for (let i = 1; i < 4; i++) g.lineBetween(x + (w * i) / 4, y, x + (w * i) / 4, y + h);
        break;
      case 'raised_bed':
        g.fillStyle(0x5a3d22, 1).fillRect(x, y, w, h);
        g.lineStyle(3, wood, 1).strokeRect(x, y, w, h);
        g.lineStyle(1, 0x3b2814, 0.8);
        for (let i = 1; i < 4; i++) g.lineBetween(x + 4, y + (h * i) / 4, x + w - 4, y + (h * i) / 4);
        break;
      case 'fence':
        g.fillStyle(wood, 1).fillRect(x, y, w, h);
        g.fillStyle(dark, 1);
        for (let i = 0; i <= 4; i++) g.fillRect(x + ((w - 2) * i) / 4, y - 1, 2, h + 2);
        break;
      case 'gate':
        if (b.open) {
          g.lineStyle(2, wood, 0.9).lineBetween(x, y, x, y + (b.w > b.h ? w : h));
          g.lineStyle(1, dark, 0.5).strokeRect(x, y, w, h);
        } else {
          g.fillStyle(0xb98652, 1).fillRect(x, y, w, h);
          g.lineStyle(1.5, dark, 1).strokeRect(x, y, w, h);
        }
        break;
      case 'stable':
      case 'coop':
        g.fillStyle(b.type === 'stable' ? 0x8b4a32 : 0xa8683c, 1).fillRect(x, y, w, h);
        g.lineStyle(2, dark, 1).strokeRect(x, y, w, h).lineBetween(x, y, x + w, y + h).lineBetween(x + w, y, x, y + h);
        break;
      case 'rain_barrel':
      case 'cistern': {
        const r = Math.min(w, h) / 2;
        g.fillStyle(b.type === 'cistern' ? 0x445a66 : 0x35617a, 1).fillCircle(x + w / 2, y + h / 2, r);
        g.lineStyle(2, 0x1c2f3a, 1).strokeCircle(x + w / 2, y + h / 2, r);
        if (b.capacity_l) {
          const f = Math.max(0, Math.min(1, (b.fill_l ?? 0) / b.capacity_l));
          g.fillStyle(0x7cc6ea, 0.85).fillCircle(x + w / 2, y + h / 2, Math.max(1, r * 0.75 * Math.sqrt(f)));
        }
        break;
      }
      case 'compost_toilet':
        g.fillStyle(0x6f8a52, 1).fillRect(x, y, w, h);
        g.lineStyle(2, dark, 1).strokeRect(x, y, w, h);
        g.fillStyle(0x2d3a20, 1).fillRect(x + w * 0.3, y + h * 0.3, w * 0.4, h * 0.4);
        break;
      case 'barricade':
        g.fillStyle(0x7a5a38, 1).fillRect(x, y, w, h);
        g.lineStyle(2, 0x3a2a18, 1).strokeRect(x, y, w, h).lineBetween(x, y, x + w, y + h).lineBetween(x + w, y, x, y + h);
        break;
      case 'wood_store':
        g.fillStyle(0xb98652, 1).fillRect(x, y, w, h);
        g.lineStyle(1.5, dark, 1).strokeRect(x, y, w, h);
        g.fillStyle(0xd9b07a, 1);
        for (let i = 0; i < 4; i++) g.fillCircle(x + (w * (i + 0.5)) / 4, y + h / 2, Math.min(h * 0.28, 6));
        break;
      case 'pond_water': {
        const f = Math.max(0, Math.min(1, (b.fill_l ?? 0) / Math.max(1, b.capacity_l ?? 1)));
        g.fillStyle(0x4f9cc4, 0.25 + 0.6 * f).fillRect(x + 1, y + 1, w - 2, h - 2);
        break;
      }
      default:
        g.fillStyle(0xaaaaaa, 0.8).fillRect(x, y, w, h);
    }
  }

  destroy(): void {
    this.g.destroy();
  }
}

// ---- Bedienung ------------------------------------------------------------------------------------------

type Mode = { kind: 'off' } | { kind: 'build'; plan: BuildPlan } | { kind: 'dig'; dig: string };

export interface BuildHost {
  /** Ergebnis einer Bau-Aktion (Erzaehlung, Ereignisse, neuer Zustand) ins Spiel uebernehmen. */
  onResult(r: BuildResult): void;
  /** Tasten der Szene (WASD) frei geben/sperren, falls noetig. */
  setKeyboard?(on: boolean): void;
}

export class BuildUI {
  readonly root = el('div', 'bldpanel hidden');
  private btn = el('button', 'btn bldbtn', 'Bauen (B)');
  private status: BuildStatus | null = null;
  private mode: Mode = { kind: 'off' };
  private rot = 0;
  private corner: [number, number] | null = null;
  private layer: BuildLayer | null = null;
  private ghost: Phaser.GameObjects.Graphics | null = null;
  private label: Phaser.GameObjects.Text | null = null;
  private lastKey = '';
  private lastCheck: BuildCheck | null = null;
  private seq = 0;
  private busy = false;
  private timer = 0;
  private msgEl = el('p', 'bldmsg');
  private tab: 'build' | 'dig' | 'list' = 'build';
  private machine = true;
  private cellId: string | null = null;

  constructor(private scene: WorldScene, private host: BuildHost, parent: HTMLElement, hudParent: HTMLElement) {
    parent.append(this.root);
    hudParent.append(this.btn);
    this.btn.addEventListener('click', () => this.toggle());
    window.addEventListener('keydown', (e) => {
      if ((e.target as HTMLElement | null)?.matches?.('input, textarea, select')) return;
      if (!document.body.classList.contains('playing') || e.ctrlKey || e.metaKey || e.altKey) return;
      const k = e.key.toLowerCase();
      if (k === 'b') this.toggle();
      else if (k === 'r' && this.mode.kind === 'build') {
        this.rot = this.rot === 0 ? 90 : 0;
        this.lastKey = '';
      } else if (k === 'escape' && this.mode.kind !== 'off') this.setMode({ kind: 'off' });
    });
    this.scene.events.on('update', () => this.tick());
  }

  get active(): boolean {
    return this.mode.kind !== 'off';
  }

  private ensureLayer(): void {
    if (!this.layer) this.layer = new BuildLayer(this.scene);
    if (!this.ghost) {
      this.ghost = this.scene.add.graphics().setDepth(17.6);
      this.label = this.scene.add.text(0, 0, '', { font: '11px system-ui', color: '#fff', backgroundColor: 'rgba(0,0,0,.6)', padding: { x: 3, y: 1 } }).setDepth(17.7).setVisible(false);
    }
  }

  /** Nach jeder Zustandsaenderung: Gelaende/Bauten der aktiven Zelle neu holen und zeichnen. */
  async refresh(): Promise<void> {
    const mine = ++this.seq;
    try {
      const s = await buildApi.status();
      if (mine !== this.seq || !s.available) return;
      this.applyStatus(s);
    } catch {
      /* ohne Bau-API (Einzel-Ausschnitt, Mock) bleibt alles wie es ist */
    }
  }

  /** Die Zelle der Figur hat gewechselt (Szene). */
  cellChanged(): void {
    this.cellId = this.scene.cellId;
    void this.refresh();
  }

  /** Terrain aus dem Zell-Export (state/overlay) uebernehmen, ohne zu fragen. */
  applyTerrain(t: TerrainView | null | undefined): void {
    if (!t) return;
    this.ensureLayer();
    this.layer!.draw(t);
    this.scene.setExtraBlocks(this.blockRects(t));
  }

  private applyStatus(s: BuildStatus): void {
    this.status = s;
    this.cellId = s.cell ?? this.cellId;
    this.ensureLayer();
    this.layer!.draw(s.terrain);
    this.scene.setExtraBlocks(this.blockRects(s.terrain));
    if (!this.root.classList.contains('hidden')) this.render();
  }

  private blockRects(t: TerrainView | null): Array<[number, number, number, number]> {
    if (!t) return [];
    const names = Object.fromEntries(Object.entries(t.codes).map(([k, v]) => [v, k]));
    const out: Array<[number, number, number, number]> = [];
    for (const [x, y, w, h, c] of t.g) if (names[c] !== 'mound') out.push([x, y, w, h]);
    for (const b of t.b) if (b.blocks) out.push([b.x, b.y, b.w, b.h]);
    return out;
  }

  toggle(): void {
    if (this.root.classList.contains('hidden')) this.open();
    else this.close();
  }

  open(): void {
    this.root.classList.remove('hidden');
    this.btn.classList.add('on');
    void this.refresh().then(() => this.render());
    this.render();
  }

  close(): void {
    this.setMode({ kind: 'off' });
    this.root.classList.add('hidden');
    this.btn.classList.remove('on');
  }

  /** Bauwerk angeklickt (Interaktion): Panel mit seinen Funktionen. */
  openStructure(o: WorldObject): void {
    this.root.classList.remove('hidden');
    this.btn.classList.add('on');
    this.tab = 'list';
    void this.refresh().then(() => {
      this.render(o.structure?.id);
    });
  }

  private setMode(m: Mode): void {
    this.mode = m;
    this.corner = null;
    this.lastKey = '';
    this.lastCheck = null;
    this.ghost?.clear();
    this.label?.setVisible(false);
    this.scene.buildTool = m.kind === 'off' ? null : (tx, ty) => this.click(tx, ty);
    if (this.root.classList.contains('hidden')) return;
    this.render();
  }

  private msg(t: string, bad = false): void {
    this.msgEl.textContent = t;
    this.msgEl.className = `bldmsg${bad ? ' bad' : ''}`;
  }

  // ---- Vorschau am Zeiger
  private footprint(tx: number, ty: number): [number, number, number, number] | null {
    const m = this.mode;
    if (m.kind === 'build') {
      const sw = this.rot === 90 ? m.plan.h : m.plan.w, sh = this.rot === 90 ? m.plan.w : m.plan.h;
      return [Math.round(tx - sw / 2), Math.round(ty - sh / 2), sw, sh];
    }
    if (m.kind === 'dig') {
      if (!this.corner) return [tx, ty, 1, 1];
      const x0 = Math.min(this.corner[0], tx), y0 = Math.min(this.corner[1], ty);
      return [x0, y0, Math.abs(tx - this.corner[0]) + 1, Math.abs(ty - this.corner[1]) + 1];
    }
    return null;
  }

  private tick(): void {
    if (this.mode.kind === 'off' || !this.ghost) return;
    const pt = this.scene.pointerTile();
    const g = this.ghost.clear();
    if (!pt) {
      this.label?.setVisible(false);
      return;
    }
    const r = this.footprint(pt[0], pt[1]);
    if (!r) return;
    const key = `${r.join(',')}|${this.rot}|${this.machine}`;
    if (key !== this.lastKey) {
      this.lastKey = key;
      this.lastCheck = null;
      window.clearTimeout(this.timer);
      const mine = key;
      this.timer = window.setTimeout(() => void this.check(r, mine), 90);
    }
    const ok = this.lastCheck?.ok;
    const col = this.lastCheck === null ? 0xffd27a : ok ? 0x7bd65b : 0xe0584f;
    g.fillStyle(col, 0.3).fillRect(r[0] * TILE_W, r[1] * TILE_W, r[2] * TILE_W, r[3] * TILE_W);
    g.lineStyle(1.5, col, 0.95).strokeRect(r[0] * TILE_W, r[1] * TILE_W, r[2] * TILE_W, r[3] * TILE_W);
    const m = this.mode;
    const txt = m.kind === 'build' ? m.plan.name : `${(r[2] * TILE_M).toFixed(1)} × ${(r[3] * TILE_M).toFixed(1)} m`;
    this.label?.setText(txt).setPosition(r[0] * TILE_W, r[1] * TILE_W - 14).setVisible(true);
  }

  private async check(r: [number, number, number, number], key: string): Promise<void> {
    const m = this.mode;
    try {
      const res = m.kind === 'build'
        ? await buildApi.check({ plan: m.plan.id, x: r[0], y: r[1], rot: this.rot })
        : m.kind === 'dig' && this.corner
          ? await buildApi.check({ kind: m.dig, rect: r, machine: this.machine })
          : null;
      if (key !== this.lastKey || !res) return;
      this.lastCheck = res;
      if (res.ok) {
        if (m.kind === 'dig') this.msg(`${res.m3?.toFixed(1)} m³ · ${fmtMin(res.minutes ?? 0)}${res.fuel_l ? ` · ${res.fuel_l.toFixed(1)} l Diesel` : ''}${res.machine ? ' (Maschine)' : ''} - Klick bestätigt`);
        else this.msg('Platz frei - Klick zum Bauen');
      } else this.msg(res.reason ?? 'geht nicht', true);
    } catch (e) {
      this.msg(`Fehler: ${(e as Error).message}`, true);
    }
  }

  // ---- Klick in der Welt
  private click(tx: number, ty: number): boolean {
    const m = this.mode;
    if (m.kind === 'off' || this.busy) return true;
    const r = this.footprint(tx, ty);
    if (!r) return false;
    if (m.kind === 'build') {
      void this.run(() => buildApi.place(m.plan.id, r[0], r[1], this.rot));
      return true;
    }
    if (!this.corner) {
      this.corner = [tx, ty];
      this.lastKey = '';
      this.msg('Zweite Ecke anklicken (Esc bricht ab)');
      return true;
    }
    const rect = [...r];
    this.corner = null;
    this.lastKey = '';
    if (m.dig === 'fill') void this.run(() => buildApi.fill(rect, this.machine));
    else void this.run(() => buildApi.dig(m.dig, rect, this.machine));
    return true;
  }

  private async run(fn: () => Promise<BuildResult>): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    this.msg('…');
    try {
      const r = await fn();
      this.host.onResult(r);
      if (r.build) this.applyStatus(r.build);
      this.msg(r.ok ? 'Erledigt.' : r.reason ?? 'Das geht nicht', !r.ok);
    } catch (e) {
      this.msg(`Fehler: ${(e as Error).message}`, true);
    } finally {
      this.busy = false;
      this.lastKey = '';
      if (!this.root.classList.contains('hidden')) this.render();
    }
  }

  // ---- Panel
  private render(focus?: string): void {
    const r = this.root;
    r.replaceChildren();
    const head = el('div', 'bldhead');
    const x = el('button', 'x', '×');
    x.title = 'Schließen';
    x.addEventListener('click', () => this.close());
    head.append(el('b', undefined, 'Bauen und Graben'), x);
    r.append(head);
    const s = this.status;
    if (!s) return void r.append(el('p', 'bldinfo', 'Lädt …'), this.msgEl);
    if (!s.available) return void r.append(el('p', 'bldinfo', s.reason ?? 'Bauen ist hier nicht verfügbar'));
    const tabs = el('div', 'bldtabs');
    for (const [id, label] of [['build', 'Bauen'], ['dig', 'Graben'], ['list', 'Bauwerke']] as const) {
      const b = el('button', `btn${this.tab === id ? ' primary' : ''}`, label);
      b.addEventListener('click', () => {
        this.tab = id;
        if (id === 'list') this.setMode({ kind: 'off' });
        this.render();
      });
      tabs.append(b);
    }
    r.append(tabs);
    if (this.tab === 'build') this.renderBuild(r, s);
    else if (this.tab === 'dig') this.renderDig(r, s);
    else this.renderList(r, s, focus);
    r.append(this.msgEl);
  }

  private renderBuild(r: HTMLElement, s: BuildStatus): void {
    const sel = this.mode.kind === 'build' ? this.mode.plan.id : null;
    if (s.helpers > 1) r.append(el('p', 'bldinfo', `Mit Helfer: ${s.helpers} Personen packen an.`));
    for (const p of s.plans) {
      const row = el('div', `bldplan${sel === p.id ? ' sel' : ''}${p.affordable ? '' : ' off'}`);
      const top = el('div', 'bldtop');
      top.append(el('b', undefined, p.name), el('span', 'bldmeta', `${(p.w * TILE_M).toFixed(1)} × ${(p.h * TILE_M).toFixed(1)} m · ${fmtMin(p.minutes)}${p.people > 1 ? ` · ${p.people} Personen` : ''}`));
      row.append(top, el('div', 'bldinfo', p.info));
      const mats = el('div', 'bldmats');
      for (const m of p.mats) mats.append(el('span', `chip${m.have >= m.need ? ' good' : ' warn'}`, `${m.need}× ${m.name} (${m.have})`));
      for (const t of p.tools) mats.append(el('span', `chip${t.have ? ' good' : ' bad'}`, t.name));
      row.append(mats);
      row.addEventListener('click', () => {
        this.rot = 0;
        this.ensureLayer();
        this.setMode({ kind: 'build', plan: p });
        this.msg('Platz wählen: Klick baut, R dreht, Esc beendet');
      });
      r.append(row);
    }
  }

  private renderDig(r: HTMLElement, s: BuildStatus): void {
    const d = s.dig;
    const tool = d.machine ? `${d.machine.type === 'excavator' ? 'Bagger' : 'Radlader'} (${d.machine.m3_h} m³/h, ${d.machine.l_h} l/h)` : d.tool ? `Spaten/Schaufel (${d.hand_m3_h.toFixed(2).replace('.', ',')} m³/h)` : 'kein Grabwerkzeug';
    r.append(el('p', 'bldinfo', `Werkzeug: ${tool}. Aushub liegt bereit: ${(s.terrain?.pool_m3 ?? 0).toFixed(1).replace('.', ',')} m³.`));
    if (d.machine) {
      const lab = el('label', 'bldchk');
      const cb = el('input');
      cb.type = 'checkbox';
      cb.checked = this.machine;
      cb.addEventListener('change', () => (this.machine = cb.checked));
      lab.append(cb, document.createTextNode(' Maschine benutzen'));
      r.append(lab);
    }
    const sel = this.mode.kind === 'dig' ? this.mode.dig : null;
    const items: Array<[string, string, string]> = Object.entries(d.kinds).map(([k, v]) => [k, v.name, `${v.depth_m} m tief`]);
    items.push(['fill', 'Zuschütten / einebnen', 'Löcher füllen, Wälle abtragen']);
    for (const [k, name, hint] of items) {
      const row = el('div', `bldplan${sel === k ? ' sel' : ''}`);
      const top = el('div', 'bldtop');
      top.append(el('b', undefined, name), el('span', 'bldmeta', hint));
      row.append(top);
      row.addEventListener('click', () => {
        this.ensureLayer();
        this.setMode({ kind: 'dig', dig: k });
        this.msg('Erste Ecke anklicken, dann die zweite');
      });
      r.append(row);
    }
    const gr = (s.terrain?.graves ?? []).filter((g) => !g.closed);
    if (gr.length) {
      r.append(el('p', 'bldinfo', `Offene Gräber: ${gr.map((g) => `${g.kind === 'mass_grave' ? 'Massengrab' : 'Grab'} ${g.bodies.length}/${g.slots}`).join(', ')}. Tote hinaustragen und dort bestatten (Leichen anklicken).`));
    }
  }

  private renderList(r: HTMLElement, s: BuildStatus, focus?: string): void {
    const bs = s.terrain?.b ?? [];
    if (!bs.length) r.append(el('p', 'bldinfo', 'Hier steht noch nichts.'));
    const ef = s.effects;
    if (ef.greenhouse) r.append(el('p', 'bldinfo', `Gewächshaus: Saison +${ef.season_days} Tage, +${ef.frost_protect_c.toFixed(0)} °C.`));
    for (const b of bs) {
      const row = el('div', `bldplan${focus === b.id ? ' sel' : ''}`);
      const top = el('div', 'bldtop');
      const state = b.type === 'gate' ? (b.open ? 'offen' : 'zu') : b.fill_l !== undefined ? `${b.fill_l.toFixed(0)} / ${(b.capacity_l ?? 0).toFixed(0)} l` : b.uses !== undefined ? `${b.uses} Nutzungen` : '';
      top.append(el('b', undefined, b.name), el('span', 'bldmeta', state));
      row.append(top);
      const acts = el('div', 'bldacts');
      const add = (txt: string, fn: () => Promise<BuildResult>) => {
        const bt = el('button', 'btn', txt);
        bt.addEventListener('click', (e) => {
          e.stopPropagation();
          void this.run(fn);
        });
        acts.append(bt);
      };
      if (b.type === 'gate') add(b.open ? 'Schließen' : 'Öffnen', () => buildApi.act('toggle', b.id));
      if (b.fill_l !== undefined) add('Flaschen füllen (1)', () => buildApi.act('draw', b.id, { qty: 1 }));
      if (b.type === 'compost_toilet') add('Benutzen', () => buildApi.act('use', b.id));
      if (b.type === 'wood_store') {
        add('Brennholz einlagern', () => buildApi.act('stow', b.id, { item: 'firewood', qty: 1 }));
        add('Brennholz holen', () => buildApi.act('fetch', b.id, { item: 'firewood', qty: 1 }));
      }
      if (b.type !== 'pond_water') add('Abreißen', () => buildApi.demolish(b.id));
      row.append(acts);
      r.append(row);
    }
  }
}
