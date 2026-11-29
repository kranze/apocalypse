import Phaser from 'phaser';
import type { AssetIndex } from './assets';
import { Props } from './props';
import { Terrain, WORLD_PPM } from './terrain';
import type { World } from './world';

const TILE_W = 8; // Weltpixel pro Kachel
const V_MIN = 8; // sichtbare Meter (Breite) bei maximalem Zoom
const V_MAX = 50; // ... bei minimalem Zoom (Gesamtkarte G darf darueber hinaus)
const ROOF_FADE_V = 16; // unterhalb dieser Sichtbreite (m) verschwinden alle Daecher

export class WorldScene extends Phaser.Scene {
  private terrain!: Terrain;
  private props!: Props;
  private visibleM = 30; // aktuelle Sichtbreite in Metern
  private targetM = 30;
  private anchor = { x: 0, y: 0 }; // Bildschirmpunkt, der beim Zoomen fix bleibt
  private tip = document.getElementById('tip') as HTMLDivElement;
  private overview = false;
  private lastTip = '';

  constructor(private world: World, private assets: AssetIndex) {
    super('world');
  }

  create(): void {
    if (import.meta.env.DEV) (window as unknown as { __scene: WorldScene }).__scene = this; // Debug-Hook
    this.terrain = new Terrain(this, this.world, this.assets);
    this.props = new Props(this, this.world, this.assets);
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
    this.input.on('pointermove', (p: Phaser.Input.Pointer) => {
      if (p.isDown) {
        cam.scrollX -= (p.x - p.prevPosition.x) / cam.zoom;
        cam.scrollY -= (p.y - p.prevPosition.y) / cam.zoom;
      }
    });
    this.input.keyboard!.on('keydown-H', () => this.gotoStart());
    this.input.keyboard!.on('keydown-G', () => this.gotoOverview());
    this.game.canvas.addEventListener('mouseleave', () => (this.tip.style.display = 'none'));
    document.getElementById('hud')!.textContent += `   |   ${this.assets.source}`;
  }

  private center(): { x: number; y: number } {
    const [px, py] = this.world.json.player_start;
    return { x: (px + 1) * TILE_W, y: (py + 1) * TILE_W };
  }

  private gotoStart(): void {
    const c = this.center();
    const cam = this.cameras.main;
    this.overview = false;
    this.visibleM = this.targetM = 30;
    this.applyZoom(cam.width / 2, cam.height / 2);
    cam.centerOn(c.x, c.y);
  }

  private gotoOverview(): void {
    const cam = this.cameras.main;
    const m = this.world.n * this.world.tileM;
    this.overview = true;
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

  update(_t: number, dt: number): void {
    const cam = this.cameras.main;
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
    const [px, py] = this.world.json.player_start;
    const fb = this.world.bld[(py + 1) * n + px + 1];
    if (fb >= 0) inside.add(fb);
    this.props.updateRoofs(dt, this.visibleM < ROOF_FADE_V, inside);
    this.props.updateRing(z);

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
