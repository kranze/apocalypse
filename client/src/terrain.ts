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
  driveway: '#7d7d82', lot: '#6e6e73', floor: '#d8c9a8', canopy: '#8fa3b8', buffer: '#466e3c', carport: '#aaaa96', roof: '#a4573f',
};
export const STRUCT_COLORS: Record<string, string> = {
  wall: '#1b1b1b', door: '#8b5a2b', window: '#7ec8e3', fence: '#a67c52', hedge: '#2f6b2f', tree: '#2e5e22', post: '#000000',
};
const FLOOR_HOUSE = '#d8c9a8', FLOOR_START = '#f3e3a0', FLOOR_SHOP = '#cfe0e8', FLOOR_IND = '#cdcdb8';
const INDUSTRIAL = new Set(['electronics_factory', 'metal_works', 'car_repair', 'warehouse']);

type Fill = string | CanvasPattern;

/** Raster, das ein Terrain zeichnet: die Welt oder ein gedrehter Frame (#76). */
export interface TerrainLayer {
  w: number;
  h: number;
  ground: Uint8Array;
  struct: Uint8Array;
  bld: Int16Array;
}

export interface TerrainOpts {
  /** Frame: Chunk-Image (lokale Pixel x,y der linken oberen Ecke) in die Welt setzen/drehen. */
  place?: (img: Phaser.GameObjects.Image, x: number, y: number) => void;
  /** Praefix der Textur-Keys (eindeutig je Raster). */
  keyPrefix?: string;
  /** Statt dunklem Grund transparent lassen (Frame-Rand liegt ueber der Welt). */
  transparent?: boolean;
}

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
  private whole: { img: Phaser.GameObjects.Image; key: string } | null = null;

  private readonly layer: TerrainLayer;
  private readonly prefix: string;
  /** Hex-Welt (#90): Versatz (Weltpixel) dieses Rasters gegenueber der aktiven Zelle; nur ohne eigenes `place`. */
  off = { x: 0, y: 0 };

  constructor(
    private scene: Phaser.Scene,
    private world: World,
    private assets: AssetIndex,
    layer?: TerrainLayer,
    private opts: TerrainOpts = {},
  ) {
    this.layer = layer ?? { w: world.n, h: world.n, ground: world.ground, struct: world.struct, bld: world.bld };
    this.prefix = opts.keyPrefix ?? 'chunk';
    for (const b of world.json.buildings) {
      this.floorBuilding.set(
        b.id,
        b.start ? FLOOR_START : b.type === 'house' || b.type === 'garage' ? FLOOR_HOUSE : INDUSTRIAL.has(b.type) ? FLOOR_IND : FLOOR_SHOP,
      );
    }
  }

  /** Das Ganzbild (buildAll) oder null. */
  wholeImage(): Phaser.GameObjects.Image | null {
    return this.whole?.img ?? null;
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
    if (this.off.x || this.off.y) view = { x: view.x - this.off.x, y: view.y - this.off.y, w: view.w, h: view.h };
    const lod = Terrain.lodFor(zoom);
    this.lod = lod;
    const cw = CHUNK_TILES * 8; // Chunk-Breite in Weltpixeln
    const nCx = Math.ceil(this.layer.w / CHUNK_TILES), nCy = Math.ceil(this.layer.h / CHUNK_TILES);
    const cx0 = Math.max(0, Math.floor(view.x / cw));
    const cy0 = Math.max(0, Math.floor(view.y / cw));
    const cx1 = Math.min(nCx - 1, Math.floor((view.x + view.w) / cw));
    const cy1 = Math.min(nCy - 1, Math.floor((view.y + view.h) / cw));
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

  /**
   * Das ganze (kleine) Raster als EIN Bild in voller Aufloesung anlegen (Frames, #76). Einzelne
   * Chunk-Bilder wurden gedreht teilweise unvollstaendig gezeichnet; ein Bild hat weder Naehte noch
   * Luecken. Raster > 4096 px je Seite wuerden eine kleinere Aufloesung brauchen (Prototyp: 32 px/Kachel).
   */
  buildAll(lod = 0): void {
    const px = LOD_PX[lod];
    const nCx = Math.ceil(this.layer.w / CHUNK_TILES), nCy = Math.ceil(this.layer.h / CHUNK_TILES);
    const cv = document.createElement('canvas');
    cv.width = this.layer.w * px;
    cv.height = this.layer.h * px;
    const x = cv.getContext('2d')!;
    for (let cy = 0; cy < nCy; cy++) {
      for (let cx = 0; cx < nCx; cx++) {
        const c = this.build(lod, cx, cy);
        x.drawImage(this.scene.textures.get(c.key).getSourceImage() as HTMLCanvasElement, (cx * CHUNK_TILES - PAD) * px, (cy * CHUNK_TILES - PAD) * px);
        c.img.destroy();
        this.scene.textures.remove(c.key);
        this.bytes -= c.bytes;
      }
    }
    const key = `${this.prefix}:whole${lod}`;
    const tex = this.scene.textures.addCanvas(key, cv)!;
    tex.setFilter(Phaser.Textures.FilterMode.LINEAR); // gedrehte Textur: lineare Filterung
    const img = this.scene.add
      .image(0, 0, key)
      .setOrigin(0, 0)
      .setDisplaySize(this.layer.w * 8, this.layer.h * 8)
      .setDepth(0);
    if (this.opts.place) this.opts.place(img, 0, 0);
    else img.setPosition(this.off.x, this.off.y);
    this.whole = { img, key };
  }

  /** Alle Bilder um (dx, dy) Weltpixel verschieben (Mehrzellen-Ansicht, #90). */
  moveImages(dx: number, dy: number): void {
    for (const c of this.chunks.values()) c.img.setPosition(c.img.x + dx, c.img.y + dy);
    if (this.whole) this.whole.img.setPosition(this.whole.img.x + dx, this.whole.img.y + dy);
  }

  /** Versatz aendern: vorhandene Bilder mitnehmen, neue entstehen schon dort. */
  shift(dx: number, dy: number): void {
    this.off = { x: this.off.x + dx, y: this.off.y + dy };
    this.moveImages(dx, dy);
  }

  /** Alle Bilder und Texturen freigeben. */
  destroy(): void {
    for (const c of this.chunks.values()) {
      c.img.destroy();
      this.scene.textures.remove(c.key);
    }
    this.chunks.clear();
    this.shown.clear();
    this.bytes = 0;
    if (this.whole) {
      this.whole.img.destroy();
      this.scene.textures.remove(this.whole.key);
      this.whole = null;
    }
  }

  /** Ganzbild verwerfen und mit anderer Aufloesung neu aufbauen (viele Frames, #81). */
  rebuildAll(lod: number): void {
    if (this.whole) {
      this.whole.img.destroy();
      this.scene.textures.remove(this.whole.key);
      this.whole = null;
    }
    this.buildAll(lod);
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
    // 'roof' (massive Gebaeude, z. B. am Gebietsrand): Dach-Textur der Sprite-Zuordnung, sonst Dachfarbe
    const asset = (slot === 'g' ? this.assets.ground : this.assets.struct).get(name) ?? (slot === 'g' && name === 'roof' ? this.assets.roof ?? undefined : undefined);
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
    const w = this.layer;
    const n = w.w;
    const px = LOD_PX[lod];
    const tiles = CHUNK_TILES + 2 * PAD;
    const size = tiles * px;
    const cv = document.createElement('canvas');
    cv.width = cv.height = size;
    const ctx = cv.getContext('2d')!;
    const tx0 = cx * CHUNK_TILES - PAD;
    const ty0 = cy * CHUNK_TILES - PAD;
    ctx.imageSmoothingEnabled = lod < 2;
    if (!this.opts.transparent) {
      ctx.fillStyle = '#15171c';
      ctx.fillRect(0, 0, size, size);
    }
    ctx.setTransform(px, 0, 0, px, -tx0 * px, -ty0 * px); // Benutzerraum = Kachelkoordinaten

    const gl = this.world.json.legend.ground;
    const sl = this.world.json.legend.struct;
    const xa = Math.max(0, tx0), xb = Math.min(n, tx0 + tiles);
    const ya = Math.max(0, ty0), yb = Math.min(w.h, ty0 + tiles);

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
        if (gl[code] !== undefined && gl[code] !== 'void') {
          // Code ausserhalb der Legende = nichts zeichnen (Stockwerke: Kacheln ausserhalb des Grundrisses, #83);
          // 'void' = Kachel, die eine andere Hex-Zelle besitzt (#88)
          ctx.fillStyle = this.style(ctx, 'g', gl[code], lod, fv);
          ctx.fillRect(x, y, x2 - x, 1.02);
        }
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
        const roofAt = (i: number) => gl[w.ground[i]] === 'roof';
        const onRoof = sl[code] === 'wall' && roofAt(y * n + x);
        let x2 = x + 1;
        while (x2 < xb && w.struct[y * n + x2] === code && (sl[code] !== 'wall' || roofAt(y * n + x2) === onRoof)) x2++;
        if (onRoof) {
          // Wand unter einem Dach: blockiert nur, Zeichnung kommt vom Dach-Boden (nie schwarz)
          x = x2;
          continue;
        }
        if (sl[code] !== 'frame' && sl[code] !== 'void') {
          // 'frame' = Footprint-Maske unter einem gedrehten Grundstueck (#76): unsichtbar, der Frame zeichnet darueber;
          // 'void' = ausserhalb des Gebaeude-Grundrisses auf einer Ebene (#83)
          ctx.fillStyle = this.style(ctx, 's', sl[code], lod);
          ctx.fillRect(x, y, x2 - x, 1.02);
        }
        x = x2;
      }
    }

    const key = `${this.prefix}:${lod}:${cx}:${cy}`;
    this.scene.textures.addCanvas(key, cv);
    const world = (CHUNK_TILES + 2 * PAD) * 8;
    const img = this.scene.add
      .image((cx * CHUNK_TILES - PAD) * 8, (cy * CHUNK_TILES - PAD) * 8, key)
      .setOrigin(0, 0)
      .setDisplaySize(world, world)
      .setDepth(0);
    if (this.opts.place) this.opts.place(img, (cx * CHUNK_TILES - PAD) * 8, (cy * CHUNK_TILES - PAD) * 8);
    else img.setPosition(img.x + this.off.x, img.y + this.off.y);
    const bytes = size * size * 4;
    this.bytes += bytes;
    return { img, key, bytes, used: this.frame };
  }
}
