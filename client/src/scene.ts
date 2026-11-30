import Phaser from 'phaser';
import type { Corpse, Pet, Tile, WorldObject } from './api';
import type { AssetIndex } from './assets';
import { Entities } from './entities';
import { buildNav, findPath, nearestClear, nearestReachable, stepMove, type NavMap } from './nav';
import { Props } from './props';
import { Terrain, WORLD_PPM } from './terrain';
import type { World } from './world';

const TILE_W = 8; // Weltpixel pro Kachel
const V_MIN = 8; // sichtbare Meter (Breite) bei maximalem Zoom
const V_MAX = 50; // ... bei minimalem Zoom (Gesamtkarte G darf darueber hinaus)
const ROOF_FADE_V = 16; // unterhalb dieser Sichtbreite (m) verschwinden alle Daecher
const WALK_MS = 1.4; // Gehtempo (m/s)
const RUN_MS = 3; // Laufen mit Shift (m/s)
const STEP_HZ = 3.5; // Schrittwechsel Stand/Gehen
const CLICK_PX = 6; // Bewegung unterhalb dieser Strecke gilt als Klick, nicht als Ziehen
const SCRIPT_MS = 2.2; // Tempo bei vom Sim-Kern angeordneten Wegen (Freitext-Bewegung, m/s)
const SNAP_MAX = 12; // Kacheln: so weit darf der Klick neben dem erreichbaren Ziel liegen (3 m)

/** Meldet dem Sim-Kern (POST /api/move) die Kachel; ok=false -> Figur geht zurueck auf `tile`. */
export type MoveSync = (tile: Tile) => Promise<{ ok: boolean; tile: Tile }>;

export class WorldScene extends Phaser.Scene {
  private terrain!: Terrain;
  private props!: Props;
  private visibleM = 30; // aktuelle Sichtbreite in Metern
  private targetM = 30;
  private anchor = { x: 0, y: 0 }; // Bildschirmpunkt, der beim Zoomen fix bleibt
  private tip = document.getElementById('tip') as HTMLDivElement;
  private overview = false;
  private lastTip = '';

  // Spielfigur (Kachel-Koordinaten, Mittelpunkt der 2x2-Figur)
  private nav!: NavMap;
  private fx = 0;
  private fy = 0;
  private path: Array<[number, number]> = []; // Wegpunkte (Mittelpunkte), naechster zuerst
  private heading = 0; // Zielwinkel (rad, 0 = Norden)
  private shown = 0; // angezeigter Winkel
  private stepPhase = 0;
  private following = true; // Kamera folgt der Figur
  private downAt = { x: 0, y: 0 };
  private dragged = false;
  private keys!: Record<string, Phaser.Input.Keyboard.Key>;
  private marker!: Phaser.GameObjects.Graphics;
  private debugPath!: Phaser.GameObjects.Graphics;
  private showPath = false;
  private hint = document.createElement('div');
  private hintTimer = 0;
  private entities!: Entities;

  // Klickbare Objekte (#73): Liste vom Server, Hover/Klick wird hier aufgeloest
  private objects: WorldObject[] = [];
  private hover: WorldObject | null = null;
  private hoverG!: Phaser.GameObjects.Graphics;
  private onObject: ((o: WorldObject, x: number, y: number) => void) | null = null;
  private arrive: (() => void) | null = null; // Rueckruf, sobald die Figur am Objekt angekommen ist
  private useLabel: string | null = null; // "Benutzen mit"-Modus: Name des Gegenstands
  /** Klick auf den Boden (z. B. "Benutzen mit"-Modus beenden). */
  onGround: (() => void) | null = null;

  // Sim-Kern-Sync
  private sync: MoveSync | null = null;
  private syncBusy = false;
  private syncKey = ''; // Knoten (Raum), den der Server zuletzt kennt
  private syncTile: Tile = [0, 0]; // Kachel, die der Server zuletzt kennt
  private curKey = 'out';
  private scripted = false; // Weg wurde vom Sim-Kern angeordnet (kein Rueckmelden)

