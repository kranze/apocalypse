// Smartphone-Overlay (#75): reine Darstellung. Zustand und Inhalt kommen vom Server (GET /api/phone,
// POST /api/phone/open|action); jede Handlung (lesen, anrufen, posten, laden ...) ist eine Sim-Kern-Aktion
// und kostet dort Spielzeit und Akku. Hier wird nichts berechnet oder gebucht.
import type { Api, ContactPerson, Phone, PhoneAppId, PhoneContent, PhoneResp } from './api';
import './phone.css';

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

export interface PhoneHost {
  api: Api;
  /** Handlung ausfuehren (Zug-Warteschlange); Ergebnis (Protokoll, Zustand) uebernimmt der Host. */
  act(app: PhoneAppId, action: string, params?: Record<string, unknown>): Promise<PhoneResp>;
  /** Spieltasten sperren, solange das Handy offen ist. */
  setKeyboard(on: boolean): void;
  onToggle(open: boolean): void;
}

const ICONS: Record<PhoneAppId, string> = { messages: '✉', calls: '☎', social: '◎', contacts: '☺', news: '▤', flashlight: '☀', settings: '⚙' };
const PAD = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#'];
const KIND_LABEL: Record<string, string> = { lebenszeichen: 'Lebenszeichen', suche: 'Suche', hilfe_angebot: 'Hilfe anbieten', frage_lage: 'Frage zur Lage' };
const ASK: Record<string, string> = { melden: 'melden', auskunft: 'Auskunft', treffen: 'Treffen' };
const fmt = (m: number): string => (m < 1 ? '< 1 min' : `${Math.round(m)} min`);
const pct = (x: number): string => `${x.toFixed(1).replace('.', ',')} %`;

export class PhoneOverlay {
  readonly root = el('div', 'phone hidden');
  private status = el('div', 'ph-status');
  private screen = el('div', 'ph-screen');
  private nav = el('div', 'ph-nav');
  private notice = el('div', 'ph-notice hidden');
  private ph: Phone | null = null;
  private app: PhoneAppId | null = null;
  private content: PhoneContent | null = null;
  private busy = false;
  private seq = 0;
  // UI-Zustand je App (ueberlebt das Neuzeichnen)
  private thread: string | null = null;
  private tab: Record<string, string> = {};
  private channel = 'all';
  private compose = false;
  private replyTo: string | null = null;
  private dial = '';
  private person: string | null = null;
  private cOffer = 'none';
  private cDir = 'open';
  private cChan = 'messenger';

  constructor(private h: PhoneHost, parent: HTMLElement) {
    const home = el('button', 'ph-home');
    home.title = 'Startbildschirm';
    home.addEventListener('click', () => this.goHome());
    const back = el('button', 'ph-back', '‹');
    back.title = 'Zurück';
    back.addEventListener('click', () => this.back());
    const close = el('button', 'ph-x', '×');
    close.title = 'Handy weglegen (Esc / M)';
    close.addEventListener('click', () => this.toggle(false));
    this.nav.append(back, home, close);
    const body = el('div', 'ph-body');
    body.append(this.status, this.notice, this.screen, this.nav);
    this.root.append(body);
    parent.append(this.root);
    // Tippen im Handy gehoert dem Feld: Spieltasten (WASD, I, H, G, P, T, M) loesen nichts aus
    for (const t of ['keydown', 'keyup'] as const)
      this.root.addEventListener(t, (e) => {
        const tg = e.target as HTMLElement;
        if (tg.matches('input, textarea, select')) {
          if (t === 'keydown' && (e as KeyboardEvent).key === 'Escape') tg.blur();
          e.stopPropagation();
        }
      });
    window.addEventListener('keydown', (e) => {
      if (!document.body.classList.contains('playing') || e.ctrlKey || e.metaKey || e.altKey) return;
      const tg = e.target as HTMLElement | null;
      if (tg?.matches?.('input, textarea, select')) return;
      if (e.key === 'm' || e.key === 'M') this.toggle();
      else if (e.key === 'Escape' && this.isOpen()) this.toggle(false);
    });
  }

