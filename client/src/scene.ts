import Phaser from 'phaser';
import type { AssetIndex } from './assets';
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
const SNAP_MAX = 12; // Kacheln: so weit darf der Klick neben dem erreichbaren Ziel liegen (3 m)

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

  constructor(private world: World, private assets: AssetIndex) {
    super('world');
  }

  create(): void {
    if (import.meta.env.DEV) (window as unknown as { __scene: WorldScene }).__scene = this; // Debug-Hook
    this.terrain = new Terrain(this, this.world, this.assets);
    this.props = new Props(this, this.world, this.assets);
    this.nav = buildNav(this.world.json);
    this.fx = this.world.json.player_start[0] + 1;
    this.fy = this.world.json.player_start[1] + 1;
    this.marker = this.add.graphics().setDepth(18);
    this.debugPath = this.add.graphics().setDepth(18);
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
    this.input.on('pointerdown', (p: Phaser.Input.Pointer) => {
      this.downAt = { x: p.x, y: p.y };
      this.dragged = false;
    });
    this.input.on('pointermove', (p: Phaser.Input.Pointer) => {
      if (!p.isDown) return;
      if (!this.dragged && Math.hypot(p.x - this.downAt.x, p.y - this.downAt.y) > CLICK_PX) this.dragged = true;
      if (this.dragged) {
        this.following = false; // Ziehen entkoppelt die Kamera, H zentriert wieder
        cam.scrollX -= (p.x - p.prevPosition.x) / cam.zoom;
        cam.scrollY -= (p.y - p.prevPosition.y) / cam.zoom;
      }
    });
    this.input.on('pointerup', (p: Phaser.Input.Pointer) => {
      if (this.dragged || p.button !== 0) return;
      const z = cam.zoom;
      const wx = cam.scrollX + cam.width / 2 + (p.x - cam.width / 2) / z;
      const wy = cam.scrollY + cam.height / 2 + (p.y - cam.height / 2) / z;
      this.walkTo(wx / TILE_W, wy / TILE_W);
    });
    this.input.keyboard!.on('keydown-H', () => this.gotoStart());
    this.input.keyboard!.on('keydown-G', () => this.gotoOverview());
    this.input.keyboard!.on('keydown-P', () => (this.showPath = !this.showPath));
    this.events.once('shutdown', () => this.hint.remove());
    this.game.canvas.addEventListener('mouseleave', () => (this.tip.style.display = 'none'));
    document.getElementById('hud')!.textContent =
      `Klick = hinlaufen, WASD/Pfeile = gehen (Shift = laufen), Mausrad = Zoom, Ziehen = Kamera, H = Figur, G = Gesamtkarte, P = Pfad   |   ${this.assets.source}`;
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
    this.path = path.slice(1).map(([x, y]) => [x + 1, y + 1]);
    if (!this.path.length) this.path = [[goal[0] + 1, goal[1] + 1]];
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
      const l = Math.hypot(vx, vy);
      const [nx, ny] = stepMove(this.nav, this.fx, this.fy, (vx / l) * d, (vy / l) * d);
      moved = Math.hypot(nx - this.fx, ny - this.fy) > 1e-6;
      if (moved) {
        this.fx = nx;
        this.fy = ny;
      }
      this.heading = Math.atan2(vx, -vy);
    } else if (this.path.length) {
      let left = d;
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

    if (hovering && p.active) {
      const txt = this.world.describe(tx, ty);
      if (txt !== this.lastTip) this.tip.textContent = this.lastTip = txt;
      this.tip.style.display = p.isDown ? 'none' : 'block';
      const rect = this.game.canvas.getBoundingClientRect();
      this.tip.style.left = `${Math.min(rect.left + p.x + 14, innerWidth - 400)}px`;
      this.tip.style.top = `${Math.max(4, Math.min(rect.top + p.y + 14, innerHeight - this.tip.offsetHeight - 8))}px`;
    } else this.tip.style.display = 'none';
  }
}
