// Klickbare Objekte (#73): Kontextmenue mit Optionen aus dem Sim-Kern, "Mehr Ideen", Inventar-Panel und
// "Benutzen mit"-Modus. Reine Darstellung: Der Server (POST /api/interact/*) liefert Optionen, prueft
// Ideen im Trockenlauf und fuehrt aus; hier wird nichts berechnet oder gebucht.
import type { Api, InvItem, Opt, OptionsResp, WorldObject } from './api';

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

export interface InteractHost {
  api: Api;
  /** Zum Objekt laufen (Wegfindung), danach `done`. */
  walkTo(o: WorldObject, done: () => void): void;
  /** Option ausfuehren (Zug-Warteschlange, Protokoll, Zustand aktualisieren). */
  run(optionId: string, label: string): void;
  /** Freitext-Zeile vorbelegen (Eigene Idee...). */
  prefill(text: string): void;
  /** Modus-Anzeige in der Szene (Cursor/Tooltip). */
  useMode(label: string | null): void;
  /** Fahrzeug-Panel zu einem angeklickten Fahrzeug oeffnen (#97), nach dem Hinlaufen. */
  drive?(o: WorldObject): void;
  /** Wallbox/Ladesaeule anklicken (#104): E-Auto laden, nach dem Hinlaufen. */
  charge?(o: WorldObject): void;
  /** Bauwerk anklicken (#99): Panel mit Funktionen (Tor, Wasser holen, Lager, Abriss), nach dem Hinlaufen. */
  structure?(o: WorldObject): void;
}

export const fmtMin = (m: number): string => (m < 1 ? '< 1 min' : m < 60 ? `${Math.round(m)} min` : `${(m / 60).toFixed(1).replace('.', ',')} h`);
const fmtKg = (k: number): string => `${k.toFixed(1).replace('.', ',')} kg`;

export class Interact {
  private menu = el('div', 'omenu hidden');
  private panel = el('div', 'invpanel hidden');
  private banner = el('div', 'usebanner hidden');
  private list = el('div', 'invlist');
  private seq = 0; // verwirft Antworten veralteter Menues
  private use: { id: string; name: string } | null = null;
  private items: InvItem[] = [];
  private playing = () => document.body.classList.contains('playing');

  constructor(private h: InteractHost, root: HTMLElement) {
    const head = el('div', 'invhead');
    const close = el('button', 'x', '×');
    close.title = 'Schließen (I)';
    close.addEventListener('click', () => this.togglePanel(false));
    head.append(el('b', undefined, 'Inventar'), close);
    this.panel.append(head, this.list, el('p', 'invhint', 'Gegenstand anklicken, dann ein Objekt: „Benutzen mit …“'));
    this.banner.append(el('span'), (() => {
      const b = el('button', 'btn', 'Abbrechen');
      b.addEventListener('click', () => this.setUse(null));
      return b;
    })());
    root.append(this.panel, this.banner);
    document.body.append(this.menu);
    document.addEventListener(
      'pointerdown',
      (e) => {
        if (!this.menu.classList.contains('hidden') && !this.menu.contains(e.target as Node)) this.closeMenu();
      },
      true,
    );
    window.addEventListener('keydown', (e) => {
      if (!this.playing() || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === 'Escape') {
        if (!this.menu.classList.contains('hidden')) this.closeMenu();
        else if (this.use) this.setUse(null);
      } else if (e.key === 'i' || e.key === 'I') this.togglePanel();
    });
  }

  // ---- Inventar-Panel + Benutzen-mit-Modus -----------------------------------------------------

  togglePanel(on?: boolean): void {
    const show = on ?? this.panel.classList.contains('hidden');
    this.panel.classList.toggle('hidden', !show);
    document.querySelector('.btn.inv')?.classList.toggle('on', show);
  }

  reset(): void {
    this.closeMenu();
    this.setUse(null);
    this.togglePanel(false);
  }