  isOpen(): boolean {
    return !this.root.classList.contains('hidden');
  }

  toggle(open?: boolean): void {
    const on = open ?? !this.isOpen();
    if (on === this.isOpen()) return;
    this.root.classList.toggle('hidden', !on);
    document.querySelector('.btn.phonebtn')?.classList.toggle('on', on);
    this.h.setKeyboard(!on);
    this.h.onToggle(on);
    if (on) void this.open(this.app);
    else (document.activeElement as HTMLElement | null)?.blur?.();
  }

  reset(): void {
    this.toggle(false);
    this.app = null;
    this.content = null;
    this.ph = null;
    this.thread = null;
    this.person = null;
    this.compose = false;
    this.replyTo = null;
    this.dial = '';
    this.root.classList.remove('light');
  }

  /** Neuer Telefon-Zustand (z. B. nach jedem Zug): Statuszeile aktualisieren. */
  setPhone(p: Phone): void {
    this.ph = p;
    if (this.isOpen()) this.drawStatus();
  }

  private async open(app: PhoneAppId | null): Promise<void> {
    const mine = ++this.seq;
    try {
      const r = app ? await this.h.api.phoneOpen(app) : null;
      if (mine !== this.seq) return;
      if (r) {
        this.ph = r.phone;
        this.content = r.content;
      } else {
        this.ph = await this.h.api.phone();
        this.content = null;
      }
    } catch (e) {
      if (mine === this.seq) this.say(`Fehler: ${(e as Error).message}`, true);
      return;
    }
    this.draw();
  }

  private goHome(): void {
    this.notice.classList.add('hidden');
    this.app = null;
    this.content = null;
    this.thread = null;
    this.person = null;
    this.compose = false;
    this.replyTo = null;
    void this.open(null);
  }

  private back(): void {
    if (this.thread) this.thread = null;
    else if (this.compose || this.replyTo) {
      this.compose = false;
      this.replyTo = null;
    } else return this.goHome();
    this.draw();
  }

  private async openApp(app: PhoneAppId): Promise<void> {
    this.notice.classList.add('hidden');
    this.app = app;
    this.thread = null;
    this.compose = false;
    this.replyTo = null;
    await this.open(app);
  }

  /** Eine Sim-Kern-Aktion ausfuehren: kurz "…", dann Ergebnis. */
  private async run(action: string, params: Record<string, unknown> = {}, app: PhoneAppId | null = this.app): Promise<PhoneResp | null> {
    if (this.busy || !app) return null;
    this.busy = true;
    this.root.classList.add('busy');
    this.say('…');
    try {
      const r = await this.h.act(app, action, params);
      this.ph = r.phone;
      this.content = r.content;
      this.say(this.summary(r), !r.ok);
      return r;
    } catch (e) {
      this.say(`Fehler: ${(e as Error).message}`, true);
      return null;
    } finally {
      this.busy = false;
      this.root.classList.remove('busy');
      this.draw();
    }
  }

  private summary(r: PhoneResp): string {
    if (!r.ok) return r.reason ?? 'Das geht nicht.';
    const bits: string[] = [];
    if (r.minutes > 0) bits.push(fmt(r.minutes));
    if (r.battery_delta_pct) bits.push(`Akku ${r.battery_delta_pct > 0 ? '+' : '−'}${pct(Math.abs(r.battery_delta_pct))}`);
    return bits.length ? `Erledigt · ${bits.join(' · ')}` : 'Erledigt';
  }

  private say(text: string, bad = false): void {
    this.notice.textContent = text;
    this.notice.classList.toggle('bad', bad);
    this.notice.classList.remove('hidden');
  }

  // ---- Zeichnen ---------------------------------------------------------------------------------