  constructor(private world: World, private assets: AssetIndex) {
    super('world');
  }

  create(): void {
    if (import.meta.env.DEV) (window as unknown as { __scene: WorldScene }).__scene = this; // Debug-Hook
    this.terrain = new Terrain(this, this.world, this.assets);
    this.props = new Props(this, this.world, this.assets);
    this.entities = new Entities(this, this.assets);
    this.nav = buildNav(this.world.json);
    this.fx = this.world.json.player_start[0] + 1;
    this.fy = this.world.json.player_start[1] + 1;
    this.marker = this.add.graphics().setDepth(18);
    this.debugPath = this.add.graphics().setDepth(18);
    this.hoverG = this.add.graphics().setDepth(17.5);
    this.keys = this.input.keyboard!.addKeys('W,A,S,D,UP,DOWN,LEFT,RIGHT,SHIFT') as Record<string, Phaser.Input.Keyboard.Key>;
    Object.assign(this.hint.style, {
      position: 'fixed', left: '50%', bottom: '24px', transform: 'translateX(-50%)', background: 'rgba(10,10,14,.85)',
      border: '1px solid #555', padding: '5px 10px', borderRadius: '4px', pointerEvents: 'none', zIndex: '6', display: 'none',
    });
    document.body.appendChild(this.hint);
    const cam = this.cameras.main;
    this.gotoStart();
    this.anchor = { x: cam.width / 2, y: cam.height / 2 };

    this.input.on('wheel', (p: Phaser.Input.Pointer, _o: unknown, _dx: number, dy: number) => {
      const k = dy < 0 ? 1 / 1.2 : 1.2;
      const max = this.overview ? Math.max(V_MAX, this.targetM) : V_MAX;
      this.targetM = Phaser.Math.Clamp(this.targetM * k, V_MIN, max);
      if (this.targetM <= V_MAX) this.overview = false;
      this.anchor = { x: p.x, y: p.y };
    });
    const onCanvas = (p: Phaser.Input.Pointer) => (p.event as Event | undefined)?.target === this.game.canvas;
    this.input.on('pointerdown', (p: Phaser.Input.Pointer) => {
      if (!onCanvas(p)) return this.cancelPress();
      this.ignoreDrag = false;
      this.downAt = { x: p.x, y: p.y };
      this.dragged = false;
    });
    this.input.on('pointermove', (p: Phaser.Input.Pointer) => {
      if (!p.isDown || this.ignoreDrag) return;
      if (!this.dragged && Math.hypot(p.x - this.downAt.x, p.y - this.downAt.y) > CLICK_PX) this.dragged = true;
      if (this.dragged) {
        this.following = false; // Ziehen entkoppelt die Kamera, H zentriert wieder
        cam.scrollX -= (p.x - p.prevPosition.x) / cam.zoom;
        cam.scrollY -= (p.y - p.prevPosition.y) / cam.zoom;
      }
    });
    this.input.on('pointerup', (p: Phaser.Input.Pointer) => {
      if (this.dragged || p.button !== 0 || this.ignoreDrag || !onCanvas(p)) return (this.ignoreDrag = false);
      const z = cam.zoom;
      const wx = cam.scrollX + cam.width / 2 + (p.x - cam.width / 2) / z;
      const wy = cam.scrollY + cam.height / 2 + (p.y - cam.height / 2) / z;
      const hit = document.body.classList.contains('playing') ? this.objectAt(wx, wy) : null;
      if (hit && this.onObject) {
        const ev = p.event as MouseEvent;
        return this.onObject(hit, ev.clientX, ev.clientY);
      }
      this.arrive = null;
      this.walkTo(wx / TILE_W, wy / TILE_W);
      this.onGround?.();
    });
    this.input.keyboard!.on('keydown-H', () => this.gotoStart());
    this.input.keyboard!.on('keydown-G', () => this.gotoOverview());
    this.input.keyboard!.on('keydown-P', () => (this.showPath = !this.showPath));
    this.input.keyboard!.on('keydown-T', () => (this.debugTip = !this.debugTip)); // Kachel-Tooltip im Spiel (Debug)
    this.events.once('shutdown', () => this.hint.remove());
    this.game.canvas.addEventListener('mouseleave', () => (this.tip.style.display = 'none'));
    document.getElementById('hud')!.textContent =
      `Klick = hinlaufen, WASD/Pfeile = gehen (Shift = laufen), Mausrad = Zoom, Ziehen = Kamera, H = Figur, G = Gesamtkarte, P = Pfad   |   ${this.assets.source}`;
  }

