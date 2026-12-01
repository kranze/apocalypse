// Leichen und Tiere aus dem Sim-State. Reine Darstellung: Positionen kommen vom Server, der Client
// zeichnet nur (Sprite-Schluessel corpse_*/pet_* aus mapping.extra.state_sprites, sonst Platzhalter).
import Phaser from 'phaser';
import type { AssetIndex } from './assets';
import type { Corpse, Pet } from './api';
import type { Grids } from './frames';
import { WORLD_PPM } from './terrain';

const T = 8; // Weltpixel pro Kachel
const FOLLOW_NEAR = 3.5; // Kacheln: naeher als das bleibt der Hund stehen
const FOLLOW_KEEP = 2.5; // Kacheln: so nah an der Figur laeuft er heran

function mk(w: number, h: number, draw: (x: CanvasRenderingContext2D) => void): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  draw(c.getContext('2d')!);
  return c;
}

/** Platzhalter-Texturen (liegende graue Form bzw. kleiner Kreis), registriert unter ph:<state-key>. */
function makePlaceholders(scene: Phaser.Scene): void {
  const add = (key: string, c: HTMLCanvasElement) => {
    if (!scene.textures.exists(key)) scene.textures.addCanvas(key, c);
  };
  const body = (fill: string, extra?: (x: CanvasRenderingContext2D) => void) => (x: CanvasRenderingContext2D) => {
    x.fillStyle = fill;
    x.strokeStyle = 'rgba(0,0,0,.6)';
    x.lineWidth = 3;
    x.beginPath();
    x.ellipse(64, 24, 58, 18, 0, 0, Math.PI * 2);
    x.fill();
    x.stroke();
    x.beginPath(); // Kopf
    x.arc(14, 24, 11, 0, Math.PI * 2);
    x.fill();
    x.stroke();
    extra?.(x);
  };
  add('ph:corpse_fresh', mk(128, 48, body('#8e939c')));
  add('ph:corpse_decayed', mk(128, 48, body('#6d765c')));
  add('ph:corpse_skeleton', mk(128, 48, body('#d9d5c3', (x) => {
    x.strokeStyle = 'rgba(80,70,50,.7)';
    x.lineWidth = 2;
    for (let i = 36; i < 100; i += 10) {
      x.beginPath();
      x.moveTo(i, 12);
      x.lineTo(i, 36);
      x.stroke();
    }
  })));
  add('ph:corpse_covered', mk(128, 48, (x) => {
    x.fillStyle = '#c9c2ae';
    x.strokeStyle = 'rgba(0,0,0,.6)';
    x.lineWidth = 3;
    x.beginPath();
    x.roundRect(4, 6, 120, 36, 10);
    x.fill();
    x.stroke();
    x.strokeStyle = 'rgba(0,0,0,.25)';
    x.beginPath();
    x.moveTo(30, 10);
    x.quadraticCurveTo(64, 24, 30, 38);
    x.stroke();
  }));
  const dot = (fill: string) => (x: CanvasRenderingContext2D) => {
    x.fillStyle = fill;
    x.strokeStyle = 'rgba(0,0,0,.7)';
    x.lineWidth = 4;
    x.beginPath();
    x.arc(32, 32, 24, 0, Math.PI * 2);
    x.fill();
    x.stroke();
    x.fillStyle = '#000'; // "Nase": zeigt die Laufrichtung (oben)
    x.beginPath();
    x.arc(32, 12, 5, 0, Math.PI * 2);
    x.fill();
  };
  add('ph:pet_dog', mk(64, 64, dot('#a8763e')));
  add('ph:pet_cat', mk(64, 64, dot('#8b8d94')));
  add('ph:pet_cage', mk(64, 64, (x) => {
    x.fillStyle = 'rgba(200,200,210,.35)';
    x.strokeStyle = '#555';
    x.lineWidth = 4;
    x.fillRect(6, 6, 52, 52);
    x.strokeRect(6, 6, 52, 52);
    x.lineWidth = 2;
    for (let i = 16; i < 58; i += 10) {
      x.beginPath();
      x.moveTo(i, 6);
      x.lineTo(i, 58);
      x.stroke();
    }
  }));
}

