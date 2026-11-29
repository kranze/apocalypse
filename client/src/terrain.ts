// Statische Ebenen (Boden + Struktur) als Chunk-Texturen mit Detailstufen (LOD).
// Chunks werden lazy aus den Kachel-Rastern in 2D-Canvases gerendert und als Phaser-Texturen
// angelegt; nur sichtbare Chunks existieren als Image. 800x800 Kacheln bleiben so flott.
import Phaser from 'phaser';
import type { AssetIndex, AssetRef } from './assets';
import type { World } from './world';

/** Weltpixel pro Meter (Phaser-Welt). 1 Kachel = 0,25 m = 8 Weltpixel. */
export const WORLD_PPM = 32;
export const CHUNK_TILES = 32;
const PAD = 1; // Ueberlappung in Kacheln gegen Nahtlinien
/** Canvas-Pixel pro Kachel je LOD. */
const LOD_PX = [32, 8, 2];
const MAX_CACHE_BYTES = 450 * 1024 * 1024;

export const GROUND_COLORS: Record<string, string> = {
  grass: '#5b8c4a', park_grass: '#4f8a3c', asphalt: '#3a3a3f', sidewalk: '#9a9a9a', path: '#c9b88a',
  driveway: '#7d7d82', lot: '#6e6e73', floor: '#d8c9a8', canopy: '#8fa3b8', buffer: '#466e3c', carport: '#aaaa96',
};
export const STRUCT_COLORS: Record<string, string> = {
  wall: '#1b1b1b', door: '#8b5a2b', window: '#7ec8e3', fence: '#a67c52', hedge: '#2f6b2f', tree: '#2e5e22', post: '#000000',
};
const FLOOR_HOUSE = '#d8c9a8', FLOOR_START = '#f3e3a0', FLOOR_SHOP = '#cfe0e8', FLOOR_IND = '#cdcdb8';
const INDUSTRIAL = new Set(['electronics_factory', 'metal_works', 'car_repair', 'warehouse']);

type Fill = string | CanvasPattern;

interface Chunk {
  img: Phaser.GameObjects.Image;
  key: string;
  bytes: number;
  used: number;
}

export class Terrain {
  private chunks = new Map<string, Chunk>();
  private shown = new Set<string>();
  private bytes = 0;
  private frame = 0;
  private lod = -1;
  private styleCache = new Map<string, Fill>();
  private avgCache = new Map<string, string>();
  private floorBuilding = new Map<number, string>();

  constructor(
    private scene: Phaser.Scene,
    private world: World,
    private assets: AssetIndex,
  ) {
    for (const b of world.json.buildings) {
      this.floorBuilding.set(
        b.id,
        b.start ? FLOOR_START : b.type === 'house' || b.type === 'garage' ? FLOOR_HOUSE : INDUSTRIAL.has(b.type) ? FLOOR_IND : FLOOR_SHOP,
      );
    }
  }

  get currentLod(): number {
    return this.lod;
  }

  /** LOD anhand der Bildschirmpixel pro Kachel waehlen. */
  static lodFor(zoom: number): number {
    const pxPerTile = zoom * (WORLD_PPM * 0.25);
    return pxPerTile > 10 ? 0 : pxPerTile > 3.2 ? 1 : 2;
  }

  /** Sichtbare Chunks sicherstellen; view in Weltpixeln. */
  update(view: { x: number; y: number; w: number; h: number }, zoom: number): void {
    this.frame++;
    const lod = Terrain.lodFor(zoom);
    this.lod = lod;
    const cw = CHUNK_TILES * 8; // Chunk-Breite in Weltpixeln
    const nC = Math.ceil(this.world.n / CHUNK_TILES);
    const cx0 = Math.max(0, Math.floor(view.x / cw));
    const cy0 = Math.max(0, Math.floor(view.y / cw));
    const cx1 = Math.min(nC - 1, Math.floor((view.x + view.w) / cw));
    const cy1 = Math.min(nC - 1, Math.floor((view.y + view.h) / cw));
    const want = new Set<string>();
    for (let cy = cy0; cy <= cy1; cy++) {
      for (let cx = cx0; cx <= cx1; cx++) {
        const k = `${lod}:${cx}:${cy}`;
        want.add(k);
        let c = this.chunks.get(k);
        if (!c) {
          c = this.build(lod, cx, cy);
          this.chunks.set(k, c);
        }
        c.used = this.frame;
        if (!this.shown.has(k)) c.img.setVisible(true);
      }
    }
    for (const k of this.shown) if (!want.has(k)) this.chunks.get(k)?.img.setVisible(false);
    this.shown = want;
    this.evict();
  }

  private evict(): void {
    if (this.bytes <= MAX_CACHE_BYTES) return;
    const old = [...this.chunks.values()].filter((c) => c.used !== this.frame).sort((a, b) => a.used - b.used);
    for (const c of old) {
      if (this.bytes <= MAX_CACHE_BYTES * 0.8) break;
      this.chunks.delete(c.key);
      c.img.destroy();
      this.scene.textures.remove(c.key);
      this.bytes -= c.bytes;
    }
  }

  // --- Stile ----------------------------------------------------------------------------

