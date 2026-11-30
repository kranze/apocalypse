// Client-API v0 (docs/CLIENT_API.md): Typen und Fetch-Client. Der Client schickt nur Absichten;
// der Sim-Kern bleibt die einzige Wahrheit.

export type Tile = [number, number];

export interface Labelled {
  label: string;
  value: number;
}
export interface Status {
  hunger: Labelled;
  thirst: Labelled;
  fatigue: Labelled;
  mood: Labelled;
  health: Labelled;
  illness: string | null;
  load_kg: number;
  capacity_kg: number;
  power: boolean;
  water: boolean;
  indoor_temp_c?: number;
}
export interface Corpse {
  id: string;
  tile: Tile;
  name: string | null;
  stage: number;
  stage_name: string;
  visual: 'fresh' | 'decayed' | 'skeleton';
  covered: boolean;
}
export interface Pet {
  id: string;
  species: 'hund' | 'katze' | 'kleintier' | string;
  name: string | null;
  tile?: Tile | null; // fehlt, solange das Tier nur gehoert wurde
  alive: boolean;
  following: boolean;
  own: boolean;
}
/** Inventar-Eintrag: `item` = deutscher Name (abwaertskompatibel), `id` = Katalog-ID (fuer "Benutzen mit"). */
export interface InvItem {
  item: string;
  qty: number;
  id?: string;
  unit_kg?: number;
  mass_kg?: number;
  quality?: number | null;
  state?: string | null; // frisch | noch gut | angegangen (nur Verderbliches)
  edible?: boolean;
}
export interface State {
  seed: number;
  time: { day: number; clock: string; minutes: number };
  player: { node: string; node_name: string; tile: Tile; alive: boolean };
  status: Status;
  profile: { name: string; age: number; beruf: string; wohnort: string };
  corpses: Corpse[];
  pets: Pet[];
  inventory: InvItem[];
  log_tail: string[];
}
export interface GameEvent {
  kind: 'discovery' | 'pet' | 'smell' | 'status' | 'travel' | 'info' | string;
  text: string;
}

export interface Choice {
  value: string | number;
  label: string;
}
export interface Question {
  key: string;
  label: string;
  kind: 'choice' | 'text' | 'children' | string;
  choices?: Choice[]; // choice; bei children die moeglichen Anzahlen (0..3)
  suggestion?: string;
  suggestions?: Record<string, string>; // Namensvorschlag je Geschlecht
  group_key?: string; // children: Antwort-Schluessel der Altersgruppen je Kind (kind_groups)
  group_choices?: Record<string, Choice[]>; // children: Altersgruppen je Alters-Index
  allow_random?: boolean;
  help?: string;
}
/** Antworten: ein fehlender Schluessel bedeutet "Zufall" (der Server wuerfelt und liefert die Vorschau). */
export interface PreviewRow {
  label: string;
  text: string;
  keys: string[]; // Fragen hinter der Zeile (fuer "Ändern")
}
export interface Preview {
  summary_rows: PreviewRow[];
}
export type Answers = Record<string, unknown>;

export interface ActResp {
  narration: string;
  events: GameEvent[];
  state: State;
}
export interface MoveResp {
  ok: boolean;
  narration: string | null;
  events: GameEvent[];
  state: State;
}
export interface NewResp {
  narration: string;
  state: State;
}

// ---- Interaktion (#73): klickbare Objekte, Optionen, Ideen
export interface Ref {
  kind: 'container' | 'door' | 'corpse' | 'pet' | 'tap' | 'item' | string;
  id: string;
}
export interface WorldObject {
  ref: Ref;
  name: string;
  node: string | null;
  node_name: string | null;
  rect: [number, number, number, number] | null; // x, y, w, h in Kacheln (null: keine Kartenposition, z. B. Keller)
  tile: Tile | null;
  here: boolean;
  state?: string;
}
export interface UsedItem {
  item: string;
  name: string;
}
export interface Opt {
  option_id: string;
  label: string;
  group: 'Aktion' | 'Inhalt' | 'Idee' | string;
  minutes: number;
  available: boolean;
  reason: string | null;
  uses: UsedItem[];
  needs: string[];
  idea: boolean;
}
export interface OptionsResp {
  ref: Ref;
  name: string;
  with_item: UsedItem | null;
  options: Opt[];
  prefix: string; // Vorbelegung fuer "Eigene Idee..."
  note: string | null;
}
export interface IdeasResp {
  ref: Ref;
  options: Opt[];
  proposed: number;
  dropped: number;
  note: string | null;
}
export interface DoResp {
  ok: boolean;
  reason: string | null;
  narration: string;
  events: GameEvent[];
  state: State;
}

export interface Api {
  mock: boolean;
  options(): Promise<{ questions: Question[] }>;
  preview(answers: Answers): Promise<Preview>;
  newGame(seed: number, answers: Answers | null): Promise<NewResp>;
  state(): Promise<State>;
  act(text: string): Promise<ActResp>;
  move(tile: Tile): Promise<MoveResp>;
  objects(): Promise<{ objects: WorldObject[] }>;
  interactOptions(ref: Ref, withItem?: string | null): Promise<OptionsResp>;
  interactIdeas(ref: Ref, withItem?: string | null): Promise<IdeasResp>;
  interactDo(optionId: string): Promise<DoResp>;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

async function req<T>(path: string, body?: unknown, timeoutMs = 120000): Promise<T> {
  const ctl = new AbortController();
  const t = window.setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const r = await fetch(`/api${path}`, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: ctl.signal,
    });
    const text = await r.text();
    let json: unknown = null;
    try {
      json = JSON.parse(text);
    } catch {
      /* kein JSON (z. B. Proxy-Fehlerseite) */
    }
    if (!r.ok || json === null) {
      const msg = (json as { error?: string } | null)?.error ?? `Server-Fehler (${r.status})`;
      throw new ApiError(msg, r.status);
    }
    return json as T;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(e instanceof DOMException && e.name === 'AbortError' ? 'Zeitüberschreitung' : 'Server nicht erreichbar', 0);
  } finally {
    window.clearTimeout(t);
  }
}

export const realApi: Api = {
  mock: false,
  options: () => req('/profile/options'),
  preview: (answers) => req('/profile/preview', { answers }),
  newGame: (seed, answers) => req('/new', { seed, answers }),
  state: () => req('/state'),
  act: (text) => req('/act', { text }),
  move: (tile) => req('/move', { tile }),
  objects: () => req('/objects'),
  interactOptions: (ref, withItem) => req('/interact/options', { ref, with_item: withItem ?? null }),
  interactIdeas: (ref, withItem) => req('/interact/ideas', { ref, with_item: withItem ?? null }, 180000),
  interactDo: (optionId) => req('/interact/do', { option_id: optionId }),
};
