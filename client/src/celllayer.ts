// Eine Hex-Zelle in der Mehrzellen-Ansicht (#90): Boden/Struktur der Weltraster, Frames (Gebaeude) und Daecher
// als Szenen-Bilder, um den Zellversatz verschoben (Weltpixel relativ zur aktiven Zelle). Die aktive Zelle
// hat Versatz 0; ihre Logik (Objekte, Figur, Navigation) haengt die Szene separat an.
import type Phaser from 'phaser';
import type { AssetIndex } from './assets';
import { FrameView } from './frameview';
import { walkMap } from './nav';
import { makeRoofs, type Roof } from './props';
import { Terrain } from './terrain';
import type { World } from './world';

const MARGIN = 160; // Weltpixel: Frames/Daecher schon etwas vor dem Bildrand zeichnen

export class CellLayer {
  readonly terrain: Terrain;
  readonly views: FrameView[];
  off = { x: 0, y: 0 };
  private roofs: Roof[] = [];
  private roofsDone = new Set<number | 'world'>();
  private walkCache: Uint8Array | null = null;
  private bounds: Array<{ x0: number; y0: number; x1: number; y1: number }>;
  private voidCode: number;
  readonly origin: [number, number];

  /**
   * @param multi Hex-Welt: Boden transparent (Nachbarzellen scheinen durch `void` hindurch)
   * @param lazy  Frames erst zeichnen, wenn sie im Bild liegen (Nachbarzellen)
   */
  constructor(
    private scene: Phaser.Scene,
    readonly world: World,
    private assets: AssetIndex,
    readonly id: string | null,
    multi: boolean,
    lazy: boolean,
  ) {
    this.origin = world.json.cell?.origin_tile ?? [0, 0];
    const tag = id ?? 'w';
    this.terrain = new Terrain(scene, world, assets, undefined, { keyPrefix: `t:${tag}`, transparent: multi });
    this.views = world.frames.map((fr) => new FrameView(scene, world, assets, fr, `${tag}:`, lazy));
    this.bounds = this.views.map((v) => v.bounds());
    this.voidCode = world.json.legend.ground.indexOf('void');
  }

  /** Begehbarkeit des Weltrasters (Struktur + blockierende Objekte), einmal berechnet. */
  walk(): Uint8Array {
    return (this.walkCache ??= walkMap(this.world.json));
  }

  /** Gehoert die globale Kachel dieser Zelle (im Raster, Boden nicht `void`)? */
  owns(gx: number, gy: number): boolean {
    const x = gx - this.origin[0], y = gy - this.origin[1], n = this.world.n;
    if (x < 0 || y < 0 || x >= n || y >= n) return false;
    return this.world.ground[y * n + x] !== this.voidCode;
  }

  /** Zelle (samt Bildern) um (dx, dy) Weltpixel verschieben. */
  shift(dx: number, dy: number): void {
    this.off = { x: this.off.x + dx, y: this.off.y + dy };
    this.terrain.shift(dx, dy);
    for (const v of this.views) v.shift(dx, dy);
    for (const r of this.roofs) r.img.setPosition(r.img.x + dx, r.img.y + dy);
  }

  /** Sichtbare Teile aktualisieren; `view` in Weltpixeln der aktiven Zelle. Passive Zellen zeichnen auch Daecher. */
  update(view: { x: number; y: number; w: number; h: number }, zoom: number, active: boolean): void {
    this.terrain.update(view, zoom);
    const ox = this.off.x, oy = this.off.y;
    const vx0 = view.x - MARGIN, vy0 = view.y - MARGIN, vx1 = view.x + view.w + MARGIN, vy1 = view.y + view.h + MARGIN;
    const blds = this.world.json.buildings;
    for (let i = 0; i < this.views.length; i++) {
      const v = this.views[i], b = this.bounds[i];
      if (!v.built && !(b.x1 + ox >= vx0 && b.x0 + ox <= vx1 && b.y1 + oy >= vy0 && b.y0 + oy <= vy1)) continue;
      v.ensureBuilt();
      if (!active && !this.roofsDone.has(i)) {
        this.roofsDone.add(i);
        const mine = blds.filter((q) => q.frame === i);
        if (mine.length) this.roofs.push(...makeRoofs(this.scene, this.world, this.assets, this.views, mine, `${this.id}p`));
      }
    }
    if (!active && !this.roofsDone.has('world')) {
      this.roofsDone.add('world');
      const mine = blds.filter((q) => q.frame == null);
      if (mine.length) this.roofs.push(...makeRoofs(this.scene, this.world, this.assets, this.views, mine, `${this.id}p`, this.off));
    }
  }

  /** Daecher der Passiv-Darstellung entfernen (die aktive Zelle zeichnet ihre eigenen ueber `Props`). */
  dropRoofs(): void {
    for (const r of this.roofs) {
      r.img.destroy();
      const k = `roof:${this.id}p:${r.b.id}`;
      if (this.scene.textures.exists(k)) this.scene.textures.remove(k);
    }
    this.roofs = [];
    this.roofsDone.clear();
  }

  destroy(): void {
    this.dropRoofs();
    this.terrain.destroy();
    for (const v of this.views) v.destroy();
  }
}
