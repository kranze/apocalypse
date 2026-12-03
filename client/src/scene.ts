import Phaser from 'phaser';
import type { Corpse, Pet, State, Tile, WorldObject } from './api';
import type { AssetIndex } from './assets';
import { Entities } from './entities';
import { FrameView } from './frameview';
import { Grids, type FrameData, type FrameId, type Step } from './frames';
import { LevelView, levelName } from './levels';
import { CellLayer } from './celllayer';
import { applyBlocks, navFromWalk, nearestClear, stepMove, type NavMap } from './nav';
import { blockingRects, drawOpening } from './openings';
import { NatureView } from './nature';
import { PvView } from './pv';
import { Props } from './props';
import { WORLD_PPM } from './terrain';
import type { World } from './world';

const TILE_W = 8; // Weltpixel pro Kachel
const V_MIN = 8; // sichtbare Meter (Breite) bei maximalem Zoom
const V_MAX = 300; // ... bei minimalem Zoom; seit der Hex-Welt deutlich weiter (Gesamtkarte G darf darueber hinaus)
const ROOF_FADE_V = 16; // unterhalb dieser Sichtbreite (m) verschwinden alle Daecher
const WALK_MS = 1.4; // Gehtempo (m/s)
const RUN_MS = 4.5; // Laufen mit Shift bzw. per Doppelklick (m/s)
const CLICK_MAX_MS = 6; // Klick-Wege: Hoechsttempo auf langen Strecken (m/s)
const CLICK_ZONE_M = 8; // Restweg (m), unterhalb dessen Klick-Wege im Gehtempo bleiben
const CLICK_ACCEL = 3; // Beschleunigung auf Klick-Wegen (m/s^2)
const CLICK_DECEL = 3; // Abbremsen zum Ziel hin (m/s^2): bestimmt, ab wann gebremst wird
const DBLCLICK_MS = 300; // Doppelklick auf den Boden: zweiter Klick innerhalb dieser Zeit ...
const DBLCLICK_PX = 24; // ... und innerhalb dieses Abstands (Bildschirmpixel)
const STEP_SPEED_MAX = 3; // Schrittfrequenz waechst mit dem Tempo bis zu diesem Faktor
const STEP_HZ = 3.5; // Schrittwechsel Stand/Gehen
const CLICK_PX = 6; // Bewegung unterhalb dieser Strecke gilt als Klick, nicht als Ziehen
const SCRIPT_MS = 2.2; // Tempo bei vom Sim-Kern angeordneten Wegen (Freitext-Bewegung, m/s)
const SNAP_MAX = 12; // Kacheln: so weit darf der Klick neben dem erreichbaren Ziel liegen (3 m)

const PORTAL_R = 1.8; // Kacheln: so nah an einem Portal-Anker rastet die WASD-Figur ueber die Grenze (#76)
const PORTAL_LOCK_MS = 450; // danach Hysterese: kein sofortiges Zurueckspringen

/** Meldet dem Sim-Kern (POST /api/move) Kachel + Raster (null = Welt, sonst Frame); ok=false -> Figur geht zurueck auf `tile`. */
export type MoveSync = (tile: Tile, frame: FrameId, level: number) => Promise<{ ok: boolean; tile: Tile; frame: FrameId; level: number; cell?: string | null }>;

/** Trefferflaeche im Raster `f` (Kachel-Koordinaten; Frame-lokal, wenn f != null). */
interface Box {
  c?: string; // Zelle (nur wenn nicht die aktive): Frames und Versatz stammen aus deren Layer (#95)
  f: FrameId;
  x: number;
  y: number;
  w: number;
  h: number;
  rot?: number; // Entitaeten: Drehung (rad) um die Mitte, Koordinaten dann in Welt-Kacheln
}

export class WorldScene extends Phaser.Scene {
  // Hex-Welt (#90): alle angelegten Zellen im Bild; die aktive Zelle (world) traegt Figur, Navigation und Objekte
  private layers = new Map<string, CellLayer>();
  private layer!: CellLayer;
  /** Aktive Zelle (null = Einzel-Ausschnitt). */
  cellId: string | null = null;
  private multi = false;
  private goalGlobal: [number, number] | null = null; // Klickziel in globalen Kacheln (ueber Zellgrenzen hinweg)
  private syncCell: string | null = null;
  private rawObjects: WorldObject[] = [];
  private rawCorpses: Corpse[] = [];
  private rawPets: Pet[] = [];
  /** Wartet der Server noch auf die Meldung der aktuellen Zelle/Position? Dann zaehlt seine Zelle (noch) nicht. */
  get syncPending(): boolean {
    return this.syncBusy || this.cellId !== this.syncCell;
  }

  /** Vor einer Aktion: laufende Positionsmeldung abwarten und die aktuelle Kachel melden, damit der Sim-Kern
   *  die Aktion an der echten Position ausfuehrt und keine veraltete Kachel zurueckmeldet (sonst laeuft die
   *  Figur nach der Aktion dorthin zurueck). Bricht nach `maxMs` ab. */
  async flushSync(maxMs = 3000): Promise<void> {
    const t0 = performance.now();
    const idle = async () => {
      while (this.syncBusy && performance.now() - t0 < maxMs) await new Promise((r) => setTimeout(r, 25));
    };
    await idle();
    if (!this.path.length) this.checkSync(false);
    await idle();
  }

  /** Liegt die vom Server gemeldete Position (Zelle, Kachel, Welt-Raster) nahe an der Figur? */
  closeTo(cell: string | null, tile: Tile, frame: FrameId, tol = 8): boolean {
    const L = this.layers.get(cell ?? '');
    if (!L || frame !== null || this.fFrame !== null) return false;
    const [wx, wy] = this.figWorld();
    return Math.hypot(tile[0] + 1 + L.origin[0] - (wx + this.layer.origin[0]), tile[1] + 1 + L.origin[1] - (wy + this.layer.origin[1])) < tol;
  }

  /** Bauen/Graben (#99): aktiver Modus faengt Klicks auf Kacheln der aktiven Zelle ab (true = verbraucht). */
  buildTool: ((tx: number, ty: number) => boolean) | null = null;
  private extraBlocks: Array<[number, number, number, number]> = [];

  /** Zusaetzliche Sperren der aktiven Zelle (Bauten, Gruben, Waelle) fuer die Wegfindung. */
  setExtraBlocks(rects: Array<[number, number, number, number]>): void {
    this.extraBlocks = rects;
    this.applyDoorBlocks();
  }

  /** Kachel unter dem Zeiger (aktive Zelle, Welt-Raster) oder null ausserhalb. */
  pointerTile(): [number, number] | null {
    const p = this.input.activePointer;
    const cam = this.cameras.main, z = cam.zoom;
    const tx = Math.floor((cam.scrollX + cam.width / 2 + (p.x - cam.width / 2) / z) / TILE_W);
    const ty = Math.floor((cam.scrollY + cam.height / 2 + (p.y - cam.height / 2) / z) / TILE_W);
    return tx >= 0 && ty >= 0 && tx < this.world.n && ty < this.world.n ? [tx, ty] : null;
  }

  /** Rueckruf: eine Zelle wurde aktiv (Nachbarn nachladen, Objekte neu holen). */
  onCellChange: ((id: string) => void) | null = null;
  private props!: Props;
  private driving = false;
  private nature: NatureView | null = null; // Tageslicht, Wetter, Schatten (#96)
  private pv: PvView | null = null; // Solarmodule auf Daechern und Freiflaechen (#84)
  private visibleM = 30; // aktuelle Sichtbreite in Metern
  private targetM = 30;
  private anchor = { x: 0, y: 0 }; // Bildschirmpunkt, der beim Zoomen fix bleibt
  private tip = document.getElementById('tip') as HTMLDivElement;
  private overview = false;
  private lastTip = '';