  private draw(): void {
    this.drawStatus();
    this.root.classList.toggle('light', !!this.ph?.flashlight && this.app === 'flashlight');
    const p = this.ph;
    this.screen.replaceChildren();
    if (!p) return void this.screen.append(el('p', 'ph-hint', 'Lädt …'));
    if (!p.available) return this.drawOff(p);
    if (!this.app) return this.drawHome(p);
    const c = this.content ?? {};
    const draw = { messages: () => this.drawMessages(p, c), calls: () => this.drawCalls(p, c), social: () => this.drawSocial(p, c),
      contacts: () => this.drawContacts(c),
      news: () => this.drawNews(p, c), flashlight: () => this.drawFlash(p), settings: () => this.drawSettings(p, c) }[this.app];
    const head = el('h3', 'ph-title', p.apps.find((a) => a.id === this.app)?.name ?? '');
    this.screen.append(head);
    draw();
  }

  private drawStatus(): void {
    const p = this.ph;
    const bars = el('span', 'ph-bars');
    const n = p?.network;
    for (let i = 1; i <= 4; i++) bars.append(el('i', n && i <= n.bars ? 'on' : ''));
    const net = el('span', 'ph-net', !p || !p.network ? '' : p.network.bars === 0 ? 'Kein Netz' : p.network.online ? '' : 'kein Internet');
    const wifi = el('span', `ph-wifi${n?.wifi ? ' on' : ''}`, n?.wifi ? 'WLAN' : '');
    const b = p?.battery_pct;
    const bat = el('span', `ph-bat${b !== null && b !== undefined && b <= 15 ? ' low' : ''}`, b === null || b === undefined ? '' : `${b} %`);
    this.status.replaceChildren(el('b', undefined, p ? p.clock : ''), el('span', 'grow'), bars, net, wifi, bat);
  }

  private drawOff(p: Phone): void {
    const off = el('div', 'ph-off');
    off.append(el('div', 'ph-bolt', p.reason_code === 'no_phone' ? '∅' : '⚡'), el('p', undefined, p.reason ?? 'Das Handy ist aus.'));
    if (p.reason_code === 'battery_empty') {
      const b = el('button', 'btn primary', 'Am Strom laden (60 min)');
      b.disabled = !p.can_charge || this.busy;
      b.addEventListener('click', () => void this.run('charge', { minutes: 60 }, 'settings'));
      off.append(b);
      if (!p.can_charge && p.can_charge_reason) off.append(el('p', 'ph-hint', p.can_charge_reason));
    }
    this.screen.append(off);
  }

  private drawHome(p: Phone): void {
    const grid = el('div', 'ph-grid');
    for (const a of p.apps) {
      const b = el('button', 'ph-app');
      b.append(el('span', 'ph-ico', ICONS[a.id] ?? '•'), el('span', 'ph-name', a.name));
      if (a.badge) b.append(el('span', 'ph-badge', String(a.badge)));
      b.addEventListener('click', () => void this.openApp(a.id));
      grid.append(b);
    }
    this.screen.append(grid);
  }

  private btn(label: string, fn: () => void, cls = '', disabled = false): HTMLButtonElement {
    const b = el('button', `btn ${cls}`.trim(), label);
    b.disabled = disabled || this.busy;
    b.addEventListener('click', fn);
    return b;
  }

  private drawMessages(p: Phone, c: PhoneContent): void {
    const unread = p.unread.messages;
    const bar = el('div', 'ph-bar');
    bar.append(this.btn(unread ? `Neue Nachrichten abrufen (${unread})` : 'Nach Neuem sehen', () => void this.run('read'), 'primary'));
    this.screen.append(bar);
    const th = c.threads ?? [];
    if (this.thread) {
      const t = th.find((x) => x.from === this.thread);
      this.screen.append(el('h4', 'ph-sub', this.thread));
      for (const m of t?.messages ?? []) {
        const b = el('div', 'ph-msg');
        b.append(el('div', 'ph-text', m.text), el('div', 'ph-when', m.wann));
        this.screen.append(b);
      }
      return;
    }
    if (!th.length) this.screen.append(el('p', 'ph-hint', 'Du hast noch keine Nachricht gelesen.'));
    for (const t of th) {
      const last = t.messages[t.messages.length - 1];
      const row = el('button', 'ph-row');
      row.append(el('b', undefined, t.from), el('span', 'ph-prev', last?.text ?? ''), el('span', 'ph-when', last?.wann ?? ''));
      row.addEventListener('click', () => {
        this.thread = t.from;
        this.draw();
      });
      this.screen.append(row);
    }
  }