interface CorpseView {
  img: Phaser.GameObjects.Image;
  data: Corpse;
  w: number;
}
interface PetView {
  img: Phaser.GameObjects.Image;
  data: Pet;
  x: number;
  y: number;
  w: number;
}

const SPECIES: Record<string, { key: string; m: number; label: string }> = {
  hund: { key: 'pet_dog', m: 0.6, label: 'Hund' },
  katze: { key: 'pet_cat', m: 0.4, label: 'Katze' },
  kleintier: { key: 'pet_cage', m: 0.5, label: 'Kleintier' },
};

export class Entities {
  private corpses = new Map<string, CorpseView>();
  private pets = new Map<string, PetView>();
  private level = 0; // Ebene der Figur (#83): nur Leichen/Tiere dieser Ebene sind sichtbar

  constructor(private scene: Phaser.Scene, private assets: AssetIndex, private grids: Grids) {
    makePlaceholders(scene);
  }

  /** Server-Kachel (Raster `frame`: null = Welt, sonst gedrehtes Grundstueck, #76) -> Weltpixel + Drehung der Darstellung. */
  private place(tile: [number, number], frame: number | null | undefined): { x: number; y: number; rot: number } {
    const f = frame ?? null;
    const [wx, wy] = this.grids.toWorld(f, tile[0] + 0.5, tile[1] + 0.5);
    return { x: wx * T, y: wy * T, rot: f === null ? 0 : this.grids.frames[f].rad };
  }

  /** Textur + Groesse (Meter): echtes Sprite aus dem Mapping, sonst Platzhalter. */
  private look(key: string, defW: number, defH: number): { tex: string; w: number; h: number } {
    const a = this.assets.stateSprites.get(key);
    if (a && this.scene.textures.exists(a.key)) {
      const img = this.scene.textures.get(a.key).getSourceImage() as HTMLImageElement;
      const h = a.entry.height_m ?? defH;
      const w = a.entry.width_m ?? (h * img.width) / img.height;
      return { tex: a.key, w, h };
    }
    return { tex: `ph:${key}`, w: defW, h: defH };
  }

  private corpseKey(c: Corpse): string {
    return c.covered ? 'corpse_covered' : `corpse_${c.visual}`;
  }

  /** Ebene der Figur: Leichen/Tiere anderer Stockwerke ausblenden. */
  setLevel(level: number): void {
    this.level = level;
    for (const v of this.corpses.values()) v.img.setVisible((v.data.level ?? 0) === level);
    for (const v of this.pets.values()) v.img.setVisible((v.data.level ?? 0) === level);
  }

  sync(corpses: Corpse[], pets: Pet[]): void {
    const seenC = new Set<string>();
    for (const c of corpses) {
      seenC.add(c.id);
      const l = this.look(this.corpseKey(c), 1.7, 0.6);
      let v = this.corpses.get(c.id);
      const pl = this.place(c.tile, c.frame);
      if (!v) {
        v = { img: this.scene.add.image(pl.x, pl.y, l.tex).setDepth(12), data: c, w: l.w };
        this.corpses.set(c.id, v);
      }
      v.data = c;
      v.w = l.w;
      v.img.setTexture(l.tex).setDisplaySize(l.w * WORLD_PPM, l.h * WORLD_PPM).setPosition(pl.x, pl.y).setRotation(pl.rot);
      v.img.setVisible((c.level ?? 0) === this.level);
    }
    for (const [id, v] of this.corpses) if (!seenC.has(id)) (v.img.destroy(), this.corpses.delete(id));

    const seenP = new Set<string>();
    for (const p of pets) {
      if (!p.tile) continue; // nur gehoert: nicht sichtbar
      seenP.add(p.id);
      const sp = SPECIES[p.species] ?? SPECIES.kleintier;
      const key = p.alive || p.species === 'kleintier' ? sp.key : 'corpse_fresh';
      const l = this.look(key, sp.m, sp.m);
      const pl = this.place(p.tile, p.frame);
      const px = pl.x, py = pl.y;
      let v = this.pets.get(p.id);
      if (!v) {
        v = { img: this.scene.add.image(px, py, l.tex).setDepth(16).setRotation(pl.rot), data: p, x: px, y: py, w: l.w };
        this.pets.set(p.id, v);
      }
      v.data = p;
      v.w = l.w;
      v.img.setTexture(l.tex).setDisplaySize(l.w * WORLD_PPM, l.h * WORLD_PPM).setVisible((p.level ?? 0) === this.level);
      if (!p.following) {
        v.x = px; // nicht folgend: genau dort, wo der Server es sagt
        v.y = py;
        v.img.setRotation(pl.rot);
      }
    }
    for (const [id, v] of this.pets) if (!seenP.has(id)) (v.img.destroy(), this.pets.delete(id));
  }

