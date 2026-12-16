// Unit tests for the card logic: the card file is evaluated with stubs, no browser needed.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL('../custom_components/public_transport/frontend/public-transport-card.js', import.meta.url), 'utf8');
const defined = {};
const context = {
  HTMLElement: class {},
  customElements: { get: (name) => defined[name], define: (name, cls) => (defined[name] = cls) },
  window: {},
  navigator: { language: 'en' },
  document: { addEventListener() {}, removeEventListener() {} },
  CSS: { escape: (s) => s },
  setInterval: () => 1,
  clearInterval() {},
  console: { info() {}, log: console.log },
  CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init?.detail; } },
};
vm.createContext(context);
vm.runInContext(
  `${source}\nthis.tp = { TransportMobilityCard, transportStation, transportStationLevel, transportMobilitySceneSvg, transportMobilityEditorSchema, TRANSPORT_MOBILITY_DEFAULTS, transportEsc, transportLang, transportLocale, transportMinutes, transportColor, transportFill, transportDepartures, TransportCard, TransportMiniCard, TransportI18n, transportEditorSchema, TRANSPORT_DEFAULTS, transportWatchOutside, TransportCardEditor };`,
  context,
);
const { transportEsc, transportLang, transportLocale, transportMinutes, transportColor, transportFill, transportDepartures, TransportCard, TransportMiniCard, TransportI18n, transportEditorSchema } = context.tp;

const NOW = Date.parse('2026-11-13T08:00:00Z');
const at = (min) => new Date(NOW + min * 60000).toISOString();
const dep = (line, min, extra = {}) => ({ line_id: line, line, color: '#e30613', text_color: '#ffffff', destination: `To ${line}`, departure: at(min), realtime: true, delay: 0, ...extra });
const stopState = (extra = {}, attrs = {}) => ({
  state: at(3),
  attributes: { config_entry_id: 'e1', stop_name: 'Central', network: 'STAR', mode: 'bus', departures: [dep('C4', 3), dep('11', 9, { realtime: false, delay: null })], alerts: [], ...attrs },
  ...extra,
});

// A card with a fake root: the render methods write into these elements.
function makeCard(cls = TransportCard, config = {}, states = { 'sensor.central_next_departure': stopState() }) {
  const card = Object.create(cls.prototype);
  card._config = { ...context.tp.TRANSPORT_DEFAULTS, ...config };
  card._hass = { states, language: 'en', locale: { language: 'en' }, callService: () => Promise.resolve() };
  card._open = {};
  card._now = () => NOW;
  card._zoomed = false;
  return card;
}

test('transportEsc escapes HTML in text and attributes', () => {
  assert.equal(transportEsc('<b a="1">\'&'), '&lt;b a=&quot;1&quot;&gt;&#39;&amp;');
  assert.equal(transportEsc(null), '');
});

test('line colors are used only when they are #rrggbb', () => {
  assert.equal(transportColor('#3e9d44', 'x'), '#3e9d44');
  assert.equal(transportColor('red;background:url(x)', 'x'), 'x');
  assert.equal(transportColor(undefined, '#fff'), '#fff');
});

test('transportMinutes counts whole minutes and never goes below zero', () => {
  assert.equal(transportMinutes(at(3.9), NOW), 3);
  assert.equal(transportMinutes(at(-1), NOW), 0);
  assert.ok(Number.isNaN(transportMinutes('nope', NOW)));
  assert.equal(transportFill('{n} min', { n: 4 }), '4 min');
});

test('stop sensors give departures, line sensors next_departures', () => {
  assert.equal(transportDepartures({ departures: [1] }).length, 1);
  assert.equal(transportDepartures({ next_departures: [1, 2] }).length, 2);
  assert.equal(transportDepartures({}), null);
});

test('language follows Home Assistant, the option wins, unknown falls back to English', () => {
  assert.equal(transportLang({ locale: { language: 'fr-FR' } }), 'fr');
  assert.equal(transportLang({ locale: { language: 'sr-Latn' } }), 'sr-Latn');
  assert.equal(transportLang({ locale: { language: 'pt-BR' } }), 'pt');
  assert.equal(transportLang({ locale: { language: 'ja' } }), 'en');
  assert.equal(transportLang({ language: 'fr' }, { language: 'de' }), 'de');
  assert.equal(transportLocale({ language: 'pt' }), 'pt-PT');
});

const CARD_LANGS = ['fr', 'de', 'es', 'sr', 'sr-Latn', 'it', 'nl', 'pt', 'pl', 'ro', 'da', 'sv', 'bg', 'ru', 'uk', 'hu', 'sk', 'cs', 'sl', 'lv', 'el'];
const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? flat(v, `${p}${k}.`) : [[`${p}${k}`, String(v)]]));

test('every card language has exactly the English keys, placeholders and no empty text', () => {
  const en = Object.fromEntries(flat(TransportI18n.en));
  const holders = (s) => (s.match(/\{\w+\}/g) || []).sort();
  assert.deepEqual(Object.keys(TransportI18n).sort(), ['en', ...CARD_LANGS].sort());
  for (const lang of CARD_LANGS) {
    const entries = flat(TransportI18n[lang]);
    assert.deepEqual(entries.map(([k]) => k).sort(), Object.keys(en).sort(), lang);
    for (const [key, value] of entries) {
      assert.ok(value.trim(), `${lang} ${key}`);
      assert.deepEqual(holders(value), holders(en[key]), `${lang} ${key}`);
    }
  }
});

test('Serbian stays in one script', () => {
  for (const [key, value] of flat(TransportI18n.sr)) {
    assert.doesNotMatch(value.replace(/Public Transport|entities|P\+R|\{\w+\}/g, ''), /[A-Za-z]/, key);
  }
  for (const [key, value] of flat(TransportI18n['sr-Latn'])) assert.doesNotMatch(value, /[Ѐ-ӿ]/, key);
});

test('the editor offers every language, the auto choice first', () => {
  const schema = transportEditorSchema(TransportI18n.en.editor);
  const language = schema.find((f) => f.name === 'language');
  const values = JSON.parse(JSON.stringify(language.selector.select.options.map((o) => o.value)));
  assert.deepEqual(values, ['', 'en', ...CARD_LANGS]);
  const entities = schema.find((f) => f.name === 'entities');
  assert.equal(entities.selector.entity.filter.integration, 'public_transport');
});