  private drawCalls(_p: Phone, c: PhoneContent): void {
    const tab = this.tab.calls ?? 'contacts';
    this.screen.append(this.tabs('calls', [['contacts', 'Kontakte'], ['pad', 'Wählfeld'], ['log', 'Anrufliste']]));
    if (c.last_call) {
      const lc = el('div', 'ph-call');
      lc.append(el('b', undefined, `${c.last_call.name}, ${c.last_call.clock}`), el('p', undefined, c.last_call.text));
      this.screen.append(lc);
    }
    if (tab === 'contacts') {
      for (const k of c.contacts ?? []) {
        const row = el('div', 'ph-row static');
        const main = el('div', 'ph-rowmain');
        main.append(el('b', undefined, k.name));
        if (k.last_message) main.append(el('span', 'ph-prev', `„${k.last_message.text}“`));
        row.append(main, this.btn('Anrufen', () => void this.run('dial', { contact: k.target }), 'ph-small'));
        this.screen.append(row);
      }
    } else if (tab === 'pad') {
      const inp = el('input', 'ph-dial');
      inp.type = 'text';
      inp.value = this.dial;
      inp.placeholder = 'Nummer';
      inp.maxLength = 20;
      inp.addEventListener('input', () => (this.dial = inp.value));
      const pad = el('div', 'ph-pad');
      for (const k of PAD) {
        const b = el('button', 'btn', k);
        b.addEventListener('click', () => {
          this.dial = (this.dial + k).slice(0, 20);
          inp.value = this.dial;
        });
        pad.append(b);
      }
      const go = this.btn('Wählen', () => this.dial && void this.run('dial', { number: this.dial }), 'primary');
      this.screen.append(inp, pad, go);
    } else {
      if (!(c.calls ?? []).length) this.screen.append(el('p', 'ph-hint', 'Noch keine Anrufe.'));
      for (const k of c.calls ?? []) {
        const row = el('div', 'ph-row static');
        const main = el('div', 'ph-rowmain');
        main.append(el('b', undefined, k.name), el('span', 'ph-prev', k.text));
        row.append(main, el('span', 'ph-when', k.clock));
        this.screen.append(row);
      }
    }
  }

  private tabs(key: string, items: [string, string][]): HTMLElement {
    const t = el('div', 'ph-tabs');
    const cur = this.tab[key] ?? items[0][0];
    for (const [id, label] of items) {
      const b = el('button', `ph-tab${cur === id ? ' sel' : ''}`, label);
      b.addEventListener('click', () => {
        this.tab[key] = id;
        this.draw();
      });
      t.append(b);
    }
    return t;
  }

