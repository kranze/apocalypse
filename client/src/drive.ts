// Fahren (#97): Fahrzeug-Panel (einsteigen, aufbrechen, kurzschliessen, Starthilfe, tanken, freischaufeln,
// aussteigen) und die Fahr-Schnittstelle fuer die Uebersichtskarte (Ziel waehlen, Modus Strasse/Gelaende/
// gemischt, Plan mit Zeit und Verbrauch, Losfahren). Reine Darstellung: Der Server (POST /api/drive/*)
// rechnet und bucht; hier wird nichts berechnet. Siehe docs/CLIENT_API.md, Abschnitt "Fahren".
import type { GameEvent, State } from './api';

export type DriveMode = 'road' | 'offroad' | 'mixed';
export const DRIVE_MODES: Array<{ id: DriveMode; label: string; hint: string }> = [
  { id: 'road', label: 'Straße', hint: 'nur auf dem Straßennetz, umfährt Wracks' },
  { id: 'offroad', label: 'Gelände', hint: 'querfeldein über Wiese, Acker und Feldwege' },
  { id: 'mixed', label: 'gemischt', hint: 'Straßen, wo sie schneller sind, sonst Gelände' },
];

export interface DriveStart {
  key: boolean; wired: boolean; flat: boolean; empty: boolean; locked: boolean;
  can_hotwire: boolean; p_hotwire: number; leads: boolean; can_jump: boolean; can_break_in: boolean;
}
export interface DriveVehicle {
  id: string; type: string; unit: 'l' | 'kwh'; capacity: number; level: number | null; amount: number | null;
  locked: boolean; key_in?: boolean; wired: boolean; stuck: boolean; flat: boolean | null; dist_m?: number;
  start?: DriveStart; pumps?: string[]; seats?: number; cargo_kg?: number;
  mine?: boolean; garage?: boolean;
}
/** Ladepunkt in der Naehe (#104): Wallbox/Ladesaeule; `power` = Netz | Solarstrom/Speicher (island) | null (kein Strom). */
export interface DriveCharger {
  id: string; kind: 'public' | 'private' | 'wallbox'; kw: number; dist_m?: number; in_reach: boolean;
  power: 'grid' | 'island' | null;
}
export interface DriveStatus {
  available: boolean; reason?: string | null; in_vehicle?: boolean; vehicle?: DriveVehicle | null;
  passengers?: number; canister_l?: number; chargers?: DriveCharger[];
}
export interface DriveModePlan {
  mode: DriveMode; label: string; available: boolean; reason?: string | null;
  distance_m?: number; minutes?: number; stuck_p?: number; noise?: string; warnings?: string[];
  fuel?: { unit: 'l' | 'kwh'; need: number; have: number; range_km: number | null };
  polyline_m?: number[][]; classes?: Record<string, number>;
}
export interface DrivePlan {
  available: boolean; reason?: string | null; ready?: boolean; ready_reason?: string | null;
  recommended?: DriveMode | null; modes: Partial<Record<DriveMode, DriveModePlan>>;
}
export interface DriveGo {
  ok: boolean; reason?: string | null; narration?: string | null; events?: GameEvent[]; state?: State;
  arrived?: boolean; stuck?: boolean; died?: boolean;
  result?: { polyline_m?: number[][]; minutes?: number; distance_m?: number };
}
export interface DriveTarget { place?: string; cell?: string }

/** Schnittstelle fuer die Uebersichtskarte (Ziel waehlen -> Plan -> Los). */
export interface DriveHooks {
  active(): boolean;
  plan(target: DriveTarget, mode: DriveMode): Promise<DrivePlan>;
  go(target: DriveTarget, mode: DriveMode): Promise<DriveGo>;
}

async function jget<T>(url: string): Promise<T> {
  const r = await fetch(url);
  const t = await r.text();
  if (!r.ok || t.trimStart().startsWith('<')) throw new Error(`HTTP ${r.status}`);
  return JSON.parse(t) as T;
}
async function jpost<T>(url: string, body: unknown): Promise<T> {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const t = await r.text();
  if (t.trimStart().startsWith('<')) throw new Error(`HTTP ${r.status}`);
  const j = JSON.parse(t) as T & { error?: string };
  if (!r.ok) throw new Error(j.error ?? `HTTP ${r.status}`);
  return j;
}

export const driveApi = {
  status: (vehicle?: string) => jget<DriveStatus>(vehicle ? `/api/drive?vehicle=${encodeURIComponent(vehicle)}` : '/api/drive'),
  plan: (t: DriveTarget, mode?: DriveMode) => jpost<DrivePlan>('/api/drive/plan', { ...t, mode }),
  go: (t: DriveTarget, mode: DriveMode) => jpost<DriveGo>('/api/drive/go', { ...t, mode }),
  act: (what: 'enter' | 'breakin' | 'hotwire' | 'jump' | 'refuel' | 'unstick' | 'leave' | 'charge', body: Record<string, unknown> = {}) =>
    jpost<DriveGo & { drive?: DriveStatus }>(`/api/drive/${what}`, body),
};