  private debugTip = false; // im Spielmodus ist der Kachel-Tooltip aus, T schaltet ihn zum Debuggen ein
  private ignoreDrag = false;
  private cancelPress(): void {
    this.ignoreDrag = true; // Druck begann ausserhalb des Canvas (UI-Panel): weder Klick noch Ziehen
  }

  private center(): { x: number; y: number } {
    return { x: this.fx * TILE_W, y: this.fy * TILE_W };
  }

  private gotoStart(): void {
    const c = this.center();
    const cam = this.cameras.main;
    this.overview = false;
    this.following = true;
    this.visibleM = this.targetM = 30;
    this.applyZoom(cam.width / 2, cam.height / 2);
    cam.centerOn(c.x, c.y);
  }

  private gotoOverview(): void {
    const cam = this.cameras.main;
    const m = this.world.n * this.world.tileM;
    this.overview = true;
    this.following = false;
    this.visibleM = this.targetM = Math.max(m, (m * cam.width) / cam.height);
    this.applyZoom(cam.width / 2, cam.height / 2);
    cam.centerOn((this.world.n * TILE_W) / 2, (this.world.n * TILE_W) / 2);
  }

  /** Zoom aus der Sichtbreite (m) setzen; Ankerpunkt (Bildschirm) bleibt an derselben Weltposition. */
  private applyZoom(ax: number, ay: number): void {
    const cam = this.cameras.main;
    const w2s = (sx: number, sy: number) => ({
      x: cam.scrollX + cam.width / 2 + (sx - cam.width / 2) / cam.zoom,
      y: cam.scrollY + cam.height / 2 + (sy - cam.height / 2) / cam.zoom,
    });
    const before = w2s(ax, ay);
    cam.setZoom(cam.width / (this.visibleM * WORLD_PPM));
    const after = w2s(ax, ay);
    cam.scrollX += before.x - after.x;
    cam.scrollY += before.y - after.y;
  }

  /** Klick-zum-Laufen: Zielpunkt in Kachel-Koordinaten (Gleitkomma). */
  private walkTo(tfx: number, tfy: number): void {
    const n = this.nav.n;
    if (tfx < 0 || tfy < 0 || tfx >= n || tfy >= n) return;
    let start: [number, number] | null = [Math.round(this.fx - 1), Math.round(this.fy - 1)];
    if (!this.nav.clear[start[1] * n + start[0]]) start = nearestClear(this.nav, start[0], start[1], 2);
    if (!start) return this.showHint('Figur steckt fest');
    const ta = Math.round(tfx - 1), tb = Math.round(tfy - 1);
    const goal = nearestReachable(this.nav, start, ta, tb, SNAP_MAX);
    const path = goal && findPath(this.nav, start, goal);
    if (!goal || !path) return this.showHint('Dorthin kommt man nicht');
    if (Math.hypot(goal[0] - ta, goal[1] - tb) > 1.5) this.showHint('Naechste erreichbare Stelle');
    this.scripted = false;
    this.path = path.slice(1).map(([x, y]) => [x + 1, y + 1]);
    if (!this.path.length) this.path = [[goal[0] + 1, goal[1] + 1]];
  }

  // ---- Klickbare Objekte (#73) -------------------------------------------------------------