  // ---- Kontakte (#98) ---------------------------------------------------------------------------
  private drawContacts(c: PhoneContent): void {
    const w = c.window;
    if (!w) return void this.screen.append(el('p', 'ph-hint', 'Lädt …'));
    if (this.person) {
      const who = (c.people ?? []).find((x) => x.sid === this.person);
      if (who) return this.drawPerson(c, who);
      this.person = null;
    }
    // Netzfenster: Zeitdruck sichtbar machen
    const box = el('div', `ph-window ${w.phase}`);
    box.append(el('b', undefined, w.label));
    const bar = el('div', 'ph-urg');
    const fill = el('i');
    fill.style.width = `${Math.round(w.urgency * 100)}%`;
    bar.append(fill);
    box.append(bar);
    const chans = el('div', 'ph-chips');
    for (const ch of w.channels) {
      const left = ch.closes_in_min === null ? '' : ch.closes_in_min <= 0 ? '' : ` · noch ${ch.closes_in_min >= 2880 ? Math.round(ch.closes_in_min / 1440) + ' T' : ch.closes_in_min >= 120 ? Math.round(ch.closes_in_min / 60) + ' h' : Math.round(ch.closes_in_min) + ' min'}`;
      const chip = el('span', `ph-chip${ch.open ? ' sel' : ''}`, `${ch.name.replace(/ \(.*\)$/, '')}${ch.open ? left : ' · zu'}`);
      if (ch.note) chip.title = ch.note;
      chans.append(chip);
    }
    box.append(chans);
    this.screen.append(box);
    if (c.companion) this.screen.append(el('p', 'ph-hint', `Begleiter: ${c.companion.name}${c.queue?.length ? ` · ${c.queue.length} wartet auf einen Platz` : ''}`));
    for (const ev of c.events ?? []) this.screen.append(el('p', 'ph-hint', ev.text));
    const bar2 = el('div', 'ph-bar');
    for (const k of ['cb', 'ham'] as const) {
      const r = c.radio?.[k];
      if (!r) continue;
      const b = this.btn(k === 'cb' ? 'CB-Funk abhören' : 'Amateurfunk abhören', () => void this.run('scan', { channel: k }), '', !r.available);
      if (!r.available && r.why) b.title = r.why;
      bar2.append(b);
    }
    this.screen.append(bar2);
    const people = c.people ?? [];
    if (!people.length) this.screen.append(el('p', 'ph-hint', 'Noch kennst du niemanden. Lies den Feed (Social) oder höre den Funk ab.'));
    for (const x of people) {
      const row = el('button', 'ph-item');
      const st = { none: '', open: 'im Gespräch', counter: 'Gegenvorschlag', agreed: 'verabredet', declined: 'abgelehnt', cancelled: 'abgesagt', missed: 'verpasst', arrived: 'angekommen' }[x.status];
      row.append(el('b', undefined, x.name), el('span', 'ph-dim', ` · ${x.km} km ${x.richtung} · ${x.site.kind === 'rural' ? 'Land' : x.site.kind === 'town' ? 'Stadt' : 'Großstadt'}${st ? ' · ' + st : ''}`));
      row.addEventListener('click', () => {
        this.person = x.sid;
        this.draw();
      });
      this.screen.append(row);
    }
  }