export const fmtMinutes = (m: number): string => (m < 1 ? '< 1 min' : m < 60 ? `${Math.round(m)} min` : `${(m / 60).toFixed(1).replace('.', ',')} h`);
export const fmtMeters = (m: number): string => (m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(1).replace('.', ',')} km`);
const TYPE_DE: Record<string, string> = {
  car: 'Pkw', car_electric: 'Elektroauto', van: 'Transporter', truck: 'Lkw', tractor: 'Traktor', excavator: 'Bagger',
  wheel_loader: 'Radlader', motorcycle: 'Motorrad',
};
export const vehicleName = (t: string): string => TYPE_DE[t] ?? t.replace(/_/g, ' ');
export const fuelText = (v: { unit: 'l' | 'kwh'; amount: number | null; capacity: number }): string =>
  v.amount === null ? 'kein Antrieb' : `${v.amount.toFixed(v.unit === 'l' ? 0 : 1)} / ${v.capacity.toFixed(0)} ${v.unit === 'l' ? 'l' : 'kWh'}`;

export interface DriveHost {
  /** Ergebnis einer Fahrzeug-Aktion (Erzaehlung, Ereignisse, neuer Zustand) ins Spiel uebernehmen. */
  onResult(r: DriveGo): void;
  /** Uebersichtskarte oeffnen, um ein Ziel zu waehlen. */
  openMap(): void;
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

/** Kleines Panel "Fahrzeug": Zustand des angeklickten bzw. des eigenen Fahrzeugs und seine Aktionen. */
export class DrivePanel {
  readonly root = el('div', 'drvpanel hidden');
  private vid: string | null = null;
  private inVehicle = false;
  private busy = false;

  constructor(private host: DriveHost, parent: HTMLElement) {
    parent.append(this.root);
  }

  /** Spielzustand: sitzt die Figur im Fahrzeug? Dann Panel zeigen (bis zum Aussteigen). */
  setState(st: State): void {
    const inV = !!st.drive?.in_vehicle;
    if (inV) {
      this.vid = st.drive!.vehicle;
      if (!this.inVehicle || !this.root.classList.contains('hidden')) void this.open(this.vid!); // beim Einsteigen oeffnen, sonst nur auffrischen
    } else if (this.inVehicle) {
      this.close();
    }
    this.inVehicle = inV;
  }

  get active(): boolean {
    return this.inVehicle;
  }

  close(): void {
    this.root.classList.add('hidden');
  }

  /** Panel fuer ein Fahrzeug oeffnen (nach dem Hinlaufen). */
  async open(vid: string): Promise<void> {
    this.vid = vid;
    let s: DriveStatus;
    try {
      s = await driveApi.status(vid);
    } catch (e) {
      this.msg(`Fahrzeug-Zustand nicht verfügbar: ${(e as Error).message}`);
      return;
    }
    this.render(s);
  }

  private msg(t: string): void {
    const m = this.root.querySelector('.drvmsg');
    if (m) m.textContent = t;
  }

  private render(s: DriveStatus): void {
    const r = this.root;
    r.replaceChildren();
    r.classList.remove('hidden');
    const head = el('div', 'drvhead');
    const x = el('button', 'x', '×');
    x.title = 'Schließen';
    x.addEventListener('click', () => this.close());
    const v = s.vehicle && s.vehicle.id === this.vid ? s.vehicle : null;
    head.append(el('b', undefined, v ? vehicleName(v.type) : 'Fahrzeug'), x);
    r.append(head);
    if (!s.available) {
      r.append(el('p', 'drvmsg', s.reason ?? 'Fahren ist hier nicht verfügbar'));
      return;
    }
    const inV = !!s.in_vehicle && v !== null;
    if (v) {
      const st = v.start;
      const bits = [`${vehicleName(v.type)}`, `${v.unit === 'kwh' ? 'Akku' : 'Tank'}: ${fuelText(v)}${v.level !== null ? ` (${Math.round(v.level * 100)} %)` : ''}`];
      bits.push(v.locked ? 'verschlossen' : 'unverschlossen');
      if (v.wired) bits.push('kurzgeschlossen');
      else if (v.key_in) bits.push('Schlüssel steckt');
      else if (st?.key) bits.push('Schlüssel vorhanden');
      else bits.push('kein Schlüssel');
      if (v.flat) bits.push('Starterbatterie leer');
      if (v.stuck) bits.push('festgefahren');
      if (s.passengers) bits.push(`${s.passengers} Mitfahrer`);
      r.append(el('p', 'drvinfo', bits.join(' · ')));
    } else r.append(el('p', 'drvinfo', 'Du hast dieses Fahrzeug noch nicht benutzt.'));
    const acts = el('div', 'drvacts');
    const btn = (txt: string, title: string, fn: () => void, off = false) => {
      const b = el('button', 'btn', txt);
      b.title = title;
      b.disabled = off || this.busy;
      b.addEventListener('click', fn);
      acts.append(b);
    };
    const st = v?.start;
    if (!inV) {
      btn('Einsteigen', 'In das Fahrzeug steigen', () => void this.act('enter'));
      if (st?.locked) btn('Aufbrechen', st.can_break_in ? 'Scheibe einschlagen (laut)' : 'Braucht Werkzeug; ohne Werkzeug: Fahrzeug anklicken, Objektmenü „Scheibe einschlagen“', () => void this.act('breakin'), !st.can_break_in);
    } else {
      if (!st?.key && !st?.wired) btn('Kurzschließen', `Werkzeug und Geschick (Chance ca. ${Math.round((st?.p_hotwire ?? 0) * 100)} %)`, () => void this.act('hotwire'), !st?.can_hotwire);
      if (v?.stuck) btn('Freischaufeln', 'Festgefahrenes Fahrzeug befreien', () => void this.act('unstick'));
      btn('Ziel wählen …', 'Karte öffnen: Ziel anklicken, Modus wählen, losfahren', () => this.host.openMap(), !!v?.stuck);
      btn('Aussteigen', 'Fahrzeug verlassen', () => void this.act('leave'));
    }
    if (v?.flat) btn('Starthilfe', 'Starthilfekabel + zweites Fahrzeug oder Ersatzbatterie', () => void this.act('jump'), !st?.can_jump);
    if (v && v.unit === 'l') {
      btn('Tanken (Kanister)', `Kraftstoffkanister im Gepäck: ${(s.canister_l ?? 0).toFixed(0)} l`, () => void this.act('refuel', { source: 'canister' }), !(s.canister_l ?? 0));
      btn('Tanken (Zapfsäule)', 'braucht Strom und eine Zapfsäule beim Fahrzeug', () => void this.act('refuel', { source: 'pump' }), !v.pumps?.length);
    }
    if (v && v.unit === 'kwh') {
      const ch = s.chargers?.find((c) => c.in_reach);
      const why = !ch ? 'braucht eine Wallbox oder Ladesäule beim Fahrzeug' : ch.power ? `${ch.kw.toFixed(0)} kW, ${ch.power === 'grid' ? 'Netzstrom' : 'Solarstrom/Speicher'}` : 'der Ladepunkt hat keinen Strom';
      btn('Laden', why, () => void this.act('charge', ch ? { charger: ch.id } : {}), !ch || !ch.power);
    }
    r.append(acts, el('p', 'drvmsg'));
  }

  /** Klick auf eine Wallbox/Ladesaeule: das E-Auto in Reichweite laden (nach dem Hinlaufen). */
  async charge(chargerId: string): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      const r = await driveApi.act('charge', { charger: chargerId });
      this.host.onResult(r);
      if (!r.ok && !r.narration) this.host.onResult({ ...r, narration: r.reason ?? 'Das Laden geht nicht' });
    } catch (e) {
      this.host.onResult({ ok: false, narration: `Fehler: ${(e as Error).message}` });
    } finally {
      this.busy = false;
    }
  }

  private async act(what: 'enter' | 'breakin' | 'hotwire' | 'jump' | 'refuel' | 'unstick' | 'leave' | 'charge', extra: Record<string, unknown> = {}): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    this.msg('…');
    try {
      const r = await driveApi.act(what, { vehicle: this.vid, ...extra });
      this.host.onResult(r);
      if (r.drive) this.render(r.drive);
      if (!r.ok) this.msg(r.reason ?? 'Das geht nicht');
    } catch (e) {
      this.msg(`Fehler: ${(e as Error).message}`);
    } finally {
      this.busy = false;
    }
  }
}

/** Route (globale Meter) mit konstanter Geschwindigkeit ablaufen: `step(x, y, angle)` pro Frame, Ende -> resolve. */
export function animateRoute(points: number[][], ms: number, step: (x: number, y: number, ang: number) => void): Promise<void> {
  return new Promise((resolve) => {
    if (points.length < 2) return resolve();
    const seg: number[] = [];
    let total = 0;
    for (let i = 1; i < points.length; i++) {
      const d = Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]);
      seg.push(d);
      total += d;
    }
    const t0 = performance.now();
    const tick = () => {
      const f = Math.min(1, (performance.now() - t0) / ms);
      let target = f * total, i = 0;
      while (i < seg.length - 1 && target > seg[i]) target -= seg[i++];
      const t = seg[i] > 0 ? Math.min(1, target / seg[i]) : 1;
      const a = points[i], b = points[i + 1];
      step(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, (Math.atan2(b[0] - a[0], -(b[1] - a[1])) * 180) / Math.PI);
      if (f < 1) requestAnimationFrame(tick);
      else resolve();
    };
    requestAnimationFrame(tick);
  });
}