  /** Objektliste vom Server (Behaelter, Tueren, Leichen, Tiere, Hahn) uebernehmen. */
  setObjects(objs: WorldObject[]): void {
    this.objects = objs;
    if (this.hover && !objs.some((o) => o.ref.id === this.hover!.ref.id)) this.hover = null;
  }

  /** Klick auf ein Objekt: x/y = Bildschirmposition fuer das Menue. */
  setObjectHandler(h: (o: WorldObject, x: number, y: number) => void): void {
    this.onObject = h;
  }

  /** "Benutzen mit"-Modus (Name des Gegenstands) oder null. */
  setUseMode(label: string | null): void {
    this.useLabel = label;
  }

  /** Trefferflaeche in Kacheln, mindestens 2x2 (50 cm): duenne Tueren/Hahn waeren sonst kaum zu treffen. */
  private box(o: WorldObject): { x: number; y: number; w: number; h: number } | null {
    if (o.ref.kind === 'corpse' || o.ref.kind === 'pet') {
      const b = this.entities.boundsOf(o.ref.id);
      return b ? { x: (b.x - b.w / 2) / TILE_W, y: (b.y - b.h / 2) / TILE_W, w: b.w / TILE_W, h: b.h / TILE_W } : null;
    }
    if (!o.rect) return null;
    const [x, y, w, h] = o.rect;
    const mw = Math.max(w, 2), mh = Math.max(h, 2);
    return { x: x - (mw - w) / 2, y: y - (mh - h) / 2, w: mw, h: mh };
  }

  /** Objekt unter der Weltposition (Weltpixel): Tiere/Leichen zuerst, dann das kleinste Rechteck. */
  private objectAt(wx: number, wy: number): WorldObject | null {
    const id = this.entities.idAt(wx, wy);
    if (id) {
      const o = this.objects.find((q) => q.ref.id === id);
      if (o) return o;
    }
    const tx = wx / TILE_W, ty = wy / TILE_W;
    let best: WorldObject | null = null;
    let area = Infinity;
    for (const o of this.objects) {
      if (o.ref.kind === 'corpse' || o.ref.kind === 'pet') continue;
      const b = this.box(o);
      if (b && tx >= b.x && tx < b.x + b.w && ty >= b.y && ty < b.y + b.h && b.w * b.h < area) {
        best = o;
        area = b.w * b.h;
      }
    }
    return best;
  }

  private drawHover(zoom: number): void {
    const g = this.hoverG.clear();
    const b = this.hover && this.box(this.hover);
    if (!b) return;
    const pad = 0.15;
    const x = (b.x - pad) * TILE_W, y = (b.y - pad) * TILE_W, w = (b.w + 2 * pad) * TILE_W, h = (b.h + 2 * pad) * TILE_W;
    g.fillStyle(0xffd27a, 0.16).fillRoundedRect(x, y, w, h, 3);
    g.lineStyle(1.5 / zoom, 0xffd27a, 0.9).strokeRoundedRect(x, y, w, h, 3);
  }

  /** Zum Objekt laufen (normale Wegfindung + Sim-Kern-Sync), danach `done`. Ohne Kartenposition
   *  (Keller), bei fehlendem Weg oder wenn die Figur schon nah ist, ruft es `done` sofort: der
   *  Sim-Kern laeuft dann selbst hin. */
  walkToObject(o: WorldObject, done: () => void): void {
    const b = this.box(o);
    this.arrive = null;
    if (!b || !o.tile) return done();
    const near = this.fx >= b.x - 2.5 && this.fx <= b.x + b.w + 2.5 && this.fy >= b.y - 2.5 && this.fy <= b.y + b.h + 2.5;
    if (near) return done();
    this.path = [];
    this.walkTo(b.x + b.w / 2, b.y + b.h / 2);
    if (!this.path.length) return done(); // kein Weg gefunden (walkTo zeigt den Hinweis)
    this.arrive = done;
  }