test('getStubConfig picks the stop sensors only', () => {
  const hass = {
    states: {
      'sensor.central_next_departure': stopState(),
      'sensor.central_line_c4': { state: at(3), attributes: { config_entry_id: 'e1', next_departures: [] } },
      'sensor.other': { state: '1', attributes: {} },
    },
  };
  assert.deepEqual(JSON.parse(JSON.stringify(TransportCard.getStubConfig(hass))), { entities: ['sensor.central_next_departure'] });
  assert.deepEqual(JSON.parse(JSON.stringify(TransportCard.getStubConfig({ states: {} }))), {});
});

test('an unavailable stop sensor is found through the entity registry', () => {
  const hass = {
    states: { 'sensor.x_next_departure': { state: 'unavailable', attributes: {} } },
    entities: { 'sensor.x_next_departure': { platform: 'public_transport', translation_key: 'next_departure' } },
  };
  assert.deepEqual([...TransportCard._findEntities(hass)], ['sensor.x_next_departure']);
});

test('countdown: now, minutes, then clock time after an hour or with time_format absolute', () => {
  const card = makeCard();
  const t = TransportI18n.en;
  assert.equal(card._when(dep('C4', 0.5), t, NOW), 'Now');
  assert.equal(card._when(dep('C4', 7), t, NOW), '7 min');
  assert.match(card._when(dep('C4', 75), t, NOW), /\d{2}:\d{2}/);
  const clock = makeCard(TransportCard, { time_format: 'absolute' });
  assert.match(clock._when(dep('C4', 7), t, NOW), /\d{2}:\d{2}/);
});