  private assetImage(a: AssetRef): HTMLImageElement | null {
    if (!this.scene.textures.exists(a.key)) return null;
    return this.scene.textures.get(a.key).getSourceImage() as HTMLImageElement;
  }

  private avgColor(a: AssetRef, img: HTMLImageElement): string {
    let c = this.avgCache.get(a.key);
    if (!c) {
      const cv = document.createElement('canvas');
      cv.width = cv.height = 1;
      const x = cv.getContext('2d')!;
      x.drawImage(img, 0, 0, 1, 1);
      const d = x.getImageData(0, 0, 1, 1).data;
      c = `rgb(${d[0]},${d[1]},${d[2]})`;
      this.avgCache.set(a.key, c);
    }
    return c;
  }

  /** Fuellstil fuer einen Bodencode / Strukturcode; Textur-Pattern, sonst Platzhalterfarbe. */
  private style(ctx: CanvasRenderingContext2D, slot: 'g' | 's', name: string, lod: number, floorVariant?: string): Fill {
    const ck = `${slot}:${name}:${floorVariant ?? ''}:${lod >= 2 ? 'avg' : 'tex'}`;
    const hit = this.styleCache.get(ck);
    if (hit) return hit;
    const asset = (slot === 'g' ? this.assets.ground : this.assets.struct).get(name);
    const img = asset ? this.assetImage(asset) : null;
    let fill: Fill;
    if (asset && img) {
      if (lod >= 2) fill = this.avgColor(asset, img);
      else {
        const pat = ctx.createPattern(img, 'repeat')!;
        // ein Bild deckt tile_m Meter ab (Default 1 m); Pattern-Raum = Kacheln
        const periodTiles = (asset.entry.tile_m ?? 1) / this.world.tileM;
        pat.setTransform(new DOMMatrix().scale(periodTiles / img.width, periodTiles / img.height));
        fill = pat;
      }
    } else if (slot === 'g') {
      fill = floorVariant ?? GROUND_COLORS[name] ?? '#ff00ff';
    } else {
      fill = STRUCT_COLORS[name] ?? '#ff00ff';
    }
    this.styleCache.set(ck, fill);
    return fill;
  }

  // --- Chunk-Rendering ----------------------------------------------------------------------

  private build(lod: number, cx: number, cy: number): Chunk {
    const w = this.world;
    const n = w.n;
    const px = LOD_PX[lod];
    const tiles = CHUNK_TILES + 2 * PAD;
    const size = tiles * px;
    const cv = document.createElement('canvas');
    cv.width = cv.height = size;
    const ctx = cv.getContext('2d')!;
    const tx0 = cx * CHUNK_TILES - PAD;
    const ty0 = cy * CHUNK_TILES - PAD;
    ctx.imageSmoothingEnabled = lod < 2;
    ctx.fillStyle = '#15171c';
    ctx.fillRect(0, 0, size, size);
    ctx.setTransform(px, 0, 0, px, -tx0 * px, -ty0 * px); // Benutzerraum = Kachelkoordinaten

    const gl = w.json.legend.ground;
    const sl = w.json.legend.struct;
    const xa = Math.max(0, tx0), xb = Math.min(n, tx0 + tiles);
    const ya = Math.max(0, ty0), yb = Math.min(n, ty0 + tiles);

    // Boden: waagerechte Laeufe gleichen Stils zusammenfassen
    for (let y = ya; y < yb; y++) {
      let x = xa;
      while (x < xb) {
        const i = y * n + x;
        const code = w.ground[i];
        const fv = gl[code] === 'floor' && w.bld[i] >= 0 ? this.floorBuilding.get(w.bld[i]) : undefined;
        let x2 = x + 1;
        while (x2 < xb) {
          const j = y * n + x2;
          if (w.ground[j] !== code) break;
          if (gl[code] === 'floor' && (w.bld[j] >= 0 ? this.floorBuilding.get(w.bld[j]) : undefined) !== fv) break;
          x2++;
        }
        ctx.fillStyle = this.style(ctx, 'g', gl[code], lod, fv);
        ctx.fillRect(x, y, x2 - x, 1.02);
        x = x2;
      }
    }
    // Struktur (Waende, Tueren, Fenster, Zaeune, Hecken, Baeume)
    for (let y = ya; y < yb; y++) {
      let x = xa;
      while (x < xb) {
        const code = w.struct[y * n + x];
        if (!code) {
          x++;
          continue;
        }
        let x2 = x + 1;
        while (x2 < xb && w.struct[y * n + x2] === code) x2++;
        ctx.fillStyle = this.style(ctx, 's', sl[code], lod);
        ctx.fillRect(x, y, x2 - x, 1.02);
        x = x2;
      }
    }

    const key = `chunk:${lod}:${cx}:${cy}`;
    this.scene.textures.addCanvas(key, cv);
    const world = (CHUNK_TILES + 2 * PAD) * 8;
    const img = this.scene.add
      .image((cx * CHUNK_TILES - PAD) * 8, (cy * CHUNK_TILES - PAD) * 8, key)
      .setOrigin(0, 0)
      .setDisplaySize(world, world)
      .setDepth(0);
    const bytes = size * size * 4;
    this.bytes += bytes;
    return { img, key, bytes, used: this.frame };
  }
}
