// Spiel-Oberflaeche (HTML-Overlay): Erzaehl-Protokoll, Freitext-Eingabe, Statusleiste, Hinweise.
import type { GameEvent, Labelled, Phone, State } from './api';
import './ui.css';

export interface UiHandlers {
  onSubmit(text: string): void;
  onFocus(focused: boolean): void;
  onNewGame(): void;
  onInventory(): void;
  onPhone(): void;
  onMap?(): void;
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function weatherIcon(kind: string, night: boolean): string {
  switch (kind) {
    case 'clear': return night ? '🌙' : '☀️';
    case 'cloudy': return '☁️';
    case 'rain': return '🌧️';
    case 'thunder': return '⛈️';
    case 'fog': return '🌫️';
    case 'snow': return '🌨️';
    case 'frost': return '🧊';
    default: return '·';
  }
}

export class GameUI {
  readonly root = el('div', 'ui-root hidden');
  private bar = el('div', 'statusbar');
  private log = el('div', 'log');
  private input = el('input');
  private send = el('button', 'btn primary', 'Los');
  private toasts = el('div', 'toasts');
  private waitEl: HTMLElement | null = null;
  private phoneBtn = el('button', 'btn phonebtn', 'Handy (M)');
  private mapBtn = el('button', 'btn', 'Karte (K)');
  private floors = el('div', 'floors hidden'); // Etagenanzeige (Stockwerke, #83)