  /** Folgende Hunde laufen weich hinter der Figur her (fx/fy: Figurmitte in Kacheln). */
  update(dtMs: number, fx: number, fy: number): void {
    const k = 1 - Math.exp(-dtMs / 260);
    for (const v of this.pets.values()) {
      if (v.data.following && v.data.alive) {
        const dx = fx * T - v.x, dy = fy * T - v.y, d = Math.hypot(dx, dy) / T;
        if (d > FOLLOW_NEAR) {
          const goalX = fx * T - (dx / (d * T)) * FOLLOW_KEEP * T, goalY = fy * T - (dy / (d * T)) * FOLLOW_KEEP * T;
          v.img.setRotation(Math.atan2(dx, -dy));
          v.x += (goalX - v.x) * k;
          v.y += (goalY - v.y) * k;
        }
      }
      v.img.setPosition(v.x, v.y);
    }
  }

  /** ID (pet:N / corpse:N) des Tiers/der Leiche an der Weltposition (Weltpixel) oder null (Klick-Ziel, #73). */
  idAt(wx: number, wy: number): string | null {
    for (const v of this.pets.values()) {
      if (v.img.visible && Math.hypot(wx - v.x, wy - v.y) < Math.max(v.w * WORLD_PPM * 0.6, 6)) return v.data.id;
    }
    for (const v of this.corpses.values()) {
      if (v.img.visible && this.hitCorpse(v, wx, wy)) return v.data.id;
    }
    return null;
  }

  /** Treffer auf eine (ggf. mit ihrem Grundstueck gedrehte) Leiche: Zeiger in die Sprite-Achsen zurueckdrehen. */
  private hitCorpse(v: CorpseView, wx: number, wy: number): boolean {
    const c = Math.cos(-v.img.rotation), s = Math.sin(-v.img.rotation);
    const dx = wx - v.img.x, dy = wy - v.img.y;
    const lx = Math.abs(dx * c - dy * s), ly = Math.abs(dx * s + dy * c);
    return lx < v.w * WORLD_PPM * 0.5 && ly < Math.max(v.img.displayHeight * 0.5, 6);
  }

  /** Bildposition (Weltpixel, Mitte) und Groesse der Darstellung fuer die Hervorhebung. */
  boundsOf(id: string): { x: number; y: number; w: number; h: number; rot: number } | null {
    const p = this.pets.get(id);
    if (p) return { x: p.x, y: p.y, w: p.img.displayWidth, h: p.img.displayHeight, rot: 0 };
    const c = this.corpses.get(id);
    return c ? { x: c.img.x, y: c.img.y, w: c.img.displayWidth, h: c.img.displayHeight, rot: c.img.rotation } : null;
  }

  /** Tooltip-Text fuer die Weltposition (Weltpixel) oder null. */
  describeAt(wx: number, wy: number): string | null {
    for (const v of this.pets.values()) {
      if (v.img.visible && Math.hypot(wx - v.x, wy - v.y) < Math.max(v.w * WORLD_PPM * 0.6, 6)) {
        const sp = SPECIES[v.data.species] ?? SPECIES.kleintier;
        return `${v.data.name ?? sp.label}${v.data.name ? ` (${sp.label})` : ''}${v.data.alive ? '' : ' (tot)'}${v.data.following ? ' - folgt dir' : ''}`;
      }
    }
    for (const v of this.corpses.values()) {
      const c = v.data;
      if (v.img.visible && this.hitCorpse(v, wx, wy)) {
        return `${c.name ? `Leiche: ${c.name}` : 'Unbekannte Leiche'}${c.covered ? ' (zugedeckt)' : ''}\n${c.stage_name}`;
      }
    }
    return null;
  }
}