  setInventory(items: InvItem[]): void {
    this.items = items;
    if (this.use && !items.some((i) => i.id === this.use!.id)) this.setUse(null); // aufgebraucht
    this.list.replaceChildren();
    if (!items.length) this.list.append(el('p', 'invempty', 'Du trägst nichts bei dir.'));
    for (const it of items) {
      const row = el('div', `invrow${this.use?.id === it.id ? ' sel' : ''}`);
      const main = el('button', 'invmain');
      main.append(el('span', 'nm', it.item), el('span', 'qty', `×${it.qty}`));
      const meta = [it.mass_kg !== undefined ? fmtKg(it.mass_kg) : '', it.state ?? ''].filter(Boolean).join(' · ');
      if (meta) main.append(el('span', 'meta', meta));
      main.title = 'Mit einem Objekt benutzen';
      main.addEventListener('click', () => this.setUse(this.use?.id === it.id || !it.id ? null : { id: it.id, name: it.item }));
      const more = el('button', 'invmore', '⋯');
      more.title = 'Optionen für diesen Gegenstand';
      more.addEventListener('click', (e) => {
        if (!it.id) return;
        const r = more.getBoundingClientRect();
        this.open({ ref: { kind: 'item', id: it.id }, name: it.item, node: null, node_name: null, rect: null, tile: null, here: true }, r.right + 6, r.top);
        e.stopPropagation();
      });
      row.append(main, more);
      this.list.append(row);
    }
  }

  private setUse(u: { id: string; name: string } | null): void {
    this.use = u;
    this.banner.classList.toggle('hidden', !u);
    this.banner.firstElementChild!.textContent = u ? `Benutzen: ${u.name} – klicke ein Objekt (Esc = abbrechen)` : '';
    this.h.useMode(u ? u.name : null);
    this.setInventory(this.items);
  }

  /** Klick auf den Boden beendet den Modus. */
  cancelUse(): void {
    if (this.use) this.setUse(null);
  }

  // ---- Kontextmenue -----------------------------------------------------------------------------

  closeMenu(): void {
    this.seq++;
    this.menu.classList.add('hidden');
  }

  /** Menue fuer ein Objekt oeffnen (Optionen vom Server; mit Gegenstand im Benutzen-Modus). */
  open(o: WorldObject, x: number, y: number): void {
    const mine = ++this.seq;
    const withItem = this.use?.id ?? null;
    this.menu.replaceChildren(this.head(o, withItem ? this.use!.name : null), el('p', 'wait', 'Einen Moment …'));
    this.place(x, y);
    this.h.api
      .interactOptions(o.ref, withItem)
      .then((r) => {
        if (mine === this.seq) this.render(o, r, x, y);
      })
      .catch((e: Error) => {
        if (mine !== this.seq) return;
        this.menu.replaceChildren(this.head(o, null), el('p', 'oerr', `Die Optionen konnten nicht geladen werden: ${e.message}`));
        this.place(x, y);
      });
  }

  private head(o: WorldObject, withItem: string | null): HTMLElement {
    const h = el('div', 'ohead');
    h.append(el('b', undefined, o.name));
    if (o.state) h.append(el('span', 'ost', o.state));
    if (withItem) h.append(el('div', 'owith', `mit ${withItem}`));
    return h;
  }

  private place(x: number, y: number): void {
    const m = this.menu;
    m.classList.remove('hidden');
    const r = m.getBoundingClientRect();
    m.style.left = `${Math.max(6, Math.min(x + 10, innerWidth - r.width - 8))}px`;
    m.style.top = `${Math.max(6, Math.min(y + 10, innerHeight - r.height - 8))}px`;
  }

  private row(o: WorldObject, opt: Opt, x: number, y: number): HTMLElement {
    const b = el('button', `opt${opt.available ? '' : ' off'}${opt.idea ? ' idea' : ''}`);
    const top = el('span', 'otop');
    top.append(el('span', 'olabel', opt.label), el('span', 'omin', fmtMin(opt.minutes)));
    b.append(top);
    if (opt.idea) b.append(el('span', 'otag', 'Idee'));
    if (opt.uses.length) b.append(el('span', 'ouse', `mit ${opt.uses.map((u) => u.name).join(', ')}`));
    if (!opt.available && opt.reason) b.append(el('span', 'why', opt.reason));
    if (!opt.available && opt.needs.length) b.append(el('span', 'need', `benötigt: ${opt.needs.join(', ')}`));
    if (opt.available) {
      b.addEventListener('click', () => {
        this.closeMenu();
        this.setUse(null);
        if (o.ref.kind === 'item') this.h.run(opt.option_id, opt.label);
        else this.h.walkTo(o, () => this.h.run(opt.option_id, opt.label));
      });
    } else {
      b.setAttribute('aria-disabled', 'true');
      b.title = opt.reason ?? '';
    }
    void x;
    void y;
    return b;
  }