  constructor(private h: UiHandlers) {
    const side = el('div', 'side');
    side.append(el('h2', undefined, 'Protokoll'), this.log);
    const form = el('form', 'act');
    this.input.type = 'text';
    this.input.placeholder = 'Was tust du?';
    this.input.autocomplete = 'off';
    this.input.maxLength = 400;
    form.append(this.input, this.send);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const t = this.input.value.trim();
      if (!t || this.input.disabled) return;
      this.input.value = '';
      this.h.onSubmit(t);
    });
    this.input.addEventListener('focus', () => this.h.onFocus(true));
    this.input.addEventListener('blur', () => this.h.onFocus(false));
    // Tasten im Eingabefeld gehoeren dem Feld (WASD/H/G/P duerfen nichts ausloesen)
    for (const t of ['keydown', 'keyup'] as const) this.input.addEventListener(t, (e) => e.stopPropagation());
    this.input.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') this.input.blur();
    });
    side.append(form);
    this.phoneBtn.addEventListener('click', () => this.h.onPhone());
    this.mapBtn.addEventListener('click', () => this.h.onMap?.());
    this.root.append(this.bar, this.toasts, this.floors, side);
    document.body.append(this.root);
    // Statusleiste bricht um; Spielfläche und Hinweise folgen ihrer tatsächlichen Höhe
    new ResizeObserver(() => {
      const h = Math.ceil(this.bar.getBoundingClientRect().height);
      if (h && `${h}px` !== document.documentElement.style.getPropertyValue('--bar-h')) {
        document.documentElement.style.setProperty('--bar-h', `${h}px`);
        window.dispatchEvent(new Event('resize'));
      }
    }).observe(this.bar);
  }

  show(): void {
    this.root.classList.remove('hidden');
    document.body.classList.add('playing');
    window.dispatchEvent(new Event('resize')); // Phaser (RESIZE) an die neue Flaeche anpassen
  }

  hide(): void {
    this.root.classList.add('hidden');
    document.body.classList.remove('playing');
    window.dispatchEvent(new Event('resize'));
  }

  clear(): void {
    this.log.replaceChildren();
    this.toasts.replaceChildren();
  }

  focusInput(): void {
    this.input.focus();
  }

  /** Freitext-Zeile vorbelegen (z. B. "Kühlschrank: ") und fokussieren, Cursor ans Ende. */
  prefill(text: string): void {
    this.input.value = text;
    this.input.focus();
    this.input.setSelectionRange(text.length, text.length);
  }

  private append(cls: string, text: string): HTMLElement {
    const p = el('p', cls, text);
    this.waitEl ? this.log.insertBefore(p, this.waitEl) : this.log.append(p);
    this.log.scrollTop = this.log.scrollHeight;
    return p;
  }

  private lastNarr = '';
  narrate(text: string): void {
    this.lastNarr = text;
    for (const para of text.split(/\n{2,}/)) if (para.trim()) this.append('narr', para.trim());
  }
  you(text: string): void {
    this.append('you', text);
  }
  system(text: string): void {
    this.append('sys', text);
  }
  /** Ereignis: Protokollzeile + kurzer Hinweis oben. */
  event(e: GameEvent): void {
    const norm = (s: string) => s.toLowerCase().replace(/\s+/g, ' ').trim();
    // Entdeckungen und Ereignisse, die schon in der eben gezeigten Erzählung stehen, nicht doppelt protokollieren
    if (e.kind !== 'discovery' && !(this.lastNarr && norm(this.lastNarr).includes(norm(e.text)))) this.append(`ev ${e.kind}`, e.text);
    const t = el('div', `toast ${e.kind}`, e.text);
    this.toasts.append(t);
    window.setTimeout(() => (t.style.opacity = '0'), 4500);
    window.setTimeout(() => t.remove(), 5100);
    while (this.toasts.children.length > 4) this.toasts.firstElementChild?.remove();
  }

  /** Ladeanzeige: Eingabe gesperrt, solange der Server antwortet. */
  busy(on: boolean): void {
    this.input.disabled = on;
    this.send.disabled = on;
    this.waitEl?.remove();
    this.waitEl = null;
    if (on) {
      const w = el('p', 'wait');
      w.append('Einen Moment', el('span', undefined, '.'), el('span', undefined, '.'), el('span', undefined, '.'));
      this.log.append(w);
      this.waitEl = w;
      this.log.scrollTop = this.log.scrollHeight;
    } else if (document.body.classList.contains('playing')) this.input.focus();
  }

  /** Handy-Knopf: Zaehler fuer Ungelesenes, gedimmt bei leerem Akku/ohne Handy. */
  setPhone(p: Phone): void {
    const n = p.available ? p.unread.messages + p.unread.social : 0;
    this.phoneBtn.textContent = n ? `Handy (M) · ${n}` : 'Handy (M)';
    this.phoneBtn.classList.toggle('dim', !p.available);
    this.phoneBtn.title = p.available ? `Akku ${p.battery_pct} %` : (p.reason ?? '');
  }

  /** Etagenanzeige: alle Ebenen des Starthauses, die der Figur hervorgehoben; Hinweis, wenn der Aufzug steht. */
  setBuilding(b: State['building'], level: number): void {
    this.floors.classList.toggle('hidden', !b);
    if (!b) return;
    const rows = [...b.levels].sort((x, y) => y.level - x.level).map((l) => {
      const r = el('div', `floor${l.level === level ? ' cur' : ''}`);
      r.title = l.name;
      r.append(el('span', 'fn', l.level < 0 ? 'UG' : l.level === 0 ? 'EG' : `${l.level}. OG`));
      return r;
    });
    const lift = b.shafts.some((s) => s.kind === 'elevator');
    const note = lift ? el('div', `lift${b.elevator_power ? '' : ' off'}`, b.elevator_power ? 'Aufzug' : 'Aufzug steht') : null;
    this.floors.replaceChildren(el('div', 'ftitle', 'Etage'), ...rows, ...(note ? [note] : []));
  }

  /** Datum/Wochentag, Tag-/Nacht-Symbol, Wetter, Temperatur, Wind und Schneehöhe (#103); fehlt ohne Natur-Daten. */
  private natureChips(s: State): HTMLElement[] {
    const out: HTMLElement[] = [];
    const sym = (icon: string, text: string, cls: string, title?: string) => {
      const c = el('span', `chip nat ${cls}`);
      c.append(el('span', 'ico', icon), text);
      if (title) c.title = title;
      return c;
    };
    if (s.date) {
      const wd = s.date.weekday_de ?? '';
      out.push(sym('📅', `${wd ? `${wd}, ` : ''}${s.date.text}`, 'date'));
    }
    if (s.sun) {
      const night = s.sun.phase === 'nacht';
      const dusk = s.sun.phase === 'daemmerung';
      out.push(sym(night ? '🌙' : dusk ? '🌅' : '☀️', s.time.clock, 'clock', s.sun.sunrise ? `Sonnenaufgang ${s.sun.sunrise}, Sonnenuntergang ${s.sun.sunset}` : undefined));
    }
    const w = s.weather;
    if (w) {
      const night = s.sun?.phase === 'nacht';
      out.push(sym(weatherIcon(w.kind, night), w.label, 'wx'));
      out.push(sym('🌡️', `${w.temp_c.toFixed(1).replace('.', ',')} °C`, `temp${w.temp_c <= 0 ? ' cold' : ''}`));
      const dirs = ['N', 'NO', 'O', 'SO', 'S', 'SW', 'W', 'NW'];
      out.push(sym('💨', `${w.wind_ms.toFixed(0)} m/s ${dirs[Math.round(w.wind_dir / 45) % 8]}`, 'wind', 'Windgeschwindigkeit und Richtung, aus der er weht'));
    }
    const cm = s.ground?.snow_cm ?? 0;
    if (cm >= 0.5) out.push(sym('❄️', `${cm < 10 ? cm.toFixed(1).replace('.', ',') : Math.round(cm)} cm`, `snow${cm >= 15 ? ' warn' : ''}`, 'Schneehöhe'));
    return out;
  }

  setState(s: State): void {
    this.setBuilding(s.building, s.player.level ?? 0);
    const st = s.status;
    const chip = (label: string, v: string, cls = '') => {
      const c = el('span', `chip ${cls}`);
      c.append(el('b', undefined, label), v);
      return c;
    };
    // Alle Statuswerte: 0..1, 1 = bestmöglich (satt, ausgeruht, gesund, gefasst)
    const level = (l: string, x: Labelled) => chip(l, x.label, x.value < 0.2 ? 'bad' : x.value < 0.4 ? 'warn' : '');
    const time = el('span', 'time', s.sun ? `Tag ${s.time.day + 1}` : `Tag ${s.time.day + 1}, ${s.time.clock}`);
    const nodes: HTMLElement[] = [
      time,
      ...this.natureChips(s),
      chip('Ort', s.player.level ? `${s.player.node_name} (${s.player.level < 0 ? 'Keller' : `${s.player.level}. OG`})` : s.player.node_name),
      level('Hunger', st.hunger),
      level('Durst', st.thirst),
      level('Müde', st.fatigue),
      level('Stimmung', st.mood),
      level('Gesundheit', st.health),
    ];
    if (st.illness) nodes.push(chip('Krank', st.illness, 'bad'));
    nodes.push(
      chip('Last', `${st.load_kg.toFixed(1)}/${st.capacity_kg.toFixed(0)} kg`, st.load_kg > st.capacity_kg * 0.9 ? 'warn' : ''),
      chip('Strom', st.power ? 'ja' : 'aus', st.power ? 'good' : 'warn'),
      chip('Wasser', st.water ? 'ja' : 'aus', st.water ? 'good' : 'warn'),
    );
    const grow = el('span', 'grow');
    const ib = el('button', 'btn inv', 'Inventar (I)');
    ib.addEventListener('click', () => this.h.onInventory());
    const nb = el('button', 'btn', 'Neues Spiel');
    nb.addEventListener('click', () => this.h.onNewGame());
    this.bar.replaceChildren(...nodes, grow, this.mapBtn, this.phoneBtn, ib, nb);
  }
}