  private drawPerson(c: PhoneContent, x: ContactPerson): void {
    const NEED: Record<string, string> = { wasser: 'Wasser', nahrung: 'Nahrung', sicherheit: 'Sicherheit', unterkunft: 'Unterkunft', medizin: 'Medizin', gesellschaft: 'Gesellschaft' };
    const OFFER: Record<string, string> = { none: 'ohne Angebot', location: 'Ort: mein Zuhause', supplies: 'Vorräte', safety: 'Sicherheit', rural: 'Land (Wasser, Felder)', town: 'Stadt (Medizin, Material)', skills: 'Fähigkeiten', help: 'Hilfe' };
    const DIR: Record<string, string> = { open: 'offen lassen', you_come: 'du kommst zu mir', i_come: 'ich komme zu dir' };
    const CH: Record<string, string> = { messenger: 'Messenger', call: 'Anruf', cb: 'CB-Funk', ham: 'Amateurfunk' };
    this.screen.append(this.btn('‹ Kontakte', () => {
      this.person = null;
      this.draw();
    }));
    this.screen.append(el('h4', 'ph-sub', `${x.name}, ${x.beruf}`));
    const trust = x.trust === null ? 'noch unbekannt' : `${Math.round(x.trust * 100)} %`;
    this.screen.append(el('p', 'ph-hint', `${x.km} km Richtung ${x.richtung} (${x.ort}) · Vorräte: ${x.supplies} · Wasser: ${x.water} · Fähigkeiten: ${x.skills.join(', ')} · braucht: ${x.needs.length ? x.needs.map((n) => NEED[n] ?? n).join(', ') : 'nichts Dringendes'} · Vertrauen: ${trust}`));
    for (const m of x.log) this.screen.append(el('div', m.who === 'me' ? 'ph-msg me' : 'ph-msg', (m.who === 'system' ? '· ' : '') + m.text));
    if (x.meeting) {
      const m = x.meeting;
      this.screen.append(el('p', 'ph-hint', `Verabredet: ${m.who_moves === 'they' ? 'Er/sie kommt zu dir' : 'Du gehst zu ' + m.point.name}${m.km !== undefined ? ` (${m.km} km, ca. ${m.travel})` : ''}${m.arrive_text ? `. Ankunft etwa ${m.arrive_text}, Frist ${m.deadline_text}` : ''}. Bedingungen: ${m.conditions.map((q) => q.text).join(' ')}`));
    }
    const bar = el('div', 'ph-bar');
    if (x.status === 'counter') bar.append(this.btn('Gegenvorschlag annehmen', () => void this.run('accept_counter', { sid: x.sid, channel: this.cChan }), 'primary'));
    if (x.status === 'agreed') bar.append(this.btn('Absagen', () => void this.run('cancel', { sid: x.sid, channel: this.cChan })));
    this.screen.append(bar);
    if (x.status === 'agreed' || x.status === 'arrived') return;
    const f = el('form', 'ph-form');
    const ch = el('select');
    for (const [id, r] of Object.entries(x.channels)) {
      const o = new Option(`${CH[id] ?? id}${r.ok ? '' : ' (' + (r.why ?? 'nicht möglich') + ')'}`, id);
      o.disabled = !r.ok;
      ch.append(o);
    }
    if (x.channels[this.cChan]?.ok) ch.value = this.cChan;
    else {
      const first = Object.entries(x.channels).find(([, r]) => r.ok);
      if (first) ch.value = this.cChan = first[0];
    }
    ch.addEventListener('change', () => (this.cChan = ch.value));
    const offer = el('select');
    for (const o of c.offers ?? []) offer.append(new Option(OFFER[o] ?? o, o));
    offer.value = this.cOffer;
    offer.addEventListener('change', () => (this.cOffer = offer.value));
    const dir = el('select');
    for (const d of c.directions ?? []) dir.append(new Option(DIR[d] ?? d, d));
    dir.value = this.cDir;
    dir.addEventListener('change', () => (this.cDir = dir.value));
    const ta = el('textarea');
    ta.rows = 3;
    ta.maxLength = 600;
    ta.placeholder = 'Frei schreiben (oder nur Angebot wählen). Was du behauptest, prüft der Sim-Kern gegen die Wirklichkeit.';
    const send = this.btn('Senden', () => undefined, 'primary');
    send.type = 'submit';
    f.append(ch, offer, dir, ta, send);
    f.addEventListener('submit', (e) => {
      e.preventDefault();
      void this.run('talk', { sid: x.sid, channel: ch.value, offer: offer.value, direction: dir.value, text: ta.value.trim() || undefined });
    });
    this.screen.append(f);
  }

  private drawSocial(p: Phone, c: PhoneContent): void {
    if (this.compose) return this.drawCompose(c);
    const bar = el('div', 'ph-bar');
    const n = p.unread.social;
    bar.append(
      this.btn(n ? `Feed aktualisieren (${n} neu)` : 'Feed aktualisieren', () => void this.run('read'), 'primary'),
      this.btn('Schreiben', () => {
        this.compose = true;
        this.draw();
      }),
    );
    this.screen.append(bar);
    if (!p.network?.online) this.screen.append(el('p', 'ph-hint bad', 'Keine Internetverbindung – der Feed lädt nicht.'));
    this.screen.append(this.tabs('social', [['feed', 'Feed'], ['mine', 'Meine Beiträge']]));
    if ((this.tab.social ?? 'feed') === 'mine') return this.drawMine(c);
    const chips = el('div', 'ph-chips');
    for (const ch of [{ id: 'all', name: 'Alle' }, ...(c.channels ?? []), { id: 'none', name: 'Antworten' }]) {
      const b = el('button', `ph-chip${this.channel === ch.id ? ' sel' : ''}`, ch.name.replace(/ \(.*\)$/, ''));
      b.addEventListener('click', () => {
        this.channel = ch.id;
        this.draw();
      });
      chips.append(b);
    }
    this.screen.append(chips);
    const feed = (c.feed ?? []).filter((f) => this.channel === 'all' || (this.channel === 'none' ? f.sid && f.kind !== 'post' : f.channel === this.channel));
    if (!feed.length) this.screen.append(el('p', 'ph-hint', c.feed?.length ? 'Hier ist nichts.' : 'Du hast noch nichts gelesen. Aktualisiere den Feed.'));
    for (const f of feed) this.screen.append(this.feedItem(f, c));
    for (const pf of this.channel === 'all' ? c.profiles ?? [] : []) {
      const b = el('div', 'ph-post prof');
      b.append(el('b', undefined, `Profil: ${pf.name}`), el('p', undefined, pf.text));
      this.screen.append(b);
    }
  }