  private render(o: WorldObject, r: OptionsResp, x: number, y: number): void {
    const m = this.menu;
    m.replaceChildren(this.head(o, r.with_item?.name ?? null));
    if (o.vehicle?.drivable && this.h.drive) {
      const dv = el('button', 'opt');
      const top = el('span', 'otop');
      top.append(el('span', 'olabel', o.vehicle.mine ? 'Fahrzeug ansehen / Fahren' : 'Einsteigen / Fahren'));
      dv.append(top);
      if (o.vehicle.locked) dv.append(el('span', 'why', 'verschlossen'));
      dv.addEventListener('click', () => {
        this.closeMenu();
        this.setUse(null);
        this.h.walkTo(o, () => this.h.drive!(o));
      });
      m.append(dv);
    }
    if (o.charger && this.h.charge) {
      const cb = el('button', `opt${o.charger.power ? '' : ' off'}`);
      const ctop = el('span', 'otop');
      ctop.append(el('span', 'olabel', 'E-Auto laden'));
      cb.append(ctop);
      if (!o.charger.power) cb.append(el('span', 'why', 'kein Strom'));
      else cb.append(el('span', 'ouse', `${o.charger.kw.toFixed(0)} kW · ${o.charger.power === 'grid' ? 'Netzstrom' : 'Solarstrom/Speicher'}`));
      cb.addEventListener('click', () => {
        this.closeMenu();
        this.setUse(null);
        this.h.walkTo(o, () => this.h.charge!(o));
      });
      m.append(cb);
    }
    if (o.structure && this.h.structure) {
      const sb = el('button', 'opt');
      const stop = el('span', 'otop');
      stop.append(el('span', 'olabel', 'Bauwerk bedienen / abreißen'));
      sb.append(stop);
      sb.addEventListener('click', () => {
        this.closeMenu();
        this.setUse(null);
        this.h.walkTo(o, () => this.h.structure!(o));
      });
      m.append(sb);
    }
    let group = '';
    for (const opt of r.options) {
      if (opt.group !== group && opt.group !== 'Aktion') m.append(el('div', 'ogrp', opt.group === 'Inhalt' ? 'Inhalt' : opt.group));
      group = opt.group;
      m.append(this.row(o, opt, x, y));
    }
    if (!r.options.length) m.append(el('p', 'onote', r.note ?? 'Hier fällt dir nichts Naheliegendes ein.'));
    const foot = el('div', 'ofoot');
    const ideas = el('button', 'btn', 'Mehr Ideen …');
    ideas.addEventListener('click', () => void this.more(o, r, ideas, foot, x, y));
    const own = el('button', 'btn', 'Eigene Idee …');
    own.addEventListener('click', () => {
      this.closeMenu();
      this.setUse(null);
      this.h.prefill(r.prefix);
    });
    foot.append(ideas, own);
    m.append(foot);
    this.place(x, y);
  }

  private async more(o: WorldObject, r: OptionsResp, btn: HTMLButtonElement, foot: HTMLElement, x: number, y: number): Promise<void> {
    const mine = this.seq;
    btn.disabled = true;
    btn.textContent = 'Überlege …';
    try {
      const res = await this.h.api.interactIdeas(o.ref, r.with_item?.item ?? null);
      if (mine !== this.seq) return;
      btn.remove();
      if (!res.options.length) foot.before(el('p', 'onote', res.note ?? 'Dazu fällt mir nichts Ausführbares ein.'));
      else {
        foot.before(el('div', 'ogrp', 'Ideen (vom Sim-Kern geprüft)'));
        for (const opt of res.options) foot.before(this.row(o, opt, x, y));
      }
      this.place(x, y);
    } catch (e) {
      if (mine !== this.seq) return;
      btn.disabled = false;
      btn.textContent = 'Mehr Ideen …';
      foot.before(el('p', 'oerr', `Ideen nicht verfügbar: ${(e as Error).message}`));
      this.place(x, y);
    }
  }
}