  private checkArrive(): void {
    if (this.arrive && !this.path.length && !this.scripted) {
      const f = this.arrive;
      this.arrive = null;
      f();
    }
  }

  // ---- Anbindung an den Sim-Kern -------------------------------------------------------------

  /** Aktiviert das Rueckmelden (POST /api/move) bei Raumwechsel bzw. Ankunft. */
  enableSync(handler: MoveSync): void {
    this.sync = handler;
  }

  /** Tastatur an/aus (Eingabefeld hat Fokus). */
  setKeyboard(on: boolean): void {
    const kb = this.input.keyboard!;
    kb.enabled = on;
    if (!on) kb.resetKeys();
  }

  /** Figur sofort auf die Kachel (Anker, obere linke der 2x2-Figur) setzen. */
  teleport(tile: Tile): void {
    this.fx = tile[0] + 1;
    this.fy = tile[1] + 1;
    this.path = [];
    this.scripted = false;
    this.world.player = [tile[0], tile[1]];
    this.curKey = this.keyAt(tile);
    this.syncKey = this.curKey;
    this.syncTile = [tile[0], tile[1]];
    const c = this.center();
    this.props.placeFigure(c.x, c.y, this.shown, false, 0);
    if (this.following) this.cameras.main.centerOn(c.x, c.y);
  }

  /** Vom Sim-Kern bewegte Figur (Freitext "geh in die Kueche"): mit der Wegfindung hinlaufen. */
  walkToTile(tile: Tile): void {
    const here: Tile = [Math.round(this.fx - 1), Math.round(this.fy - 1)];
    if (Math.hypot(tile[0] - here[0], tile[1] - here[1]) < 3) {
      this.syncKey = this.curKey = this.keyAt(tile);
      this.syncTile = [tile[0], tile[1]];
      return;
    }
    let start: Tile | null = here;
    if (!this.nav.clear[start[1] * this.nav.n + start[0]]) start = nearestClear(this.nav, start[0], start[1], 2);
    const goal: Tile = nearestClear(this.nav, tile[0], tile[1], 2) ?? tile;
    const path = start && findPath(this.nav, start, goal);
    if (!path || path.length < 2) return this.teleport(tile);
    this.syncKey = this.keyAt(tile); // der Server kennt das Ziel schon
    this.syncTile = [tile[0], tile[1]];
    this.scripted = true;
    this.path = path.slice(1).map(([x, y]) => [x + 1, y + 1]);
    this.following = true;
  }

  setEntities(corpses: Corpse[], pets: Pet[]): void {
    this.entities.sync(corpses, pets);
  }

  /** Knoten-Schluessel einer Kachel (Raum, sonst "out"; Tuerkacheln ohne Raum behalten den bisherigen). */
  private keyAt(tile: Tile): string {
    const n = this.world.n;
    const x = Math.min(n - 1, tile[0] + 1), y = Math.min(n - 1, tile[1] + 1);
    const r = this.world.room[y * n + x];
    if (r >= 0) return `r${r}`;
    return this.world.bld[y * n + x] >= 0 ? this.curKey : 'out';
  }

  private checkSync(moving: boolean): void {
    if (!this.sync || this.syncBusy) return;
    this.curKey = this.keyAt(this.world.player);
    if (this.scripted) {
      if (this.path.length) return;
      this.scripted = false; // angekommen: Server kennt die Position bereits
      this.curKey = this.syncKey;
      return;
    }
    const t = this.world.player;
    const same = t[0] === this.syncTile[0] && t[1] === this.syncTile[1];
    if (this.curKey === this.syncKey && (moving || same)) return;
    const tile: Tile = [t[0], t[1]];
    const key = this.curKey;
    this.syncBusy = true;
    this.sync(tile)
      .then((r) => {
        if (r.ok) {
          this.syncKey = key;
          this.syncTile = tile;
        } else {
          this.teleport(r.tile); // Rollback auf die gueltige Server-Position
          this.showHint('Das geht nicht');
        }
      })
      .catch(() => {
        this.syncKey = key; // Server nicht erreichbar: nicht endlos neu versuchen
        this.syncTile = tile;
      })
      .finally(() => (this.syncBusy = false));
  }