  // Spielfigur (Kachel-Koordinaten, Mittelpunkt der 2x2-Figur)
  private grids!: Grids;
  private views: FrameView[] = [];
  private fFrame: FrameId = null; // Raster der Figur: null = Welt, sonst Frame-ID (#76); fx/fy sind dort lokal
  private fx = 0;
  private fy = 0;
  private hop: { wx: number; wy: number } | null = null; // Figur gerade zwischen zwei Rastern (Weltkachel-Mitte)
  private portalLock = 0; // ms Hysterese nach einem WASD-Portalwechsel
  private path: Step[] = []; // Wegpunkte (Mittelpunkte), naechster zuerst
  private heading = 0; // Zielwinkel in Weltrichtung (rad, 0 = Norden)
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

  // Stockwerke (#83): nur die Ebene der Figur ist sichtbar (Ueberlagerung ueber dem Erdgeschoss), andere bleiben aus
  private level = 0;
  private levelViews = new Map<string, LevelView>();
  private levelBuilding = -1; // Gebaeude, dessen Erdgeschoss-Objekte gerade ausgeblendet sind
  private onLevel: ((level: number) => void) | null = null;

  // Klickbare Objekte (#73): Liste vom Server, Hover/Klick wird hier aufgeloest
  private objects: WorldObject[] = [];
  private hover: WorldObject | null = null;
  private openG!: Phaser.GameObjects.Graphics;
  private hoverG!: Phaser.GameObjects.Graphics;
  private onObject: ((o: WorldObject, x: number, y: number) => void) | null = null;
  private arrive: (() => void) | null = null; // Rueckruf, sobald die Figur am Objekt angekommen ist
  private useLabel: string | null = null; // "Benutzen mit"-Modus: Name des Gegenstands
  /** Klick auf den Boden (z. B. "Benutzen mit"-Modus beenden). */
  onGround: (() => void) | null = null;
  /** Hex-Welt (#88): Klick auf eine Kachel, die eine andere Zelle besitzt (`void`) - der Server bewegt die Figur hinueber. */
  onVoidClick: ((tile: Tile) => void) | null = null;

  // Sim-Kern-Sync
  private sync: MoveSync | null = null;
  private syncBusy = false;
  private syncKey = ''; // Knoten (Raum), den der Server zuletzt kennt
  private syncTile: Tile = [0, 0]; // Kachel, die der Server zuletzt kennt
  private syncFrame: FrameId = null; // Raster dieser Kachel
  private syncLevel = 0; // Ebene dieser Kachel (#83)
  private synced = false; // erst nach dem ersten teleport() (Spielstart/Weiterspielen) an den Server melden
  private curKey = 'out';
  private runClick = false; // Doppelklick: Klick-Weg im Renntempo
  private clickMs = WALK_MS; // aktuelles Tempo auf Klick-Wegen (m/s)
  private lastClick = { t: -1e9, x: 0, y: 0 }; // fuer die Doppelklick-Erkennung
  private scripted = false; // Weg wurde vom Sim-Kern angeordnet (kein Rueckmelden)

  constructor(private world: World, private assets: AssetIndex) {
    super('world');
  }