test('a stop shows the banner scene, the next departure, then the following ones with line badges and state pills', () => {
  const card = makeCard();
  const html = card._renderFull(card._stops(), TransportI18n.en);
  assert.match(html, /class="banner bus/);
  assert.match(html, /class="veh waiting"/);
  // The next departure (C4) on its own, with its precision and approach bar; the following one (11) in the board.
  assert.match(html, /class="lb big" style="--lc:#e30613;--lt:#ffffff">C4</);
  assert.match(html, /class="prec ok live"/);
  assert.match(html, /class="approach"/);
  assert.equal((html.match(/class="dep[ "]/g) || []).length, 1);
  assert.match(html, /class="pill idle" title="Timetable time/);
  // A single stop: no tabs, the "Then" label; its name is the banner's title.
  assert.doesNotMatch(html, /role="tablist"/);
  assert.match(html, /class="then">Then</);
  assert.match(html, /class="name">Central</);
  assert.match(html, /2 departures · STAR/);
  assert.match(html, /50% real time/);
});

test('the scene drives the vehicle in when the next departure is close, with waves for real time', () => {
  const states = { 'sensor.a': stopState({}, { departures: [dep('C4', 1), dep('C4', 2.5)] }) };
  const html = makeCard(TransportCard, {}, states)._renderFull([{ id: 'sensor.a', st: states['sensor.a'] }], TransportI18n.en);
  assert.match(html, /class="veh arriving"/);
  assert.match(html, /class="waves"/);
  assert.match(html, /class="count soon"/);
  assert.match(html, /class="vdot soon"/);
  assert.match(html, /class="dep soon"/);
  assert.match(html, /class="pill active" title="Real time"><span class="dot"><\/span><span class="t">Now</);
});

test('the approach bar puts the vehicle at the stop when the countdown reaches zero', () => {
  const card = makeCard();
  assert.match(card._approach({ ...dep('C4', 10), _mode: 'bus' }, NOW), /--p:4%/);
  assert.match(card._approach({ ...dep('C4', 5), _mode: 'bus' }, NOW), /--p:48%/);
  assert.match(card._approach({ ...dep('C4', 0), _mode: 'bus' }, NOW), /--p:92%/);
  assert.match(card._approach({ ...dep('C4', 30), _mode: 'bus' }, NOW), /--p:4%/);
});

test('a metro stop draws a train on rails and round line badges; a tram its catenary', () => {
  const states = { 'sensor.m': stopState({}, { mode: 'metro', departures: [dep('a', 4), dep('b', 6)] }) };
  const html = makeCard(TransportCard, {}, states)._renderFull([{ id: 'sensor.m', st: states['sensor.m'] }], TransportI18n.en);
  assert.match(html, /class="banner metro/);
  assert.match(html, /class="lb round big"/);
  assert.match(html, /class="lb round"/);
  const tram = { 'sensor.t': stopState({}, { mode: 'tram', departures: [dep('T1', 4)] }) };
  const t = makeCard(TransportCard, {}, tram)._renderFull([{ id: 'sensor.t', st: tram['sensor.t'] }], TransportI18n.en);
  assert.match(t, /class="catenary"/);
  assert.match(t, /class="panto"/);
});

test('no departure shows the quiet message and an empty scene', () => {
  const states = { 'sensor.a': stopState({}, { departures: [] }) };
  const html = makeCard(TransportCard, {}, states)._renderFull([{ id: 'sensor.a', st: states['sensor.a'] }], TransportI18n.en);
  assert.match(html, /class="veh empty"/);
  assert.match(html, /class="next quiet"/);
  assert.match(html, /No departure announced for now/);
});

test('show_scene false hides the scene, max_departures limits the rows', () => {
  const states = { 'sensor.a': stopState({}, { departures: [dep('C4', 3), dep('11', 5), dep('12', 7)] }) };
  const card = makeCard(TransportCard, { show_scene: false, max_departures: 1 }, states);
  const html = card._renderFull(card._stops(), TransportI18n.en);
  assert.doesNotMatch(html, /class="scene/);
  assert.match(html, /class="banner bus plain st-ontime"/);
  assert.equal((html.match(/class="dep[ "]/g) || []).length, 1);
});

test('a late departure shows its delay in its pill', () => {
  const states = { 'sensor.a': stopState({}, { departures: [dep('C4', 8, { delay: 3 })] }) };
  const html = makeCard(TransportCard, {}, states)._renderFull([{ id: 'sensor.a', st: states['sensor.a'] }], TransportI18n.en);
  assert.match(html, /class="pill warn" title="\+3 min late"><span class="dot"><\/span><span class="t">\+3 min</);
});

test('stale data and an unavailable sensor are said, with the stop named; several stops get tabs', () => {
  const states = { 'sensor.a': stopState({}, { stale: true }), 'sensor.b': { state: 'unavailable', attributes: {} } };
  const card = makeCard(TransportCard, { entities: ['sensor.a', 'sensor.b'] }, states);
  const html = card._renderFull(card._stops(), TransportI18n.en);
  assert.match(html, /Central · Network unreachable/);
  assert.match(html, /sensor\.b · Departures are unavailable/);
  assert.match(html, /role="tablist"/);
});

test('tabs: all the stops, then one per stop named after its mode; a tab shows its stop only', () => {
  const metro = stopState({}, { mode: 'metro', departures: [dep('a', 1), dep('a', 4)] });
  const card = makeCard(TransportCard, { entities: ['sensor.bus', 'sensor.metro'] }, { 'sensor.bus': stopState(), 'sensor.metro': metro });
  const t = TransportI18n.en;
  assert.deepEqual([...card._tabs(card._stops(), t).map((x) => x.label)], ['All', 'Bus', 'Metro']);
  let html = card._renderFull(card._stops(), t);
  assert.match(html, /class="tab active"[^>]*data-tab="all"/);
  assert.match(html, /class="banner metro/);
  card._tab = 'sensor.bus';
  html = card._renderFull(card._stops(), t);
  assert.match(html, /class="tab active"[^>]*data-tab="sensor.bus"/);
  assert.match(html, /class="banner bus/);
  assert.doesNotMatch(html, /class="lb round/);
  // Two stops of the same mode: named after the stop.
  const two = makeCard(TransportCard, { entities: ['sensor.a', 'sensor.b'] }, { 'sensor.a': stopState(), 'sensor.b': stopState({}, { stop_name: 'Gare' }) });
  assert.deepEqual([...two._tabs(two._stops(), t).map((x) => x.label)], ['All', 'Central', 'Gare']);
});

test('the banner turns to night when the theme is dark, even with the sun up, and stays day with a light theme after sunset', () => {
  const night = vm.runInContext('transportIsNight', context);
  assert.equal(night({ states: { 'sun.sun': { state: 'below_horizon' } } }), false);
  assert.equal(night({ states: { 'sun.sun': { state: 'below_horizon' } }, themes: { darkMode: true } }), true);
  assert.equal(night({ states: { 'sun.sun': { state: 'above_horizon' } }, themes: { darkMode: true } }), true);
  assert.equal(night({ states: { 'sun.sun': { state: 'above_horizon' } }, themes: { darkMode: false } }), false);
  assert.equal(night({ states: { 'sun.sun': { state: 'unavailable' } }, themes: { darkMode: true } }), true);
  assert.equal(night({ states: { 'sun.sun': { state: 'above_horizon' } }, themes: { darkMode: true } }, { illustration_theme: 'day' }), false);
  assert.equal(night({ states: { 'sun.sun': { state: 'above_horizon' } }, themes: { darkMode: false } }, { illustration_theme: 'night' }), true);
  assert.equal(night({ states: {}, themes: { darkMode: true } }), true);
  assert.equal(night({ states: {} }), false);
});

test('alerts: a folded section with a chevron, opened on click, with level, lines and link', () => {
  const alerts = [{ id: 'P1', title: 'Works', description: 'Moved', level: 3, lines: ['C4'], end: at(60 * 24), url: 'https://www.star.fr/x' }];
  const states = { 'sensor.a': stopState({}, { alerts }) };
  const card = makeCard(TransportCard, {}, states);
  let html = card._renderFull(card._stops(), TransportI18n.en);
  assert.match(html, /aria-expanded="false"/);
  assert.match(html, /alert-icon shake/);
  assert.doesNotMatch(html, /alert-title/);
  card._open['sensor.a'] = true;
  html = card._renderFull(card._stops(), TransportI18n.en);
  assert.match(html, /aria-expanded="true"/);
  assert.match(html, /alert-title">Works/);
  assert.match(html, /class="tag">C4/);
  assert.match(html, /Major disruption/);
  assert.match(html, /href="https:\/\/www.star.fr\/x"/);
  const off = makeCard(TransportCard, { show_alerts: false }, states);
  assert.doesNotMatch(off._renderFull(off._stops(), TransportI18n.en), /class="alerts/);
});

test('an alert link that is not http(s) is not rendered', () => {
  const alerts = [{ id: 'P1', title: 'X', level: 1, lines: [], url: 'javascript:alert(1)' }];
  const states = { 'sensor.a': stopState({}, { alerts }) };
  const card = makeCard(TransportCard, {}, states);
  card._open['sensor.a'] = true;
  assert.doesNotMatch(card._renderFull(card._stops(), TransportI18n.en), /javascript:/);
});

test('header status: alerts first, then real time, timetable, no departure', () => {
  const t = TransportI18n.en;
  const card = makeCard();
  assert.deepEqual({ ...card._status(card._stops(), t) }, { cls: 'ok live', text: 'Real time' });
  const timetable = makeCard(TransportCard, {}, { 'sensor.a': stopState({}, { departures: [dep('11', 4, { realtime: false })] }) });
  assert.equal(timetable._status(timetable._stops(), t).text, 'Timetable');
  const alerts = makeCard(TransportCard, {}, { 'sensor.a': stopState({}, { alerts: [{ id: 'a', level: 2 }, { id: 'b', level: 1 }] }) });
  assert.deepEqual({ ...alerts._status(alerts._stops(), t) }, { cls: 'warn', text: 'Alerts: 2', n: 2 });
  const none = makeCard(TransportCard, {}, { 'sensor.a': stopState({}, { departures: [] }) });
  assert.equal(none._status(none._stops(), t).text, 'No departure');
});

test('texts from the network are escaped', () => {
  const states = { 'sensor.a': stopState({}, { departures: [dep('<b>', 4, { destination: '<img onerror=x>' })] }) };
  const html = makeCard(TransportCard, {}, states)._renderFull([{ id: 'sensor.a', st: states['sensor.a'] }], TransportI18n.en);
  assert.doesNotMatch(html, /<img onerror/);
  assert.doesNotMatch(html, /<b>/);
});

test('the mini card is compact: the banner tells the next departure of all the stops, its approach bar, a detail button', () => {
  const metro = stopState({}, { mode: 'metro', departures: [dep('a', 1), dep('a', 4), dep('a', 8)] });
  const bus = stopState({}, { departures: [dep('C4', 3, { delay: 2, scheduled: at(1) }), dep('11', 5)] });
  const card = makeCard(TransportMiniCard, { entities: ['sensor.bus', 'sensor.metro'] }, { 'sensor.bus': bus, 'sensor.metro': metro });
  assert.equal(card._compact(), true);
  let html = card._renderCompact(card._stops(), TransportI18n.en);
  // A single scene, for the metro a minute away though it is the second stop.
  assert.equal((html.match(/class="scene"/g) || []).length, 1);
  assert.match(html, /class="banner mini metro/);
  assert.match(html, /class="veh arriving"/);
  assert.match(html, /class="mline"><span class="lb round"/);
  assert.match(html, /class="rt ok live"/);
  assert.match(html, /class="approach"/);
  assert.doesNotMatch(html, /class="dep[ "]/);
  assert.match(card._detailButton(TransportI18n.en), /data-action="detail"/);
  // On time: the status pill after the line and destination says real time.
  assert.match(html, /class="trow"><div class="mline">[\s\S]*?<\/div><span class="hpill" title="Real time">/);
  // A late bus: its delay in the amber pill (not repeated under it), the expected time and the timetable time struck through.
  const late = makeCard(TransportMiniCard, {}, { 'sensor.bus': bus });
  html = late._renderCompact(late._stops(), TransportI18n.en);
  assert.match(html, /class="banner mini bus st-late/);
  assert.match(html, /<span class="hpill" title="\+2 min">/);
  assert.doesNotMatch(html, /class="delay warn"/);
  assert.match(html, /<div class="stats"><span class="at">[^<]*<\/span><span class="was">/);
  card._zoomed = true;
  assert.equal(card._compact(), false);
  assert.match(card._detailButton(TransportI18n.en), /Back to the compact view/);
});

test('the full card groups the following departures by line and destination, with their next times', () => {
  const states = { 'sensor.a': stopState({}, { departures: [dep('C4', 3), dep('11', 5), dep('C4', 9), dep('C4', 12), dep('C4', 20), dep('C4', 75, { destination: 'Other' })] }) };
  const card = makeCard(TransportCard, {}, states);
  const html = card._renderFull(card._stops(), TransportI18n.en);
  // C4 at 3 min is the next departure; then 11, C4 (9, 12, 20) and C4 to Other.
  assert.equal((html.match(/class="dep[ "]/g) || []).length, 3);
  assert.match(html, /class="when">9 min<\/span>/);
  assert.match(html, /then 12, 20 min/);
  // After an hour, the clock time.
  assert.match(html, /class="when">\d{2}:\d{2}/);
  const clock = makeCard(TransportCard, { time_format: 'absolute' }, states);
  assert.match(clock._renderFull(clock._stops(), TransportI18n.en), /then \d{2}:\d{2}/);
});

test('several stops share one banner; a late real-time departure strikes its timetable time', () => {
  const late = stopState({}, { departures: [dep('C4', 2, { delay: 2, scheduled: at(0) })] });
  const card = makeCard(TransportCard, { entities: ['sensor.a', 'sensor.b'] }, { 'sensor.a': late, 'sensor.b': stopState() });
  const html = card._renderFull(card._stops(), TransportI18n.en);
  assert.equal((html.match(/class="scene"/g) || []).length, 1);
  assert.match(html, /class="was">\d{2}:\d{2}/);
});

test('the mini card header keeps the title readable: alert sign and count, or the dot alone', () => {
  const alerts = [{ id: 'a', level: 2 }, { id: 'b', level: 1 }];
  const card = makeCard(TransportMiniCard, {}, { 'sensor.a': stopState({}, { alerts }) });
  const status = card._status(card._stops(), TransportI18n.en);
  assert.equal(status.n, 2);
  assert.match(TransportCard._styles(), /\.chip\.short\.has-alerts \.cicon \{ display: block; \}/);
  assert.match(TransportCard._styles(), /\.chip\.short:not\(\.has-alerts\) \.t \{ display: none; \}/);
});

test('the refresh action targets the entries of the shown stops', async () => {
  const calls = [];
  const card = makeCard();
  card._hass.callService = (domain, service, data) => calls.push([domain, service, data]) && Promise.resolve();
  card._render = () => {};
  card._refresh();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [['public_transport', 'refresh', { config_entry_id: 'e1' }]]);
  assert.equal(card._refreshing, false);
});

test('styles: animations stop with prefers-reduced-motion, no filled button, the road runs under the whole banner', () => {
  const css = TransportCard._styles();
  for (const name of ['tp-arrive', 'tp-idle', 'tp-puff', 'tp-wave', 'tp-glow', 'tp-shake', 'tp-spin']) {
    assert.match(css, new RegExp(`@keyframes ${name} `), name);
  }
  assert.match(css, /prefers-reduced-motion: reduce\) \{ \* \{ animation: none !important/);
  assert.match(css, /\.ground \{ position: absolute; left: 0; right: 0; bottom: 0;/);
  assert.doesNotMatch(css, /\.iconbtn[^{]*\{[^}]*background: var\(--tp-accent\)/);
});

test('the cards and their editors are registered for the card picker', () => {
  assert.ok(defined['public-transport-card']);
  assert.ok(defined['public-transport-mini-card']);
  assert.ok(defined['public-transport-card-editor']);
  assert.ok(defined['public-transport-mobility-card']);
  assert.ok(defined['public-transport-mobility-card-editor']);
  assert.deepEqual(JSON.parse(JSON.stringify(context.window.customCards.map((c) => c.type))), ['public-transport-card', 'public-transport-mini-card', 'public-transport-mobility-card']);
});

test('the network logo replaces the header icon when every stop shares it', () => {
  const logo = '/public_transport_static/logos/star.svg';
  const one = makeCard(TransportCard, {}, { 'sensor.a': stopState({}, { logo }), 'sensor.b': stopState({}, { logo }) });
  assert.equal(one._logo(one._stops()), logo);
  const mixed = makeCard(TransportCard, {}, { 'sensor.a': stopState({}, { logo }), 'sensor.b': stopState() });
  assert.equal(mixed._logo(mixed._stops()), '');
});

test('the header status colors the icon and the stop display: on time, delayed, disrupted, none', () => {
  const render = (attrs, config = {}) => {
    const states = { 'sensor.a': stopState({}, attrs) };
    const card = makeCard(TransportCard, config, states);
    return card._renderFull(card._stops(), TransportI18n.en);
  };
  assert.match(render({}), /class="banner bus st-ontime"/);
  const late = render({ departures: [dep('C4', 6, { delay: 3 })] });
  assert.match(late, /st-late/);
  assert.match(late, /class="late">.*>\+3'</);
  const grave = render({ alerts: [{ id: 'x', level: 2 }] });
  assert.match(grave, /st-disrupted/);
  assert.match(grave, /class="alert"/);
  // A mere information does not disrupt; hidden alerts do not either.
  assert.match(render({ alerts: [{ id: 'x', level: 1 }] }), /st-ontime/);
  assert.match(render({ alerts: [{ id: 'x', level: 3 }] }, { show_alerts: false }), /st-ontime/);
  assert.match(render({ stale: true }), /st-disrupted/);
  const none = render({ departures: [] });
  assert.match(none, /st-none/);
  assert.match(none, />--</);
  assert.match(render({ departures: [dep('C4', 1)] }), /class="bmin blink"[^>]*>▶</);
  assert.match(render({ departures: [dep('C4', 7)] }), />7&#39;</);
});

test('the banner is 90px with a 10px road or rail strip; illustration_theme forces day or night; illustration false keeps a classic header', () => {
  const css = TransportCard._styles();
  assert.match(css, /height: 90px;/);
  assert.match(css, /--g: 10px;/);
  const night = vm.runInContext('transportIsNight', context);
  const dark = { states: {}, themes: { darkMode: true } };
  assert.equal(night(dark, { illustration_theme: 'day' }), false);
  assert.equal(night({ states: {} }, { illustration_theme: 'night' }), true);
  assert.equal(night(dark, { illustration_theme: 'auto' }), true);
  const card = makeCard(TransportCard, { illustration_theme: 'night' });
  assert.match(card._renderFull(card._stops(), TransportI18n.en), /class="banner bus night st-ontime"[^>]*><div class="ground g-road">/);
  const plain = makeCard(TransportCard, { illustration: false });
  const html = plain._renderFull(plain._stops(), TransportI18n.en);
  assert.doesNotMatch(html, /class="scene/);
  assert.match(html, /plain/);
  const fields = JSON.stringify(transportEditorSchema(TransportI18n.en.editor));
  assert.match(fields, /"illustration_theme"/);
  for (const lang of Object.keys(TransportI18n)) {
    for (const key of ['illustration_theme', 'theme_auto', 'theme_day', 'theme_night']) assert.ok(TransportI18n[lang].editor[key], `${lang}.${key}`);
  }
});

test('status pill: beside the whole title only when both fit, else under the other lines, else its dot only (by measure)', () => {
  const css = TransportCard._styles();
  // Under the other lines (kept to one line), or its dot only, by the classes the card sets after measuring.
  assert.match(css, /\.titles\.below \.hpill \{ order: 9; max-width: 100%; margin-top: 2px; \}/);
  assert.match(css, /\.titles\.below > \.stats \{ white-space: nowrap; \}/);
  assert.match(css, /\.titles\.dot-only \.hpill \.t \{ position: absolute;/);
  // The only width rule left for the pill: its dot only on a card of 200 px or less.
  assert.equal((css.match(/\.hpill \.t \{ position: absolute;/g) || []).length, 2);
  assert.match(css, /@container tp-card \(max-width: 200px\) \{ \.hpill \{ padding: 4px; \}/);
  // The measure compares the whole title, never four characters of it, and stops without a layout (no getComputedStyle).
  assert.doesNotMatch(source, /transportFourChars/);
  const card = makeCard();
  assert.doesNotThrow(() => card._fitPill());
});

test('a tap elsewhere (press and release outside, as on iOS) folds the card back, and so does leaving the page', () => {
  const card = makeCard(TransportMiniCard);
  card._render = () => {};
  card._setZoom = (z) => { card._zoomed = z; };
  const w = context.tp.transportWatchOutside(card, (ev) => card._onOutsideMini(ev));
  card._onOutsideMini = (ev) => { if (card._zoomed && !ev.composedPath().includes(card)) card._setZoom(false); };
  card._zoomed = true;
  w.tap({ composedPath: () => [card] });
  assert.equal(card._zoomed, true);
  w.tap({ composedPath: () => [] });
  assert.equal(card._zoomed, false);
  card._zoomed = true;
  card._open = { s1: true };
  card.disconnectedCallback();
  assert.equal(card._zoomed, false);
  assert.deepEqual({ ...card._open }, {});
});

test('the clock tick does not rewrite the card when nothing changed', () => {
  const card = makeCard();
  let writes = 0;
  const body = { set innerHTML(v) { writes++; } };
  const haCard = { classList: { toggle() {} } };
  card._root = { querySelector: (s) => (s === '.body' ? body : haCard), querySelectorAll: () => [], activeElement: null };
  card._renderFull = () => '<div>same</div>';
  card._render();
  card._render();
  assert.equal(writes, 1);
  card._renderFull = () => '<div>new</div>';
  card._render();
  assert.equal(writes, 2);
});

// ── DOM patching (layout shift): a redraw keeps the nodes on the page ───────────────────────────────────────────
// A tiny DOM, enough for the patch helper: elements with attributes and children, and text nodes.
class FakeNode {
  constructor(type, name, value = null) {
    this.nodeType = type;
    this.nodeName = name.toUpperCase();
    this.localName = name.toLowerCase();
    this.nodeValue = value;
    this.childNodes = [];
    this.parentNode = null;
    this.attrs = new Map();
  }
  get attributes() {
    return [...this.attrs].map(([name, value]) => ({ name, value, namespaceURI: null }));
  }
  hasAttribute(n) {
    return this.attrs.has(n);
  }
  getAttribute(n) {
    return this.attrs.has(n) ? this.attrs.get(n) : null;
  }
  setAttribute(n, v) {
    this.attrs.set(n, String(v));
  }
  removeAttribute(n) {
    this.attrs.delete(n);
  }
  get lastChild() {
    return this.childNodes[this.childNodes.length - 1] || null;
  }
  insertBefore(n, ref) {
    if (n.parentNode) n.parentNode.removeChild(n);
    const i = ref ? this.childNodes.indexOf(ref) : this.childNodes.length;
    this.childNodes.splice(i, 0, n);
    n.parentNode = this;
    return n;
  }
  removeChild(n) {
    this.childNodes.splice(this.childNodes.indexOf(n), 1);
    n.parentNode = null;
    return n;
  }
  replaceChild(n, o) {
    this.insertBefore(n, o);
    return this.removeChild(o);
  }
  get firstChild() {
    return this.childNodes[0] || null;
  }
}
const fakeEl = (name, attrs = {}, ...kids) => {
  const e = new FakeNode(1, name);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  for (const k of kids) e.insertBefore(typeof k === "string" ? new FakeNode(3, "#text", k) : k, null);
  return e;
};

test("a redraw patches the card in place: pictures, images and texts keep their nodes", () => {
  const patch = vm.runInContext("transportMorphChildren", context);
  const img = fakeEl("img", { src: "logo.svg", alt: "" });
  const svg = fakeEl("svg", { class: "scene" }, fakeEl("path", { d: "M0 0" }));
  const label = fakeEl("span", { class: "t" }, "3 min");
  const root = fakeEl("div", {}, fakeEl("div", { class: "banner st-ok", "data-wrap": "" }, svg, img), label, fakeEl("p", {}, "gone"));
  const next = fakeEl("div", {}, fakeEl("div", { class: "banner st-late" }, fakeEl("svg", { class: "scene" }, fakeEl("path", { d: "M0 0" })), fakeEl("img", { src: "logo.svg", alt: "" })), fakeEl("span", { class: "t" }, "2 min"));
  const banner = root.childNodes[0];
  const text = label.childNodes[0];
  patch(root, next);
  // The same nodes, updated: no picture or image is re-created (they would be laid out again)
  assert.equal(root.childNodes[0], banner);
  assert.equal(banner.childNodes[0], svg);
  assert.equal(banner.childNodes[1], img);
  assert.equal(root.childNodes[1], label);
  assert.equal(label.childNodes[0], text);
  assert.equal(text.nodeValue, "2 min");
  assert.equal(banner.getAttribute("class"), "banner st-late");
  assert.equal(banner.hasAttribute("data-wrap"), false);
  // What the new HTML no longer has is removed
  assert.equal(root.childNodes.length, 2);
});

test("a redraw replaces only the nodes whose element changed, and keeps an open dialog open", () => {
  const patch = vm.runInContext("transportMorphChildren", context);
  const dlg = fakeEl("dialog", { id: "zoom", open: "" });
  const keep = fakeEl("div", { class: "a" });
  const root = fakeEl("div", {}, keep, fakeEl("span", {}, "x"), dlg);
  const fresh = fakeEl("button", { class: "b" });
  patch(root, fakeEl("div", {}, fakeEl("div", { class: "a" }), fresh, fakeEl("dialog", { id: "zoom" })));
  assert.deepEqual(root.childNodes.map((n) => n.localName), ["div", "button", "dialog"]);
  assert.equal(root.childNodes[0], keep);
  assert.equal(root.childNodes[1], fresh);
  assert.equal(root.childNodes[2], dlg);
  // `open` belongs to showModal() / close(), not to the HTML
  assert.equal(dlg.hasAttribute("open"), true);
});

test("a hass update that changes no stop sensor does not redraw the card; a stop sensor update does", () => {
  const card = makeCard(TransportCard, { entity: 'sensor.central_next_departure' });
  let renders = 0;
  card._render = () => renders++;
  const states = { 'sensor.central_next_departure': stopState(), 'sensor.other': { state: '1', attributes: {} } };
  card.hass = { states, themes: { darkMode: false } };
  assert.equal(renders, 1);
  // Another entity changes: the card is not touched (no DOM change, nothing laid out again)
  card.hass = { states: { ...states, 'sensor.other': { state: '2', attributes: {} } }, themes: { darkMode: false } };
  assert.equal(renders, 1);
  card.hass = { states: { ...states, 'sensor.central_next_departure': stopState() }, themes: { darkMode: false } };
  assert.equal(renders, 2);
});

test("a redraw keeps what a Home Assistant element drew in itself, and replaces it when its attributes change", () => {
  const patch = vm.runInContext("transportMorphChildren", context);
  // <ha-icon> draws its own content (and may style its own node): the redraw leaves it alone
  const icon = fakeEl("ha-icon", { icon: "mdi:refresh", style: "display: inline-flex" }, fakeEl("svg"));
  const root = fakeEl("div", {}, icon);
  patch(root, fakeEl("div", {}, fakeEl("ha-icon", { icon: "mdi:refresh" })));
  assert.equal(root.childNodes[0], icon);
  assert.equal(icon.childNodes.length, 1);
  assert.equal(icon.getAttribute("style"), "display: inline-flex");
  // Another icon: a new element, which draws the new icon
  patch(root, fakeEl("div", {}, fakeEl("ha-icon", { icon: "mdi:check" })));
  assert.notEqual(root.childNodes[0], icon);
  assert.equal(root.childNodes[0].getAttribute("icon"), "mdi:check");
  // An element we fill ourselves (<ha-card>) is patched like any other
  const card = fakeEl("ha-card", { class: "mini" }, fakeEl("div", {}, "a"));
  const host = fakeEl("div", {}, card);
  patch(host, fakeEl("div", {}, fakeEl("ha-card", {}, fakeEl("div", {}, "b"))));
  assert.equal(host.childNodes[0], card);
  assert.equal(card.hasAttribute("class"), false);
  assert.equal(card.childNodes[0].childNodes[0].nodeValue, "b");
});

// Home Assistant's <ha-card> is a Lit element: it lays out its content from its first update only, a microtask after it
// is connected. Measured before, the title and the pill are 0 px wide and the pill lands on the wrong line for a frame:
// the card waits for that update (updateComplete), then measures once.
test("the status pill is measured only once <ha-card> has drawn its content", async () => {
  context.getComputedStyle = () => ({});
  const card = makeCard();
  const asked = [];
  let drawn;
  const haCard = { hasUpdated: false, updateComplete: new Promise((done) => (drawn = done)) };
  const root = {
    querySelector: (sel) => (sel === "ha-card" ? haCard : (asked.push(sel), null)),
    querySelectorAll: (sel) => (asked.push(sel), []),
  };
  card._root = root;
  card._fitPill();
  card._fitPill();
  await null;
  assert.deepEqual(asked, [], "nothing measured before <ha-card>'s first update");
  haCard.hasUpdated = true;
  drawn(true);
  await haCard.updateComplete;
  await null;
  assert.ok(asked.length > 0, "measured once it is drawn");
  const once = asked.length;
  card._fitPill();
  assert.equal(asked.length, once * 2, "then measured right away, with no wait");
  delete context.getComputedStyle;
});

// ── Bikes and P+R card (issue #51) ──
const { TransportMobilityCard, transportStation, transportStationLevel, transportMobilitySceneSvg, transportMobilityEditorSchema } = context.tp;
const station = (state, attrs = {}) => ({ state: String(state), attributes: { network: 'STAR', logo: '/public_transport_static/logos/star.svg', config_entry_id: 'm1', open: true, ...attrs } });
const mobilityStates = () => ({
  'sensor.star_bikes_republique': station(13, { kind: 'bike', name: 'République', capacity: 20, docks: 7 }),
  'sensor.star_bikes_gares': station(2, { kind: 'bike', name: 'Gares', capacity: 20, docks: 18 }),
  'sensor.star_spaces_poterie': station(212, { kind: 'park', name: 'Poterie', capacity: 450, spaces: { pmr: 8, ev: 4, carpool: 10 } }),
  'sensor.star_spaces_freville': station(0, { kind: 'park', name: 'Henri Fréville', capacity: 384 }),
});
function makeMobility(config = {}, states = mobilityStates(), lang = 'en') {
  const card = Object.create(TransportMobilityCard.prototype);
  card._config = { ...context.tp.TRANSPORT_DEFAULTS, ...context.tp.TRANSPORT_MOBILITY_DEFAULTS, entities: Object.keys(states), ...config };
  card._open = {};
  card._hass = { states, language: lang, locale: { language: lang }, entities: {}, callService: () => Promise.resolve() };
  return card;
}

test('bikes and P+R: stations found from the registry, bike stations first', () => {
  const states = mobilityStates();
  const entities = {
    'sensor.star_spaces_poterie': { platform: 'public_transport', translation_key: 'park_ride' },
    'sensor.star_bikes_gares': { platform: 'public_transport', translation_key: 'bike_station' },
    'sensor.central_next_departure': { platform: 'public_transport', translation_key: 'next_departure' },
    'sensor.other': { platform: 'other', translation_key: 'bike_station' },
    'sensor.star_bikes_republique': { platform: 'public_transport', translation_key: 'bike_station', hidden: true },
  };
  const found = TransportMobilityCard._findEntities({ states, entities });
  assert.deepEqual(JSON.parse(JSON.stringify(found)), ['sensor.star_bikes_gares', 'sensor.star_spaces_poterie']);
  const card = makeMobility();
  assert.deepEqual(card._stops().map((m) => m.name).join('|'), 'République|Gares|Poterie|Henri Fréville');
});

test('bikes and P+R: levels of a station', () => {
  const lvl = (state, attrs) => transportStationLevel(transportStation('sensor.x', station(state, attrs)));
  assert.equal(lvl(13, { kind: 'bike' }), 'ok');
  assert.equal(lvl(2, { kind: 'bike' }), 'warn');
  assert.equal(lvl(0, { kind: 'bike' }), 'crit');
  assert.equal(lvl(30, { kind: 'park', capacity: 400 }), 'warn');
  assert.equal(lvl(0, { kind: 'park', capacity: 400 }), 'crit');
  assert.equal(lvl(5, { kind: 'park', open: false }), 'idle');
  assert.equal(lvl('unavailable', { kind: 'park' }), 'idle');
  // The kind of an unavailable sensor (no attributes) comes from its translation key.
  const hass = { entities: { 'sensor.y': { translation_key: 'park_ride' } } };
  assert.equal(transportStation('sensor.y', { state: 'unavailable', attributes: {} }, hass).kind, 'park');
});

test('bikes and P+R: banner and rows', () => {
  const card = makeMobility();
  const t = card._t();
  const stations = card._stops();
  const banner = card._renderBanner(stations, t);
  assert.match(banner, /st-disrupted/);
  assert.match(banner, /<div class="name">Bikes and P\+R<\/div>/);
  assert.match(banner, /Empty or full: 1/);
  assert.match(banner, /Followed: 4 · STAR/);
  assert.match(banner, /logos\/star\.svg/);
  assert.match(banner, /class="psign"/);
  const list = card._renderList(stations, t);
  assert.match(list, /Bike stations[\s\S]*République[\s\S]*Park and ride[\s\S]*P\+R Poterie/);
  assert.match(list, /<b>13<\/b><span>Free docks: 7<\/span>/);
  assert.match(list, /<b>212<\/b><span>\/ 450<\/span>/);
  assert.match(list, /Disabled 8 · Electric 4 · Car-pool 10/);
  assert.match(list, /class="mrow park crit"[^>]*data-entity="sensor\.star_spaces_freville"/);
  assert.match(list, /<b>Full<\/b>/);
  // The stations not updated: the figures kept, the banner red, Offline.
  const stale = makeMobility({}, { 'sensor.s': station(4, { kind: 'bike', name: 'S', stale: true }) });
  const sb = stale._renderBanner(stale._stops(), t);
  assert.match(sb, /st-disrupted/);
  assert.match(sb, />Offline</);
  // Only one kind: its own title; all well: Available, in green.
  const bikes = makeMobility({ entities: ['sensor.star_bikes_republique'] });
  const b = bikes._renderBanner(bikes._stops(), t);
  assert.match(b, /Bike stations/);
  assert.match(b, /st-ontime/);
  assert.match(b, />Available</);
  assert.doesNotMatch(b, /class="psign"/);
  // The title option, French.
  const fr = makeMobility({ title: 'Mes P+R' }, mobilityStates(), 'fr');
  assert.match(fr._renderBanner(fr._stops(), fr._t()), /Mes P\+R/);
  assert.match(fr._renderList(fr._stops(), fr._t()), /Parcs relais/);
});

test('bikes and P+R: the picture shows what is left', () => {
  const count = (svg, cls) => (svg.match(new RegExp(`class="${cls}"`, 'g')) || []).length;
  assert.equal(count(transportMobilitySceneSvg(3, null), 'bk'), 3);
  assert.equal(count(transportMobilitySceneSvg(0, 2), 'bk'), 0);
  assert.equal(count(transportMobilitySceneSvg(0, 2), 'car'), 2);
  assert.equal(count(transportMobilitySceneSvg(null, 1), 'bstation'), 0);
  assert.equal(TransportMobilityCard._shown([]), null);
  const card = makeMobility();
  const st = card._stops();
  assert.equal(TransportMobilityCard._shown(st.filter((m) => m.kind === 'bike')), 2);
  assert.equal(TransportMobilityCard._shown(st.filter((m) => m.kind === 'park')), 1);
});

test('bikes and P+R: a row opens the sensor, refresh asks for the entries shown', () => {
  const card = makeMobility();
  const events = [];
  card.dispatchEvent = (e) => events.push(e);
  card._render = () => {};
  const row = { getAttribute: (k) => ({ 'data-action': 'more', 'data-entity': 'sensor.star_bikes_gares' })[k] };
  assert.match(card._emptyText(card._t()), /No station found/);
  card._onClick({ target: { closest: () => row }, composedPath: () => [] });
  assert.equal(events[0].type, 'hass-more-info');
  assert.equal(events[0].detail.entityId, 'sensor.star_bikes_gares');
  const calls = [];
  card._hass.callService = (...args) => { calls.push(args); return Promise.resolve(); };
  card._t = () => TransportI18n.en;
  card._refresh();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [['public_transport', 'refresh', { config_entry_id: 'm1' }]]);
});

test('bikes and P+R: an editor of its own options', () => {
  const names = transportMobilityEditorSchema(TransportI18n.en.editor).flatMap((f) => (f.schema ? f.schema.map((x) => x.name) : [f.name]));
  assert.deepEqual(JSON.parse(JSON.stringify(names)), ['entities', 'title', 'show_title', 'show_scene', 'show_refresh', 'illustration_theme', 'language']);
  const only = transportMobilityEditorSchema(TransportI18n.en.editor, ['sensor.a'])[0].selector.entity;
  assert.deepEqual(JSON.parse(JSON.stringify(only.include_entities)), ['sensor.a']);
  // No countdown to follow: no clock.
  assert.equal(TransportMobilityCard.prototype._ticks(), false);
  assert.equal(TransportCard.prototype._ticks(), true);
});

test('visual editor: schema and labels set again once the language\'s translations are in', () => {
  // Until its file has loaded, a language reads the English texts (scripts/i18n-split.mjs).
  const fr = { ...TransportI18n.fr.editor };
  for (const k of Object.keys(fr)) TransportI18n.fr.editor[k] = TransportI18n.en.editor[k];
  try {
    const ed = new context.tp.TransportCardEditor();
    ed._form = {};
    ed._hass = { language: 'en', locale: { language: 'en' }, states: {} };
    const config = { type: 'custom:public-transport-card', language: 'fr' };
    ed.setConfig(config);
    const form = ed._form;
    const [schema, label] = [form.schema, form.computeLabel];
    assert.equal(label({ name: 'language' }), TransportI18n.en.editor.language);
    Object.assign(TransportI18n.fr.editor, fr);
    // The redraw the translations loader asks for once the file is in.
    ed.setConfig(config);
    assert.notEqual(form.schema, schema);
    assert.notEqual(form.computeLabel, label);
    assert.equal(form.computeLabel({ name: 'language' }), fr.language);
    // Nothing changed: the schema is kept.
    const kept = form.schema;
    ed.setConfig(config);
    assert.equal(form.schema, kept);
  } finally {
    Object.assign(TransportI18n.fr.editor, fr);
  }
});

test('charter: no filled button — only the frosted header buttons of the banner have a face, tabs are underlined', () => {
  const css = TransportCard._styles() + context.tp.TransportMobilityCard._styles();
  for (const [, sel, body] of css.matchAll(/([^{}]*(?:button|\.btn|\.tab|\.iconbtn)[^{}]*)\{([^}]*)\}/g)) {
    if (/:hover|:focus/.test(sel)) continue;
    const bg = body.match(/background(?:-color)?:\s*([^;]+)/);
    if (!bg) continue;
    // The 24 px round buttons sit on the illustrated banner: their frosted face stays.
    assert.match(sel, /\.iconbtn/, `${sel.trim()} is filled: ${bg[1]}`);
    assert.match(bg[1], /rgba\(255,\s*255,\s*255,\s*\.\d+\)/, `${sel.trim()} is frosted, not filled: ${bg[1]}`);
  }
  assert.match(css, /\.tab\.active \{ color: var\(--primary-text-color\); border-bottom-color: var\(--tp-accent\); \}/);
});

test('the next line selects the train or bus illustration at a mixed stop (#59)', () => {
  const render = (mode) => {
    const st = stopState({}, { mode: 'bus', departures: [{ ...dep('TER', 3), mode }, dep('C4', 9)] });
    return makeCard(TransportCard, {}, { 'sensor.m': st })._renderFull([{ id: 'sensor.m', st }], TransportI18n.en);
  };
  assert.match(render('train'), /class="banner train/);
  assert.match(render('train'), /class="ground g-rail"/);
  assert.match(render('bus'), /class="banner bus/);
  assert.match(render(undefined), /class="banner bus/);
});