  private feedItem(f: NonNullable<PhoneContent['feed']>[number], c: PhoneContent): HTMLElement {
    const b = el('div', `ph-post${f.kind !== 'post' ? ' direct' : ''}`);
    const head = el('div', 'ph-phead');
    head.append(el('b', undefined, f.von), el('span', 'ph-when', `${f.wann} · ${f.clock}`));
    b.append(head);
    if (f.kanal) b.append(el('div', 'ph-chan', f.kanal));
    b.append(el('p', 'ph-text', f.text));
    if (f.bitte) {
      const q = f.bitte;
      const box = el('div', `ph-req st-${q.stand}`);
      box.append(el('span', undefined, `Bitte (${ASK[q.art] ?? q.art}) · Frist ${q.frist} · ${q.stand}`));
      if (q.stand === 'offen') {
        const acts = el('div', 'ph-qa');
        const mk = (label: string, answer: string) => this.btn(label, () => void this.run('reply', { request_id: q.id, answer }), 'ph-small');
        acts.append(mk('Zusagen', 'zusagen'), mk('Auskunft geben', 'auskunft'), mk('Ablehnen', 'ablehnen'));
        box.append(acts);
      }
      b.append(box);
    }
    const target = f.sid && (c.reply_targets ?? []).some((t) => t.sid === f.sid) ? f.sid : null;
    if (target) {
      if (this.replyTo === target) b.append(this.replyForm(target));
      else {
        const rb = this.btn('Antworten', () => {
          this.replyTo = target;
          this.draw();
        }, 'ph-small');
        b.append(rb);
      }
    }
    return b;
  }

  private replyForm(sid: string): HTMLElement {
    const f = el('form', 'ph-form');
    const ta = el('textarea');
    ta.rows = 3;
    ta.maxLength = 600;
    ta.placeholder = 'Deine Antwort (wörtlich)';
    const send = this.btn('Senden', () => undefined, 'primary ph-small');
    send.type = 'submit';
    f.append(ta, send);
    f.addEventListener('submit', (e) => {
      e.preventDefault();
      const text = ta.value.trim();
      if (!text) return;
      this.replyTo = null;
      void this.run('reply', { thread: sid, text });
    });
    window.setTimeout(() => ta.focus(), 0);
    return f;
  }

  private drawCompose(c: PhoneContent): void {
    const f = el('form', 'ph-form');
    f.append(el('h4', 'ph-sub', 'Neuer Beitrag'));
    const ta = el('textarea');
    ta.rows = 5;
    ta.maxLength = c.max_text ?? 600;
    ta.placeholder = 'Was schreibst du? Dein Text wird unverändert gepostet.';
    const chans = el('div', 'ph-checks');
    const boxes: [string, HTMLInputElement][] = [];
    for (const ch of c.channels ?? []) {
      const l = el('label');
      const cb = el('input');
      cb.type = 'checkbox';
      cb.checked = ch.id === 'regional';
      boxes.push([ch.id, cb]);
      l.append(cb, ' ', ch.name);
      chans.append(l);
    }
    const kind = el('select');
    kind.append(new Option('Art: automatisch', ''));
    for (const k of c.post_kinds ?? []) kind.append(new Option(KIND_LABEL[k] ?? k, k));
    const lang = el('select');
    lang.append(new Option('Sprache: Deutsch', 'de'), new Option('Englisch', 'en'), new Option('andere', 'other'));
    const row = el('div', 'ph-bar');
    const send = this.btn('Absenden', () => undefined, 'primary');
    send.type = 'submit';
    row.append(send, this.btn('Abbrechen', () => this.back()));
    f.append(ta, el('div', 'ph-hint', 'Kanäle (jeder weitere kostet eine Minute):'), chans, kind, lang, row);
    f.addEventListener('submit', (e) => {
      e.preventDefault();
      const text = ta.value.trim();
      const channels = boxes.filter(([, b]) => b.checked).map(([id]) => id);
      if (!text) return this.say('Schreib zuerst etwas.', true);
      if (!channels.length) return this.say('Wähle mindestens einen Kanal.', true);
      this.compose = false;
      void this.run('post', { text, channels, kind: kind.value || undefined, language: lang.value });
    });
    this.screen.append(f);
    window.setTimeout(() => ta.focus(), 0);
  }