  create(): void {
    if (import.meta.env.DEV) (window as unknown as { __scene: WorldScene }).__scene = this; // Debug-Hook
    this.cellId = this.world.json.cell?.id ?? null;
    this.multi = this.cellId !== null;
    this.nature = new NatureView(this);
    this.pv = new PvView(this);
    this.syncCell = this.cellId;
    this.layer = new CellLayer(this, this.world, this.assets, this.cellId, this.multi, false);
    this.layers.set(this.cellId ?? '', this.layer);
    this.buildLogic();
    this.fFrame = this.world.json.player_start_frame ?? null;
    this.fx = this.world.json.player_start[0] + 1;
    this.fy = this.world.json.player_start[1] + 1;
    this.applyLevel(this.world.playerLevel);
    this.marker = this.add.graphics().setDepth(18);
    this.debugPath = this.add.graphics().setDepth(18);
    this.hoverG = this.add.graphics().setDepth(17.5);
    this.openG = this.add.graphics().setDepth(11); // Tuer-/Fensterzustand (#95): ueber Objekten (10), unter Daechern/Figur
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
      if (this.buildTool && document.body.classList.contains('playing') && this.buildTool(Math.floor(wx / TILE_W), Math.floor(wy / TILE_W))) return;
      const hit = document.body.classList.contains('playing') ? this.objectAt(wx, wy) : null;
      if (hit && this.onObject) {
        this.lastClick.t = -1e9;
        const ev = p.event as MouseEvent;
        return this.onObject(hit, ev.clientX, ev.clientY);
      }
      this.arrive = null;
      const loc = this.grids.locate(wx / TILE_W, wy / TILE_W); // Klick in einem gedrehten Grundstueck: in den Frame zurueckrechnen
      if (loc.f === null && this.onVoidClick && this.isVoid(loc.x, loc.y) && !this.ownedByLoaded(loc.x, loc.y)) {
        this.onVoidClick([Math.floor(loc.x), Math.floor(loc.y)]);
        return;
      }
      this.walkTo(loc.f, loc.x, loc.y);
      const now = performance.now();
      const dbl = now - this.lastClick.t < DBLCLICK_MS && Math.hypot(p.x - this.lastClick.x, p.y - this.lastClick.y) < DBLCLICK_PX;
      this.lastClick = dbl ? { t: -1e9, x: 0, y: 0 } : { t: now, x: p.x, y: p.y };
      if (dbl && this.path.length) this.runClick = true;
      this.onGround?.();
    });
    this.input.keyboard!.on('keydown-H', () => this.gotoStart());
    this.input.keyboard!.on('keydown-G', () => this.gotoOverview());
    this.input.keyboard!.on('keydown-P', () => (this.showPath = !this.showPath));
    this.input.keyboard!.on('keydown-T', () => (this.debugTip = !this.debugTip)); // Kachel-Tooltip im Spiel (Debug)
    this.events.once('shutdown', () => this.hint.remove());
    this.game.canvas.addEventListener('mouseleave', () => (this.tip.style.display = 'none'));
    document.getElementById('hud')!.textContent =
      `Klick = hinlaufen, WASD/Pfeile = gehen (Shift = laufen), Mausrad = Zoom, Ziehen = Kamera, H = Figur, G = Gesamtkarte, K = Übersichtskarte, P = Pfad   |   ${this.assets.source}`;
  }

  private debugTip = false; // im Spielmodus ist der Kachel-Tooltip aus, T schaltet ihn zum Debuggen ein
  private ignoreDrag = false;
  private cancelPress(): void {
    this.ignoreDrag = true; // Druck begann ausserhalb des Canvas (UI-Panel): weder Klick noch Ziehen
  }

  /** Figurmitte in Welt-Kacheln (auch im Frame und waehrend eines Portalsprungs). */
  private figWorld(): [number, number] {
    return this.hop ? [this.hop.wx, this.hop.wy] : this.grids.toWorld(this.fFrame, this.fx, this.fy);
  }

  /** Figurmitte in Weltpixeln. */
  private center(): { x: number; y: number } {
    const [x, y] = this.figWorld();
    return { x: x * TILE_W, y: y * TILE_W };
  }

  /** Portalsprung abschliessen (z. B. wenn WASD ihn unterbricht). */
  private finishHop(): void {
    const s = this.path.find((q) => q.hop);
    if (this.hop && s) {
      this.fFrame = s.f;
      this.fx = s.x;
      this.fy = s.y;
      this.path = this.path.slice(this.path.indexOf(s) + 1);
    }
    this.hop = null;
  }

  // ---- Mehrzellen-Ansicht (#90) ---------------------------------------------------------------

  /** Logik der aktiven Zelle (Navigation, Objekte, Figur, Entitaeten) aufbauen. */
  private buildLogic(): void {
    this.views = this.layer.views;
    this.grids = new Grids(this.compositeNav(), this.world.frames);
    this.props = new Props(this, this.world, this.assets, this.views, this.cellId ?? '');
    this.entities = new Entities(this, this.assets, this.grids);
    this.levelViews = new Map();
    this.levelBuilding = -1;
    this.level = 0;
    this.entities.setLevel(0);
    this.entities.sync(this.myCorpses(), this.myPets());
  }

  private destroyLogic(): void {
    this.entities.sync([], []);
    this.props.destroy();
    for (const v of this.levelViews.values()) v.destroy();
    this.levelViews.clear();
  }

  /** Begehbarkeit der aktiven Zelle; `void`-Kacheln (Nachbarzellen) gelten dort, wo eine geladene Nachbarzelle begehbar ist. */
  private compositeNav(): NavMap {
    const w = this.world, n = w.n;
    const walk = this.layer.walk().slice();
    if (this.layers.size > 1) {
      const voidCode = w.json.legend.ground.indexOf('void');
      const [ax, ay] = this.layer.origin;
      for (const L of this.layers.values()) {
        if (L === this.layer) continue;
        const dx = L.origin[0] - ax, dy = L.origin[1] - ay, ln = L.world.n;
        const lw = L.walk(), lg = L.world.ground, lv = L.world.json.legend.ground.indexOf('void');
        for (let y = Math.max(0, dy); y < Math.min(n, dy + ln); y++) {
          for (let x = Math.max(0, dx); x < Math.min(n, dx + ln); x++) {
            const i = y * n + x;
            if (w.ground[i] !== voidCode) continue;
            const li = (y - dy) * ln + (x - dx);
            if (lg[li] !== lv) walk[i] = lw[li];
          }
        }
      }
    }
    return navFromWalk(walk, n, n);
  }

  private rebuildNav(): void {
    this.grids.worldNav = this.compositeNav();
    this.applyDoorBlocks();
  }

  hasCell(id: string): boolean {
    return this.layers.has(id);
  }

  /** Sonne/Wetter/Licht/Boden vom Server (#96). */
  setNature(st: Pick<State, 'sun' | 'weather' | 'light' | 'ground'>): void {
    this.nature?.set(st);
    this.pv?.set(st);
  }

  cellIds(): string[] {
    return [...this.layers.keys()];
  }

  /** Zelle (Detail-Export) als Nachbarn dazunehmen; sie wird um den Zellversatz verschoben gezeichnet. */
  addCell(world: World): void {
    const id = world.json.cell?.id;
    if (!this.multi || !id || this.layers.has(id)) return;
    const L = new CellLayer(this, world, this.assets, id, true, true);
    L.shift((L.origin[0] - this.layer.origin[0]) * TILE_W, (L.origin[1] - this.layer.origin[1]) * TILE_W);
    this.layers.set(id, L);
    this.rebuildNav();
    this.setObjects(this.rawObjects);
  }

  removeCell(id: string): void {
    const L = this.layers.get(id);
    if (!L || L === this.layer) return;
    L.destroy();
    this.layers.delete(id);
    this.rebuildNav();
    this.setObjects(this.rawObjects);
  }

  /** Figurmitte in globalen Metern (x Ost, y Sued) - fuer das Nachladen der Nachbarzellen. */
  figureMeters(): [number, number] {
    const [wx, wy] = this.figWorld();
    const tm = this.world.tileM;
    return [(wx + this.layer.origin[0]) * tm, (wy + this.layer.origin[1]) * tm];
  }

  private myCorpses(): Corpse[] {
    return this.rawCorpses.filter((c) => !this.cellId || !c.cell || c.cell === this.cellId);
  }
  private myPets(): Pet[] {
    return this.rawPets.filter((c) => !this.cellId || !c.cell || c.cell === this.cellId);
  }

  /** Aktive Zelle wechseln: Koordinaten, Kamera und Nachbarversatz mitnehmen; Logik der neuen Zelle aufbauen. */
  private switchTo(id: string): boolean {
    const L = this.layers.get(id);
    if (!L || L === this.layer) return false;
    const dx = L.origin[0] - this.layer.origin[0], dy = L.origin[1] - this.layer.origin[1];
    const walking = this.path.length > 0 && !this.scripted;
    this.finishHop();
    this.destroyLogic();
    L.dropRoofs();
    for (const l of this.layers.values()) l.shift(-dx * TILE_W, -dy * TILE_W);
    this.layer = L;
    this.world = L.world;
    this.cellId = id;
    const cam = this.cameras.main;
    cam.scrollX -= dx * TILE_W;
    cam.scrollY -= dy * TILE_W;
    if (this.fFrame === null) {
      this.fx -= dx;
      this.fy -= dy;
    }
    this.buildLogic();
    this.path = [];
    this.arrive = null;
    this.scripted = false;
    this.hover = null;
    this.world.player = [Math.round(this.fx - 1), Math.round(this.fy - 1)];
    this.world.playerFrame = this.fFrame;
    this.curKey = this.keyAt(this.fFrame, this.world.player);
    this.applyLevel(0);
    this.setObjects(this.rawObjects);
    if (walking && this.goalGlobal) this.walkTo(null, this.goalGlobal[0] - L.origin[0], this.goalGlobal[1] - L.origin[1]);
    this.onCellChange?.(id);
    return true;
  }

  /** Vom Server angeordneter Zellwechsel (Reise, Freitext): Zelle (muss geladen sein) aktivieren, Figur auf die Kachel setzen. */
  teleportCell(cell: string | null, tile: Tile, frame: FrameId = null, level = 0): void {
    if (cell && cell !== this.cellId) this.switchTo(cell);
    this.teleport(tile, frame, level);
  }

  /** Figur auf einer Kachel, die eine geladene Nachbarzelle besitzt? Dann dorthin wechseln (Grenzuebertritt zu Fuss). */
  private checkBorder(): void {
    if (this.layers.size < 2 || this.fFrame !== null || this.level !== 0 || this.hop) return;
    const tx = Math.floor(this.fx), ty = Math.floor(this.fy);
    if (!this.isVoid(tx, ty)) return;
    const gx = tx + this.layer.origin[0], gy = ty + this.layer.origin[1];
    for (const L of this.layers.values()) {
      if (L !== this.layer && L.id && L.owns(gx, gy)) {
        this.switchTo(L.id);
        return;
      }
    }
  }

  /** Besitzt eine geladene Zelle die globale Kachel zur lokalen (x, y) der aktiven? */
  private ownedByLoaded(x: number, y: number): boolean {
    const gx = Math.floor(x) + this.layer.origin[0], gy = Math.floor(y) + this.layer.origin[1];
    for (const L of this.layers.values()) if (L.owns(gx, gy)) return true;
    return false;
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
    for (const v of this.levelViews.values()) v.show(false); // Uebersicht (G): Gebaeude von aussen, Dach zu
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

  /** Klick-zum-Laufen: Zielpunkt in Kachel-Koordinaten (Gleitkomma) im Raster `f` (null = Welt, sonst Frame). */
  private walkTo(f: FrameId, tfx: number, tfy: number): void {
    if (this.level !== 0 && f !== this.fFrame) return this.showHint(`Du bist im ${levelName(this.level)} – erst die Treppe nehmen`);
    const nv = this.grids.navOf(f);
    this.goalGlobal = f === null && this.multi ? [tfx + this.layer.origin[0], tfy + this.layer.origin[1]] : null;
    if (f === null && this.multi && this.layers.size > 1) {
      tfx = Math.min(nv.n - 3, Math.max(2, tfx)); // Ziel jenseits des Rasters: bis zum Rand laufen, dann zaehlt der Zellwechsel
      tfy = Math.min(nv.h - 3, Math.max(2, tfy));
    }
    if (tfx < 0 || tfy < 0 || tfx >= nv.n || tfy >= nv.h) return;
    this.finishHop();
    const cur = this.grids.navOf(this.fFrame);
    let start: [number, number] | null = [Math.round(this.fx - 1), Math.round(this.fy - 1)];
    if (!cur.clear[start[1] * cur.n + start[0]]) start = nearestClear(cur, start[0], start[1], 2);
    if (!start) return this.showHint('Figur steckt fest');
    const ta = Math.round(tfx - 1), tb = Math.round(tfy - 1);
    const r = this.grids.route(this.fFrame, start, f, ta, tb, SNAP_MAX); // A* je Raster, ueber Portale
    if (!r) return this.showHint('Dorthin kommt man nicht');
    if (Math.hypot(r.goal[0] - ta, r.goal[1] - tb) > 1.5) this.showHint('Naechste erreichbare Stelle');
    this.scripted = false;
    this.runClick = false;
    this.path = r.steps;
    if (!this.path.length) this.path = [{ f, x: r.goal[0] + 1, y: r.goal[1] + 1 }];
  }

  // ---- Klickbare Objekte (#73) -------------------------------------------------------------

  /** Objektliste vom Server (Behaelter, Tueren, Leichen, Tiere, Hahn) uebernehmen. */
  setObjects(all: WorldObject[]): void {
    this.rawObjects = all;
    // Ziele der aktiven Zelle und geladener Nachbarzellen (Gebaeude am Zellrand, #95); Kachel-/Frame-IDs
    // gelten je Zelle - die Zuordnung laeuft ueber (cell, frame, level, rect), siehe box()/cellFrame().
    const objs = all.filter((o) => !this.cellId || !o.cell || o.cell === this.cellId || this.layers.has(o.cell));
    this.objects = objs;
    if (this.hover && !objs.some((o) => o.ref.id === this.hover!.ref.id)) this.hover = null;
    this.applyDoorBlocks();
  }

  /** Verschlossene/verbarrikadierte Tueren (Zustand aus der Sim-API) sperren schon den Client-Weg (#95). */
  private applyDoorBlocks(): void {
    const per = new Map<NavMap, Array<[number, number, number, number]>>();
    for (const o of blockingRects(this.objects)) {
      if ((o.level ?? 0) !== 0 || (o.cell && o.cell !== this.cellId)) continue;
      const f = o.frame ?? null;
      const nv = f === null ? this.grids.worldNav : this.grids.frames[f]?.nav;
      if (!nv) continue;
      (per.get(nv) ?? per.set(nv, []).get(nv)!).push(o.rect!);
    }
    if (this.extraBlocks.length) (per.get(this.grids.worldNav) ?? per.set(this.grids.worldNav, []).get(this.grids.worldNav)!).push(...this.extraBlocks);
    for (const nv of [this.grids.worldNav, ...this.grids.frames.map((fr) => fr.nav)]) applyBlocks(nv, per.get(nv) ?? []);
  }

  /** Frame `f` der Zelle `c` (undefined = aktive Zelle). */
  private cellFrame(c: string | undefined, f: FrameId): FrameData | null {
    if (f === null) return null;
    const w = c && c !== this.cellId ? this.layers.get(c)?.world : this.world;
    return w?.frames[f] ?? null;
  }

  /** Versatz (Kacheln) der Zelle `c` zur aktiven Zelle. */
  private cellOff(c: string | undefined): [number, number] {
    if (!c || c === this.cellId) return [0, 0];
    const L = this.layers.get(c);
    return L ? [L.origin[0] - this.layer.origin[0], L.origin[1] - this.layer.origin[1]] : [0, 0];
  }

  /** Lokale Kachelkoordinate (Zelle c, Raster f) -> Weltkachel der Szene. */
  private cellToWorld(c: string | undefined, f: FrameId, x: number, y: number): [number, number] {
    const fr = this.cellFrame(c, f);
    const [wx, wy] = fr ? fr.toWorld(x, y) : [x, y];
    const [dx, dy] = this.cellOff(c);
    return [wx + dx, wy + dy];
  }

  /** Weltkachel der Szene -> lokale Koordinate (Zelle c, Raster f). */
  private cellToLocal(c: string | undefined, f: FrameId, wx: number, wy: number): [number, number] {
    const [dx, dy] = this.cellOff(c);
    const fr = this.cellFrame(c, f);
    return fr ? fr.toLocal(wx - dx, wy - dy) : [wx - dx, wy - dy];
  }

  /** Klick auf ein Objekt: x/y = Bildschirmposition fuer das Menue. */
  setObjectHandler(h: (o: WorldObject, x: number, y: number) => void): void {
    this.onObject = h;
  }

  /** "Benutzen mit"-Modus (Name des Gegenstands) oder null. */
  setUseMode(label: string | null): void {
    this.useLabel = label;
  }

  /** Trefferflaeche in Kacheln, mindestens 2x2 (50 cm): duenne Tueren/Hahn waeren sonst kaum zu treffen.
   *  Objekte im gedrehten Grundstueck: Rechteck in lokalen Kacheln (f = Frame-ID). */
  private box(o: WorldObject): Box | null {
    if (o.ref.kind === 'corpse' || o.ref.kind === 'pet') {
      const b = this.entities.boundsOf(o.ref.id);
      return b ? { f: null, x: (b.x - b.w / 2) / TILE_W, y: (b.y - b.h / 2) / TILE_W, w: b.w / TILE_W, h: b.h / TILE_W, rot: b.rot } : null;
    }
    if (!o.rect) return null;
    const [x, y, w, h] = o.rect;
    const mw = Math.max(w, 2), mh = Math.max(h, 2);
    const c = o.cell && o.cell !== this.cellId ? o.cell : undefined;
    return { c, f: o.frame ?? null, x: x - (mw - w) / 2, y: y - (mh - h) / 2, w: mw, h: mh };
  }

  /** Objekt unter der Weltposition (Weltpixel): Tiere/Leichen zuerst, dann das kleinste Rechteck.
   *  Zeiger wird je Frame per inverser Transformation in dessen lokale Kacheln zurueckgerechnet. */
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
      if (o.ref.kind === 'corpse' || o.ref.kind === 'pet' || (o.level ?? 0) !== this.level) continue;
      const b = this.box(o);
      if (!b) continue;
      const [px, py] = this.cellToLocal(b.c, b.f, tx, ty);
      if (px >= b.x && px < b.x + b.w && py >= b.y && py < b.y + b.h && b.w * b.h < area) {
        best = o;
        area = b.w * b.h;
      }
    }
    return best;
  }

  /** Debug (nur Dev, automatisierte Klicktests): Bildschirmmitte eines klickbaren Objekts. */
  screenOf(id: string): { x: number; y: number; level: number } | null {
    const o = this.objects.find((q) => q.ref.id === id);
    const b = o ? this.box(o) : null;
    if (!o || !b) return null;
    const pts = this.corners(b, 0);
    const wx = pts.reduce((s, p) => s + p.x, 0) / pts.length;
    const wy = pts.reduce((s, p) => s + p.y, 0) / pts.length;
    const cam = this.cameras.main, z = cam.zoom;
    return { x: (wx - cam.scrollX - cam.width / 2) * z + cam.width / 2, y: (wy - cam.scrollY - cam.height / 2) * z + cam.height / 2, level: o.level ?? 0 };
  }

  /** Eckpunkte (Weltpixel) einer Trefferflaeche inkl. Rand, auch gedreht (Frame bzw. Entitaet). */
  private corners(b: Box, pad: number): Phaser.Math.Vector2[] {
    const x0 = b.x - pad, y0 = b.y - pad, x1 = b.x + b.w + pad, y1 = b.y + b.h + pad;
    const pts: Array<[number, number]> = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
    return pts.map(([x, y]) => {
      if (b.rot) {
        const cx = b.x + b.w / 2, cy = b.y + b.h / 2, c = Math.cos(b.rot), s = Math.sin(b.rot);
        [x, y] = [cx + (x - cx) * c - (y - cy) * s, cy + (x - cx) * s + (y - cy) * c];
      }
      const [wx, wy] = b.c ? this.cellToWorld(b.c, b.f, x, y) : this.grids.toWorld(b.f, x, y);
      return new Phaser.Math.Vector2(wx * TILE_W, wy * TILE_W);
    });
  }

  private drawHover(zoom: number): void {
    const g = this.hoverG.clear();
    const b = this.hover && this.box(this.hover);
    if (!b) return;
    const pts = this.corners(b, 0.15);
    g.fillStyle(0xffd27a, 0.16).fillPoints(pts, true);
    g.lineStyle(1.5 / zoom, 0xffd27a, 0.9).strokePoints(pts, true);
  }

  /** Zum Objekt laufen (normale Wegfindung + Sim-Kern-Sync), danach `done`. Ohne Kartenposition
   *  (Keller), bei fehlendem Weg oder wenn die Figur schon nah ist, ruft es `done` sofort: der
   *  Sim-Kern laeuft dann selbst hin. */
  walkToObject(o: WorldObject, done: () => void): void {
    const b = this.box(o);
    this.arrive = null;
    // Tueren/Fenster: nie hinlaufen. Die Trefferflaeche liegt auf der Schwelle; wer ihre Mitte ansteuert, wechselt
    // den Raum (Sync), und die gewaehlte Option ("durch die Tuer nach X") ist dann weg (409). Der Sim-Kern laeuft
    // selbst hin, der Client folgt nach dem Ergebnis.
    if (o.ref.kind === 'door') return done();
    if (o.ref.kind === 'window') return this.walkToWindow(b, done);
    if (!b || !o.tile || b.c) return done(); // ohne Position bzw. in einer Nachbarzelle: der Sim-Kern laeuft selbst hin
    // Naehe im Raster der Trefferflaeche pruefen (Figur im selben Frame: lokal; Welt-Ziel: Weltposition)
    const [nx, ny] = b.f === this.fFrame ? [this.fx, this.fy] : this.figWorld();
    const near = (b.f === this.fFrame || b.f === null) && nx >= b.x - 2.5 && nx <= b.x + b.w + 2.5 && ny >= b.y - 2.5 && ny <= b.y + b.h + 2.5;
    if (near) return done();
    this.path = [];
    this.walkTo(b.f, b.x + b.w / 2, b.y + b.h / 2);
    if (!this.path.length) return done(); // kein Weg gefunden (walkTo zeigt den Hinweis)
    this.arrive = done;
  }

  /** Fenster: vor das Fenster laufen, auf der Seite der Figur (gleicher Bereichsschluessel), nie durch die Schwelle. */
  private walkToWindow(b: Box | null, done: () => void): void {
    if (!b || b.c) return done();
    const nav = this.grids.navOf(b.f);
    const key = this.keyAt(this.fFrame, this.world.player);
    const [wx, wy] = this.figWorld();
    const cheb = (x: number, y: number): number => Math.max(b.x - x, x - (b.x + b.w), b.y - y, y - (b.y + b.h), 0);
    let best: [number, number] | null = null;
    let bd = Infinity;
    const x0 = Math.max(0, Math.floor(b.x) - 4), x1 = Math.min(nav.n - 2, Math.ceil(b.x + b.w) + 3);
    const y0 = Math.max(0, Math.floor(b.y) - 4), y1 = Math.min(nav.h - 2, Math.ceil(b.y + b.h) + 3);
    for (let y = y0; y <= y1; y++) {
      for (let x = x0; x <= x1; x++) {
        if (!nav.clear[y * nav.n + x]) continue;
        const d = cheb(x + 1, y + 1);
        if (d < 1 || d > 3) continue;
        if (this.keyAt(b.f, [x, y]) !== key) continue;
        const [tx, ty] = this.grids.toWorld(b.f, x + 1, y + 1);
        const dist = Math.hypot(tx - wx, ty - wy);
        if (dist < bd) { bd = dist; best = [x, y]; }
      }
    }
    if (!best) return done();
    const [nx, ny] = b.f === this.fFrame ? [this.fx, this.fy] : [wx, wy];
    if (b.f === this.fFrame && Math.hypot(nx - (best[0] + 1), ny - (best[1] + 1)) < 1.5) return done();
    this.path = [];
    this.walkTo(b.f, best[0] + 1, best[1] + 1);
    if (!this.path.length) return done();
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

  /** Gehoert die Welt-Kachel einer anderen Hex-Zelle (Boden `void`, #88)? Ausserhalb des Rasters: ja. */
  private isVoid(x: number, y: number): boolean {
    const n = this.world.n;
    const tx = Math.floor(x), ty = Math.floor(y);
    if (tx < 0 || ty < 0 || tx >= n || ty >= n) return true;
    return this.world.json.legend.ground[this.world.ground[ty * n + tx]] === 'void';
  }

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

  /** Figur sofort auf die Kachel (Anker, obere linke der 2x2-Figur) im Raster `frame` (null = Welt) setzen. */
  teleport(tile: Tile, frame: FrameId = null, level = 0): void {
    this.fFrame = frame;
    this.fx = tile[0] + 1;
    this.fy = tile[1] + 1;
    this.applyLevel(level);
    this.hop = null;
    this.fx = tile[0] + 1;
    this.fy = tile[1] + 1;
    this.path = [];
    this.scripted = false;
    this.world.player = [tile[0], tile[1]];
    this.world.playerFrame = frame;
    this.curKey = this.keyAt(frame, tile);
    this.syncKey = this.curKey;
    this.syncTile = [tile[0], tile[1]];
    this.syncFrame = frame;
    this.syncLevel = level;
    this.syncCell = this.cellId;
    this.synced = true;
    const c = this.center();
    this.props.placeFigure(c.x, c.y, this.shown, false, 0);
    if (this.following) this.cameras.main.centerOn(c.x, c.y);
  }

  /** Ebene der Figur (Stockwerke, #83): Ueberlagerung, Navigation und Sichtbarkeit umschalten. Das Gebaeude ist das,
   *  in dem die Figur (fFrame/fx/fy) steht. Ohne Daten fuer diese Ebene bleibt es bei Ebene 0. */
  private applyLevel(level: number): void {
    const ffr = this.fFrame === null ? null : this.world.frames[this.fFrame];
    const n = ffr ? ffr.w : this.world.n;
    const bld = ffr ? ffr.bld : this.world.bld;
    const b = bld[Math.floor(this.fy) * n + Math.floor(this.fx)];
    const lv = level !== 0 && b >= 0 ? this.world.level(b, level) : undefined;
    if (!lv) level = 0;
    for (const v of this.levelViews.values()) v.show(false);
    if (this.levelBuilding >= 0) this.props.setBuildingHidden(this.levelBuilding, false);
    this.level = level;
    this.world.playerLevel = level;
    this.entities.setLevel(level);
    if (lv) {
      const k = `${lv.building}:${lv.level}`;
      let view = this.levelViews.get(k);
      if (!view) this.levelViews.set(k, (view = new LevelView(this, this.world, this.assets, this.props, this.views, lv, this.cellId ?? '')));
      view.show(!this.overview);
      this.props.setBuildingHidden(lv.building, true);
      this.levelBuilding = lv.building;
      this.grids.levelNav = lv.nav(this.world);
      this.grids.levelFrame = lv.frame;
    } else {
      this.grids.levelNav = null;
      this.levelBuilding = -1;
    }
    this.onLevel?.(level);
  }

  /** Rueckruf bei Ebenenwechsel (Etagenanzeige). */
  setLevelHandler(h: (level: number) => void): void {
    this.onLevel = h;
  }

  /** Vom Sim-Kern bewegte Figur (Freitext "geh in die Kueche"): mit der Wegfindung hinlaufen. */
  walkToTile(tile: Tile, frame: FrameId = null, level = 0): void {
    if (level !== this.level) return this.teleport(tile, frame, level); // Treppe/Aufzug: sofort in die andere Ebene
    this.finishHop();
    const here: Tile = [Math.round(this.fx - 1), Math.round(this.fy - 1)];
    if (frame === this.fFrame && Math.hypot(tile[0] - here[0], tile[1] - here[1]) < 3) {
      this.syncKey = this.curKey = this.keyAt(frame, tile);
      this.syncTile = [tile[0], tile[1]];
      this.syncFrame = frame;
      this.syncLevel = level;
      return;
    }
    const cur = this.grids.navOf(this.fFrame);
    let start: Tile | null = here;
    if (!cur.clear[start[1] * cur.n + start[0]]) start = nearestClear(cur, start[0], start[1], 2);
    const r = start && this.grids.route(this.fFrame, start, frame, tile[0], tile[1], 2);
    if (!r || r.steps.length < 1) return this.teleport(tile, frame, level);
    this.syncKey = this.keyAt(frame, tile); // der Server kennt das Ziel schon
    this.syncTile = [tile[0], tile[1]];
    this.syncFrame = frame;
    this.syncLevel = level;
    this.scripted = true;
    this.path = r.steps;
    this.following = true;
  }

  setEntities(corpses: Corpse[], pets: Pet[]): void {
    this.rawCorpses = corpses;
    this.rawPets = pets;
    this.entities.sync(this.myCorpses(), this.myPets());
  }

  /** Knoten-Schluessel einer Kachel im Raster `frame` (Raum, sonst "out"; Tuerkacheln ohne Raum behalten den bisherigen). */
  private keyAt(frame: FrameId, tile: Tile): string {
    if (this.level !== 0) {            // Stockwerke (#83): Raeume der Ebene (Host-Koordinaten)
      const b = this.levelBuilding;
      const lv = b >= 0 ? this.world.level(b, this.level) : undefined;
      const r = lv ? lv.roomAt(tile[0] + 1, tile[1] + 1) : -1;
      return r >= 0 ? `r${r}` : this.curKey;
    }
    const fr = frame === null ? null : this.world.frames[frame];
    const w = fr ? fr.w : this.world.n, h = fr ? fr.h : this.world.n;
    const room = fr ? fr.room : this.world.room, bld = fr ? fr.bld : this.world.bld;
    const x = Math.min(w - 1, tile[0] + 1), y = Math.min(h - 1, tile[1] + 1);
    const r = room[y * w + x];
    if (r >= 0) return `r${r}`;
    return bld[y * w + x] >= 0 ? this.curKey : 'out';
  }

  private checkSync(moving: boolean): void {
    if (!this.sync || !this.synced || this.syncBusy || this.hop) return;
    this.curKey = this.keyAt(this.fFrame, this.world.player);
    if (this.scripted) {
      if (this.path.length) return;
      this.scripted = false; // angekommen: Server kennt die Position bereits
      this.curKey = this.syncKey;
      return;
    }
    const t = this.world.player;
    const same = t[0] === this.syncTile[0] && t[1] === this.syncTile[1] && this.fFrame === this.syncFrame && this.level === this.syncLevel;
    if (this.cellId === this.syncCell && this.curKey === this.syncKey && this.fFrame === this.syncFrame && this.level === this.syncLevel && (moving || same)) return;
    const tile: Tile = [t[0], t[1]];
    const key = this.curKey;
    const frame = this.fFrame;
    const level = this.level;
    const cell = this.cellId;
    this.syncBusy = true;
    this.sync(tile, frame, level)
      .then((r) => {
        if (r.ok) {
          this.syncCell = cell;
          this.syncKey = key;
          this.syncTile = tile;
          this.syncFrame = frame;
          this.syncLevel = level;
        } else {
          this.teleportCell(r.cell ?? this.cellId, r.tile, r.frame, r.level); // Rollback auf die gueltige Server-Position
          this.showHint('Das geht nicht');
        }
      })
      .catch(() => {
        this.syncCell = cell;
        this.syncKey = key; // Server nicht erreichbar: nicht endlos neu versuchen
        this.syncTile = tile;
        this.syncFrame = frame;
        this.syncLevel = level;
      })
      .finally(() => (this.syncBusy = false));
  }

  private showHint(txt: string): void {
    this.hint.textContent = txt;
    this.hint.style.display = 'block';
    window.clearTimeout(this.hintTimer);
    this.hintTimer = window.setTimeout(() => (this.hint.style.display = 'none'), 1600);
  }

  /** WASD-Portalwechsel: Frame <-> Welt nur ueber die exportierten Portal-Anker, mit Einrasten und Hysterese. */
  private tryPortal(ux: number, uy: number): void {
    if (this.portalLock > 0 || this.level !== 0) return;
    if (this.fFrame !== null) {
      const fr = this.world.frames[this.fFrame];
      for (const p of fr.portals) {
        const [lc, wc] = this.grids.portalCenters(p);
        if (Math.hypot(this.fx - lc[0], this.fy - lc[1]) > PORTAL_R) continue;
        const [lx, ly] = fr.toWorld(lc[0], lc[1]);
        const ox = wc[0] - lx, oy = wc[1] - ly, ol = Math.hypot(ox, oy) || 1;
        if ((ux * ox + uy * oy) / ol < 0.3) continue; // nur wenn die Eingabe nach draussen zeigt
        this.fFrame = null;
        [this.fx, this.fy] = wc;
        this.portalLock = PORTAL_LOCK_MS;
        return;
      }
      return;
    }
    for (const fr of this.world.frames) {
      for (const p of fr.portals) {
        const [lc, wc] = this.grids.portalCenters(p);
        if (Math.hypot(this.fx - wc[0], this.fy - wc[1]) > PORTAL_R) continue;
        const [lx, ly] = fr.toWorld(lc[0], lc[1]);
        const ox = lx - wc[0], oy = ly - wc[1], ol = Math.hypot(ox, oy) || 1;
        if ((ux * ox + uy * oy) / ol < 0.3) continue; // nur wenn die Eingabe in den Frame zeigt
        this.fFrame = fr.id;
        [this.fx, this.fy] = lc;
        this.portalLock = PORTAL_LOCK_MS;
        return;
      }
    }
  }

  /** Figur sitzt im Fahrzeug (#97): Sprite ausgeblendet, keine eigene Bewegung bis zum Aussteigen. */
  setDriving(on: boolean): void {
    if (this.driving === on) return;
    this.driving = on;
    Props.figureHidden = on;
    if (on) {
      this.path = [];
      this.arrive = null;
    }
  }

  /** Restweg des Klick-Pfads in Metern (Weltabstand, Portal-Spruenge eingerechnet). */
  private pathRemainM(): number {
    let [px, py] = this.figWorld();
    let tot = 0;
    for (const s of this.path) {
      const [tx, ty] = this.grids.toWorld(s.f, s.x, s.y);
      tot += Math.hypot(tx - px, ty - py);
      px = tx;
      py = ty;
    }
    return tot * this.world.tileM;
  }

  /** Tempo auf Klick-Wegen: waechst weich mit dem Restweg, bremst vor dem Ziel; `run` setzt ein Mindesttempo. */
  private clickSpeed(dtS: number, run: boolean): number {
    const r = this.pathRemainM();
    let target = Math.min(CLICK_MAX_MS, Math.sqrt(WALK_MS * WALK_MS + 2 * CLICK_DECEL * Math.max(0, r - CLICK_ZONE_M)));
    if (run) target = Math.max(target, Math.min(RUN_MS, Math.sqrt(WALK_MS * WALK_MS + 2 * CLICK_DECEL * Math.max(0, r - 2))));
    const v = target < this.clickMs ? target : Math.min(target, this.clickMs + CLICK_ACCEL * dtS);
    return Math.max(WALK_MS, v);
  }

  /** Figur fortschreiben (zeitbasiert): WASD/Pfeile haben Vorrang vor dem Klick-Pfad. */
  private moveFigure(dt: number): void {
    if (this.driving) {
      const c = this.center();
      this.props.placeFigure(c.x, c.y, this.shown, false, 0);
      return;
    }
    const k = this.keys;
    const vx = (k.D.isDown || k.RIGHT.isDown ? 1 : 0) - (k.A.isDown || k.LEFT.isDown ? 1 : 0);
    const vy = (k.S.isDown || k.DOWN.isDown ? 1 : 0) - (k.W.isDown || k.UP.isDown ? 1 : 0);
    const d = (((k.SHIFT.isDown ? RUN_MS : WALK_MS) / this.world.tileM) * Math.min(dt, 100)) / 1000; // Kacheln
    this.portalLock = Math.max(0, this.portalLock - dt);
    let moved = false;
    if (vx || vy) {
      this.finishHop();
      this.path = [];
      this.arrive = null;
      this.scripted = false;
      this.runClick = false;
      const l = Math.hypot(vx, vy);
      const ux = vx / l, uy = vy / l; // Eingabe in Weltrichtung (Bildschirm)
      // im gedrehten Grundstueck: Eingabevektor um -Winkel in den Frame drehen, dann die lokale Kollision
      const [lx, ly] = this.fFrame === null ? [ux, uy] : this.world.frames[this.fFrame].dirToLocal(ux, uy);
      const [nx, ny] = stepMove(this.grids.navOf(this.fFrame), this.fx, this.fy, lx * d, ly * d);
      moved = Math.hypot(nx - this.fx, ny - this.fy) > 1e-6;
      if (moved) {
        this.fx = nx;
        this.fy = ny;
      }
      this.heading = Math.atan2(ux, -uy);
      this.tryPortal(ux, uy);
    } else if (this.path.length) {
      let left = d * (this.scripted ? SCRIPT_MS / WALK_MS : 1);
      if (!this.scripted) {
        this.clickMs = this.clickSpeed(Math.min(dt, 100) / 1000, k.SHIFT.isDown || this.runClick);
        left = ((this.clickMs / this.world.tileM) * Math.min(dt, 100)) / 1000;
      }
      while (left > 0 && this.path.length) {
        const s = this.path[0];
        if (s.hop) {
          // Frame-Wechsel: kurzer gerader Weg im Weltraum zwischen den beiden Portal-Ankern
          const [tx, ty] = this.grids.toWorld(s.f, s.x, s.y);
          const [cx, cy] = this.figWorld();
          const dx = tx - cx, dy = ty - cy, dist = Math.hypot(dx, dy);
          if (dist > 1e-6) this.heading = Math.atan2(dx, -dy);
          if (dist <= left) {
            this.fFrame = s.f;
            this.fx = s.x;
            this.fy = s.y;
            this.hop = null;
            left -= dist;
            this.path.shift();
          } else {
            this.hop = { wx: cx + (dx / dist) * left, wy: cy + (dy / dist) * left };
            left = 0;
          }
        } else {
          const dx = s.x - this.fx, dy = s.y - this.fy, dist = Math.hypot(dx, dy);
          const rot = this.fFrame === null ? 0 : this.world.frames[this.fFrame].rad; // lokale -> Weltrichtung
          if (dist > 1e-6) this.heading = Math.atan2(dx, -dy) + rot;
          if (dist <= left) {
            this.fx = s.x;
            this.fy = s.y;
            left -= dist;
            this.path.shift();
          } else {
            this.fx += (dx / dist) * left;
            this.fy += (dy / dist) * left;
            left = 0;
          }
        }
        moved = true;
      }
    }
    // Blickwinkel weich nachfuehren (kuerzester Weg)
    this.shown += Phaser.Math.Angle.Wrap(this.heading - this.shown) * (1 - Math.exp(-dt / 55));
    if (!this.path.length) this.clickMs = WALK_MS;
    const stepK = !(vx || vy) && !this.scripted && this.path.length ? Math.min(STEP_SPEED_MAX, this.clickMs / WALK_MS) : 1;
    this.stepPhase = moved ? this.stepPhase + (dt / 1000) * STEP_HZ * stepK : 0;
    const c = this.center();
    this.props.placeFigure(c.x, c.y, this.shown, moved, this.stepPhase);
    this.world.player = [Math.round(this.fx - 1), Math.round(this.fy - 1)];
    this.world.playerFrame = this.fFrame;
    this.checkBorder();
    this.checkSync(moved);
  }

  /** Tuer-/Fensterzustand der sichtbaren Ziele (#95); in der Gesamtansicht und bei weitem Zoom entfaellt es. */
  private drawOpenings(view: { x: number; y: number; w: number; h: number }): void {
    const g = this.openG.clear();
    if (this.overview || this.visibleM > 120) return;
    const m = 24;
    for (const o of this.objects) {
      if ((o.ref.kind !== 'door' && o.ref.kind !== 'window') || !o.rect || (o.level ?? 0) !== this.level) continue;
      if (o.ref.kind === 'window' && this.visibleM > 60) continue;
      const c = o.cell && o.cell !== this.cellId ? o.cell : undefined;
      const f = o.frame ?? null;
      const map = (x: number, y: number): [number, number] => {
        const [wx, wy] = this.cellToWorld(c, f, x, y);
        return [wx * TILE_W, wy * TILE_W];
      };
      const [px, py] = map(o.rect[0] + o.rect[2] / 2, o.rect[1] + o.rect[3] / 2);
      if (px < view.x - m || py < view.y - m || px > view.x + view.w + m || py > view.y + view.h + m) continue;
      drawOpening(g, map, o);
    }
  }

  private drawOverlays(zoom: number): void {
    const g = this.marker.clear();
    const wp = (s: Step): [number, number] => {
      const [x, y] = this.grids.toWorld(s.f, s.x, s.y);
      return [x * TILE_W, y * TILE_W];
    };
    const last = this.path.length ? wp(this.path[this.path.length - 1]) : null;
    if (last) {
      const r = Math.max(0.2 * WORLD_PPM, 5 / zoom);
      g.lineStyle(2 / zoom, 0x00e5ff, 0.9).strokeCircle(last[0], last[1], r);
      g.fillStyle(0x00e5ff, 0.6).fillCircle(last[0], last[1], r * 0.25);
    }
    const d = this.debugPath.clear();
    if (this.showPath && this.path.length) {
      const c = this.center();
      d.lineStyle(1.5 / zoom, 0xffe600, 0.9).beginPath().moveTo(c.x, c.y);
      for (const s of this.path) d.lineTo(...wp(s));
      d.strokePath();
    }
  }

  /**
   * Hintergrund-Takt: Ist der Tab verdeckt oder im Hintergrund, stoppt der Browser requestAnimationFrame
   * (und Phaser pausiert seine Schleife). Damit ein Klick-Weg trotzdem zu Ende gelaufen wird, schreibt
   * ein gedrosselter Timer die Figur weiter – in 100-ms-Schritten, damit Kollision/Portale/Sync gleich
   * bleiben wie im Vordergrund. Rendering holt Phaser beim Zurueckkehren nach.
   */
  private bgTimer: number | null = null;
  private bgHooked = false;
  private bgLast = 0;
  private onVisibility = (): void => {
    if (document.hidden) {
      if (this.bgTimer !== null) return;
      this.bgLast = performance.now();
      this.bgTimer = window.setInterval(() => {
        const now = performance.now();
        let left = Math.min(now - this.bgLast, 60_000);
        this.bgLast = now;
        if (!this.path.length && !this.arrive) return;
        while (left > 0) {
          const step = Math.min(left, 100);
          this.moveFigure(step);
          this.checkArrive();
          left -= step;
          if (!this.path.length && !this.arrive) break;
        }
      }, 250);
    } else if (this.bgTimer !== null) {
      window.clearInterval(this.bgTimer);
      this.bgTimer = null;
    }
  };

  update(_t: number, dt: number): void {
    const cam = this.cameras.main;
    if (this.bgTimer === null && !this.bgHooked) {
      this.bgHooked = true;
      document.addEventListener('visibilitychange', this.onVisibility);
      this.events.once('destroy', () => document.removeEventListener('visibilitychange', this.onVisibility));
    }
    this.moveFigure(dt);
    this.checkArrive();
    const fw = this.figWorld();
    this.entities.update(dt, fw[0], fw[1]);
    if (this.following) {
      const k = 1 - Math.exp(-dt / 130);
      cam.scrollX += (fw[0] * TILE_W - (cam.scrollX + cam.width / 2)) * k;
      cam.scrollY += (fw[1] * TILE_W - (cam.scrollY + cam.height / 2)) * k;
    }
    this.visibleM += (this.targetM - this.visibleM) * (1 - Math.exp(-dt / 70));
    if (Math.abs(this.visibleM - this.targetM) < 0.01) this.visibleM = this.targetM;
    this.applyZoom(this.anchor.x, this.anchor.y);

    // Kamera in der Karte halten
    const mapPx = this.world.n * TILE_W;
    let bx0 = 0, by0 = 0, bx1 = mapPx, by1 = mapPx;
    for (const L of this.layers.values()) {
      bx0 = Math.min(bx0, L.off.x);
      by0 = Math.min(by0, L.off.y);
      bx1 = Math.max(bx1, L.off.x + mapPx);
      by1 = Math.max(by1, L.off.y + mapPx);
    }
    const cxw = cam.scrollX + cam.width / 2, cyw = cam.scrollY + cam.height / 2;
    cam.scrollX += Phaser.Math.Clamp(cxw, bx0, bx1) - cxw;
    cam.scrollY += Phaser.Math.Clamp(cyw, by0, by1) - cyw;

    const z = cam.zoom;
    const vw = cam.width / z, vh = cam.height / z;
    for (const v of this.views) v.focus(v.fr.id === this.fFrame);
    const viewRect = { x: cam.scrollX + cam.width / 2 - vw / 2, y: cam.scrollY + cam.height / 2 - vh / 2, w: vw, h: vh };
    for (const L of this.layers.values()) L.update(viewRect, z, L === this.layer);
    this.nature?.update(dt, cam, this.layers.values(), this.visibleM, this.overview);
    if (this.pv) {
      const ra = new Map(this.props.roofs.map((r) => [r.b.id, r.alpha] as const));
      this.pv.update(cam, this.layers.values(), this.visibleM, this.overview, (L, bid) => (L === this.layer ? ra.get(bid) ?? 1 : 1));
    }

    // Zeiger -> Kachel
    const p = this.input.activePointer;
    const wx = cam.scrollX + cam.width / 2 + (p.x - cam.width / 2) / z;
    const wy = cam.scrollY + cam.height / 2 + (p.y - cam.height / 2) / z;
    const tx = Math.floor(wx / TILE_W), ty = Math.floor(wy / TILE_W);
    const n = this.world.n;
    const hovering = tx >= 0 && ty >= 0 && tx < n && ty < n;

    const inside = new Set<number>();
    const under = this.grids.locate(wx / TILE_W, wy / TILE_W); // Zeiger in der Welt oder in einem gedrehten Grundstueck
    if (hovering) {
      const ufr = under.f === null ? null : this.world.frames[under.f];
      const b = ufr ? ufr.bld[Math.floor(under.y) * ufr.w + Math.floor(under.x)] : this.world.bld[ty * n + tx];
      if (b >= 0) inside.add(b);
    }
    const ffr = this.fFrame === null ? null : this.world.frames[this.fFrame];
    const fb = ffr ? ffr.bld[Math.floor(this.fy) * ffr.w + Math.floor(this.fx)] : this.world.bld[Math.floor(this.fy) * n + Math.floor(this.fx)];
    if (fb >= 0) inside.add(fb);
    if (!this.overview) {
      const cur = this.levelBuilding >= 0 ? this.levelViews.get(`${this.levelBuilding}:${this.level}`) : undefined;
      if (cur && !cur.shown) cur.show(true);
    }
    this.props.updateRoofs(dt, this.visibleM < ROOF_FADE_V && !this.overview, this.overview ? new Set<number>() : inside);
    this.props.updateRing(z);
    this.drawOverlays(z);
    this.drawOpenings(viewRect);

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
      const txt = ent ?? (under.f === null ? this.world.describe(tx, ty) : this.world.describe(Math.floor(under.x), Math.floor(under.y), under.f));
      if (txt !== this.lastTip) this.tip.textContent = this.lastTip = txt;
      this.tip.style.display = p.isDown ? 'none' : 'block';
      const rect = this.game.canvas.getBoundingClientRect();
      this.tip.style.left = `${Math.min(rect.left + p.x + 14, innerWidth - 400)}px`;
      this.tip.style.top = `${Math.max(4, Math.min(rect.top + p.y + 14, innerHeight - this.tip.offsetHeight - 8))}px`;
    } else this.tip.style.display = 'none';
  }
}
