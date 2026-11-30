// Asset-Index: art/sprites (Vertrag #65/#66) mit Dev-Fallback und Platzhalter-Logik.
// Fehlende Eintraege sind kein Fehler: der Renderer zeichnet dann Platzhalterfarben.

export interface ManifestEntry {
  file: string;
  kind?: string; // sprite | texture | autotile
  width_m?: number;
  height_m?: number;
  tile_m?: number;
  anchor?: string; // center | topleft
}
export interface Mapping {
  ground?: Record<string, string>;
  struct?: Record<string, string>;
  objects?: Record<string, string>;
  extra?: { objects_variants?: Record<string, string[]>; state_sprites?: Record<string, string> };
  figures?: Record<string, string[]>; // z. B. player: [Stand, Gehen]
}
export interface AssetRef {
  name: string;
  key: string; // Phaser-Texture-Key
  url: string;
  entry: ManifestEntry;
}

const BASE = import.meta.env.BASE_URL;

/** Dev-Fallback: Grok-Testbilder (kopiert nach public/sprites-dev durch scripts/prepare.mjs). */
const DEV_OBJECTS: Record<string, string> = {
  bed_double: 'bett_doppel',
  wardrobe: 'kleiderschrank',
  kitchen_counter: 'kuechenzeile',
  fridge: 'kuehlschrank',
  sofa: 'sofa',
  kitchen_table: 'tisch_stuehle',
  car: 'auto',
};
const DEV_PLAYER = 'figur_a';
const STATE_KEYS = ['corpse_covered', 'corpse_fresh', 'corpse_decayed', 'corpse_skeleton', 'pet_dog', 'pet_cat', 'pet_cage'];

async function fetchJson<T>(url: string): Promise<T | null> {
  try {
    const r = await fetch(url);
    if (!r.ok) return null;
    const t = await r.text();
    if (t.trimStart().startsWith('<')) return null; // SPA-Fallback des Dev-Servers
    return JSON.parse(t) as T;
  } catch {
    return null;
  }
}

async function imageExists(url: string): Promise<boolean> {
  try {
    const r = await fetch(url, { method: 'HEAD' });
    return r.ok && (r.headers.get('content-type') ?? '').startsWith('image/');
  } catch {
    return false;
  }
}

export class AssetIndex {
  ground = new Map<string, AssetRef>();
  struct = new Map<string, AssetRef>();
  objects = new Map<string, AssetRef>();
  /** Varianten pro Objekt-Typ (z. B. Autofarben); Auswahl stabil ueber die Objekt-ID. */
  objectVariants = new Map<string, AssetRef[]>();
  /** Zustands-Sprites (corpse_*, pet_*) aus mapping.extra.state_sprites bzw. direkt per Manifest-Name. */
  stateSprites = new Map<string, AssetRef>();
  player: AssetRef | null = null;
  playerWalk: AssetRef | null = null; // Schrittbild (zweites Bild von mapping.figures.player)
  roof: AssetRef | null = null;
  source = 'Platzhalter';

  all(): AssetRef[] {
    const m = new Map<string, AssetRef>();
    for (const g of [this.ground, this.struct, this.objects]) for (const a of g.values()) m.set(a.key, a);
    for (const vs of this.objectVariants.values()) for (const a of vs) m.set(a.key, a);
    for (const a of this.stateSprites.values()) m.set(a.key, a);
    if (this.player) m.set(this.player.key, this.player);
    if (this.playerWalk) m.set(this.playerWalk.key, this.playerWalk);
    if (this.roof) m.set(this.roof.key, this.roof);
    return [...m.values()];
  }

  /** Sprite fuer ein Objekt: Variante (stabil ueber die ID) oder Standard-Eintrag. */
  objectFor(type: string, id: number): AssetRef | undefined {
    const vs = this.objectVariants.get(type);
    return vs?.length ? vs[Math.abs(id) % vs.length] : this.objects.get(type);
  }

  /** Entfernt Eintraege, deren Bild nicht geladen werden konnte. */
  drop(keys: Set<string>): void {
    for (const g of [this.ground, this.struct, this.objects]) for (const [k, a] of g) if (keys.has(a.key)) g.delete(k);
    for (const [k, vs] of this.objectVariants) {
      const left = vs.filter((a) => !keys.has(a.key));
      if (left.length) this.objectVariants.set(k, left);
      else this.objectVariants.delete(k);
    }
    for (const [k, a] of this.stateSprites) if (keys.has(a.key)) this.stateSprites.delete(k);
    if (this.player && keys.has(this.player.key)) this.player = null;
    if (this.playerWalk && keys.has(this.playerWalk.key)) this.playerWalk = null;
    if (this.roof && keys.has(this.roof.key)) this.roof = null;
  }
}

export async function loadAssetIndex(): Promise<AssetIndex> {
  const idx = new AssetIndex();
  const manifest = await fetchJson<Record<string, ManifestEntry>>(`${BASE}sprites/manifest.json`);
  const mapping = await fetchJson<Mapping>(`${BASE}sprites/mapping.json`);
  const ref = (name: string): AssetRef | null => {
    const e = manifest?.[name];
    return e ? { name, key: `a:${name}`, url: `${BASE}sprites/${e.file}`, entry: e } : null;
  };
  let real = 0;
  if (manifest && mapping) {
    const slots: [keyof Mapping, Map<string, AssetRef>][] = [
      ['ground', idx.ground],
      ['struct', idx.struct],
      ['objects', idx.objects],
    ];
    for (const [slot, store] of slots) {
      for (const [code, name] of Object.entries(mapping[slot] ?? {})) {
        const r = ref(name);
        if (r) {
          store.set(code, r);
          real++;
        }
      }
    }
    for (const [type, names] of Object.entries(mapping.extra?.objects_variants ?? {})) {
      const refs = names.map(ref).filter((r): r is AssetRef => r !== null);
      if (refs.length) idx.objectVariants.set(type, refs);
    }
  }
  const firstOf = (...names: string[]): AssetRef | null => {
    for (const n of names) {
      const r = ref(n);
      if (r) return r;
    }
    return null;
  };
  const pf = mapping?.figures?.player ?? [];
  idx.player = firstOf(...pf.slice(0, 1), 'figur_spieler', 'player', 'figur_a', 'figure');
  idx.playerWalk = firstOf(...pf.slice(1, 2), 'figur_spieler_geh');
  idx.roof = firstOf('roof', 'dach');
  for (const k of STATE_KEYS) {
    const r = firstOf(mapping?.extra?.state_sprites?.[k] ?? k);
    if (r) idx.stateSprites.set(k, r);
  }

  // Dev-Fallback fuer fehlende Objekt-Sprites und Figur
  let dev = 0;
  const devRef = async (n: string): Promise<AssetRef | null> => {
    const url = `${BASE}sprites-dev/${n}.png`;
    return (await imageExists(url))
      ? { name: n, key: `d:${n}`, url, entry: { file: `${n}.png`, kind: 'sprite' } }
      : null;
  };
  for (const [type, name] of Object.entries(DEV_OBJECTS)) {
    if (idx.objects.has(type) || idx.objectVariants.has(type)) continue;
    const r = await devRef(name);
    if (r) {
      idx.objects.set(type, r);
      dev++;
    }
  }
  if (!idx.player) {
    idx.player = await devRef(DEV_PLAYER);
    if (idx.player) dev++;
  }
  idx.source = `${real} Assets aus art/sprites, ${dev} Dev-Fallback, Rest Platzhalter`;
  return idx;
}