  private drawMine(c: PhoneContent): void {
    const posts = c.my_posts ?? [];
    const ans = c.my_answers ?? [];
    if (!posts.length && !ans.length) this.screen.append(el('p', 'ph-hint', 'Du hast noch nichts geschrieben.'));
    for (const m of posts) {
      const b = el('div', 'ph-post mine');
      b.append(el('b', undefined, `Du · ${m.clock}`), el('div', 'ph-chan', m.channels.join(', ')), el('p', 'ph-text', m.text));
      this.screen.append(b);
    }
    for (const m of ans) {
      const b = el('div', 'ph-post mine');
      b.append(el('b', undefined, `Du an ${m.an} · ${m.clock}`), el('p', 'ph-text', m.text));
      this.screen.append(b);
    }
  }

  private drawNews(p: Phone, c: PhoneContent): void {
    this.screen.append(this.btn('Nachrichten aktualisieren', () => void this.run('read'), 'primary'));
    if (!p.network?.online) this.screen.append(el('p', 'ph-hint bad', 'Keine Internetverbindung.'));
    const items = c.items ?? [];
    if (!items.length) this.screen.append(el('p', 'ph-hint', 'Noch keine Meldung gelesen.'));
    for (const i of items) {
      const b = el('div', 'ph-post');
      b.append(el('div', 'ph-chan', `${i.source} · ${i.clock}`), el('b', undefined, i.title), el('p', 'ph-text', i.text));
      this.screen.append(b);
    }
  }

  private drawFlash(p: Phone): void {
    const on = p.flashlight;
    const b = el('button', `ph-torch${on ? ' on' : ''}`, on ? 'AN' : 'AUS');
    b.disabled = this.busy;
    b.addEventListener('click', () => void this.run('toggle', { on: !on }, 'flashlight'));
    this.screen.append(b, el('p', 'ph-hint', 'Nur Anzeige: Der Sim-Kern kennt noch kein Licht und bucht dafür nichts.'));
  }

  private drawSettings(p: Phone, c: PhoneContent): void {
    const b = c.battery_pct ?? p.battery_pct ?? 0;
    const meter = el('div', 'ph-meter');
    const fill = el('i');
    fill.style.width = `${b}%`;
    meter.append(fill);
    this.screen.append(el('h4', 'ph-sub', `Akku ${b} %`), meter);
    if (c.hours_active !== undefined)
      this.screen.append(el('p', 'ph-hint', `Reicht noch ca. ${String(c.hours_active).replace('.', ',')} h bei Nutzung, ca. ${Math.round(c.hours_standby ?? 0)} h im Ruhezustand.`));
    const n = p.network;
    if (n) this.screen.append(el('p', 'ph-hint', `Netz: ${n.label} · Mobilfunk ${Math.round(n.mobile * 100)} % · Internet ${Math.round(n.internet * 100)} %${n.wifi ? ' · WLAN an' : ''}`));
    this.screen.append(el('h4', 'ph-sub', 'Laden'));
    const row = el('div', 'ph-bar');
    for (const m of c.charge_options ?? [15, 30, 60, 120]) row.append(this.btn(`${m} min`, () => void this.run('charge', { minutes: m }, 'settings'), '', !p.can_charge));
    this.screen.append(row);
    if (!p.can_charge && p.can_charge_reason) this.screen.append(el('p', 'ph-hint bad', p.can_charge_reason));
    else this.screen.append(el('p', 'ph-hint', `Am Stromnetz ca. ${c.charge_per_hour_pct ?? 50} % pro Stunde.`));
  }
}