  private showHint(txt: string): void {
    this.hint.textContent = txt;
    this.hint.style.display = 'block';
    window.clearTimeout(this.hintTimer);
    this.hintTimer = window.setTimeout(() => (this.hint.style.display = 'none'), 1600);
  }

  /** Figur fortschreiben (zeitbasiert): WASD/Pfeile haben Vorrang vor dem Klick-Pfad. */
  private moveFigure(dt: number): void {
    const k = this.keys;
    const vx = (k.D.isDown || k.RIGHT.isDown ? 1 : 0) - (k.A.isDown || k.LEFT.isDown ? 1 : 0);
    const vy = (k.S.isDown || k.DOWN.isDown ? 1 : 0) - (k.W.isDown || k.UP.isDown ? 1 : 0);
    const d = (((k.SHIFT.isDown ? RUN_MS : WALK_MS) / this.world.tileM) * Math.min(dt, 100)) / 1000; // Kacheln
    let moved = false;
    if (vx || vy) {
      this.path = [];
      this.arrive = null;
      this.scripted = false;
      const l = Math.hypot(vx, vy);
      const [nx, ny] = stepMove(this.nav, this.fx, this.fy, (vx / l) * d, (vy / l) * d);
      moved = Math.hypot(nx - this.fx, ny - this.fy) > 1e-6;
      if (moved) {
        this.fx = nx;
        this.fy = ny;
      }
      this.heading = Math.atan2(vx, -vy);
    } else if (this.path.length) {
      let left = d * (this.scripted ? SCRIPT_MS / WALK_MS : 1);
      while (left > 0 && this.path.length) {
        const [tx, ty] = this.path[0];
        const dx = tx - this.fx, dy = ty - this.fy, dist = Math.hypot(dx, dy);
        if (dist > 1e-6) this.heading = Math.atan2(dx, -dy);
        if (dist <= left) {
          this.fx = tx;
          this.fy = ty;
          left -= dist;
          this.path.shift();
        } else {
          this.fx += (dx / dist) * left;
          this.fy += (dy / dist) * left;
          left = 0;
        }
        moved = true;
      }
    }
    // Blickwinkel weich nachfuehren (kuerzester Weg)
    this.shown += Phaser.Math.Angle.Wrap(this.heading - this.shown) * (1 - Math.exp(-dt / 55));
    this.stepPhase = moved ? this.stepPhase + (dt / 1000) * STEP_HZ : 0;
    this.props.placeFigure(this.fx * TILE_W, this.fy * TILE_W, this.shown, moved, this.stepPhase);
    this.world.player = [Math.round(this.fx - 1), Math.round(this.fy - 1)];
    this.checkSync(moved);
  }

  private drawOverlays(zoom: number): void {
    const g = this.marker.clear();
    const last = this.path.length ? this.path[this.path.length - 1] : null;
    if (last) {
      const r = Math.max(0.2 * WORLD_PPM, 5 / zoom);
      g.lineStyle(2 / zoom, 0x00e5ff, 0.9).strokeCircle(last[0] * TILE_W, last[1] * TILE_W, r);
      g.fillStyle(0x00e5ff, 0.6).fillCircle(last[0] * TILE_W, last[1] * TILE_W, r * 0.25);
    }
    const d = this.debugPath.clear();
    if (this.showPath && this.path.length) {
      d.lineStyle(1.5 / zoom, 0xffe600, 0.9).beginPath().moveTo(this.fx * TILE_W, this.fy * TILE_W);
      for (const [x, y] of this.path) d.lineTo(x * TILE_W, y * TILE_W);
      d.strokePath();
    }
  }

