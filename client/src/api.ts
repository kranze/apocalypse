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
  frame?: number | null; // Raster von tile: null/fehlt = Welt, sonst Frame-ID (gedrehtes Grundstueck, #76)
  cell?: string | null; // Hex-Welt (#88): Zelle, deren Raster tile/frame meinen; null/fehlt = Einzel-Ausschnitt
  level?: number; // Ebene (#83): -1 Keller, 0 Erdgeschoss, 1.. Obergeschosse; fehlt = 0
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
  frame?: number | null;
  cell?: string | null;
  level?: number;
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
/** Stockwerke des Starthauses (#83): fuer Etagenanzeige und Aufzug; null/fehlt = nur Erdgeschoss. */
export interface BuildingInfo {
  level_range: [number, number];
  levels: { level: number; name: string }[];
  shafts: { id: string; kind: 'stairs' | 'elevator'; rect: [number, number, number, number]; levels: number[] }[];
  elevator_power: boolean;
}
export interface State {
  seed: number;
  time: { day: number; clock: string; minutes: number };
  player: { node: string; node_name: string; tile: Tile; frame?: number | null; cell?: string | null; level?: number; alive: boolean };
  /** Hex-Welt (#88): nur im Zellmodus (`mode: 'cells'`); sonst fehlt das Feld. */
  world?: { mode: 'area' | 'cells'; cell?: string | null; start_cell?: string; cells?: string[]; pending?: string[] };
  building?: BuildingInfo | null;
  status: Status;
  profile: { name: string; age: number; beruf: string; wohnort: string };
  corpses: Corpse[];
  pets: Pet[];
  inventory: InvItem[];
  log_tail: string[];
  /** Zeit & Natur (#96); fehlt in Mock/aelteren Servern. */
  date?: { month: number; day: number; doy: number; text: string; weekday?: number; weekday_de?: string };
  sun?: { az: number; el: number; sunrise: string | null; sunset: string | null; day_length_h: number | null; phase: string };
  weather?: {
    kind: string; label: string; temp_c: number; wind_dir: number; wind_ms: number;
    precip_mm_h: number; precip_kind: 'rain' | 'snow' | null; cloud: number; pv_factor: number; rain_collect_l_m2_h: number;
  };
  light?: { outdoor: number; here: number; dark: boolean };
  ground?: { snow_cm: number; wet: number; walk_factor: number; swe_mm?: number };
  /** Photovoltaik (#84): Anlage am Ort (null ohne) und Freiflaechen der aktuellen Zelle. */
  pv?: {
    here: { kwp: number; w: number; w_possible: number; battery_kwh: number; battery_pct: number | null; island: boolean; island_inverter: boolean; switch: boolean; grid: boolean; powered: boolean; source: string; tilt: number; az: number; snow_cover: number } | null;
    fields: { id: string; kwp: number; w: number }[];
  };
  /** Fahren (#97): sitzt die Figur in einem Fahrzeug (dann Sprite ausblenden), und in welchem. */
  drive?: { in_vehicle: boolean; vehicle: string | null };
  /** Vereinbarte Treffpunkte (#98), globale Meter fuer die Uebersichtskarte. */
  meetings?: { sid: string; name: string; m: [number, number]; label: string }[];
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
  kind: 'container' | 'door' | 'corpse' | 'pet' | 'tap' | 'item' | 'stairs' | 'elevator' | string;
  id: string;
}
export interface WorldObject {
  ref: Ref;
  name: string;
  node: string | null;
  node_name: string | null;
  rect: [number, number, number, number] | null; // x, y, w, h in Kacheln (null: keine Kartenposition, z. B. Keller)
  tile: Tile | null;
  frame?: number | null; // Raster von rect/tile (#76)
  cell?: string | null; // Hex-Welt: Zelle, deren Raster rect/tile meinen
  level?: number; // Ebene des Ziels (#83); fehlt = 0
  here: boolean;
  state?: string;
  /** Tueren (#95): Darstellungszustand aus dem Sim-Kern. passable=false (locked/barricaded) sperrt den Client-Weg. */
  door?: DoorView;
  /** Fenster (#95): Darstellungszustand aus dem Sim-Kern. */
  window?: WindowView;
  /** Fahrzeug (#97): nur bei fahrbaren Fahrzeugen; `ref.id` ist die Fahrzeug-ID. */
  vehicle?: { drivable: boolean; locked: boolean; mine: boolean; stuck: boolean; type?: string; unit?: 'l' | 'kwh'; level?: number | null; owned?: boolean; garage?: boolean };
  /** Wallbox/Ladesaeule (#104): nur bei Ladepunkten; `ref.id` ist die Ladepunkt-ID. */
  charger?: { kind: string; kw: number; power: 'grid' | 'island' | null };
  /** Bauwerk (#99): nur bei Bauten; `ref.id` ist die Bau-ID. */
  structure?: { id: string; type: string; name: string; x: number; y: number; w: number; h: number; blocks: boolean; open: boolean; fill_l?: number; capacity_l?: number; store?: Record<string, number>; uses?: number };
}
export type DoorState = 'open' | 'closed' | 'locked' | 'broken' | 'barricaded';
export type WindowState = 'open' | 'closed' | 'broken' | 'barricaded';
export interface DoorView {
  state: DoorState;
  passable: boolean;
  lock: string | null;
  front: boolean; // Haustuer (Zugang von draussen)
}
export interface WindowView {
  state: WindowState;
  passable: boolean; // offen oder eingeschlagen: man koennte durchsteigen (Aktion, kein Laufweg)
  latched: boolean;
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

// ---- Smartphone-Overlay (#75): Server liefert Zustand und Inhalt, jede Handlung ist eine Sim-Kern-Aktion
export type PhoneAppId = 'messages' | 'calls' | 'social' | 'contacts' | 'news' | 'flashlight' | 'settings';
export interface PhoneNetwork {
  mobile: number;
  internet: number;
  wifi: boolean;
  online: boolean;
  bars: number; // 0..4
  label: string;
}
export interface Phone {
  available: boolean;
  reason: string | null;
  reason_code: 'dead' | 'no_phone' | 'battery_empty' | null;
  battery_pct: number | null;
  charging: boolean;
  clock: string;
  day: number;
  flashlight: boolean;
  network: PhoneNetwork | null;
  apps: { id: PhoneAppId; name: string; badge?: number }[];
  unread: { messages: number; social: number };
  can_charge: boolean;
  can_charge_reason: string | null;
}
export interface PhoneThread {
  from: string;
  kategorie: string;
  messages: { id: string; wann: string; text: string }[];
}
export interface PhoneContact {
  target: string;
  name: string;
  last_message?: { wann: string; text: string };
}
export interface PhoneCall {
  idx: number;
  clock: string;
  day: number;
  target: string;
  name: string;
  kind: string;
  text: string;
}
export interface PhoneRequest {
  id: string;
  art: string;
  frist: string;
  stand: string;
  sid: string;
}
export interface PhoneFeedItem {
  id: string;
  sid: string | null;
  von: string;
  kind: string;
  kanal: string;
  channel: string | null;
  wann: string;
  clock: string;
  day: number;
  text: string;
  bitte?: PhoneRequest;
}
/** Kontakte (#98): Netzfenster, Profile, Verhandlung. Alles kommt vom Sim-Kern. */
export interface NetWindowChannel {
  id: string;
  name: string;
  open: boolean;
  closes_in_min: number | null;
  note: string;
}
export interface ContactMeeting {
  who_moves: 'they' | 'you';
  point: { kind: string; name: string; ll: [number, number] | null; m?: [number, number] | null };
  t_meet: number;
  deadline: number;
  hours: number;
  conditions: { kind: string; text: string }[];
  // #110: Entfernung/Reisezeit und lesbare Zeiten (fehlen in aelteren Staenden)
  km?: number;
  travel?: string;
  arrive_text?: string;
  deadline_text?: string;
}
export interface ContactPerson {
  sid: string;
  name: string;
  beruf: string;
  km: number;
  richtung: string;
  ort: string;
  site: { kind: string; score: number };
  supplies: string;
  water: string;
  skills: string[];
  needs: string[];
  persona: { arch: string; fear: number; resp: number };
  trust: number | null;
  status: 'none' | 'open' | 'counter' | 'agreed' | 'declined' | 'cancelled' | 'missed' | 'arrived';
  channels: Record<string, { ok: boolean; why: string | null }>;
  log: { t: number; who: 'me' | 'them' | 'system'; text: string }[];
  counter: { direction: string; who_moves: string; hours: number } | null;
  meeting: ContactMeeting | null;
}
export interface ContactsView {
  window: { channels: NetWindowChannel[]; phase: 'open' | 'closing' | 'closed'; urgency: number; label: string; online_left_min: number };
  people: ContactPerson[];
  home: { kind: string; score: number };
  companion: { sid: string; name: string } | null;
  queue: { sid: string; name: string }[];
  events: { t: number; sid: string; kind: string; text: string }[];
  offers: string[];
  directions: string[];
  can_move: boolean;
  radio: { cb: { available: boolean; why: string | null }; ham: { available: boolean; why: string | null } };
  markers: { sid: string; name: string; m: [number, number]; label: string }[];
}

export interface PhoneContent extends Partial<ContactsView> {
  // messages
  threads?: PhoneThread[];
  unread?: number;
  // calls
  contacts?: PhoneContact[];
  calls?: PhoneCall[];
  last_call?: PhoneCall | null;
  // social
  channels?: { id: string; name: string }[];
  feed?: PhoneFeedItem[];
  my_posts?: { idx: number; clock: string; day: number; text: string; channels: string[] }[];
  my_answers?: { idx: number; clock: string; day: number; sid: string; an: string; kind: string; text: string }[];
  profiles?: { name: string; text: string }[];
  reply_targets?: { sid: string; name: string }[];
  post_kinds?: string[];
  max_text?: number;
  online?: boolean;
  // news
  items?: { id: string; source: string; title: string; text: string; clock: string; day: number }[];
  // settings / flashlight
  battery_pct?: number;
  hours_active?: number;
  hours_standby?: number;
  charge_per_hour_pct?: number;
  can_charge?: boolean;
  can_charge_reason?: string | null;
  charge_options?: number[];
  network?: PhoneNetwork;
  on?: boolean;
  note?: string;
}
export interface PhoneResp {
  ok: boolean;
  reason: string | null;
  minutes: number;
  battery_delta_pct?: number;
  narration: string | null;
  events: GameEvent[];
  phone: Phone;
  state: State;
  content: PhoneContent | null;
}

export interface Api {
  mock: boolean;
  options(): Promise<{ questions: Question[] }>;
  preview(answers: Answers): Promise<Preview>;
  newGame(seed: number, answers: Answers | null): Promise<NewResp>;
  state(): Promise<State>;
  act(text: string): Promise<ActResp>;
  move(tile: Tile, frame?: number | null, level?: number, cell?: string | null): Promise<MoveResp>;
  objects(): Promise<{ objects: WorldObject[] }>;
  interactOptions(ref: Ref, withItem?: string | null): Promise<OptionsResp>;
  interactIdeas(ref: Ref, withItem?: string | null): Promise<IdeasResp>;
  interactDo(optionId: string): Promise<DoResp>;
  phone(): Promise<Phone>;
  phoneOpen(app: PhoneAppId): Promise<PhoneResp>;
  phoneAct(app: PhoneAppId, action: string, params?: Record<string, unknown>): Promise<PhoneResp>;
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
  move: (tile, frame, level, cell) => req('/move', { tile, frame: frame ?? null, level: level ?? 0, cell: cell ?? null }),
  objects: () => req('/objects'),
  interactOptions: (ref, withItem) => req('/interact/options', { ref, with_item: withItem ?? null }),
  interactIdeas: (ref, withItem) => req('/interact/ideas', { ref, with_item: withItem ?? null }, 180000),
  interactDo: (optionId) => req('/interact/do', { option_id: optionId }),
  phone: () => req('/phone'),
  phoneOpen: (app) => req('/phone/open', { app }),
  phoneAct: (app, action, params) => req('/phone/action', { app, action, params: params ?? {} }),
};