  update(_t: number, dt: number): void {
    const cam = this.cameras.main;
    this.moveFigure(dt);
    this.checkArrive();
    this.entities.update(dt, this.fx, this.fy);
    if (this.following) {
      const k = 1 - Math.exp(-dt / 130);
      cam.scrollX += (this.fx * TILE_W - (cam.scrollX + cam.width / 2)) * k;
      cam.scrollY += (this.fy * TILE_W - (cam.scrollY + cam.height / 2)) * k;
    }
    this.visibleM += (this.targetM - this.visibleM) * (1 - Math.exp(-dt / 70));
    if (Math.abs(this.visibleM - this.targetM) < 0.01) this.visibleM = this.targetM;
    this.applyZoom(this.anchor.x, this.anchor.y);

    // Kamera in der Karte halten
    const mapPx = this.world.n * TILE_W;
    const cxw = cam.scrollX + cam.width / 2, cyw = cam.scrollY + cam.height / 2;
    cam.scrollX += Phaser.Math.Clamp(cxw, 0, mapPx) - cxw;
    cam.scrollY += Phaser.Math.Clamp(cyw, 0, mapPx) - cyw;

    const z = cam.zoom;
    const vw = cam.width / z, vh = cam.height / z;
    this.terrain.update({ x: cam.scrollX + cam.width / 2 - vw / 2, y: cam.scrollY + cam.height / 2 - vh / 2, w: vw, h: vh }, z);

    // Zeiger -> Kachel
    const p = this.input.activePointer;
    const wx = cam.scrollX + cam.width / 2 + (p.x - cam.width / 2) / z;
    const wy = cam.scrollY + cam.height / 2 + (p.y - cam.height / 2) / z;
    const tx = Math.floor(wx / TILE_W), ty = Math.floor(wy / TILE_W);
    const n = this.world.n;
    const hovering = tx >= 0 && ty >= 0 && tx < n && ty < n;

    const inside = new Set<number>();
    if (hovering) {
      const b = this.world.bld[ty * n + tx];
      if (b >= 0) inside.add(b);
    }
    const fb = this.world.bld[Math.floor(this.fy) * n + Math.floor(this.fx)];
    if (fb >= 0) inside.add(fb);
    this.props.updateRoofs(dt, this.visibleM < ROOF_FADE_V, inside);
    this.props.updateRing(z);
    this.drawOverlays(z);

    const playing = document.body.classList.contains('playing');
    this.hover = playing && hovering && p.active && !this.dragged ? this.objectAt(wx, wy) : null;
    this.drawHover(z);
    this.game.canvas.style.cursor = this.hover ? (this.useLabel ? 'crosshair' : 'pointer') : '';
    if (this.hover && p.active) {
      const o = this.hover;
      const txt = `${o.name}${o.state ? ` – ${o.state}` : ''}\n${this.useLabel ? `${this.useLabel} hier benutzen` : 'Klick: Optionen'}`;
      if (txt !== this.lastTip) this.tip.textContent = this.lastTip = txt;
      this.tip.style.display = p.isDown ? 'none' : 'block';
      const rect = this.game.canvas.getBoundingClientRect();
      this.tip.style.left = `${Math.min(rect.left + p.x + 14, innerWidth - 400)}px`;
      this.tip.style.top = `${Math.max(4, Math.min(rect.top + p.y + 14, innerHeight - this.tip.offsetHeight - 8))}px`;
    } else if (hovering && p.active && (!playing || this.debugTip)) {
      const ent = this.entities.describeAt(wx, wy);
      const txt = ent ?? this.world.describe(tx, ty);
      if (txt !== this.lastTip) this.tip.textContent = this.lastTip = txt;
      this.tip.style.display = p.isDown ? 'none' : 'block';
      const rect = this.game.canvas.getBoundingClientRect();
      this.tip.style.left = `${Math.min(rect.left + p.x + 14, innerWidth - 400)}px`;
      this.tip.style.top = `${Math.max(4, Math.min(rect.top + p.y + 14, innerHeight - this.tip.offsetHeight - 8))}px`;
    } else this.tip.style.display = 'none';
  }
}
