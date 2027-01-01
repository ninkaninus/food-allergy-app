/*
 * DOM-stub, så app/static/index.html's modul kan KØRE i node.
 *
 * Hvorfor: tests/test_frontend.py og test_offentlig_flade.py siger det selv
 * — de er statisk kontrol af kildeteksten og beviser ikke, at browseren
 * opfører sig rigtigt. En vagt, der står det forkerte sted i en betinget
 * kæde, består en substring-test og fejler i Netto. Vagterne omkring
 * "hvad skal appen tjekke for" afgør, om en dagplejer får et svar, der er
 * regnet ud fra det rigtige allergensæt, så de skal efterprøves på ADFÆRD.
 *
 * Ingen afhængigheder: der er hverken node_modules eller jsdom i repoet,
 * og det skal blive ved med at være sådan (se CLAUDE.md om frontend uden
 * byggetrin). Stubben er derfor kun det, modulet faktisk rører.
 *
 * Hvad den IKKE kan: layout, CSS, rigtig hændelsesudbredelse og alt, der
 * kræver en browser. Påstandene skal derfor handle om, hvilke URL'er der
 * blev kaldt, med hvilket allergensæt, og hvad der står i en node —
 * ikke om hvordan noget ser ud.
 *
 * Kaldes af tests/test_frontend_adfaerd.py:
 *     node frontend_stub.mjs file:///sti/til/modul.mjs <scene>
 * Skriver ét JSON-objekt til stdout og exit 0, når alle påstande holder.
 */
const [, , MODUL, SCENE] = process.argv;

/* ---------- den mindste DOM, modulet kan leve i ---------- */
const noder = new Map();
const attrRe = /<button\b([^>]*)>/g;

function attrs(tag){
  const ud = {};
  for(const m of tag.matchAll(/([a-zA-Z-]+)="([^"]*)"/g)) ud[m[1]] = m[2];
  return ud;
}
function datasaet(a){
  const d = {};
  for(const [k, v] of Object.entries(a))
    if(k.startsWith('data-'))
      d[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = v;
  return d;
}
function passer(sel, a){
  if(sel === '.chip') return (a.class || '').split(/\s+/).includes('chip');
  const m = sel.match(/\[([a-zA-Z-]+)\]/);
  if(m) return m[1] in a;
  return false;
}

function nyNode(sel){
  // innerHTML er en accessor, ikke et felt: sættes den, er de "børn", en
  // tidligere querySelectorAll gav, forældede. Uden det ville
  // paintPrefChips() hænge sine onclick på nogle objekter, og testen
  // læse nogle andre — og en vagt, der aldrig blev kaldt, ville se ud
  // som en vagt, der virkede.
  let html = '', boern = {};
  const n = {
    _sel: sel, textContent: '', value: '', hidden: false,
    get innerHTML(){ return html; },
    set innerHTML(v){ html = String(v); boern = {}; },
    disabled: false, checked: false, dataset: {}, style: {},
    _klasser: new Set(),
    classList: {
      add(k){ n._klasser.add(k); }, remove(k){ n._klasser.delete(k); },
      toggle(k, til){ (til ?? !n._klasser.has(k)) ? n._klasser.add(k) : n._klasser.delete(k); },
      contains(k){ return n._klasser.has(k); },
    },
    scrollIntoView(){}, focus(){}, blur(){}, pause(){},
    click(){ this.onclick && this.onclick(); },
    setAttribute(k, v){ this['attr:' + k] = v; },
    getAttribute(k){ return this['attr:' + k]; },
    addEventListener(t, f){ (this._lyt ||= {})[t] = f; },
    removeEventListener(){},
    insertAdjacentHTML(hvor, h){ this.innerHTML = this.innerHTML + h; },
    appendChild(){}, remove(){},
    getContext(){ return {drawImage(){}, getImageData: () => ({}) }; },
    querySelector(){ return null; },
    querySelectorAll(sel2){
      if(boern[sel2]) return boern[sel2];
      const ud = boern[sel2] = [];
      for(const m of String(this.innerHTML).matchAll(sel2 === 'select' ? /<select\b([^>]*)>/g : sel2.startsWith('details') ? /<details\b([^>]*)>/g : attrRe)){
        const a = attrs(m[1]);
        if(sel2 !== 'select' && !passer(sel2, a)) continue;
        const k = nyNode(sel2 + '#' + ud.length);
        k.dataset = datasaet(a);
        ud.push(k);
      }
      return ud;
    },
  };
  return n;
}
function node(sel){
  if(!noder.has(sel)){ noder.set(sel, nyNode(sel)); if(sel === '#lup') noder.get(sel).hidden = true; }
  return noder.get(sel);
}
const faner = ['scan', 'filter', 'koe', 'prefs'].map(v => {
  const n = nyNode('fane-' + v);
  n.dataset.view = v;
  return n;
});
globalThis.document = {
  visibilityState: 'hidden',       // kameraet skal ikke starte i en test
  querySelector(sel){
    const m = sel.match(/nav\.tabs button\[data-view="(\w+)"\]/);
    if(m) return faner.find(f => f.dataset.view === m[1]);
    return node(sel);
  },
  querySelectorAll(sel){
    if(sel === 'nav.tabs button') return faner;
    return node(sel).querySelectorAll(sel);
  },
  createElement(t){ return nyNode('<' + t + '>'); },
  addEventListener(){},
};

// Markuppen har `hidden` på de to visninger, der ikke er scan-skærmen.
// Uden det ville stubben påstå, at listen står åben i hver eneste scene.
node('#view-filter').hidden = true;
node('#view-koe').hidden = true;
node('#lup').hidden = true;
globalThis.document.body = nyNode('body');
node('#view-prefs').hidden = true;

const lager = new Map();
globalThis.localStorage = {
  getItem: k => (lager.has(k) ? lager.get(k) : null),
  setItem: (k, v) => lager.set(k, String(v)),
  removeItem: k => lager.delete(k),
};
globalThis.window = globalThis;
// Historik-API'et, som faneskiftet bruger siden 0.26.1. Uden det kaster
// modulet ved INDLÆSNING (history.replaceState står på topniveau), og
// hver eneste scene fejler med "history is not defined" — sådan blev
// manglen her opdaget. Stubben husker posterne, så en scene kan påstå
// noget om, hvad tilbageknappen ville gøre.
globalThis.__historik = [];
globalThis.history = {
  get state(){ return globalThis.__historik.at(-1) ?? null; },
  replaceState(s){ globalThis.__historik.splice(-1, 1, s); },
  pushState(s){ globalThis.__historik.push(s); },
  // Som i en browser: svaret kommer lidt efter
  back(){ setTimeout(() => { globalThis.__historik.pop(); globalThis.__lyttere.popstate({state: globalThis.__historik.at(-1) ?? null}); }, 1); },
};
// popstate-lytteren registreres med et bart addEventListener(...) på
// topniveau, altså på window === globalThis.
globalThis.__lyttere = {};
globalThis.addEventListener = (t, f) => { globalThis.__lyttere[t] = f; };
globalThis.BarcodeDetector = class { async detect(){ return []; } };
globalThis.scrollTo = () => {};
globalThis.requestAnimationFrame = f => setTimeout(f, 0);
const HANDLINGER = [];
Object.defineProperty(globalThis, 'location', {
  configurable: true, value: {origin: 'https://allergi.test', reload(){ HANDLINGER.push('reload'); }},
});
Object.defineProperty(globalThis, 'navigator', {
  configurable: true, value: {vibrate(){}},   // ingen permissions -> ingen autostart
});

/* ---------- serveren, som testen vil have den ---------- */
const ALLE = [
  ['gluten', 'Gluten', true], ['skaldyr', 'Krebsdyr', true], ['aeg', 'Æg', true],
  ['fisk', 'Fisk', true], ['jordnoed', 'Jordnødder', true], ['soja', 'Soja', true],
  ['maelkeprotein', 'Mælk', true], ['noedder', 'Nødder', true], ['selleri', 'Selleri', true],
  ['sennep', 'Sennep', true], ['sesam', 'Sesam', true], ['sulfit', 'Sulfit', true],
  ['lupin', 'Lupin', true], ['bloeddyr', 'Bløddyr', true],
  ['jordbaer', 'Jordbær', false], ['banan', 'Banan', false], ['tomat', 'Tomat', false],
].map(([slug, name, eu14]) => ({slug, name, eu14}));

const cfg = {
  allergensOk: true,
  me: {authenticated: false},
  meForsinkelse: 0,
  profilerStatus: 200,
  koe: [], koeStatus: 200,
  scan: {},          // felter, der overskriver standardsvaret på et opslag
  profiler: [{id: 1, allergens: ALLE.map(a => ({slug: a.slug, active: false}))}],
};
cfg.sletStatus = 200; cfg.fotoStatus = 200;
const VALGT = [], KODER = [], KALD = [], SLETTET = [], GEMT = [];
const svar = (krop, ok = true, status = 200) => ({
  ok, status, headers: {get: n => n === 'X-Fjernet' ? String(cfg.fjernet || 0) : null},
  json: async () => krop,
  text: async () => JSON.stringify(krop),
});
const vent = ms => new Promise(r => setTimeout(r, ms));

globalThis.FormData = class { append(){} };
globalThis.fetch = async (url, opt) => {
  KALD.push(String(url));
  const u = String(url);
  if(u === '/api/allergens')
    return cfg.allergensOk ? svar(ALLE) : svar({detail: 'nej'}, false, 500);
  if(cfg.udenNet) throw new TypeError('net');
  if(u === '/api/kopi') return cfg.kopi ? svar(cfg.kopi) : svar({}, false, 500);
  if(u === '/api/auth/me' && cfg.meFn) return cfg.meFn();
  if(u === '/api/profiles' && cfg.profFn) return cfg.profFn();
  if(u === '/api/auth/me'){
    if(cfg.meForsinkelse) await vent(cfg.meForsinkelse);
    if(cfg.meNetFejl) throw new TypeError('net');
    return svar(cfg.me);
  }
  if(u === '/api/profiles')
    return cfg.profilerStatus === 0 ? Promise.reject(new TypeError('net'))
      : svar(cfg.profiler, cfg.profilerStatus === 200, cfg.profilerStatus);
  if(u.startsWith('/api/profiles/')){
    if(cfg.valgFejl) return svar({}, false, 500);
    VALGT.push(JSON.parse(opt.body));
    return svar({ok: true});
  }
  if(u === '/api/loese'){
    VALGT.push(JSON.parse(opt.body).name);
    if(cfg.loesFejl) return svar({detail: 'Skriv, hvad det er, fx mango.'}, false, 400);
    return svar({ean: '99999000000001', ny: true});
  }
  if(u === '/api/version') return svar({version: '0.24.0'});
  if(u === '/api/attribution') return svar({varer: 23, data_sources: [{records: 2}]});
  if(u === '/api/auth/logout') return svar({ok: true});
  if(u === '/api/besked' && opt?.method === 'POST' && cfg.beskedFejl) return svar({}, false, 500);
  if(u === '/api/besked' && opt?.method === 'POST' && cfg.beskedDoed > 0){ cfg.beskedDoed--; return svar({ok: true, noegle: 'BAAA', doed: true}); }
  if(u.startsWith('/api/besked')) return svar({ok: true, noegle: 'BAAA', sendt: true});
  if(u === '/api/auth/logout-alle'){
    if(cfg.logudFejl) throw new TypeError('net');
    if(!cfg.me.authenticated) return svar({detail: 'Log ind'}, false, 401);
    cfg.me = {authenticated: false};
    return svar({ok: true, antal: 2});
  }
  if(u === '/api/auth/users' && cfg.brugereNet) throw new TypeError('net');
  if(u === '/api/auth/users') return svar(cfg.brugere || []);
  if(/^\/api\/auth\/users\/\d+\/rettigheder$/.test(u)){
    VALGT.push([u, JSON.parse(opt.body).role]);
    if(cfg.rettVent) await vent(cfg.rettVent);
    if(cfg.rettNet) throw new TypeError('net');
    if(cfg.rettStatus) return svar({detail: 'Brugeren findes ikke.'}, false, cfg.rettStatus);
    const b = cfg.brugere.find(x => u.includes(`/${x.id}/`)), rolle = JSON.parse(opt.body).role;
    cfg.brugere = cfg.brugere.map(x => x !== b ? x : rolle === 'ingen' ? {...x, active: false} : {...x, active: true, role: rolle});
    return svar({ok: true});
  }
  if(/^\/api\/auth\/users\/\d+\/adgangskode$/.test(u)){
    KODER.push([u, JSON.parse(opt.body).password]);
    if(cfg.kodeVent) await vent(cfg.kodeVent);
    return cfg.kodeFejl ? svar({detail: cfg.kodeFejl}, false, 400) : svar({ok: true, midlertidig_dage: 3});
  }
  if(u === '/api/auth/vaelg-adgangskode'){
    KODER.push([u, JSON.parse(opt.body).password]);
    if(cfg.kodeFejl) return svar({detail: cfg.kodeFejl}, false, 400);
    cfg.me = {authenticated: true, name: 'Dagplejer', email: 'd@example.dk', role: 'contributor'};
    return svar({ok: true});
  }
  if(opt?.method === 'DELETE' && /^\/api\/products\/\d+$/.test(u)){
    SLETTET.push(u.split('/')[3]);
    cfg.underSletning?.();
    return svar({ok: cfg.sletStatus === 200}, cfg.sletStatus === 200, cfg.sletStatus);
  }
  if(/\/(confirm|navn)$/.test(u)){
    if(cfg.gemVent) await vent(cfg.gemVent);
    if(cfg.gemNetFejl) throw new TypeError('net');
    GEMT.push([u, JSON.parse(opt.body)]);
    if(cfg.gemtSvar) return (cfg.koe = cfg.koe.filter(v => v.ean !== u.split('/')[3]), svar({ok: true, result: cfg.gemtSvar}));
    if(!cfg.halvtSvar) cfg.koe = cfg.koe.filter(v => v.ean !== u.split('/')[3] || (u.endsWith('/navn') && v.mangler !== 'navn'));
    return svar({ok: true});
  }
  if(u.endsWith('/navneforslag')) return svar({forslag: cfg.forslag || [], navn: cfg.navn || null, kilde: cfg.navn ? 'forsiden' : null, venter: false});
  if(u === '/api/tjek'){
    const text = JSON.parse(opt.body).text, fund = (cfg.tjek || (() => []))(text);
    await vent(cfg.tjekVent || 0);
    if(cfg.tjekFejl) throw new TypeError('net');
    return svar({allergens: fund});
  }
  if(u === '/api/ocr' || u.endsWith('/laes')){
    await vent(cfg.ocrForsinkelse || 0);
    if(cfg.ocrNetFejl) throw new TypeError('net');
    if(cfg.ocrUlaest) return svar({ok: false, error: 'x', aeldre: cfg.aeldre});
    return svar({ok: true, engine: cfg.ocrMotor || 'rapidocr', confidence: cfg.ocrSikker ?? 97, text: cfg.ocrTekst, raw: cfg.ocrRaa ?? cfg.ocrTekst + ' HELE', found_section: cfg.ocrSektion ?? true, allergens: cfg.ocrFund || [], aeldre: cfg.aeldre, huller: cfg.ocrHuller});
  }
  if(/\/foto\?slags=/.test(u) && cfg.fotoNet) throw new TypeError('net');
  if(/\/foto\?slags=/.test(u)) return (await vent(cfg.fotoForsinkelse || 0), svar({fotos: cfg.fotoForsinkelse
    ? {deklaration: {id: 77, url: '/foto/77', taget_at: '2026-12-03T10:00:00Z'}} : {}, foto_id: 77}, cfg.fotoStatus === 200, cfg.fotoStatus));
  if(u === '/api/queue' && cfg.koeVent) await vent(cfg.koeVent);
  if(u === '/api/queue')
    return cfg.koeStatus === 0 ? Promise.reject(new TypeError('net'))
      : svar(cfg.koeStatus === 200 ? cfg.koe : {detail: 'nej'}, cfg.koeStatus === 200, cfg.koeStatus);
  if(u === '/api/queue/gendan'){
    cfg.koe = [...cfg.koe, KOEVARE('5700000000977', {name: 'Tilbage'})]; cfg.fjernet = 0;
    return svar({ok: true, antal: 1});
  }
  if(/^\/api\/queue\/\d+\/fjern$/.test(u)){
    cfg.koe = cfg.koe.filter(v => v.ean !== u.split('/')[3]);
    if(cfg.netDoerEfterFjern) cfg.koeStatus = 0;
    return svar({ok: true});
  }
  if(u.startsWith('/api/scan/') && cfg.scanFlytter){       // som serveren: et opslag gør varen til den nyeste
    const e = u.split('/')[3].split('?')[0];
    cfg.koe = [...cfg.koe.filter(v => v.ean === e), ...cfg.koe.filter(v => v.ean !== e)];
  }
  if(u.startsWith('/api/scan/') && cfg.scanVent) await vent(cfg.scanVent);
  if(u.startsWith('/api/scan/')) return svar({
    ean: u.split('/')[3].split('?')[0], found: true, result: 'safe', gemt: true,
    product: {name: 'Prøve-Rugbrød', brand: 'Testbageren', ingredients_parsed: 'Rugmel, vand, salt'},
    allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'free', basis: 'manual', eu14: true}],
    fotos: {},
    ...cfg.scan,
  });
  if(/^\/api\/auth\/(telefon|telefoner)(\/|$)/.test(u) || (cfg.fam && /^\/api\/(familie|familier|invitation)(\/|$)/.test(u)) || /^\/api\/(familie|familier|invitation)(\/|$)/.test(u)){ (globalThis.__fam ||= []).push([opt.method || 'GET', u, opt.body && JSON.parse(opt.body)]); const x = cfg.fam?.[(opt.method || 'GET') + ' ' + u]; return x?.status ? svar({detail: x.detail}, false, x.status) : svar(x || {}); }
  if(u === '/api/nye-allergier'){ if(opt.method === 'POST'){ (globalThis.__nye ||= []).push(JSON.parse(opt.body)); return cfg.nyeFejl ? svar({}, false, cfg.nyeFejl) : svar({ok: true, gemt: 1, sprunget: 1}); } return svar(cfg.nye || {allergener: [], varer: []}); }
  if(u.startsWith('/api/mappe/ud')) return svar(cfg.mappeUd || []);
  if(u === '/api/mappe/skrevet'){ (globalThis.__skrevet ||= []).push(JSON.parse(opt.body)); return svar({ok: true}); }
  if(u === '/api/butik'){ if(opt.method === 'PUT') cfg.butik = {...cfg.butik, ...JSON.parse(opt.body), nu_til: new Date(Date.now() + 1e7).toISOString()}; return svar(cfg.butik || {}); }
  if(u.endsWith('/scannet')){ (globalThis.__scannet ||= []).push(u.split('/')[3]); return svar({butikker: [cfg.butik.nu || cfg.butik.fast], sat: 'x'}); }
  if(u.startsWith('/api/mappe')){ if(cfg.mappeFejl) return svar({detail: cfg.mappeFejl}, false, 400); return svar(cfg.mappe); }
  if(u.startsWith('/api/personer')){ if(cfg.personerFejl) return svar({}, false, cfg.personerFejl); (globalThis.__person ||= []).push([opt.method || 'GET', u, opt.body && JSON.parse(opt.body)]); return svar(cfg.tjekker || {}); }
  if(/\/i-stedet/.test(u)){ const d = cfg.iStedet; if(cfg.iStedetVent) await vent(cfg.iStedetVent); return svar(d || {gruppe: null, samme: false, varer: []}); }
  if(/\/historik/.test(u)){ if(cfg.historikVent) await vent(cfg.historikVent); return svar({historik: cfg.historik || []}, !cfg.historikFejl, cfg.historikFejl || 200); }
  if(/\/gentjek/.test(u)){
    if(cfg.gentjekFejl) return svar({}, false, cfg.gentjekFejl);
    if(opt.method === 'DELETE'){ cfg.koe = cfg.koe.filter(v => v.ean !== u.split('/')[3]); return svar({ok: true, gentjek: []}); }
    return svar({ok: true, gentjek: [{id: 5, af: cfg.me.name, tekst: JSON.parse(opt.body).tekst || null, mig: true, at: '2026-12-31T12:00:00Z'}]});
  }
  if(u.startsWith('/api/ingredients/suggest')){ const d = cfg.forslag || []; if(cfg.forslagVent) await vent(cfg.forslagVent); return svar(d); }
  if(u.startsWith('/api/soeg')){
    if(cfg.soegSvar) return cfg.soegSvar(u);     // scenen styrer selv, hvornår der svares
    if(cfg.soegVent) await vent(cfg.soegVent);
    if(cfg.soegStatus) return svar({detail: 'x'}, false, cfg.soegStatus);
    return svar({antal: 0, vist: 0, varer: [], facetter: {status: {alle: 0}}, ...cfg.soeg});
  }
  return svar({});
};

/* ---------- scenerne ---------- */
const $ = s => node(s);
const paastande = [];
function tjek(navn, betingelse, detalje){
  paastande.push({navn, ok: !!betingelse, detalje: detalje === undefined ? '' : String(detalje)});
}
const scanKald = () => KALD.filter(u => u.startsWith('/api/scan/'));

const FORSIDE = {front: {id: 7, url: '/foto/7', taget_at: '2026-12-03T10:00:00Z'}};
const KOEVARE = (ean, mere) => ({
  ean, reason: 'not_found', created_at: '2026-12-01T10:00:00Z', name: null, brand: null,
  has_ingredients: false, mangler: 'ingrediensliste', deklaration_foto_at: null,
  kan_goeres_nu: false, mini_url: null, ...mere,
});

const SCENER = {
  // B1: en grøn flade må ikke overleve det sæt, den blev regnet ud fra
  async b1_logud(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'admin'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'aeg', active: true}]}];
    const t = await start();
    await t.lookup('5701234567890');
    tjek('dommen vises efter opslag', $('#verdict').hidden === false);
    // hun logger ud: SERVER_ALLERGENS ryddes, sættet bliver tomt
    cfg.me = {authenticated: false};
    await t.refreshAuth();
    tjek('sættet er tomt efter logout', t.effektivAllergener().length === 0);
    tjek('spørgsmålet vises', $('#vaelgPanel').hidden === false);
    tjek('den grønne flade er væk', $('#verdict').hidden === true);
    tjek('bekræftelsespanelet er væk', $('#confirmPanel').hidden === true);
  },

  // Den anden voksne slår et allergen til, mens telefonen ligger i lommen
  async b1_vaagn_op(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    await t.lookup('5701234567890');
    await t.vaagnOp();
    tjek('uændret sæt: intet nyt opslag', scanKald().length === 1);
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'banan', active: true}]}];
    await t.vaagnOp(); await vent(5);
    tjek('nyt sæt: varen slås op igen', scanKald().length === 2 && /banan/.test(scanKald()[1]), scanKald().join(' '));

    // hjem fra telefonens kamera på dårligt signal: intet må rives ned
    for(const status of [500, 0]){
      cfg.profilerStatus = status;
      const p = t.vaagnOp();
      $('#confirmBtn').onclick(); $('#declEdit').value = 'TASTET';
      await p;
      tjek(status + ': panelet og teksten står', $('#confirmPanel').hidden === false && $('#declEdit').value === 'TASTET' && $('#verdict').hidden === false);
      tjek(status + ': påstår ikke, at man er logget ud', $('#vaelgPanel').hidden === true && !!t.USER);
      $('#cancelConfirm').onclick();
    }
    cfg.profilerStatus = 200;
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    const p = t.vaagnOp(); $('#confirmBtn').onclick(); await p;
    tjek('et nyt sæt lukker ikke et åbent panel', $('#confirmPanel').hidden === false && scanKald().length === 2);
    $('#cancelConfirm').onclick();
    cfg.profilerStatus = 401; cfg.me = {authenticated: false};
    await t.vaagnOp();
    tjek('en rigtig 401 siges', t.USER === null && $('#vaelgPanel').hidden === false);
  },

  // B1: samme, men sættet ændres uden at blive tomt
  async b1_chip(){
    lager.set('allergiscan.prefs.v2', JSON.stringify({allergens: ['maelkeprotein', 'aeg']}));
    const t = await start();
    await t.lookup('5701234567890');
    tjek('dommen vises efter opslag', $('#verdict').hidden === false);
    const chips = $('#prefChips').querySelectorAll('.chip');
    const gluten = chips.find(c => c.dataset.slug === 'gluten');
    await gluten.onclick();
    tjek('sættet blev bredere', t.effektivAllergener().length === 3);
    tjek('spørgsmålet vises ikke', $('#vaelgPanel').hidden === true);
    tjek('den forrige dom er væk', $('#verdict').hidden === true, $('#verdict').hidden);
  },

  // B2: den gamle nøgle må ikke smugle appens eget gæt med over
  async b2_gammel_noegle(){
    lager.set('allergiscan.prefs.v1', JSON.stringify({allergens: ALLE.map(a => a.slug), name: 'Barn'}));
    const t = await start();
    tjek('intet valgt: intet er grønt', !/data-taaler="(ja|nej)"/.test($('#prefChips').innerHTML) && $('#prefFarver').hidden === true);
    tjek('sættet er tomt', t.effektivAllergener().length === 0, JSON.stringify(t.effektivAllergener()));
    tjek('spørgsmålet vises', $('#vaelgPanel').hidden === false);
    await t.lookup('5701234567890');
    tjek('ingen vare blev slået op', scanKald().length === 0, KALD.join(' '));
    tjek('vagtens besked står', $('#scanHint').textContent === t.VAELG_FOERST, $('#scanHint').textContent);
  },

  // B3: beskeden må ikke blive stående, efter den er blevet usand
  async b3_besked_tages_ned(){
    const t = await start();
    await t.lookup('5701234567890');
    tjek('vagtens besked står', $('#scanHint').textContent === t.VAELG_FOERST);
    tjek('stregkoden blev stående', $('#ean').value === '5701234567890');
    const chips = $('#prefChips').querySelectorAll('.chip');
    await chips.find(c => c.dataset.slug === 'maelkeprotein').onclick();
    tjek('beskeden er afløst', $('#scanHint').textContent === t.KLAR_TIL_OPSLAG, $('#scanHint').textContent);
    tjek('spørgsmålet er væk', $('#vaelgPanel').hidden === true);
  },

  // B4: en scanning i AUTH-vinduet må ikke besvares på et gæt
  async b4_porten(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'admin'};
    cfg.meForsinkelse = 30;
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'aeg', active: true}]}];
    const import_ = import(MODUL);      // IIFE'en er nu i gang
    await import_;
    const t = globalThis.__t;
    tjek('auth er endnu ikke afklaret', t.AUTH_AFKLARET === false);
    const opslag = t.lookup('5701234567890');    // kameraet fandt en kode FØR svaret
    tjek('intet opslag endnu', scanKald().length === 0);
    await opslag;
    tjek('varen blev slået op', scanKald().length === 1, KALD.join(' '));
    tjek('med familiens sæt', /allergens=maelkeprotein%2Caeg/.test(scanKald()[0] || ''), scanKald()[0]);
    tjek('ikke kasseret med vagtens besked', $('#scanHint').textContent !== t.VAELG_FOERST);
  },

  // Listen viser også domme, og den males kun, når fanen åbnes
  async liste_naar_sessionen_udloeber(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'admin'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    $('#view-filter').hidden = false;      // hun står i listen
    await t.soeg();
    tjek('listen blev hentet', KALD.some(u => u.startsWith('/api/soeg')));
    cfg.me = {authenticated: false};       // sessionen udløber
    await t.refreshAuth();
    tjek('listen spørger nu i stedet', /id="sVaelg"/.test($('#sHits').innerHTML),
         $('#sHits').innerHTML.slice(0, 120));
  },

  // »Hvilket smør må jeg købe?« — kun det sikre, og kun for det valgte sæt
  async find_sikker_vare(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'admin'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const MARGARINE = {ean: '5701', navn: 'Bage<b>margarine', maerke: 'Lise', status: 'safe', stale: false,
      problemer: [], spor: [], billede: null, mini_url: '/api/products/5701/foto/front/7?mini=1'};
    cfg.soeg = {antal: 1, vist: 1, varer: [MARGARINE], sikre_uden_navn: 2,
      facetter: {status: {alle: 3, safe: 1, unsafe: 2, uafklaret: 0}}};
    const t = await start();
    $('#view-filter').hidden = false;
    const soegt = () => KALD.filter(u => u.startsWith('/api/soeg'));
    $('#sQ').oninput({target: {value: 'smør'}});
    await t.soeg();
    tjek('kun sikre varer fra start', /status=safe/.test(soegt().at(-1)), soegt().at(-1));
    tjek('med familiens sæt', /allergens=maelkeprotein(&|$)/.test(soegt().at(-1)), soegt().at(-1));
    tjek('antallet siger hvad', $('#sCount').textContent === '1 sikker vare for »smør«', $('#sCount').textContent);
    tjek('forsiden vises', /foto\/front\/7/.test($('#sHits').innerHTML));
    tjek('navnet er escaped', !/Bage<b>/.test($('#sHits').innerHTML));
    tjek('varer uden navn nævnes', /^2 sikre varer har intet navn/.test($('#sUdenNavn').innerHTML), $('#sUdenNavn').innerHTML);
    $('#sStatus').querySelectorAll('.chip')[2].onclick(); await vent(5);
    tjek('»Ikke sikre« er valgt', /status=unsafe/.test(soegt().at(-1)), soegt().at(-1));
    $('#sNavnGo').onclick(); await vent(5);
    tjek('og kan vises, kun de sikre', /status=safe/.test(soegt().at(-1)) && /uden_navn=1/.test(soegt().at(-1)) && /q=(&|$)/.test(soegt().at(-1)), soegt().at(-1));
    $('#sQ').oninput({target: {value: 'smør'}});
    await t.soeg();
    tjek('en ny søgning er på alle varer igen', !/uden_navn/.test(soegt().at(-1)), soegt().at(-1));

    // Ingen sikre: sig det, og vis ikke de andre som forslag.
    cfg.soeg = {antal: 0, vist: 0, varer: [], facetter: {status: {alle: 3, safe: 0, unsafe: 2, uafklaret: 1}}};
    await t.soeg();
    const h = $('#sHits').innerHTML;
    tjek('ingen sikre siges', /Ingen sikre varer for »smør«\. 1 mangler svar, og 2 er ikke sikre/.test(h), h);

    // Et nyt allergen: det gamle »Sikker« må ikke vente på et langsomt net.
    cfg.soeg = {antal: 1, vist: 1, varer: [MARGARINE], facetter: {status: {alle: 1, safe: 1}}};
    await t.soeg();
    tjek('varen vises', /Sikker/.test($('#sHits').innerHTML));
    t.SERVER_ALLERGENS.push('aeg');
    cfg.soegVent = 20;
    const i_gang = t.soeg();
    tjek('gammelt svar er væk med det samme', $('#sHits').innerHTML === '', $('#sHits').innerHTML);
    await i_gang;
    tjek('spurgt med det nye sæt', /allergens=maelkeprotein%2Caeg/.test(soegt().at(-1)), soegt().at(-1));
    tjek('nyt svar vises', /Sikker/.test($('#sHits').innerHTML));

    // Serveren svigter: rækkerne fra den forrige søgning må ikke blive stående.
    cfg.soegVent = 0; cfg.soegStatus = 500;
    $('#sQ').oninput({target: {value: 'brød'}});
    await t.soeg();
    tjek('ingen gamle rækker ved fejl', $('#sHits').innerHTML === '' && /svarede ikke/.test($('#sCount').textContent),
      $('#sCount').textContent);
  },

  // »Skjul varer med« er et led i søgningen, ikke en søgning for sig
  async skjul_varer_med(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'admin'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const V = (navn, mere) => ({ean: '1', navn, maerke: null, status: 'unverified', stale: false, problemer: [], spor: [], mini_url: null, liste: true, loes: false, ...mere});
    cfg.soeg = {antal: 3, vist: 3, varer: [V('Kiks'), V('Vafler', {liste: false}), V('Mango', {liste: false, loes: true})], facetter: {status: {alle: 3, uafklaret: 3}}};
    const t = await start(); $('#view-filter').hidden = false; $('#sUdenBoks').hidden = true; await t.soeg();
    const sidst = () => KALD.filter(u => u.startsWith('/api/soeg')).at(-1), forslag = () => $('#sUdenForslag').innerHTML,
      skriv = async o => { $('#sUden').value = o; $('#sUden').oninput(); await vent(350); }, enter = () => $('#sUden').onkeydown({key: 'Enter'});
    tjek('lukket fra start, og intet om lister', $('#sUdenKnap').hidden === false && !/ingen ingrediensliste/.test($('#sHits').innerHTML));
    $('#sUdenKnap').onclick();
    tjek('åbner med det, familien ikke selv tjekker for', $('#sUdenBoks').hidden === false && /Æg/.test(forslag()) && !/Mælk/.test(forslag()), forslag());
    await skriv('mælk');
    tjek('skriver man mælk, kommer allergenet først', /^<li><button type="button" class="chip">Mælk</.test(forslag()), forslag());
    enter(); await vent(5);
    tjek('Enter vælger allergenet', /fri_for=maelkeprotein/.test(sidst()) && !/uden=/.test(sidst()) && $('#sUdenBoks').hidden === true, sidst());
    cfg.forslag = [{label: 'Palmeolie <i>'}, {label: 'palmeolie <i>'}, {label: 'xpalme'}, {label: 'palme' + 'x'.repeat(60)}];
    $('#sUdenKnap').onclick(); await skriv('Palme,');
    tjek('jeres egne ord foreslås én gang, og ufarligt', (forslag().match(/<li>/g) || []).length === 2 && /palmeolie &lt;i&gt;/.test(forslag()), forslag());
    $('#sUdenForslag').querySelectorAll('.chip')[0].onclick(); await vent(5);
    tjek('begge dele sendes med', /fri_for=maelkeprotein/.test(sidst()) && /uden=palme(&|$)/.test(sidst()), sidst());
    tjek('det siges ved tallet', /Skjult: mælk, »palme«/.test($('#sCount').textContent), $('#sCount').textContent);
    const h = $('#sHits').innerHTML.split('<li>');
    tjek('kun varen uden liste siger det', !/ingen ingred/.test(h[1]) && /ingen ingred/.test(h[2]) && !/ingen ingred/.test(h[3]), h.join('\n'));
    // Forslag, der kommer efter lukningen, må ikke åbne noget eller stå der næste gang.
    cfg.forslagVent = 60; cfg.forslag = [{label: 'saltflager'}];
    $('#sUdenKnap').onclick(); await skriv('salt'); $('#sUdenKnap').onclick(); $('#sUdenKnap').onclick(); await vent(80);
    tjek('et sent forslag tæller ikke', !/saltflager/.test(forslag()), forslag());
    cfg.soeg = {antal: 0, vist: 0, varer: [], facetter: {status: {alle: 0}}}; await t.soeg();
    tjek('tomt på grund af fravalget siges', /når mælk, »palme« er skjult/.test($('#sHits').innerHTML), $('#sHits').innerHTML);
    $('#sUdenValgt').querySelectorAll('.chip')[1].onclick(); await vent(5);
    tjek('et tryk fjerner kun det ene', /fri_for=/.test(sidst()) && !/uden=/.test(sidst()), sidst());
    cfg.soeg = {antal: 0, vist: 0, varer: [], facetter: {status: {alle: 2, safe: 0, uafklaret: 2}}}; await t.soeg();
    tjek('ingen sikre: fravalget nævnes', /Ingen sikre varer, når mælk er skjult\. 2 mangler/.test($('#sHits').innerHTML), $('#sHits').innerHTML);
    // Serveren bruger højst ti ord og smider ét tegn væk. Siden må ikke påstå mere.
    const n = KALD.length; await skriv('a*'); enter(); await vent(5);
    tjek('et enkelt tegn vælges ikke', KALD.length === n && t.soegState.uden.size === 0);
    for(let i = 0; i < 11; i++){ $('#sUden').value = 'ord' + i; enter(); await vent(2); }
    tjek('højst ti ord, og det siges', t.soegState.uden.size === 10 && /Højst 10 ord/.test(forslag()) && !/ord10/.test(sidst()), sidst());
  },

  // Svar, der kommer i forkert rækkefølge, for sent eller slet ikke
  async soegesvar_overhaler_hinanden(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'admin'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    $('#view-filter').hidden = false;
    const venter = [];
    cfg.soegSvar = () => new Promise((ja, nej) => venter.push({ja, nej}));
    const MED = (navn, n = 1) => svar({antal: n, vist: n, varer: n ? [{ean: '1', navn, maerke: null, status: 'safe',
      stale: false, problemer: [], spor: [], mini_url: null}] : [], facetter: {status: {alle: n, safe: n}}});
    // Uden tastepausen, ellers søger den en gang til, midt i det hele.
    const soeg = ord => {
      const ur = globalThis.setTimeout;
      globalThis.setTimeout = () => 0;
      $('#sQ').oninput({target: {value: ord}});
      globalThis.setTimeout = ur;
      return t.soeg();
    };
    const liste = () => $('#sHits').innerHTML;

    let a = soeg('smør'), b = soeg('brød');
    venter[1].ja(MED('Rugbrød')); await b;
    venter[0].ja(MED('Margarine')); await a;
    tjek('et gammelt svar overskriver ikke det nye', /Rugbrød/.test(liste()) && !/Margarine/.test(liste()), liste());

    a = soeg('smør'); b = soeg('brød');
    venter[3].ja(MED('Rugbrød')); await b;
    venter[2].nej(new Error('net')); await a;
    tjek('en gammel fejl fjerner ikke det nye', /Rugbrød/.test(liste()), liste());

    a = soeg('smør');
    await vent(450);
    tjek('langsomt net: det forrige ords rækker er væk', liste() === '' && $('#sCount').textContent === 'Henter …',
      liste() + $('#sCount').textContent);
    venter[4].ja(MED('Margarine')); await a;
    tjek('og svaret vises, når det kommer', /Margarine/.test(liste()), liste());

    // Logget ud, mens der ventes: et »Sikker« for det gamle sæt må ikke dukke op.
    a = soeg('brød');
    cfg.me = {authenticated: false};
    await t.refreshAuth();
    venter[5].ja(MED('Rugbrød')); await a;
    tjek('spørgsmålet bliver stående efter logout', /id="sVaelg"/.test(liste()) && !/Sikker/.test(liste()), liste());
  },

  // »Fri« kræver en forside, og et bud på et navn er kun et bud
  async forside_og_navnebud(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const A = '5700000000901', E = '5700000000905', G = '5700000000907';
    const raekke = (state, basis) => [{slug: 'maelkeprotein', name: 'Mælk', state, basis}];
    cfg.scan = {result: 'unverified', product: {name: null, ingredients_text: 'Mel'}, fotos: {}, allergens: raekke('unknown', 'not_found_in_text')};
    cfg.navn = 'Plante margarine'; cfg.forslag = ['REMA 1000', 'plante', 'margarine'];
    const t = await start();
    await t.lookup(A); $('#confirmBtn').onclick(); await vent(10);
    tjek('budet står i feltet og siger, hvor det er fra', $('#confirmNavn').value === 'Plante margarine' && /Forslag fra forsiden/.test($('#navnNote').textContent), $('#navnNote').textContent);
    tjek('at forsiden mangler siges, før der svares', $('#manglerForside').hidden === false);
    $('#confirmChips').dataset.state = '{"maelkeprotein":"free"}';
    await $('#saveConfirm').onclick();
    tjek('intet gemmes uden en forside, heller ikke navnet', GEMT.length === 0 && /billede af forsiden/.test($('#confirmErr').textContent), JSON.stringify(GEMT));
    $('#confirmChips').dataset.state = '{"maelkeprotein":"contains"}';
    await $('#saveConfirm').onclick(); await vent(5);
    tjek('men »indeholder« kan', GEMT.length === 2 && GEMT[1][1].verdicts.maelkeprotein === 'contains', JSON.stringify(GEMT));

    // Skriver hun selv, mens budet hentes, vinder hun
    GEMT.length = 0; cfg.scan.fotos = FORSIDE;
    await t.lookup('5700000000911'); $('#confirmBtn').onclick();
    $('#confirmNavn').value = 'S'; $('#confirmNavn').oninput(); $('#confirmNavn').value = '';
    await vent(10);
    tjek('budet skriver ikke over et menneske', $('#confirmNavn').value === '', $('#confirmNavn').value);
    tjek('med en forside siges der intet', $('#manglerForside').hidden === true);

    // På listen: budet er sat, og ét tryk godkender det
    cfg.koe = [KOEVARE(E, {mangler: 'navn', tilfoejet: true, tekst: 'Mel'}), KOEVARE(G, {mangler: 'forside', tilfoejet: true, name: 'Grøn'})];
    faner.find(f => f.dataset.view === 'koe').click(); await vent(15);
    tjek('også uden billede', $('#navn-' + E).value === 'Plante margarine', $('#navn-' + E).value);
    tjek('intet er gemt af sig selv', GEMT.length === 0, JSON.stringify(GEMT));
    await $('#koeNavn').querySelectorAll('button[data-navngiv]')[0].onclick(); await vent(5);
    tjek('ét tryk godkender', GEMT.length === 1 && GEMT[0][1].name === 'Plante margarine', JSON.stringify(GEMT));

    // Grøn fra før og uden forside: en rettelse til rød skal ALTID igennem, som panelet sender den
    const to = (m, a) => [{slug: 'maelkeprotein', name: 'Mælk', state: m, basis: 'manual'}, {slug: 'aeg', name: 'Æg', state: a, basis: 'manual'}];
    cfg.scan = {result: 'safe', product: {name: 'Grøn', ingredients_text: 'Mel'}, fotos: {}, allergens: to('free', 'free')};
    GEMT.length = 0;
    await $('#koePakke').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(10);
    $('#confirmBtn').onclick();
    $('#confirmChips').dataset.state = '{"maelkeprotein":"contains","aeg":"free"}';
    globalThis.createImageBitmap = async () => { throw new Error('ikke i en test'); };
    await $('#frontFile').onchange({target: {files: [{}], value: ''}}); await vent(10);
    tjek('billedet smider ikke rettelsen væk', $('#confirmPanel').hidden === false && $('#koeVidere').hidden === true
      && JSON.parse($('#confirmChips').dataset.state).maelkeprotein === 'contains', $('#confirmChips').dataset.state);
    await $('#saveConfirm').onclick(); await vent(5);
    tjek('rettelsen til rød gemmes uden en forside', GEMT.length === 1 && GEMT[0][1].verdicts.maelkeprotein === 'contains', JSON.stringify(GEMT) + $('#confirmErr').textContent);
    cfg.scan.allergens[0].stale = true; GEMT.length = 0;
    await t.lookup(G); $('#confirmBtn').onclick(); $('#confirmChips').dataset.state = '{"maelkeprotein":"free","aeg":"free"}';
    await $('#saveConfirm').onclick();
    tjek('et modsagt »fri« er et nyt »fri«', GEMT.length === 0, JSON.stringify(GEMT));
    cfg.koe = [KOEVARE(G, {mangler: 'forside', tilfoejet: true, name: 'Grøn'})];
    faner.find(f => f.dataset.view === 'koe').click(); await vent(15);

    // Kun forsiden mangler: tag billedet, og så er den klaret
    cfg.scan = {result: 'safe', product: {name: 'Grøn', ingredients_text: 'Mel'}, fotos: {}, allergens: raekke('free', 'manual')};
    await $('#koePakke').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(10);
    tjek('det siges, hvad der mangler', /mangler et billede af forsiden/.test($('#naesteTrin').textContent) && $('#naesteTrin').hidden === false, $('#naesteTrin').textContent);
    tjek('varen er stadig sikker', $('#slab').dataset.r === 'safe', $('#slab').dataset.r);
    await $('#frontFile').onchange({target: {files: [{}], value: ''}}); await vent(10);
    tjek('billedet klarer den', $('#koeVidere').hidden === false && /Grøn er gemt/.test($('#koeVidereTxt').innerHTML), $('#koeVidereTxt').innerHTML);
  },

  // Forslag til grønt og rødt, og hvad der sker, når teksten rettes
  async forslag_efter_laesning(){
    const S3 = ['maelkeprotein', 'aeg', 'jordbaer'];
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: S3.map(slug => ({slug, active: true}))}];
    const foto = {...FORSIDE, deklaration: {id: 9, url: '/x', taget_at: '2026-12-03T10:00:00Z'}};
    const A = (slug, state, basis, mere) => ({slug, name: slug, state, basis, evidence: [], ...mere});
    const INTET = 'not_found_in_text';
    // Som motoren: hvad står der i teksten?
    const motor = tekst => S3.map(s => { const o = {maelkeprotein: 'mælk', aeg: 'æg', jordbaer: 'jordbær'}[s];
      return tekst.includes('spor af ' + o) ? A(s, 'trace_risk', 'trace_statement') : tekst.includes(o) ? A(s, 'contains', 'text_match') : A(s, 'unknown', INTET); });
    cfg.tjek = motor;
    const LANG = 'Majs, vand, salt, solsikkeolie, krydderier, løgpulver, mælk. Kan indeholde spor af æg';
    const ny = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: foto,
      allergens: S3.map(s => A(s, 'unknown', 'no_text'))};
    cfg.scan = ny; cfg.ocrTekst = LANG; cfg.ocrFund = motor(LANG);
    const t = await start();
    const st = () => JSON.parse($('#confirmChips').dataset.state);
    const forslag = () => S3.map(s => t.forslagTil(s, st()[s]) || (st()[s] ?? '-')).join();
    const aabn = async e => { await t.lookup(e); $('#confirmBtn').onclick(); await vent(30); };
    const ret = async tekst => { $('#declEdit').value = tekst; $('#declEdit')._lyt.input(); await vent(650); };

    await aabn('5700000000901');
    tjek('rødt, skal ses efter og forslag', forslag() === 'contains,efterse,free', forslag());
    tjek('et forslag er ikke et svar', st().jordbaer === null && /data-v="null" data-forslag="free"/.test($('#confirmChips').innerHTML) && /forslag: fri/.test($('#confirmChips').innerHTML), $('#confirmChips').innerHTML);
    tjek('knappen siger det', /Brug forslaget/.test($('#alleFri').textContent) && $('#alleFri').disabled === false, $('#alleFri').textContent);
    await $('#saveConfirm').onclick();
    tjek('gemmes der uden at godkende, siges det', GEMT.length === 0 && /ikke brugt forslaget/.test($('#confirmErr').textContent), $('#confirmErr').textContent);
    await $('#saveConfirm').onclick(); await vent(5);
    tjek('og forslaget sendes ikke med', GEMT.length === 1 && JSON.stringify(GEMT[0][1].verdicts) === '{"maelkeprotein":"contains"}', JSON.stringify(GEMT));

    // Et fejllæst ord rettes væk
    await aabn('5700000000902');
    $('#declEdit').value = LANG.replace('mælk', 'malt'); $('#declEdit')._lyt.input();
    tjek('mens der tjekkes, kan intet godkendes', $('#alleFri').disabled === true && /tjekker teksten/.test($('#confirmUafgjort').textContent), $('#confirmUafgjort').textContent);
    GEMT.length = 0; await $('#saveConfirm').onclick();
    tjek('eller gemmes', GEMT.length === 0 && /tjekker teksten/.test($('#confirmErr').textContent));
    await vent(650);
    tjek('det røde er væk, og der er et nyt forslag', forslag() === 'free,efterse,free', forslag());
    await ret(LANG.replace('mælk', 'jordbær').replace('spor af æg', 'korn og nødder'));
    tjek('forslaget følger teksten', forslag() === 'free,free,contains', forslag());
    tjek('og linjen over feltet handler om den nye tekst', /tjekket den igen/.test($('#ocrStatus').innerHTML) && !/fandt ingen/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);

    // Hendes egne svar
    $('#alleFri').onclick();
    tjek('godkendt', JSON.stringify(st()) === '{"maelkeprotein":"free","aeg":"free","jordbaer":"contains"}', JSON.stringify(st()));
    await ret(LANG);
    tjek('skriver hun mælk, er »fri« ikke længere sandt', st().maelkeprotein === 'contains' && st().aeg === null, JSON.stringify(st()));

    // Dårlig læsning, og ingen forbindelse
    cfg.ocrSikker = 40; await aabn('5700000000904'); await ret(LANG.replace('mælk', 'malt'));
    tjek('ét rettet ord redder ikke en dårlig læsning', !forslag().includes('free'), forslag());
    cfg.ocrSikker = 97; await aabn('5700000000905'); cfg.tjekFejl = true; await ret('Majs, mælk');
    tjek('uden svar intet forslag, og ingen samleknap', !forslag().includes('free') && $('#alleFri').disabled === true && /kunne ikke tjekke/.test($('#confirmUafgjort').textContent), $('#confirmUafgjort').textContent);
    $('#confirmChips').dataset.state = '{"maelkeprotein":"contains","aeg":"free","jordbaer":"free"}'; GEMT.length = 0;
    await $('#saveConfirm').onclick(); await vent(5);
    tjek('men hun kan svare enkeltvis og gemme', GEMT.length === 1, JSON.stringify(GEMT) + $('#confirmErr').textContent);
    cfg.tjekFejl = false;

    // Et sent svar må ikke ramme den næste vare
    await aabn('5700000000906'); cfg.tjekVent = 60;
    $('#declEdit').value = 'jordbær'; $('#declEdit')._lyt.input(); await vent(620);
    await aabn('5700000000907'); await vent(80);
    tjek('et sent svar rammer ikke den næste vare', st().jordbaer === null && $('#declEdit').value === LANG, JSON.stringify(st()));
    cfg.tjekVent = 0;
  },

  // Vejene til et forslag om »fri« på noget, der ER nævnt. Hver af dem fandtes i en
  // udgave, der aldrig kom ud.
  async det_naevnte_foreslaas_aldrig_som_fri(){
    const S3 = ['maelkeprotein', 'aeg', 'jordbaer'];
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: S3.map(slug => ({slug, active: true}))}];
    const FOTO = id => ({...FORSIDE, deklaration: {id, url: '/x', taget_at: '2026-12-03T10:00:00Z'}});
    const A = (slug, state, basis, mere) => ({slug, name: slug, state, basis, evidence: [], ...mere});
    const INTET = 'not_found_in_text';
    const motor = tekst => S3.map(s => { const o = {maelkeprotein: 'mælk', aeg: 'æg', jordbaer: 'jordbær'}[s];
      return tekst.includes('spor af ' + o) ? A(s, 'trace_risk', 'trace_statement') : tekst.includes(o) ? A(s, 'contains', 'text_match') : A(s, 'unknown', INTET); });
    cfg.tjek = motor;
    const ukendt = S3.map(s => A(s, 'unknown', 'no_text'));
    let nr = 0;
    const t = await start(), st = () => JSON.parse($('#confirmChips').dataset.state);
    const maelk = () => t.forslagTil('maelkeprotein', st().maelkeprotein) || (st().maelkeprotein ?? '-');
    const laest = (tekst, mere) => { cfg.ocrTekst = tekst; cfg.ocrFund = motor(tekst).map(a => a.slug === 'maelkeprotein' ? {...a, ...mere} : a); };
    const vare = (tekst, allergens = tekst ? motor(tekst) : ukendt, fotos = FOTO(9)) => {
      cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: tekst}, fotos, allergens}; };
    const aabn = async e => { await t.lookup(e || '57000000' + String(10000 + ++nr)); $('#confirmBtn').onclick(); await vent(30); };
    const ret = async tekst => { $('#declEdit').value = tekst; $('#declEdit')._lyt.input(); await vent(650); };
    // Det afgørende er ikke ordet på chippen, men hvad ét tryk gør.
    const ettryk = () => { $('#alleFri').disabled || $('#alleFri').onclick(); return st().maelkeprotein; };
    const holdt = navn => tjek(navn, maelk() === 'efterse' && ettryk() === null, maelk() + ' / efter tryk: ' + st().maelkeprotein);

    vare('Majs, vand og salt'); laest('Majs, vand. Kan indeholde spor af mælk'); await aabn();
    await ret('Majs, vand og salt.');
    holdt('1: billedets spor overlever en rettelse i varens egen tekst');

    const LISTE = 'majs, ' + 'vand, salt, solsikkeolie, krydderier, '.repeat(12);
    vare(null); laest(LISTE + 'eddike. Kan indeholde spor af mælk.'); await aabn();
    $('#declEdit').selectionEnd = LISTE.length + 7; $('#klipHer').onclick(); await vent(650);
    tjek('2: der blev klippet under en tiendedel', $('#declEdit').value.length > .9 * cfg.ocrTekst.length && !/mælk/.test($('#declEdit').value));
    holdt('2: sporsætningen klippet af er stadig nævnt');

    laest('Majs, salt. Kan indeholde spor af mælk', {uden_for: 'nyd med mælk'}); await aabn();
    await ret('Majs og salt. Kan indeholde spor af mælk'); await ret('Majs og salt. Kan indeholde spor af malt');
    holdt('3: nævnt et andet sted på pakken');

    // 4: opslaget ser det ikke, /api/tjek gør
    vare('Majs, mxlk, salt', S3.map(s => A(s, 'unknown', INTET)), FORSIDE);
    cfg.tjek = x => motor(x).map(a => a.slug === 'maelkeprotein' && x.includes('mxlk') ? A(a.slug, 'contains', 'ocr_fuzzy', {approximate: true}) : a);
    await aabn();
    holdt('4: et fejllæst ord i den gemte tekst');
    cfg.tjek = motor;

    vare(null, ukendt, FOTO(1)); laest('Majs, mælk, salt'); await aabn('5700000019901');
    tjek('5: det første billede er rødt', maelk() === 'contains', maelk());
    laest('sukker, vand, gær, salt, eddike'); await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(40);
    holdt('5: et billede til får ikke det første glemt');
    laest('Majs, mælk, gær'); await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(40);
    await ret('Majs, malt, gær');
    holdt('5: rettet på ét billede, men to nævnte det');
    laest('Majs, salt'); await aabn('5700000019902');
    tjek('5: men en anden vare arver det ikke', maelk() === 'free', maelk());

    vare(null); laest('Majs, vand'); cfg.ocrForsinkelse = 20;
    await t.lookup('5700000019903'); $('#confirmBtn').onclick(); $('#declEdit').value = 'Majs, mælk'; $('#declEdit')._lyt.input();
    await vent(60);
    tjek('6: tastet, mens billedet blev læst', maelk() === 'contains', maelk());
    cfg.ocrForsinkelse = 0;

    // Anden runde: ord, der kommer til ét sted, må ikke skjule, at noget er væk et andet
    const RAA = 'Sprød og god. Majs, vand, salt. Kan indeholde spor af mælk. Netto 400 g. Bedst før se låg. Produceret i Danmark af Firma A/S Vej 1 By';
    vare(null); laest('Majs, vand, salt. Kan indeholde spor af mælk.'); cfg.ocrRaa = RAA; await aabn();
    $('#visHele').onclick(); await vent(650);
    tjek('10: hele teksten står der', $('#declEdit').value === RAA, $('#declEdit').value);
    $('#declEdit').selectionEnd = RAA.indexOf(' Kan indeholde'); $('#klipHer').onclick(); await vent(650);
    holdt('10: vis hele teksten, og klip sporsætningen af');
    cfg.ocrRaa = null;
    for(const [navn, fra, til] of [
      ['ord til og sporsætningen væk', 'Majs, salt. Kan indeholde spor af mælk', 'Majs, salt, peber, løg, olie, eddike, gær, malt'],
      ['mælk slettet, et ord til et andet sted', 'Majs, mælk, vand, salt', 'Majs, vand, salt, peber'],
      ['mælk slettet, et ord delt', 'Majs, mælk, vand, sukkergær', 'Majs, vand, sukker, gær'],
      ['mælk slettet, tal delt', 'Majs 100%, vand, mælk, salt', 'Majs 100 %, vand, salt'],
      ['hele rækken skiftet ud', 'a, b, mælk, d, e', 'f, g, h, i, j'],
    ]){ vare(null); laest(fra); await aabn(); await ret(til); holdt('11: ' + navn); }
    vare(null); laest('Majs, mælk, vand, sukkergær, salt'); await aabn(); await ret('Majs, malt, vand, sukker, gær, salt');
    tjek('11: rettet, og et andet ord delt, er stadig en rettelse', maelk() === 'free', maelk());

    // Tredje runde: slettet i hånden, efter hele teksten er hentet frem
    for(const [navn, clip, raa, vaek] of [
      ['sporsætningen', 'Majs, vand, salt. Spor af mælk.', 'Majs, vand, salt. Spor af mælk. Netto 500 g. Bedst før se låg', ' Spor af mælk.'],
      ['den sidste ingrediens', 'Majs, vand, salt, mælk.', 'Majs, vand, salt, mælk. Netto 500 g. Bedst før', ' mælk.'],
      ['den første ingrediens', 'mælk, vand, salt', 'Prøv den. mælk, vand, salt. Netto 500 g', ' mælk,'],
    ]){
      vare(null); laest(clip.replace('Spor', 'spor')); cfg.ocrRaa = raa.replace('Spor', 'spor'); await aabn();
      $('#visHele').onclick(); await vent(650); await ret(cfg.ocrRaa.replace(vaek.replace('Spor', 'spor'), ''));
      holdt('15: ' + navn + ' slettet i den hele tekst');
    }
    vare(null); laest('Majs, mælk, salt'); cfg.ocrRaa = 'Prøv den. Majs, mælk, salt. Netto 500 g'; await aabn();
    $('#visHele').onclick(); await vent(650); await ret(cfg.ocrRaa.replace('mælk', 'malt'));
    tjek('15: men et rettet ord er stadig rettet', maelk() === 'free', maelk());
    cfg.ocrRaa = null;
    const klip = async tekst => { $('#declEdit').selectionEnd = $('#declEdit').value.indexOf(tekst); $('#klipHer').onclick(); };
    for(const pause of [650, 0]){
      vare(null); laest('Majs, vand. spor af mælk'); await aabn();
      await klip(' spor'); await vent(pause); await ret('Majs, vand. peber, løg, gær');
      holdt('16: klippet, og noget andet skrevet i stedet, pause ' + pause);
    }
    vare(null); laest('Majs, mælk, vand. med mælk i'); await aabn();
    await klip(' med mælk'); await vent(650); await ret('Majs, mælk, vand. peber, løg, gær'); await ret('Majs, malt, vand. peber, løg, gær');
    holdt('18: nævnt i det, der blev klippet af, OG i listen, som så rettes');
    vare(null); laest('Majs, mælk, vand. Netto 500 g i alt og bedst før'); await aabn();
    await klip(' Netto'); await vent(650);
    tjek('18: at klippe noget af, der intet nævner, gør ingen forskel', maelk() === 'contains', maelk());
    vare(null); laest('Majs, vand. spor af mælk'); await aabn();
    $('#declEdit').value = 'Majs, vand, salt. spor af mælk'; $('#declEdit')._lyt.input();
    await klip(' spor'); await ret('Majs, vand, salt. peber, løg, gær');
    holdt('16: rettet og klippet, før appen nåede at tjekke');
    vare(null); laest('Majs, mælk, vand. Netto 500 g'); await aabn(); await ret('Majs, malt, vand. Netto 500 g');
    await klip(' Netto'); await vent(650);
    tjek('16: rettet og bagefter klippet skal ses efter', maelk() === 'efterse', maelk());

    cfg.tjek = x => motor(x).map(a => a.slug === 'maelkeprotein' && x.includes('valle') ? A(a.slug, 'contains', 'text_match') : a);
    vare('Majs, valle', [A('maelkeprotein', 'free', 'manual'), ...ukendt.slice(1)]); laest('Majs, vand'); await aabn();
    tjek('17: et svar på en urørt tekst bliver stående, også efter et billede', st().maelkeprotein === 'free', JSON.stringify(st()));
    cfg.tjek = motor;

    // 19: set af serveren på et ældre billede, og appen er lige indlæst
    vare(null); laest('sukker, vand, gær'); cfg.aeldre = {naevner: ['maelkeprotein', 'gluten'], venter: 0, ulaeselige: 0}; await aabn();
    tjek('19: det siges hvorfor, og kun om de valgte', /andet billede af ingredienserne nævner:<\/b> Mælk\./.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    await ret('sukker, vand, gær, salt');
    tjek('19: også efter en rettelse', /andet billede/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    holdt('19: et ældre billede nævner det');
    laest('Majs, mælk, salt'); await aabn(); await ret('Majs, malt, salt');
    holdt('19: rettet på det nye billede, men det gamle nævner det også');
    laest('sukker, vand, gær');
    cfg.aeldre = {naevner: [], venter: 1, ulaeselige: 0}; await aabn();
    tjek('19: et ulæst ældre billede giver intet forslag', maelk() !== 'free' && /ikke er læst endnu/.test($('#ocrStatus').innerHTML), maelk());
    tjek('19: og ét tryk gør intet', ettryk() === null && $('#alleFri').disabled === true, JSON.stringify(st()));
    await ret('sukker, vand, gær, salt');
    tjek('19: heller ikke efter en rettelse', ettryk() === null && /ikke er læst endnu/.test($('#confirmUafgjort').textContent), $('#confirmUafgjort').textContent);
    cfg.aeldre = {naevner: [], venter: 0, ulaeselige: 1}; await aabn();
    tjek('19: et ulæseligt bliver nævnt', /kunne appen ikke læse sikkert/.test($('#ocrStatus').innerHTML) && maelk() === 'free', maelk());
    cfg.aeldre = undefined;

    vare(null, ukendt, FOTO(1)); laest('Majs, mælk'); await aabn('5700000019911');
    laest('Majs, vand'); vare(null, ukendt, FOTO(2)); await aabn('5700000019912');
    await aabn('5700000019911');
    holdt('12: huskes, når en anden vare har været åben imens');

    vare('Majs, vand', [A('maelkeprotein', 'free', 'manual'), ...ukendt.slice(1)]); laest('Majs, vand'); cfg.ocrForsinkelse = 20;
    await t.lookup('5700000019921'); $('#confirmBtn').onclick(); $('#declEdit').value = 'Majs, mælk'; $('#declEdit')._lyt.input(); await vent(60);
    tjek('13: »mælk« tastet under læsningen slår et gammelt »fri«', st().maelkeprotein === 'contains', JSON.stringify(st()));
    cfg.ocrForsinkelse = 0;

    vare('Majs, vand'); cfg.ocrNetFejl = true; await aabn(); await ret('Majs, vand.');
    tjek('14: et billede, der ikke kunne læses, giver intet forslag', maelk() !== 'free', maelk());
    cfg.ocrNetFejl = false;

    for(const [navn, o] of [['7: rød hos Open Food Facts', A('maelkeprotein', 'contains', 'off_allergen_tag')],
                            ['8: et spormærke uden en liste', A('maelkeprotein', 'unknown', 'no_text', {maerket: true})],
                            ['8: familiens eget »indeholder«', A('maelkeprotein', 'contains', 'manual')]]){
      vare(null, [o, ...ukendt.slice(1)]); laest('Majs, vand, salt'); await aabn();
      $('#confirmChips').dataset.state = JSON.stringify({...st(), maelkeprotein: null}); await ret('Majs, vand og salt');
      holdt(navn);
    }

    vare(null); laest('Majs, mælk, salt'); await aabn();
    await ret('Majs, salt');
    holdt('9: ordet er slettet, ikke rettet');
    await aabn(); await ret('Majs, malt, salt');
    tjek('9: ordet er rettet', maelk() === 'free', maelk());
    await ret('Majs, malt'); tjek('9: og så klippet', maelk() === 'efterse', maelk());

    // Et »fri«, der står i forvejen, røres ikke af, at panelet åbnes
    vare('Majs, mælk', [A('maelkeprotein', 'free', 'manual'), ...ukendt.slice(1)], FORSIDE); await aabn();
    tjek('et svar bliver stående, når panelet åbnes', st().maelkeprotein === 'free', JSON.stringify(st()));
  },

  // Kameraet: et rigtigt eksempel fra driften, 5705830015990 læst som 041834015990
  async stregkoden_ses_to_gange(){
    const t = await start(), RIGTIG = '5705830015990', FORKERT = '041834015990';
    // Et billede for hver 150 ms, som en almindelig telefon
    const x = (n, k) => Array(n).fill(k);
    // Et billede for hver 150 ms. `langsom` er iPhone.
    const koer = (langsom, ...koder) => { let nu = 0; const s = t.enigeOmKoden(langsom, () => nu); return koder.map(k => { const r = s(k) ? 1 : 0; nu += 150; return r; }).join(''); };
    tjek('fem læsninger skal der til', koer(false, ...x(5, RIGTIG)) === '00001', koer(false, ...x(5, RIGTIG)));
    tjek('tre på iPhone', koer(true, ...x(3, RIGTIG)) === '001');
    tjek('den skæve når ikke igennem', koer(false, ...x(4, FORKERT), ...x(5, RIGTIG)) === '000000001');
    tjek('også som 13 cifre med nul', !koer(false, ...x(7, '0' + FORKERT)).includes('1'));
    tjek('skiftevis tæller ikke sammen', !koer(false, RIGTIG, FORKERT, RIGTIG, FORKERT, RIGTIG, FORKERT, RIGTIG).includes('1'));
    tjek('en rigtig amerikansk vare kan stadig scannes', koer(false, ...x(8, '036000291452')) === '00000001' && koer(true, ...x(7, '036000291452')).includes('1'));
    tjek('og en kort kode', koer(false, ...x(5, '96385074')) === '00001');
    const hurtig = t.enigeOmKoden(false, (() => { let n = 0; return () => n += 5; })());
    tjek('det samme billede læst ti gange er stadig ét billede', !x(10, RIGTIG).some(k => hurtig(k)));

    // Selve kameraet, ikke kun tælleren
    const billeder = [FORKERT, null, RIGTIG, null, null, RIGTIG, RIGTIG, RIGTIG, RIGTIG, FORKERT];
    let vist = 0;
    navigator.mediaDevices = {getUserMedia: async () => ({getTracks: () => [{stop(){}}]})};
    globalThis.BarcodeDetector = class { async detect(){ await vent(90); const k = billeder[vist++]; return k ? [{rawValue: k}] : []; } };
    globalThis.requestAnimationFrame = f => setTimeout(f, 0);
    $('#cam').play = async () => {};
    const klar = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.me = klar; cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    await t.refreshAuth();
    $('#camBtn').onclick(); await vent(1500);
    tjek('kameraet slår kun den rigtige op', scanKald().length === 1 && scanKald()[0].includes(RIGTIG), scanKald().join(' '));
    tjek('og først ved den femte læsning', vist === 9, vist);
  },

  // Et gemt billede kan være begge dele, og de må ikke byttes om
  async gemt_billede_af_forsiden(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: {}};
    const t = await start(), A = '5700000000901', aabnet = [];
    $('#gemtValg').hidden = true;
    for(const i of ['#frontPick', '#ocrPick', '#frontFile', '#ocrFile']) $(i).click = () => aabnet.push(i);
    globalThis.createImageBitmap = async () => { throw new Error('ikke i en test'); };
    await t.lookup(A);
    $('#ocrPickBtn').onclick();
    tjek('der spørges først', $('#gemtValg').hidden === false && aabnet.length === 0, aabnet.join());
    $('#gemtForside').onclick();
    tjek('forsiden åbner galleriet, ikke kameraet', aabnet.join() === '#frontPick' && $('#gemtValg').hidden === true, aabnet.join());
    await $('#frontPick').onchange({target: {files: [{}], value: ''}}); await vent(10);
    const sendt = () => KALD.filter(u => /\/foto\?slags=/.test(u));
    tjek('og bliver gemt som forside', sendt().length === 1 && sendt()[0].includes(A + '/foto?slags=front&'), sendt().join(' '));
    tjek('uden at blive læst som ingredienser', !KALD.some(u => u.endsWith('/laes') || u === '/api/ocr'));
    $('#ocrPickBtn').onclick(); $('#gemtDekl').onclick();
    tjek('ingredienslisten som før', aabnet.join() === '#frontPick,#ocrPick', aabnet.join());
    $('#ocrPickBtn').onclick(); await t.lookup('5700000000902');
    tjek('spørgsmålet følger ikke med til næste vare', $('#gemtValg').hidden === true);
    $('#confirmBtn').onclick(); $('#forsideGemt').onclick();
    tjek('også fra panelet', aabnet.at(-1) === '#frontPick', aabnet.join());
  },

  // En ny adgangskode: den rette bruger, og koden kan læses, til den er givet videre
  async ny_adgangskode(){
    cfg.brugere = [{id: 1, name: 'Mor', email: 'm@example.dk', role: 'admin', active: true, last_login: null},
      {id: 2, name: '<i>Dagplejer', email: 'd@example.dk', role: 'contributor', active: true, last_login: null}];
    cfg.me = {authenticated: true, name: 'Mor', email: 'm@example.dk', role: 'admin'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start(); await vent(10);
    tjek('navnet er escapet', !/<i>/.test($('#usersList').innerHTML), $('#usersList').innerHTML);
    $('#usersList').querySelectorAll('button[data-nykode]')[1].onclick();
    tjek('det siges, hvem og hvad der sker', /Dagplejer/.test($('#nyKodeHvem').textContent) && /logget ud alle steder/.test($('#nyKodeTekst').textContent), $('#nyKodeTekst').textContent);
    await $('#nyKodeGem').onclick();
    tjek('en tom kode sendes ikke', KODER.length === 0 && $('#nyKodeErr').hidden === false);
    $('#nyKodeForslag').onclick(); const k1 = $('#nyKode').value; $('#nyKodeForslag').onclick();
    tjek('forslaget er langt og nyt hver gang', /^[a-z2-9]{4}(-[a-z2-9]{4}){3}$/.test(k1) && !/[01oil]/.test(k1) && k1 !== $('#nyKode').value, k1);
    cfg.kodeFejl = 'Den adgangskode er set i kendte datalæk.'; await $('#nyKodeGem').onclick();
    tjek('serverens grund vises, og koden står der', /datalæk/.test($('#nyKodeErr').textContent) && $('#nyKode').value !== '', $('#nyKodeErr').textContent);
    cfg.kodeFejl = null; KODER.length = 0; cfg.kodeVent = 20;
    const gemmer = $('#nyKodeGem').onclick();
    $('#usersList').querySelectorAll('button[data-nykode]')[0].onclick();
    tjek('mens der gemmes, kan boksen hverken lukkes eller skifte bruger', $('#nyKodeLuk').disabled === true && /Dagplejer/.test($('#nyKodeHvem').textContent));
    await gemmer; cfg.kodeVent = 0;
    tjek('bagefter kan den lukkes', $('#nyKodeLuk').disabled === false);
    tjek('den rette bruger får den', KODER.length === 1 && KODER[0][0] === '/api/auth/users/2/adgangskode' && KODER[0][1] === $('#nyKode').value, JSON.stringify(KODER));
    tjek('og den kan stadig læses', $('#nyKode').value.length === 19 && $('#nyKodeGem').hidden === true && /før du lukker/.test($('#nyKodeTekst').textContent));
    const mail = decodeURIComponent($('#nyKodeMail').href);
    tjek('mailen er klar til den rette, med koden og adressen', $('#nyKodeMail').hidden === false && mail.startsWith('mailto:d@example.dk?subject=')
      && mail.includes(KODER[0][1]) && mail.includes('https://allergi.test/') && /vælge din egen/.test(mail), mail);
    $('#nyKodeLuk').onclick();
    tjek('og er væk, når der er lukket', $('#nyKodeMail').href === '#');
    tjek('lukket er den væk', $('#nyKode').value === '' && $('#nyKodeBoks').hidden === true);
    $('#usersList').querySelectorAll('button[data-nykode]')[1].onclick(); $('#nyKode').value = 'hemmelig';
    cfg.me = {authenticated: false}; await t.refreshAuth(); await vent(5);
    tjek('også når man bliver logget ud', $('#nyKode').value === '' && $('#nyKodeBoks').hidden === true);
  },

  // Rettigheder: intet gemmes af et fejltryk, og menuen viser aldrig noget, der ikke gælder
  async rettigheder(){
    cfg.brugere = [{id: 1, name: 'Mor', email: 'm@example.dk', role: 'admin', active: true, last_login: null},
      {id: 2, name: '<i>Dagplejer', email: 'd@example.dk', role: 'contributor', active: true, last_login: null},
      {id: 3, name: 'Far', email: 'f@example.dk', role: 'curator', active: false, last_login: null}];
    cfg.me = {authenticated: true, name: 'Mor', email: 'm@example.dk', role: 'admin'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    const t = await start(); await vent(10);
    const menuer = () => $('#usersList').querySelectorAll('select'), html = () => $('#usersList').innerHTML;
    tjek('en menu for de andre, ikke for en selv', menuer().length === 2 && menuer()[0].dataset.rett === '2' && !/data-rett="1"/.test(html()), html());
    tjek('hvert trin viser også det, de lavere kan', /Kan: slå op \+ billeder<\/small>/.test(html()) && /Kan: slå op \+ billeder \+ bekræfte \+ administrere<\/small>/.test(html()) && /Kan: slå op<\/small>/.test(html())
      && (t => (t.match(/✓/g) || []).length === 3 && /✓ Sende billeder ind/.test(t) && /✕ Ikke: slette varer/.test(t))($('#trinCurator').innerHTML), html());
    tjek('den lukkede konto siger, at den ikke kan logge ind', /value="ingen" selected/.test(html()) && !/<i>/.test(html()));
    const raekker = () => $('#usersList').querySelectorAll('details[data-bruger]');
    tjek('delt op efter, hvad de må, og foldet sammen', /Kan svare på varer \(1\)[^]*Mor[^]*Kan sende billeder ind \(1\)[^]*Dagplejer[^]*Kan ikke logge ind \(1\)[^]*Far/.test(html()) && raekker().length === 3 && !/<details[^>]* open/.test(html()), html());
    tjek('har en aldrig været inde, står det på linjen, men ikke på en lukket', /<small>Administrator · Har aldrig logget ind<\/small>/.test(html()) && (html().match(/<small>[^<]*Har aldrig logget ind/g) || []).length === 2, html());
    raekker()[1].open = true; raekker()[1].ontoggle(); await t.refreshAuth(); await vent(10);
    tjek('det, der er foldet ud, bliver ved med at være det', /data-bruger="u2" open/.test(html()) && (html().match(/<details[^>]* open/g) || []).length === 1, html());
    raekker()[1].open = false; raekker()[1].ontoggle();
    cfg.brugere[1].mangler_telefonlogin = true; await t.refreshAuth(); await vent(10);
    tjek('mangler telefonens login, står det på linjen', /class="obs">Mangler telefonens login/.test(html()) && !/data-bruger="u2" open/.test(html()), html());
    cfg.brugere[1].mangler_telefonlogin = false; await t.refreshAuth(); await vent(10);
    const vaelg = (n, v) => { menuer()[n].value = v; menuer()[n].onchange(); };
    vaelg(0, 'admin');
    tjek('intet er gemt endnu, og det siges, hvad det betyder', VALGT.length === 0 && $('#rettBoks').hidden === false
      && (($('#rettTrin').innerHTML.match(/✓/g) || []).length === 4) && /✓ Invitere/.test($('#rettTrin').innerHTML) && /Ikke: slette varer/.test($('#rettTrin').innerHTML) && /Dagplejer: Administrator/.test($('#rettHvem').textContent), $('#rettTekst').textContent);
    $('#rettFortryd').onclick();
    tjek('fortryd sætter menuen tilbage', menuer()[0].value === 'contributor' && $('#rettBoks').hidden === true, menuer()[0].value);
    vaelg(0, 'curator'); vaelg(1, 'admin');
    tjek('kun én ad gangen, og den første går tilbage', menuer()[0].value === 'contributor' && /^Far/.test($('#rettHvem').textContent), menuer()[0].value);
    vaelg(1, 'ingen');
    tjek('det, der gælder i forvejen, er ikke en ændring', $('#rettBoks').hidden === true);
    vaelg(0, 'ingen');
    tjek('knappen siger, hvad den gør', $('#rettGem').textContent === 'Luk for login' && /logget ud alle steder/.test($('#rettTekst').textContent));
    cfg.rettStatus = 404; await $('#rettGem').onclick();
    tjek('serverens grund vises', /findes ikke/.test($('#rettErr').textContent) && $('#rettBoks').hidden === false);
    cfg.rettStatus = 0; cfg.rettNet = true; await $('#rettGem').onclick();
    tjek('intet svar: listen hentes og viser, hvad der gælder', /gælder nu/.test($('#rettOk').textContent) && $('#rettBoks').hidden === true && menuer()[0].value !== 'ingen' && $('#rettGem').disabled === false, $('#rettOk').textContent);
    vaelg(0, 'ingen'); cfg.brugereNet = true; await $('#rettGem').onclick();
    tjek('kan listen heller ikke hentes, siges det, og man kan prøve igen', /måske ændret/.test($('#rettErr').textContent) && $('#rettBoks').hidden === false && $('#rettGem').disabled === false);
    cfg.brugereNet = false; cfg.rettNet = false; cfg.rettVent = 20; VALGT.length = 0;
    const p = $('#rettGem').onclick(); vaelg(1, 'admin'); $('#rettFortryd').onclick(); $('#rettGem').onclick(); await p; await vent(5); cfg.rettVent = 0;
    tjek('gemmes én gang, for den rette, også når der trykkes imens', JSON.stringify(VALGT) === '[["/api/auth/users/2/rettigheder","ingen"]]', JSON.stringify(VALGT));
    tjek('listen viser det nye', $('#rettBoks').hidden === true && /Gemt\. .*Kan ikke logge ind/.test($('#rettOk').textContent) && (html().match(/value="ingen" selected/g) || []).length === 2, $('#rettOk').textContent);
    vaelg(1, 'curator');
    tjek('åbnes en konto igen, siges det om adgangskoden', /gamle adgangskode virker igen/.test($('#rettTekst').textContent), $('#rettTekst').textContent);
    $('#usersList').querySelectorAll('button[data-nykode]')[2].onclick();
    tjek('en ny kode til en lukket konto siger, at den ikke er nok', /kan ikke logge ind lige nu/.test($('#nyKodeTekst').textContent), $('#nyKodeTekst').textContent);
    cfg.rettStatus = 403; cfg.me = {...cfg.me, role: 'curator'}; await $('#rettGem').onclick(); await vent(5);
    tjek('er man ikke administrator mere, forsvinder det', $('#usersPanel').hidden === true && html() === '' && $('#rettBoks').hidden === true);
  },

  // En app, der har ligget åben i ugevis, skal opdage, at man må noget andet nu
  async aendret_rolle(){
    cfg.me = {authenticated: true, name: 'Far', email: 'f@example.dk', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    const t = await start(); await t.lookup('5701234567890');
    tjek('før: ingen liste', $('#koeFane').hidden === true);
    cfg.me = {...cfg.me, role: 'curator'}; await t.vaagnOp(); await vent(10);
    tjek('fik han lov, er listen der', $('#koeFane').hidden === false && t.USER.role === 'curator');
    $('#confirmBtn').onclick(); $('#declEdit').value = 'TASTET';
    cfg.me = {...cfg.me, role: 'contributor'}; await t.vaagnOp(); await vent(10);
    tjek('midt i et svar rives intet ned', $('#confirmPanel').hidden === false && $('#declEdit').value === 'TASTET' && t.USER.role === 'curator');
    $('#cancelConfirm').onclick(); await t.vaagnOp(); await vent(10);
    tjek('bagefter er listen væk igen', $('#koeFane').hidden === true && t.USER.role === 'contributor');
    const n = KALD.filter(u => u === '/api/auth/me').length; await t.vaagnOp(); await vent(10);
    tjek('uændret: kun det ene kald', KALD.filter(u => u === '/api/auth/me').length === n + 1);
  },

  // Rolle OG allergener ændret på én gang, på dårligt signal. Skiftet af rollen hentede
  // sættet med, og så blev den gamle grønne dom stående uden at være tjekket for det nye.
  async aendret_rolle_og_saet(){
    const gl = [{slug: 'soja', active: true}], ny = [...gl, {slug: 'fisk', active: true}], mig = {authenticated: true, name: 'F', email: 'f@example.dk'};
    cfg.me = {...mig, role: 'contributor'}; cfg.profiler = [{id: 1, allergens: gl}];
    const t = await start(); await t.lookup('5701234567890');
    let n = 0; cfg.me = {...mig, role: 'curator'};
    cfg.profFn = async () => { if(!n++) await vent(40); return svar([{id: 1, allergens: ny}]); };
    await t.vaagnOp(); await vent(60);
    tjek('langsomt svar: varen slås op med det nye sæt', scanKald().length === 2 && /fisk/.test(scanKald()[1]) && t.USER.role === 'curator', scanKald().join(' '));
    n = 0; cfg.me = {...mig, role: 'contributor'};
    cfg.profFn = async () => { if(!n++) throw new TypeError('net'); return svar([{id: 1, allergens: gl}]); };
    await t.vaagnOp(); await vent(40);
    tjek('intet svar: det gamle sæt gælder, og dommen passer til det', scanKald().length === 2 && t.effektivAllergener().includes('fisk'));
    await t.vaagnOp(); await vent(40);
    tjek('og næste gang den vågner, slås varen op', scanKald().length === 3 && !/fisk/.test(scanKald()[2]), scanKald().join(' '));
    cfg.profFn = null; cfg.profiler = [{id: 1, allergens: gl}];
    n = 0; cfg.meFn = async () => { if(n++) throw new TypeError('net'); return svar({...mig, role: 'curator'}); };
    await t.vaagnOp(); await vent(40);
    tjek('ét svar er nok: hun bliver ikke vist som logget ud', t.USER?.role === 'curator');
    n = 0; cfg.meFn = async () => { if(!n++){ await vent(40); return svar({...mig, role: 'admin'}); } return svar({authenticated: false}); };
    t.vaagnOp(); await vent(5); await t.refreshAuth(); await vent(80);
    tjek('logget ud imens: et sent svar ændrer det ikke', t.USER === null);
  },

  // En vare er slået op uden login, for det, telefonen selv havde valgt. Så logger en
  // forælder ind: kortet på skærmen siger intet om det, familien også tjekker for.
  async login_med_andet_saet(){
    lager.set('allergiscan.prefs.v2', JSON.stringify({allergens: ['soja']}));
    cfg.me = {authenticated: false}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}, {slug: 'fisk', active: true}]}];
    const t = await start(); await t.lookup('5701234567890');
    tjek('før login: et svar for ét allergen', $('#verdict').hidden === false && scanKald().length === 1);
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'}; await t.refreshAuth(); await vent(30);
    tjek('efter login slås den op igen for dem alle', scanKald().length === 2 && /fisk/.test(scanKald()[1]), scanKald().join(' '));
    await t.refreshAuth(); await vent(30);
    tjek('uændret sæt: intet nyt opslag', scanKald().length === 2);
    // Midt i et svar: teksten bliver stående, men det gamle kort kommer ikke frem igen
    $('#confirmBtn').onclick(); $('#declEdit').value = 'TASTET';
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}, {slug: 'lupin', active: true}]}]; await t.refreshAuth(); await vent(20);
    tjek('det tastede står der', $('#confirmPanel').hidden === false && $('#declEdit').value === 'TASTET' && scanKald().length === 2);
    $('#cancelConfirm').onclick();
    tjek('og den gamle dom er væk', $('#verdict').hidden === true);
  },

  // En mango har ingen stregkode, ingen forside og ingen ingrediensliste
  async uden_stregkode(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator', kraev_forside: true};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}, {slug: 'banan', active: true}]}];
    const t = await start(); await vent(5);
    tjek('feltet er der for den, der er logget ind', $('#loesBoks').hidden === false);
    await t.tilfoejLoes('  ');
    tjek('et tomt navn sendes ikke', VALGT.length === 0 && $('#loesErr').hidden === false);
    cfg.loesFejl = true; await t.tilfoejLoes('12');
    tjek('serverens grund vises, og det skrevne står der', /fx mango/.test($('#loesErr').textContent) && $('#loesNavn').value === '12');
    cfg.loesFejl = false; VALGT.length = 0;
    const raekker = tilstand => ['soja', 'banan'].map(slug => ({slug, name: slug, state: slug === 'banan' ? tilstand : 'unknown', basis: slug === 'banan' && tilstand !== 'unknown' ? 'text_match' : 'not_found_in_text'}));
    cfg.scan = {loes: true, result: 'unverified', product: {name: 'Mango', navn_er_vores: true, ingredients_text: 'Mango', ingredients_parsed: 'mango'}, allergens: raekker('unknown')};
    cfg.tjek = text => raekker(/banan/i.test(text) ? 'contains' : 'unknown');
    await t.tilfoejLoes('Mango'); await vent(20);
    tjek('den slås op, og panelet er åbent', VALGT.join() === 'Mango' && /99999000000001/.test(scanKald()[0]) && $('#confirmPanel').hidden === false, scanKald().join());
    tjek('appens eget nummer vises ikke', $('#ean').value === '' && !/99999/.test($('#prod').innerHTML + $('#confirmVare').innerHTML), $('#prod').innerHTML);
    tjek('der bedes ikke om en forside', $('#manglerForside').hidden === true && $('#naesteTrin').hidden === true);
    tjek('der tales ikke om en pakke', !/pakke/.test($('#alleFri').textContent + $('#explain').textContent + $('#confirmUafgjort').textContent) && /Brug forslaget/.test($('#alleFri').textContent), $('#alleFri').textContent + ' ' + $('#confirmUafgjort').textContent);
    $('#confirmNavn').value = 'Banan'; $('#confirmNavn').oninput(); await vent(650); await vent(20);
    tjek('rettes navnet til en, der er på listen, bliver den rød', JSON.parse($('#confirmChips').dataset.state).banan === 'contains', $('#confirmChips').dataset.state);
    $('#confirmNavn').value = 'Mango'; $('#confirmNavn').oninput(); await vent(650); await vent(20);
    $('#alleFri').onclick(); await $('#saveConfirm').onclick(); await vent(10);
    tjek('svaret gemmes uden en forside', GEMT.some(([u, b]) => u.endsWith('/99999000000001/confirm') && b.verdicts.banan === 'free'), JSON.stringify(GEMT));
    cfg.scan = {...cfg.scan, result: 'unsafe', allergens: raekker('contains')}; $('#confirmPanel').hidden = true;
    await t.tilfoejLoes('Banan'); await vent(20);
    tjek('er den på allergilisten, er rød svaret', $('#confirmPanel').hidden === true && /banan/.test($('#explain').textContent), $('#explain').textContent);
    cfg.me = {authenticated: false}; await t.refreshAuth(); await vent(5);
    tjek('uden login er feltet der ikke', $('#loesBoks').hidden === true);
  },

  // Intet signal i butikken: billedet venter på telefonen, og sendes af sig selv, én gang
  async billedet_venter(){
    cfg.me = {authenticated: true, name: 'D', email: 'd@example.dk', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    const t = await start(), foto = () => KALD.filter(u => /\/foto\?slags=/.test(u)), A = '5700000000901';
    await t.lookup(A); cfg.fotoNet = true;
    await $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(10);
    tjek('det siges, at det venter', /ikke sendt endnu|gemt på telefonen/.test($('#fotoKvittering').textContent) && $('#ventBoks').hidden === false && /^Et billede venter/.test($('#ventTekst').textContent), $('#fotoKvittering').textContent);
    await $('#ventSend').onclick(); await vent(10);
    tjek('stadig intet signal: det ligger der endnu', $('#ventBoks').hidden === false && foto().length === 2);
    // En anden logger ind på samme telefon: hans navn må ikke komme på det
    const d = cfg.me; cfg.me = {...d, email: 'far@example.dk', name: 'Far'}; cfg.fotoNet = false; await t.refreshAuth(); await vent(20);
    tjek('den næste sender det ikke', foto().length === 2 && $('#ventBoks').hidden === true, foto().length);
    cfg.me = d; await t.refreshAuth(); await vent(20);
    tjek('det sendes, når der er signal, til den rigtige vare og med samme nøgle', foto().length === 3 && new Set(foto().map(u => u.match(/noegle=(\w+)/)[1])).size === 1 && foto()[2].includes(A) && $('#ventBoks').hidden === true, foto().join(' '));
    await $('#ventSend').onclick(); await vent(10);
    tjek('og kun én gang', foto().length === 3);
    // En anden er logget ind i en anden fane: siden her ved det ikke, men serveren gør
    cfg.fotoNet = true; await $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(10); cfg.fotoNet = false;
    cfg.me = {...d, email: 'far@example.dk'}; let n = foto().length; await $('#ventSend').onclick(); await vent(10);
    tjek('det kommer ikke i den andens navn', foto().length === n && $('#ventBoks').hidden === false);
    cfg.me = d; await $('#ventSend').onclick(); await vent(10); tjek('men i den rigtiges', foto().length === n + 1 && $('#ventBoks').hidden === true);
    // Ét, der altid fejler, må ikke spærre for dem bagved. Og et, der bliver afvist, siges
    cfg.fotoNet = true; for(let i = 0; i < 2; i++){ await $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(10); } cfg.fotoNet = false;
    cfg.fotoStatus = 500; n = foto().length; await $('#ventSend').onclick(); await vent(10); tjek('begge prøves', foto().length === n + 2, foto().length - n);
    cfg.fotoStatus = 400; await $('#ventSend').onclick(); await vent(10);
    tjek('afvist: det siges', /^2 billeder.*Tag det igen/.test($('#scanHint').textContent) && $('#ventBoks').hidden === true, $('#scanHint').textContent);
    // Et billede, serveren ikke kan bruge, skal ikke sendes igen og igen
    cfg.fotoStatus = 413; await $('#frontFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(10);
    tjek('duer det ikke, venter det ikke', $('#ventBoks').hidden === true && /blev ikke gemt/.test($('#fotoKvittering').textContent), $('#fotoKvittering').textContent);
    cfg.fotoStatus = 503; await $('#frontFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(10);
    tjek('travl server: det venter', $('#ventBoks').hidden === false);
    await $('#ventSlet').onclick(); tjek('slet spørger først', $('#ventBoks').hidden === false && $('#ventSlet').textContent === 'Ja, slet');
    await $('#ventSlet').onclick(); await vent(10); tjek('og så er det væk', $('#ventBoks').hidden === true);
  },

  // Forælderen uden signal: ingen læsning, og intet kan blive grønt af det
  async forael_uden_signal(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    const t = await start(); await t.lookup('5700000000901'); cfg.fotoNet = true; const foer = KALD.length;
    await $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(20);
    tjek('der ventes ikke på en læsning, der ikke kan komme', !KALD.slice(foer).some(u => /laes|\/api\/ocr/.test(u)) && /Skriv ingredienserne/.test($('#ocrStatus').textContent), $('#ocrStatus').textContent);
    tjek('og »resten er fri« er spærret', $('#alleFri').disabled === true);
  },

  // Dagplejeren får at vide, hvad der blev læst, mens hun har pakken. Aldrig, at den er i orden
  async hjaelper_svar(){
    cfg.me = {authenticated: true, name: 'D', email: 'd@example.dk', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}, {slug: 'fisk', active: true}]}];
    const t = await start(); await t.lookup('5700000000901');
    const tag = async () => { await $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(15); return $('#laestSvar').innerHTML; };
    const a = (slug, state, mere) => ({slug, name: slug === 'soja' ? 'S<i>oja' : slug, state, ...mere});
    cfg.ocrTekst = 'Vand, soja'; cfg.ocrFund = [a('soja', 'contains'), a('fisk', 'unknown'), a('gluten', 'contains')];
    let h = await tag();
    tjek('et fund siges, kun af det, der tjekkes for', /Appen læste: S&lt;i&gt;oja\./.test(h) && /Giv den ikke/.test(h) && !/gluten/.test(h), h);
    cfg.ocrFund = [a('soja', 'unknown'), a('fisk', 'trace_risk')]; h = await tag();
    tjek('spor siges', /Spor eller usikkert: fisk/.test(h) && /Vent på svar/.test(h), h);
    cfg.ocrFund = [a('soja', 'unknown'), a('fisk', 'unknown')]; h = await tag();
    tjek('intet fund er ikke et ja', /kan tage fejl/.test(h) && /Vent på svar/.test(h) && !/sikker|fri|i orden/i.test(h), h);
    cfg.ocrSikker = 40; h = await tag();
    tjek('et dårligt billede siges med det samme', /svært at læse/.test(h) && /Tag gerne et nyt/.test(h) && !/fandt ikke noget/.test(h), h);
    // To billeder af en lang liste: det første fund må ikke forsvinde
    cfg.ocrSikker = 97; cfg.aeldre = {naevner: ['soja', 'gluten']}; h = await tag();
    tjek('det, et andet billede nævner, siges stadig', /Et andet billede af varen nævner: [^,]+\./.test(h) && /Giv den ikke/.test(h) && !/fandt ikke noget/.test(h), h);
    cfg.aeldre = undefined; cfg.ocrMotor = 'tesseract'; h = await tag(); cfg.ocrMotor = undefined;
    tjek('reservelæseren er ikke et »fandt ikke noget«', /svært at læse/.test(h) && !/fandt ikke noget/.test(h), h);
    // Forsiden tages, mens der læses: »Forsiden er gemt« må ikke dække »Appen læste: soja«
    cfg.ocrSikker = 97; cfg.ocrFund = [a('soja', 'contains')]; cfg.ocrForsinkelse = 40; await t.lookup('5700000000902');
    const laeser = $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(10);
    await $('#frontFile').onchange({target: {files: [{size: 5}], value: ''}}); await laeser; await vent(15);
    tjek('begge dele står der', /Forsiden er gemt/.test($('#fotoKvittering').textContent) && $('#fotoKvittering').hidden === false && /Appen læste: S/.test($('#laestSvar').innerHTML) && $('#laestSvar').hidden === false, $('#fotoKvittering').textContent + ' | ' + $('#laestSvar').innerHTML);
    await t.lookup('5700000000903'); tjek('og følger ikke med til næste vare', $('#laestSvar').hidden === true);
    cfg.ocrForsinkelse = 0; cfg.ocrNetFejl = true; h = await tag();
    tjek('kom der intet svar, er det stadig sendt', /sendt ind/.test(h) && !/fandt/.test(h), h);
  },

  // Farven efter »Gem« er serverens: den anden forælder kan have rettet et svar imens
  async farven_efter_gem(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    cfg.scan = {result: 'unverified', fotos: FORSIDE, product: {name: 'X', navn_er_vores: true, ingredients_text: 'Mel'}, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'not_found_in_text'}]};
    const t = await start();
    for(const [svar, ord] of [['unsafe', /✕ Den er rød/], ['safe', /✓ Den er grøn/], ['unverified', /^((?!Den er).)*$/]]){
      cfg.koe = [KOEVARE('5700000000901', {name: 'X', kan_goeres_nu: true})]; cfg.gemtSvar = svar;
      document.querySelector('nav.tabs button[data-view="koe"]').click(); await vent(10);
      $('#koeKlar').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(30);
      $('#confirmChips').dataset.state = '{"soja":"free"}'; await $('#saveConfirm').onclick(); await vent(20);
      tjek('serveren siger ' + svar, ord.test($('#koeVidereTxt').innerHTML) && /X er gemt/.test($('#koeVidereTxt').innerHTML), $('#koeVidereTxt').innerHTML + $('#confirmErr').textContent);
    }
  },

  // Frugt og grønt står på listen som alt andet, og svares på samme måde
  async frugt_paa_listen(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator', kraev_forside: true};
    cfg.profiler = [{id: 1, allergens: [{slug: 'fersken', active: true}]}];
    const f = (ean, name, reason) => KOEVARE(ean, {name, reason, loes: true, mangler: 'bekraeftelse', has_ingredients: true, kan_goeres_nu: true, tilfoejet: true});
    cfg.koe = [f('99999000000007', 'Blommer', 'loes'), f('99999000000008', 'Porrer', 'frugt')];
    const t = await start(); document.querySelector('nav.tabs button[data-view="koe"]').click(); await vent(20);
    const liste = $('#koeKlar').innerHTML;
    tjek('de står på den almindelige liste og tæller med', /Blommer/.test(liste) && /Porrer/.test(liste) && $('#koeAntal').textContent === '2', liste);
    tjek('uden nummer og dato, og det siges, at nogen har spurgt', !/99999\d+</.test(liste) && /Nogen har spurgt/.test(liste) && (liste.match(/På listen siden/g) || []).length === 1, liste);
    cfg.scan = {loes: true, result: 'unverified', foelges: ['Fersken'], product: {name: 'Blommer', navn_er_vores: true, ingredients_text: 'Blommer'}, allergens: [{slug: 'fersken', name: 'Fersken', state: 'unknown', basis: 'not_found_in_text'}]};
    cfg.tjek = () => [{slug: 'fersken', state: 'unknown', basis: 'not_found_in_text'}];
    $('#koeKlar').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(700);
    tjek('den åbnes til svar, og det siges, at den følges med fersken', $('#confirmPanel').hidden === false && /ikke tåler fersken, reagerer også/.test($('#foelgesNote').textContent) && $('#foelgesNote').hidden === false, $('#foelgesNote').textContent);
    $('#alleFri').onclick(); await $('#saveConfirm').onclick(); await vent(20);
    tjek('gemt som alt andet, og videre til den næste', GEMT.some(([u, b]) => u.endsWith('/99999000000007/confirm') && b.verdicts.fersken === 'free') && scanKald().at(-1).includes('99999000000008') && $('#forrigeVare').hidden === false, scanKald().at(-1));
  },

  // To knapper pr. allergi: hver siger det, den gør, og intet er valgt på forhånd
  async to_knapper(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}, {slug: 'fisk', active: true}, {slug: 'maelkeprotein', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Mel'}, fotos: FORSIDE, allergens: [
      {slug: 'soja', name: 'Soja', state: 'unknown', basis: 'not_found_in_text'}, {slug: 'fisk', name: 'Fisk', state: 'trace_risk', basis: 'trace_statement'}, {slug: 'maelkeprotein', name: 'M', state: 'trace_risk', basis: 'text_maybe'}]};
    cfg.tjek = () => cfg.scan.allergens;
    const t = await start(); await t.lookup('5700000000901'); $('#confirmBtn').onclick(); await vent(700);
    const st = () => JSON.parse($('#confirmChips').dataset.state), html = () => $('#confirmChips').innerHTML;
    const knap = (slug, svar) => $('#confirmChips').querySelectorAll('.chip').find(b => b.dataset.slug === slug && b.dataset.svar === svar);
    tjek('indeholder står før fri', html().indexOf('data-svar="contains"') < html().indexOf('data-svar="free"') && (html().match(/data-svar=/g) || []).length === 6, html());
    tjek('intet er valgt på forhånd', Object.values(st()).every(v => v === null) && !/aria-pressed="true"/.test(html()));
    tjek('spor siges på linjen, og andet for sig', /Fisk<small id="svar-fisk">spor på pakken/.test(html()) && /skal ses efter/.test(html()) && /forslag: fri/.test(html()), html());
    knap('soja', 'free').onclick();
    tjek('ét tryk svarer det, der står', st().soja === 'free' && knap('soja', 'free')['attr:aria-pressed'] === 'true' && knap('soja', 'contains')['attr:aria-pressed'] === 'false' && knap('soja', 'free').textContent === '✓ Fri');
    knap('soja', 'free').onclick();
    tjek('et dobbelttryk er ét svar', st().soja === 'free');
    knap('soja', 'contains').onclick();
    tjek('den anden knap skifter det med det samme', st().soja === 'contains' && knap('soja', 'contains').textContent === '✕ Indeholder' && knap('soja', 'free').textContent === 'Fri');
    await vent(420); knap('soja', 'contains').onclick();
    tjek('et tryk til tager det tilbage', st().soja === null);
    // Linjerne rykkede sig lige nu: tommelfingeren ramte en anden, end hun så
    const y = globalThis.__maal; $('#confirmChips').offsetTop = 300; y(); $('#confirmChips').offsetTop = 120; y();
    knap('fisk', 'free').onclick(); tjek('et tryk, lige efter at linjerne rykkede sig, tæller ikke', st().fisk === null);
    await vent(620);
    knap('fisk', 'free').onclick();
    tjek('kun den, der blev trykket', JSON.stringify(st()) === '{"soja":null,"fisk":"free","maelkeprotein":null}', JSON.stringify(st()));
  },

  // Teksten er foldet sammen, når den er læst sikkert, og åben, når der er tvivl
  async tekst_foldet(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]};
    const t = await start(), tag = async (mere = {}) => { Object.assign(cfg, {ocrSikker: 97, ocrSektion: true, ocrMotor: undefined, ocrNetFejl: false, ocrFund: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'not_found_in_text'}], ocrTekst: 'Mel, vand'}, mere);
      await t.lookup('5700000000901'); $('#confirmBtn').onclick(); await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(20); return $('#tekstBoks').open; };
    await t.lookup('5700000000901'); $('#confirmBtn').onclick();
    tjek('uden tekst er den åben, så der kan skrives', $('#tekstBoks').open === true);
    tjek('læst sikkert: foldet', await tag() === false);
    for(const [navn, mere] of Object.entries({usikker: {ocrSikker: 40}, reserve: {ocrMotor: 'tesseract'}, 'ingen liste': {ocrSektion: false}, 'intet svar': {ocrNetFejl: true},
      'nævnt udenfor': {ocrFund: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'not_found_in_text', uden_for: 'med soja'}]}})) tjek(navn + ': åben', await tag(mere) === true);
  },

  // Hvor langt er billedet? Og går det i stå, siges det, mens hun står der
  async hvor_langt(){
    cfg.me = {authenticated: true, name: 'D', email: 'd@example.dk', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    const t = await start(), set = [], k = $('#fotoKvittering'), foto = () => KALD.filter(u => /\/foto\?slags=/.test(u)).length; await t.lookup('5700000000901');
    let v = ''; Object.defineProperty(k, 'textContent', {get: () => v, set: x => { v = x; set.push(x); }, configurable: true});
    cfg.fremdrift = [3, 34, 38, 61, 100]; await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(10);
    tjek('procenten siges, og kun når den er ny', set.filter(x => /%|færdig/.test(x)).join('|') === 'Sender billedet… 0 %|Sender billedet… 30 %|Sender billedet… 60 %|Sender billedet… næsten færdig', set.join('|'));
    // Går i stå midt i det
    const ur = globalThis.setTimeout; globalThis.setTimeout = (f, ms, ...a) => ur(f, ms === 20000 ? 30 : ms, ...a);
    cfg.fremdrift = [40]; cfg.gaarIStaa = true; const n = foto();
    await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(20); globalThis.setTimeout = ur;
    tjek('det siges, og der er en knap, hvor hun kigger', /ikke sendt endnu|gemt på telefonen/.test(v) && $('#kortIgen').hidden === false && $('#panelIgen').hidden === true && foto() === n, v);
    await t.lookup('5700000000902'); await vent(5); tjek('ikke på en anden vare', $('#kortIgen').hidden === true && $('#ventBoks').hidden === false);
    await t.lookup('5700000000901'); await vent(5); tjek('men igen på den rigtige', $('#kortIgen').hidden === false);
    cfg.gaarIStaa = false; cfg.fremdrift = [50, 100]; cfg.ocrTekst = 'soja'; cfg.ocrFund = [{slug: 'soja', name: 'Soja', state: 'contains'}];
    await $('#kortIgenBtn').onclick(); await vent(20);
    tjek('så sendes det, og hun får svaret', foto() === n + 1 && $('#kortIgen').hidden === true && $('#ventBoks').hidden === true && /Appen læste: Soja/.test($('#laestSvar').innerHTML), $('#laestSvar').innerHTML + v);
  },

  // Et billede, der ventede, må hverken stoppe læsningen af et nyere eller dække over den
  async ventende_mens_der_laeses(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: {}, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]};
    const t = await start(), A = '5700000000901', tag = (f = '#ocrFile') => $(f).onchange({target: {files: [{}], value: ''}}); await t.lookup(A);
    cfg.fotoNet = true; await tag(); await vent(10); cfg.fotoNet = false; cfg.fotoForsinkelse = 5;
    cfg.ocrTekst = 'Mel, soja'; cfg.ocrFund = [{slug: 'soja', name: 'Soja', state: 'contains', basis: 'text_match'}]; cfg.ocrForsinkelse = 60;
    const nyt = tag(); await vent(15); await $('#panelIgenBtn').onclick(); await nyt; await vent(80);
    tjek('kun det nye bliver læst: det gamle må ikke afbryde det', KALD.filter(u => u.endsWith('/laes')).length === 1, KALD.filter(u => u.endsWith('/laes')).length);
    tjek('det nye billede er læst', $('#declEdit').value === 'Mel, soja' && JSON.parse($('#confirmChips').dataset.state).soja === 'contains', $('#ocrStatus').innerHTML);
    cfg.fotoNet = true; await tag('#frontFile'); await vent(10); cfg.fotoNet = false;
    await $('#ventSend').onclick(); await vent(20);
    tjek('en forside, der ventede, dækker ikke fundet', /Efterse på pakken:<\/b> Soja/.test($('#ocrStatus').innerHTML) && $('#ocrStatus').textContent !== 'Forsiden er gemt.', $('#ocrStatus').innerHTML);
  },

  // Forælderen: »Prøv igen« i panelet sender, og så læses billedet
  async proev_igen_i_panelet(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: {}, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]};
    const t = await start(); await t.lookup('5700000000901'); cfg.fotoNet = true;
    await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(20);
    tjek('knappen er i panelet', $('#panelIgen').hidden === false && $('#kortIgen').hidden === true && $('#tekstBoks').open === true);
    cfg.fotoNet = false; cfg.fotoForsinkelse = 1; cfg.ocrTekst = 'Mel, soja'; cfg.ocrFund = [{slug: 'soja', name: 'Soja', state: 'contains', basis: 'text_match'}];
    await $('#panelIgenBtn').onclick(); await vent(60);
    tjek('billedet er læst, og svaret følger', $('#panelIgen').hidden === true && $('#declEdit').value === 'Mel, soja' && JSON.parse($('#confirmChips').dataset.state).soja === 'contains', $('#ocrStatus').innerHTML);
  },

  // Uden signal: kendte varer med dato på, og aldrig et »Sikker«, der ligner et nyt
  async kopi_uden_signal(){
    const mig = {authenticated: true, name: 'D', email: 'd@example.dk', role: 'contributor'}; cfg.me = mig;
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}, {slug: 'fisk', active: false, severity: 'strict'}]}];
    const V = (ean, navn, status, mere) => ({ean, navn, maerke: null, gruppe: 'Brød', loes: false, status, stale: false, problemer: [], spor: [], ...mere});
    cfg.kopi = {hvem: 'd@example.dk', slugs: ['soja'], spor: {soja: 'strict'}, varer: [V('5700000000901', 'Grøn<i>t brød', 'safe'), V('5700000000902', 'Sojabrød', 'unsafe', {problemer: ['Soja']}), V('5700000000903', 'Boller', 'unverified')]};
    const t = await start(); await vent(20);
    tjek('kopien er hentet', KALD.includes('/api/kopi'));
    cfg.udenNet = true;
    const slaa = async e => { await t.lookup(e); await vent(5); return $('#slab').dataset.r; };
    tjek('grøn uden signal har sin egen flade og dato', await slaa('5700000000901') === 'net-safe' && $('#shout').textContent === 'Sikker' && /hentet i dag kl\. \d+\.\d\d.*ikke tjekket nu/.test($('#explain').textContent) && /Uden signal/.test($('#eyebrow').textContent), $('#explain').textContent);
    tjek('navnet er escapet', /Grøn&lt;i&gt;t/.test($('#prod').innerHTML));
    tjek('rød er rød', await slaa('5700000000902') === 'net-unsafe' && /Indeholder: Soja/.test($('#explain').textContent) && $('#tegn').textContent === '✕');
    tjek('ubesvaret er ikke et svar', await slaa('5700000000903') === 'net-unverified' && $('#shout').textContent === 'Ved det ikke');
    tjek('en ny vare kan fotograferes', await slaa('5700000000999') === 'net-ukendt' && !$('#ocrBtn').classList.contains('ghost') && $('#confirmBtn').hidden === true && /bliver sendt/.test($('#naesteTrin').textContent), $('#naesteTrin').textContent);
    await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(10);
    tjek('så beder den om forsiden', !$('#frontBtn').classList.contains('ghost') && /forsiden/.test($('#naesteTrin').textContent));
    await $('#frontFile').onchange({target: {files: [{}], value: ''}}); await vent(10);
    tjek('og siger, at man kan scanne videre', /Scan bare videre/.test($('#naesteTrin').textContent) && /2 billeder venter/.test($('#ventTekst').textContent), $('#ventTekst').textContent);
    // Find vare
    document.querySelector('nav.tabs button[data-view="filter"]').click(); await vent(20);
    tjek('listen kan ses, med dato', /Grøn&lt;i&gt;t/.test($('#sHits').innerHTML) && /Ingen forbindelse\. Listen er hentet i dag/.test($('#sHint').textContent), $('#sHint').textContent + $('#sHits').innerHTML);
    $('#sQ').value = 'soja'; $('#sQ').oninput({target: $('#sQ')}); await vent(500);
    tjek('og søges i', !/Boller/.test($('#sHits').innerHTML) && /1 er ikke sikre/.test($('#sHits').innerHTML), $('#sHits').innerHTML);
    // Et gammelt »Sikker« er ikke et svar
    const nu = Date.now; Date.now = () => nu() + 8 * 864e5;
    tjek('over syv dage: ikke sikker', await slaa('5700000000901') === 'net-gammel' && $('#shout').textContent === 'Ved det ikke', $('#shout').textContent);
    tjek('men rød er stadig rød', await slaa('5700000000902') === 'net-unsafe'); Date.now = nu;
    Date.now = () => nu() - 864e5; tjek('et ur, der er stillet tilbage, gør den ikke frisk', await slaa('5700000000901') === 'net-gammel'); Date.now = nu;
    // Net igen: billederne sendes, og varen slås op
    cfg.udenNet = false; KALD.length = 0; await t.refreshAuth(); await vent(40);
    tjek('billederne sendes, og den nye vare slås op', KALD.filter(u => /5700000000999\/foto\?slags/.test(u)).length === 2 && KALD.some(u => u.startsWith('/api/scan/5700000000999')) && $('#ventBoks').hidden === true, KALD.join(' '));
  },

  // Det, telefonen SELV har set siden, vinder over kopien: aldrig »Sikker« om noget, den lige så som rødt
  async kopi_foraeldet(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}];
    const V = (ean, navn) => ({ean, navn, maerke: null, gruppe: 'Brød', loes: false, status: 'safe', stale: false, problemer: [], spor: []}), A = '5700000000901', B = '5700000000902', C = '5700000000903';
    const gammel = () => ({hvem: 'f@example.dk', slugs: ['soja'], spor: {soja: 'strict'}, varer: [V(A, 'A'), V(B, 'B'), V(C, 'C')]}); cfg.kopi = gammel();
    const t = await start(); await vent(20);
    const uden = async e => { cfg.udenNet = true; await t.lookup(e); await vent(5); cfg.udenNet = false; return $('#slab').dataset.r + '|' + $('#explain').textContent; };
    // Rød siden kopien blev hentet
    const roed = {result: 'unsafe', product: {name: 'A', ingredients_text: 'Soja'}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'contains', basis: 'manual'}]};
    cfg.scan = roed; await t.lookup(A); let r = await uden(A);
    tjek('lige set rød: rød uden signal', /^net-unsafe\|Indeholder: Soja/.test(r), r);
    // Kun rød for en af flere: det samlede svar var for et ældre sæt.
    cfg.scan = {...roed, result: 'safe', allergens: [], personer: [{id: 0, navn: '', result: 'safe', problemer: [], tjek: []}, {id: 4, navn: 'B', result: 'unsafe', problemer: ['Æg'], tjek: []}]};
    await t.lookup(B); r = await uden(B); tjek('rød for en af dem: rød uden signal', /^net-unsafe\|Indeholder: Æg/.test(r), r);
    // En kopi, der var på vej, da den blev rød, må ikke rette den tilbage
    const f = globalThis.fetch; let slip; const holdt = new Promise(ok => slip = ok);
    globalThis.fetch = async (u, o) => { if(String(u) === '/api/kopi'){ const s = await f(u, o); await holdt; return s; } return f(u, o); };
    cfg.kopi = gammel(); const paaVej = t.hentKopi(true); await vent(5); cfg.scan = {...roed, product: {name: 'C'}}; await t.lookup(C); slip(); await paaVej; globalThis.fetch = f;
    r = await uden(C); tjek('heller ikke af en kopi, der var på vej', /^net-unsafe/.test(r), r);
    // Et svar taget tilbage, og nettet ryger, før det vides, hvad der blev gemt
    cfg.scan = {result: 'safe', product: {name: 'B', navn_er_vores: true, ingredients_text: 'Mel'}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'free', basis: 'manual'}]};
    await t.lookup(B); $('#confirmBtn').onclick(); await vent(20); $('#confirmChips').querySelectorAll('.chip').find(b => b.dataset.svar === 'free').onclick();
    cfg.kopi = null; cfg.gemNetFejl = true; await $('#saveConfirm').onclick(); await $('#saveConfirm').onclick(); await vent(10);
    r = await uden(B); tjek('et svar, der måske er taget tilbage, er ikke »Sikker«', /^net-unverified/.test(r), r);
  },

  // Telefonen er fuld: en gammel »Sikker« må ikke komme tilbage fra lageret
  async kopi_fuld_telefon(){
    const l = lager_(), A = '5700000000901'; cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}];
    const V = status => ({hvem: 'f@example.dk', slugs: ['soja'], spor: {soja: 'strict'}, varer: [{ean: A, navn: 'A', maerke: null, gruppe: 'Brød', loes: false, status, stale: false, problemer: [], spor: []}]}); cfg.kopi = V('safe');
    const t = await start(); await vent(40); tjek('kopien ligger i lageret', l.i('allergiscan-kopi').get('nu')?.varer[0].status === 'safe');
    l.fuld = true; cfg.scan = {result: 'unsafe', product: {name: 'A'}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'contains', basis: 'manual'}]}; await t.lookup(A); await vent(20);
    tjek('den gamle er slettet, når den nye ikke kunne gemmes', !l.i('allergiscan-kopi').has('nu'));
    cfg.udenNet = true; await t.refreshAuth(); await vent(10); await t.lookup(A); await vent(5);
    tjek('og den er stadig rød', $('#slab').dataset.r === 'net-unsafe' && t.USER?.email === 'f@example.dk', $('#slab').dataset.r);
    // En anden fane har hentet en nyere og sagt grøn: den gælder. En ældre gør ikke
    cfg.udenNet = false; l.fuld = false; cfg.kopi = V('safe'); { const ur = Date.now; Date.now = () => ur() + 61e3; await t.refreshAuth(); await vent(20); Date.now = ur; }
    tjek('der er plads igen: den ligger i lageret', l.i('allergiscan-kopi').has('nu'));
    const nu = l.i('allergiscan-kopi').get('nu'); l.i('allergiscan-kopi').set('nu', {...nu, at: nu.at - 6e4, varer: V('caution').varer}); cfg.udenNet = true; await t.refreshAuth(); await vent(10); await t.lookup(A); await vent(5);
    tjek('en ældre fra en anden fane bruges ikke', $('#slab').dataset.r === 'net-safe', $('#slab').dataset.r);
    l.i('allergiscan-kopi').set('nu', {...nu, at: nu.at + 1, varer: [{...V('unsafe').varer[0], problemer: ['Soja']}]}); await t.refreshAuth(); await vent(10); await t.lookup(A); await vent(5);
    tjek('en nyere gør', $('#slab').dataset.r === 'net-unsafe', $('#slab').dataset.r);
    l.i('allergiscan-kopi').delete('nu'); await t.refreshAuth(); await vent(10);
    tjek('logget ud i en anden fane: kopien er væk', !t.USER, t.USER?.email);
  },

  // Et nyt billede er valgt: intet kan gemmes som »fri«, før det er læst, heller ikke mens telefonen ser på det
  async nyt_billede_laaser(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', navn_er_vores: true, ingredients_text: null}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]};
    let ser = 0; const gl = document.createElement; document.createElement = t => t !== 'canvas' ? gl(t) : {getContext: () => ({drawImage(){}, getImageData(){ throw new Error('x'); }}), toBlob: ok => ok({size: 10})};
    globalThis.URL.createObjectURL = () => 'blob:x'; globalThis.URL.revokeObjectURL = () => {}; globalThis.Image = class { naturalWidth = 9; naturalHeight = 9; async decode(){ await vent(ser); } };
    const t = await start(), A = '5700000000901', tag = () => $('#ocrFile').onchange({target: {files: [{size: 5e6}], value: ''}}), roer = () => $('#confirmPanel')._lyt.pointerdown();
    const gem = async () => { $('#alleFri').onclick(); await $('#saveConfirm').onclick(); return GEMT.some(([, b]) => b.verdicts?.soja === 'free'); };
    cfg.fotoForsinkelse = 40; cfg.ocrTekst = 'Mel'; cfg.ocrFund = [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'not_found_in_text'}];
    await t.lookup(A); await tag(); await vent(10); tjek('det første billede nævner intet', $('#alleFri').disabled === false && $('#confirmPanel').hidden === false);
    // Billede to af det andet hjørne nævner soja. Hun rører panelet, mens telefonen ser på det
    cfg.ocrTekst = 'Mel, soja'; cfg.ocrFund = [{slug: 'soja', name: 'Soja', state: 'contains', basis: 'text_match'}]; ser = 40;
    const to = tag(); await vent(5); roer();
    tjek('ikke, mens telefonen ser på det', await gem() === false && /billedet bliver læst/.test($('#confirmErr').textContent), JSON.stringify(GEMT));
    $('#confirmChips').dataset.state = '{"soja":null}'; await vent(50);
    tjek('ikke, mens det sendes', $('#alleFri').disabled === true && await gem() === false, JSON.stringify(GEMT));
    await to; await vent(20);
    tjek('og bagefter er fundet der', JSON.parse($('#confirmChips').dataset.state).soja === 'contains' && /Efterse på pakken/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    // Kan det ikke sendes, siges det i panelet, og resten kan ikke svares fri
    cfg.fotoNet = true; const tre = tag(); await vent(5); roer(); await tre; await vent(10);
    tjek('intet signal: det siges, og det er låst', /gemt på telefonen|ikke sendt endnu/.test($('#ocrStatus').textContent) && $('#alleFri').disabled === true, $('#ocrStatus').textContent);
    cfg.fotoNet = false; cfg.fotoStatus = 413; const fire = tag(); await vent(5); roer(); await fire; await vent(10);
    tjek('afvist: det siges', /ikke gemt\. Tag et nyt/.test($('#ocrStatus').textContent) && $('#alleFri').disabled === true, $('#ocrStatus').textContent);
    // Det, hun har skrevet, bliver stående
    cfg.fotoStatus = 200; const fem = tag(); await vent(5); roer(); $('#declEdit').value = 'TASTET'; await fem; await vent(20);
    tjek('det tastede bliver stående', $('#declEdit').value === 'TASTET', $('#declEdit').value);
  },

  // Scannet uden signal, og signalet kommer, før billedet bliver taget: varen slås op alligevel
  async signal_foer_billedet(){
    cfg.me = {authenticated: true, name: 'D', email: 'd@example.dk', role: 'contributor'}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}];
    cfg.kopi = {hvem: 'd@example.dk', slugs: ['soja'], spor: {soja: 'strict'}, varer: []}; const t = await start(); await vent(20);
    cfg.udenNet = true; await t.lookup('5700000000999'); cfg.udenNet = false; KALD.length = 0;
    const op = () => KALD.filter(u => u.startsWith('/api/scan/5700000000999')).length;
    await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(10); tjek('slået op', op() === 1, op());
    await $('#frontFile').onchange({target: {files: [{}], value: ''}}); await vent(10); tjek('og kun én gang', op() === 1, op());
    tjek('begge billeder er krydset af', $('#frontBtn').classList.contains('gjort') && $('#ocrBtn').classList.contains('gjort'));
    // Svaret til hende må ikke vente på opslaget
    cfg.udenNet = true; await t.lookup('5700000000998'); cfg.udenNet = false; cfg.scanVent = 200; const p = $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(40);
    tjek('læsningen venter ikke på opslaget', KALD.some(u => /5700000000998.*laes$/.test(u)), KALD.slice(-3).join(' ')); await p; await vent(210);
  },

  // Det nye billede kan ikke læses, men et ældre nævner soja: det må ikke forsvinde
  async ulaest_med_gammelt_fund(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator', kraev_forside: false}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}];
    cfg.scan = {found: true, result: 'unverified', product: {name: 'Kiks', navn_er_vores: true, ingredients_text: null}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]};
    cfg.ocrUlaest = true; cfg.aeldre = {naevner: ['soja'], venter: 0, ulaeselige: 0}; cfg.tjek = () => [{slug: 'soja', name: 'Soja', state: 'unknown'}];
    const t = await start(); await t.lookup('5700000000901'); await $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(30);
    tjek('begge dele siges', /kunne ikke læses/.test($('#ocrStatus').innerHTML) && /Et andet billede af ingredienserne nævner:<\/b> Soja/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    $('#declEdit').value = 'Mel, vand'; t.tekstRettet(); await vent(700);
    if(!$('#alleFri').disabled) $('#alleFri').onclick(); await vent(5); await $('#saveConfirm').onclick(); await vent(10);
    tjek('»Resten er fri« svarer ikke for soja', !GEMT.some(([, b]) => b?.verdicts?.soja === 'free'), JSON.stringify(GEMT));
  },

  // To billeder af én liste, hvor det ene er på vej, venter eller blev afbrudt, og læsningen fejler (fundet i gennemgangen)
  async andre_billeder_undervejs(){ cfg.me={authenticated:true,name:'F',email:'f@x',role:'curator',kraev_forside:false}; cfg.profiler=[{id:1,allergens:[{slug:'soja',active:true,severity:'strict'}]}]; cfg.tjek=()=>[{slug:'soja',name:'Soja',state:'unknown',basis:'not_found_in_text'}];
    const D={id:9,url:'/x',taget_at:'2026-12-30T10:00:00Z'}, NY=(m)=>({found:true,result:'unverified',product:{name:'X',navn_er_vores:true,ingredients_text:null},fotos:{...FORSIDE,...m},allergens:[{slug:'soja',name:'Soja',state:'unknown',basis:'no_text'}]});
    const t=await start(); const F=globalThis.fetch; let laes=[],op=[],id=100;
    globalThis.fetch=async(u,o)=>{ u=String(u); if(/foto\?slags/.test(u)){ const p=op.shift()||{}; await vent(p.vent||0); if(p.net) throw new TypeError('net'); const nr=++id; return {ok:!p.st,status:p.st||200,json:async()=>({foto_id:nr,fotos:{...FORSIDE,deklaration:{...D,id:nr}}})}; } if(/laes$/.test(u)){ const p=laes.shift()||{}; await vent(p.vent||0); if(p.net) throw new TypeError('net'); return {ok:!p.st,status:p.st||200,json:async()=>p.d||{ok:true,text:'Mel',raw:'Mel',confidence:97,engine:'rapidocr',found_section:true,allergens:[{slug:'soja',name:'Soja',state:'unknown'}]}}; } return F(u,o); };
    const tag=()=>$('#ocrFile').onchange({target:{files:[{size:5}],value:''}}), skriv=async()=>{ $('#declEdit').value='Mel, vand'; t.tekstRettet(); await vent(900); }, st=()=>$('#alleFri').disabled+' | '+$('#confirmUafgjort').textContent.slice(0,120)+' | '+$('#ocrStatus').textContent.slice(0,70);
    cfg.scan=NY(); await t.lookup('5700000000901'); laes=[{st:500}]; await tag(); await vent(20); await skriv(); tjek('E1 varens foerste billede, /laes 500: kan svares samlet',!$('#alleFri').disabled,st());
    cfg.scan=NY(); await t.lookup('5700000000902'); op=[{vent:120},{}]; laes=[{st:500},{st:500}]; const p=tag(); await vent(10); const q=tag(); await p; await q; await vent(200); await skriv(); tjek('E2 billede 2 tages, foer billede 1 er gemt, /laes 500: laast',$('#alleFri').disabled,st());
    GEMT.length=0; const fri=$('#confirmChips').querySelectorAll('.chip').find?.(b=>b.dataset.svar==='free')||[...$('#confirmChips').querySelectorAll('.chip')][1]; await vent(700); fri.onclick(); await $('#saveConfirm').onclick(); await vent(10); tjek('E3 enkeltvis kan der stadig svares',GEMT.some(([,b])=>b.verdicts?.soja==='free'),JSON.stringify(GEMT[0]?.[1]?.verdicts)+' '+$('#confirmErr').textContent);
    await vent(50); cfg.scan=NY({deklaration:D}); await t.lookup('5700000000903'); laes=[{vent:300,d:{ok:true,text:'Mel, soja',raw:'Mel, soja',confidence:97,engine:'rapidocr',found_section:true,allergens:[{slug:'soja',name:'Soja',state:'contains'}]}}]; op=[{st:503,vent:20}]; let hold; const I=globalThis.Image; globalThis.URL.createObjectURL=()=>'b'; globalThis.URL.revokeObjectURL=()=>{}; globalThis.Image=class{naturalWidth=9;naturalHeight=9;async decode(){ await new Promise(r=>hold=r); }}; const g=tag(); await vent(5); $('#confirmBtn').onclick(); await vent(10); $('#confirmPanel')._lyt.pointerdown({}); hold(); await g; await vent(350); globalThis.Image=I; await skriv(); tjek('E4 panelet aabnet i haanden, det gamle billede (soja) er ved at blive laest, det nye bliver ikke gemt (503): laast',$('#alleFri').disabled,st());
    cfg.scan=NY({deklaration:D}); await t.lookup('5700000000904'); laes=[{net:true}]; $('#confirmBtn').onclick(); await vent(30); await skriv(); tjek('E5 varen har et billede fra en anden, /laes fejler: laast',$('#alleFri').disabled,st()); laes=[{d:{ok:true,text:'Mel',raw:'Mel',confidence:97,engine:'rapidocr',found_section:true,allergens:[{slug:'soja',name:'Soja',state:'unknown'}]}}]; $('#confirmBtn').onclick(); await vent(30); tjek('E5b aabnet igen, og det lykkes: ikke laast',!$('#alleFri').disabled,st());
    cfg.scan=NY(); await t.lookup('5700000000905'); op=[{net:true},{net:true}]; await tag(); await vent(10); await tag(); await vent(10); await skriv(); tjek('E6 to billeder uden signal, begge venter: laast',$('#alleFri').disabled,st()); },

  // Selve læsningen fejler: så har ingen set efter, hvad varens andre billeder nævner
  async laesning_der_fejler(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator', kraev_forside: false}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}]; cfg.tjek = () => [{slug: 'soja', name: 'Soja', state: 'unknown'}];
    const vare = dekl => ({found: true, result: 'unverified', product: {name: 'Kiks', navn_er_vores: true, ingredients_text: null}, fotos: {...FORSIDE, ...(dekl && {deklaration: {id: 3, url: '/x', taget_at: '2026-12-01T10:00:00Z'}})}, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]});
    const t = await start(), F = globalThis.fetch; let fejl = 'net';
    globalThis.fetch = async (u, o) => { if(/\/laes$/.test(u)){ if(fejl === 'net') throw new TypeError('net'); return svar({detail: 'x'}, false, fejl); } return F(u, o); };
    const proev = async (ean, dekl, hvad) => { fejl = hvad; cfg.scan = vare(dekl); GEMT.length = 0; await t.lookup(ean); await $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(20);
      $('#declEdit').value = 'Mel, vand'; t.tekstRettet(); await vent(700); const laast = $('#alleFri').disabled; if(!laast) $('#alleFri').onclick(); await vent(5); await $('#saveConfirm').onclick(); await vent(10);
      return {laast, fri: GEMT.some(([, b]) => b?.verdicts?.soja === 'free'), tekst: $('#confirmUafgjort').textContent}; };
    for(const hvad of ['net', 500]){ const d = await proev('5700000000901', true, hvad); tjek('et ældre billede, ingen har set på (' + hvad + '): ikke i flok', d.laast && !d.fri && /et andet billede af varen/.test(d.tekst), JSON.stringify(d)); }
    const d = await proev('5700000000902', false, 500); tjek('er det varens første, kan hun svare ud fra pakken', !d.laast && d.fri, JSON.stringify(d));
  },

  // Uenig i svaret: dagplejeren beder, familien ser hvorfor, og svaret ændres ikke af det
  async i_stedet(){
    cfg.me = {authenticated: true, name: 'Mor', role: 'admin'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'aeg', active: true}]}];
    const vare = (result, m) => ({found: true, result, product: {name: 'Smør'}, fotos: {}, gentjek: [], allergens: [{slug: 'aeg', name: 'Æg', state: result === 'safe' ? 'free' : 'contains', basis: 'manual'}], ...m});
    cfg.iStedet = {gruppe: 'Køl', samme: true, varer: [{ean: '5700000000099', navn: 'Marg<b>', maerke: null, mini_url: null}]};
    const t = await start(), kald = () => KALD.filter(u => u.includes('/i-stedet'));
    cfg.scan = vare('safe'); await t.lookup('5701234567890'); await vent(5);
    tjek('intet på en grøn vare', kald().length === 0 && $('#iStedet').hidden === true);
    cfg.scan = vare('unsafe'); await t.lookup('5701234567890'); await vent(5);
    tjek('spørger om husets eget sæt', /maelkeprotein%2Caeg/.test(kald()[0] || ''), kald()[0]);
    tjek('vises, og navnet er kun tekst', $('#iStedet').hidden === false && $('#iStedet').innerHTML.includes('Marg&lt;b&gt;'));
    const foer = scanKald().length; $('#iStedet').querySelectorAll('button[data-ean]')[0].onclick(); await vent(5);
    tjek('et tryk åbner varen', scanKald().length === foer + 1 && scanKald().at(-1).includes('5700000000099'));
    // Fra »Mangler svar« står hun ikke i butikken.
    cfg.koe = [KOEVARE('5701234567890', {name: 'Smør'})]; cfg.iStedetVent = 5;
    faner.find(f => f.dataset.view === 'koe').click(); await vent(10);
    await $('#koePakke').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(30);
    tjek('ikke fra »Mangler svar«', scanKald().at(-1).includes('5701234567890') && $('#iStedet').hidden === true && $('#iStedet').innerHTML === '');
    // Svaret kommer, efter en anden vare er åbnet.
    cfg.iStedetVent = 40; await t.lookup('5701234567890');
    cfg.scan = vare('safe'); await t.lookup('5700000000099'); await vent(60);
    tjek('et sent svar lander ikke på en anden vare', $('#iStedet').hidden === true && $('#iStedet').innerHTML === '');
  },
  async historik(){
    cfg.me = {authenticated: false};
    cfg.scan = {found: true, result: 'safe', product: {name: 'Kiks'}, fotos: {}, gentjek: [], allergens: [{slug: 'aeg', name: 'Æg', state: 'free', basis: 'manual'}]};
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    localStorage.setItem('allergiscan.prefs.v2', JSON.stringify({allergens: ['aeg']}));
    const t = await start();
    await t.lookup('5701234567890'); tjek('ikke uden login', $('#historik').hidden === true);
    cfg.me = {authenticated: true, name: 'Hjælper', role: 'contributor'}; await t.refreshAuth(); await t.lookup('5701234567890');
    tjek('også dagplejeren', $('#historik').hidden === false && $('#historik').open === false);
    tjek('hentes først, når den åbnes', !KALD.some(u => u.includes('/historik')));
    cfg.historik = [{art: 'svar', af: '<i>Far', at: '2026-12-31T12:05:00Z', tekst: null, aendringer: [
        {navn: 'Mælk', foer: 'free', efter: 'contains'}, {navn: 'Æg', foer: null, efter: 'free'}, {navn: 'Soja', foer: null, efter: 'free'}, {navn: 'Fisk', foer: 'free', efter: null}]},
      {art: 'gentjek', af: 'Hjælper', at: '2026-12-30T12:05:00Z', tekst: '<script>', aendringer: []}];
    $('#historik').open = true; await $('#historik').ontoggle();
    const h = $('#historikListe').innerHTML;
    tjek('rettelsen siges', h.includes('Rettet fra »fri« til »indeholder«:</b> Mælk'), h);
    tjek('ens svar er samlet', h.includes('Fri:</b> Æg, Soja') && h.includes('Svaret taget tilbage:</b> Fisk'), h);
    tjek('navn og tekst er kun tekst', !h.includes('<i>') && !h.includes('<script>'));
    cfg.historikFejl = 500; await $('#historik').ontoggle();
    tjek('en fejl siges', /kunne ikke hentes/.test($('#historikListe').innerHTML));
    cfg.historikFejl = 0; cfg.historikVent = 40; const sen = $('#historik').ontoggle();
    await t.lookup('5700000000099'); await sen;
    tjek('et sent svar lander ikke på en anden vare', $('#historikListe').innerHTML === '' && $('#historik').open === false);
    cfg.historikVent = 0; $('#historik').open = true; await $('#historik').ontoggle();
    cfg.me = {authenticated: false}; await t.refreshAuth();
    tjek('væk, når hun logger ud', $('#historik').hidden === true && $('#historikListe').innerHTML === '');
  },
  async selvopdatering(){
    const ss = new Map(); globalThis.sessionStorage = {getItem: k => ss.get(k) ?? null, setItem: (k, v) => ss.set(k, String(v)), removeItem: k => ss.delete(k)};
    cfg.me = {authenticated: true, name: 'Mor', role: 'curator', email: 'm@example.dk'}; cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    cfg.scan = {found: true, result: 'safe', product: {name: 'Kiks'}, fotos: {}, gentjek: [], gemt: true, allergens: [{slug: 'aeg', name: 'Æg', state: 'free', basis: 'manual'}]};
    ss.set('allergiscan.igen', JSON.stringify({view: 'scan', ean: '5701234567890', fra: '0.1.0'}));
    const reload = () => HANDLINGER.filter(x => x === 'reload').length;
    let v = null; const f = globalThis.fetch; globalThis.fetch = (u, o) => u === '/api/version' ? Promise.resolve({ok: true, json: async () => ({version: v})}) : f(u, o);
    document.visibilityState = 'visible';
    for(const n of ['#confirmPanel', '#sloeret', '#gentjekForm', '#personForm', '#nyKodeBoks', '#invLinkBoks', '#nyFamKlar', '#invBoks', '#rettBoks', '#tlfForm', '#nyeListe', '#loginTrin2', '#vaelgKode', '#prefSpoerg']) $(n).hidden = true;
    const t = await start(); await vent(20); v = t.SIDE_VERSION;
    tjek('hun lander på den vare, hun var ved, og det siges', scanKald().at(-1)?.includes('5701234567890') && $('#opdateret').hidden === false && !ss.has('allergiscan.igen'));
    t.versionKl = 0; await t.tjekVersion(); tjek('samme version: intet sker', !t.nyVersion && !t.opdaterSelv({}) && reload() === 0);
    v = '9.9.9'; t.versionKl = 0; await t.tjekVersion(); tjek('en ny version ses', t.nyVersion === '9.9.9');
    for(const n of ['#confirmPanel', '#invLinkBoks', '#nyKodeBoks', '#sloeret', '#gentjekForm']){
      $(n).hidden = false; tjek('aldrig hen over ' + n, t.opdaterSelv({}) === false && t.optagetAf() === n); $(n).hidden = true; }
    $('#confirmPanel').hidden = false; $('#confirmPanel').getClientRects = () => []; tjek('heller ikke, når det står under en anden fane', !t.opdaterSelv({}) && t.optagetAf() === '#confirmPanel');
    delete $('#confirmPanel').getClientRects; $('#confirmPanel').hidden = true;
    { const ur = Date.now; Date.now = () => ur() + 91e3; tjek('ikke, når serveren ikke lige har svaret', !t.opdaterSelv({}) && t.optagetAf() === 'net'); Date.now = ur; }
    { const g = globalThis.fetch; let slip; globalThis.fetch = (u, o) => o?.method === 'POST' ? new Promise(r => { slip = () => r({ok: false, status: 500, json: async () => ({})}); }) : g(u, o);
      $('#loginEmail').value = 'x'; $('#loginPw').value = 'y'; const p = $('#loginGo').onclick(); tjek('ikke, mens noget bliver sendt', !t.opdaterSelv({}) && t.optagetAf() === 'gemmer', t.optagetAf()); slip(); await p; await vent(520);
      $('#loginEmail').value = $('#loginPw').value = ''; $('#loginErr').hidden = true; globalThis.fetch = g; }
    $('#lup').hidden = false; tjek('eller et stort billede', !t.opdaterSelv({})); $('#lup').hidden = true;
    faner.find(x => x.dataset.view === 'koe').onclick(); tjek('appens egne faneskift tæller ikke', reload() === 0);
    faner.find(x => x.dataset.view === 'scan').onclick({isTrusted: true});
    tjek('et rigtigt tryk gør', reload() === 1 && JSON.parse(ss.get('allergiscan.igen')).view === 'scan', ss.get('allergiscan.igen'));
    t.nyVersion = null; t.versionKl = 0; await t.tjekVersion(); tjek('ikke i ring, hvis den gamle side kom igen', !t.nyVersion);
    // Uden plads til at huske det kunne den køre i ring.
    globalThis.sessionStorage.setItem = () => { throw new Error('fuld'); }; t.nyVersion = '9.9.8'; tjek('så hellere ikke', t.opdaterSelv({}) === false && reload() === 1);
  },
  async flertal(){
    cfg.me = {authenticated: false}; lager.set('allergiscan.prefs.v2', JSON.stringify({allergens: ['aeg']}));
    const vare = (result, state, fri, indeholder) => ({found: true, result, product: {name: 'Kiks'}, fotos: {}, gentjek: [], allergens: [{slug: 'aeg', name: 'Æg', state, basis: 'flertal', evidence: [], stemmer: {fri, indeholder, spor: 0}}]});
    const t = await start();
    cfg.scan = vare('safe', 'free', 3, 0); await t.lookup('5701234567890');
    tjek('grøn siger, hvor mange', $('#slab').dataset.r === 'safe' && /Mindst 3 familier har svaret/.test($('#explain').textContent) && /3 familier siger fri/.test($('#rows').innerHTML) && !/ikke alle er enige/.test($('#explain').textContent), $('#explain').textContent);
    cfg.scan = vare('safe', 'free', 4, 1); await t.lookup('5701234567890');
    tjek('uenighed står på selve den grønne og ved tallene', /ikke alle er enige om æg/.test($('#explain').textContent) && /<b>4 familier siger fri, 1 familie siger, at den indeholder det<\/b>/.test($('#rows').innerHTML), $('#explain').textContent + $('#rows').innerHTML);
    cfg.scan = vare('unsafe', 'contains', 1, 2); await t.lookup('5701234567890');
    tjek('rød siger, at det er de fleste', /De fleste familier har svaret, at den indeholder: æg/.test($('#explain').textContent), $('#explain').textContent);
    cfg.scan = vare('caution', 'trace_risk', 2, 2); await t.lookup('5701234567890');
    cfg.scan = {...vare('safe', 'free', 3, 0)}; cfg.scan.allergens[0].laest = 'contains'; await t.lookup('5701234567890');
    tjek('læser appen det selv, siges det også på en grøn', /appen læser æg/.test($('#explain').textContent) && /appen læser det i listen/.test($('#rows').innerHTML), $('#explain').textContent);
    cfg.scan = vare('caution', 'trace_risk', 2, 2); await t.lookup('5701234567890');
    tjek('lige er gul og siges', /ikke enige/.test($('#explain').textContent), $('#explain').textContent);
  },
  async telefonlogin(){
    const kald = (m, u) => (globalThis.__fam || []).filter(x => x[0] === m && x[1] === u), b = (...n) => new Uint8Array(n).buffer;
    globalThis.PublicKeyCredential = class {}; let svarer = 'nej', spurgt = 0, valgt = null;
    navigator.credentials = {
      get: async o => { spurgt++; valgt = o.publicKey; if(svarer === 'nej') throw new Error('NotAllowedError'); return {rawId: b(251, 255), response: {clientDataJSON: b(1), authenticatorData: b(2), signature: b(3)}}; },
      create: async o => { valgt = o.publicKey; if(svarer === 'nej') throw Object.assign(new Error('x'), {name: 'NotAllowedError'}); return {rawId: b(9), response: {clientDataJSON: b(1), getAuthenticatorData: () => b(2), getPublicKey: () => b(3), getPublicKeyAlgorithm: () => -7}}; }};
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    cfg.me = {authenticated: false}; cfg.fam = {'POST /api/auth/telefon/ind': {name: 'Mor'}, 'POST /api/auth/telefon/start': {challenge: 'AQI', rpId: 'x', allowCredentials: []}};
    const t = await start(); await vent(10);
    tjek('knappen er der', $('#loginTlf').hidden === false);
    const f = globalThis.fetch; globalThis.fetch = (u, o) => u === '/api/auth/login' ? Promise.resolve({ok: true, status: 200, json: async () => ({telefon: {challenge: 'AQI', rpId: 'x', allowCredentials: [{type: 'public-key', id: '-_8'}]}})}) : f(u, o);
    await $('#loginGo').onclick(); await vent(5);
    tjek('adgangskoden alene lukker ikke ind', !t.USER && $('#loginTrin2').hidden === false && spurgt === 1 && valgt.allowCredentials[0].id[0] === 251 && valgt.allowCredentials[0].id[1] === 255);
    tjek('fortrudt kan prøves igen', /prøve igen/.test($('#loginErr').textContent) && !kald('POST', '/api/auth/telefon/ind').length);
    svarer = 'ja'; cfg.me = {authenticated: true, name: 'Mor', role: 'admin', email: 'm@example.dk', source: 'local', telefonlogin: false, mangler_telefonlogin: true};
    await $('#loginTrin2Go').onclick(); await vent(10);
    tjek('inde bagefter', !!t.USER && $('#loginTrin2').hidden === true && kald('POST', '/api/auth/telefon/ind')[0][2].id === '-_8', JSON.stringify(kald('POST', '/api/auth/telefon/ind')[0]));
    tjek('siges, når det er et krav', $('#tlfBoks').hidden === false && $('#tlfSkal').hidden === false);
    // Slå til
    cfg.fam['POST /api/auth/telefoner/start'] = {challenge: 'AQI', user: {id: 'AQI', name: 'm', displayName: 'Mor'}, excludeCredentials: []}; cfg.fam['POST /api/auth/telefoner'] = {ok: true};
    $('#tlfTil').onclick(); await $('#tlfGo').onclick(); tjek('uden adgangskode sker intet', !kald('POST', '/api/auth/telefoner/start').length);
    $('#tlfPw').value = 'hemmelig'; svarer = 'nej'; await $('#tlfGo').onclick(); tjek('et nej siges', /ikke slået til/.test($('#tlfSagt').textContent) && !kald('POST', '/api/auth/telefoner').length);
    svarer = 'ja'; cfg.me = {...cfg.me, telefonlogin: true, mangler_telefonlogin: false}; cfg.fam['GET /api/auth/telefoner'] = [{id: 4, navn: 'Pixel<i>', siden: '2026-12-31T10:00:00Z', brugt: null}];
    await $('#tlfGo').onclick(); await vent(10);
    tjek('slået til, og adgangskoden er glemt', kald('POST', '/api/auth/telefoner').length === 1 && $('#tlfPw').value === '' && /Slået til/.test($('#tlfSagt').textContent) && $('#tlfListe').innerHTML.includes('Pixel&lt;i&gt;'));
    const x = $('#tlfListe').querySelectorAll('button[data-tlf]')[0]; await x.onclick(); await $('#tlfGo').onclick(); tjek('uden adgangskoden fjernes intet', !kald('DELETE', '/api/auth/telefoner/4').length && $('#tlfForm').hidden === false);
    $('#tlfPw').value = 'hemmelig'; await $('#tlfGo').onclick(); await vent(5);
    tjek('med den gør det', kald('DELETE', '/api/auth/telefoner/4').length === 1 && kald('DELETE', '/api/auth/telefoner/4')[0][2].password === 'hemmelig' && $('#tlfPw').value === '' && /Fjernet/.test($('#tlfSagt').textContent), $('#tlfSagt').textContent);
    cfg.me = {...cfg.me, telefonlogin: false, mangler_telefonlogin: true}; delete globalThis.PublicKeyCredential; await t.refreshAuth(); await vent(5);
    tjek('kan browseren ikke, siges det, hvad der så skal til', $('#tlfBoks').hidden === false && $('#tlfSkal').hidden === false && $('#tlfTil').hidden === true && /Chrome eller Safari/.test($('#tlfTekst').textContent), $('#tlfTekst').textContent);
  },
  async andres_svar(){
    cfg.me = {authenticated: true, name: 'Mor', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: ['maelkeprotein', 'aeg', 'soja'].map(slug => ({slug, active: true}))}];
    cfg.scan = {found: true, result: 'caution', product: {name: 'Kiks', navn_er_vores: true, ingredients_text: 'Mel, vand'}, fotos: FORSIDE, gentjek: [], allergens: [
      {slug: 'maelkeprotein', name: 'Mælk', state: 'trace_risk', basis: 'anden_familie', anden: 'contains'},
      {slug: 'aeg', name: 'Æg', state: 'unknown', basis: 'not_found_in_text', anden: 'free'},
      {slug: 'soja', name: 'Soja', state: 'free', basis: 'manual', anden: null}]};
    const t = await start(); await t.lookup('5701234567890');
    tjek('gul, og det siges hvorfor', $('#slab').dataset.r === 'caution' && /en anden familie har svaret, at den indeholder det/.test($('#rows').innerHTML) && /en anden familie har svaret fri/.test($('#rows').innerHTML), $('#rows').innerHTML);
    tjek('uenighed om vores eget »fri« siges, og kun dér', ($('#rows').innerHTML.match(/Se på pakken igen/g) || []).length === 0);
    $('#confirmBtn').onclick(); await vent(30);
    const st = JSON.parse($('#confirmChips').dataset.state);
    tjek('intet er valgt på forhånd', st.maelkeprotein === null && st.aeg === null, JSON.stringify(st));
    tjek('begge nævnes, hvor der svares', /en anden familie: indeholder/.test($('#confirmChips').innerHTML), $('#confirmChips').innerHTML.slice(0, 600));
    tjek('»fri« foreslås aldrig, hvor en anden har svaret indeholder', !/data-slug="maelkeprotein"[^>]*data-forslag="free"/.test($('#confirmChips').innerHTML));
    tjek('forklaringen siger ikke spor, når det er en anden families svar', /^En anden familie har svaret, at den indeholder: Mælk\. Tjek pakken\.$/.test($('#explain').textContent), $('#explain').textContent);
    tjek('og heller ikke, at det er nævnt på pakken', !/Nævnt på pakken/.test($('#confirmUafgjort').textContent) && /En anden familie/.test($('#confirmUafgjort').textContent), $('#confirmUafgjort').textContent);
    // Uden en liste er deres »fri« ikke et forslag: ét tryk ville gøre varen grøn på deres svar alene.
    cfg.scan = {...cfg.scan, result: 'unverified', product: {...cfg.scan.product, ingredients_text: ''}, allergens: ['maelkeprotein', 'aeg', 'soja'].map(slug => ({slug, name: slug, state: 'unknown', basis: 'no_text', anden: 'free'}))};
    await t.lookup('5701234567891'); $('#confirmBtn').onclick(); await vent(30);
    tjek('uden tekst foreslås intet', $('#alleFri').textContent === 'Resten er fri' && !/data-forslag="free"/.test($('#confirmChips').innerHTML), $('#alleFri').textContent);
    cfg.scan = {...cfg.scan, result: 'safe', allergens: [{slug: 'soja', name: 'Soja', state: 'free', basis: 'manual', anden: 'contains'}]}; await t.lookup('5701234567890');
    tjek('grøn er stadig grøn, men uenigheden står på varen', $('#slab').dataset.r === 'safe' && /Se på pakken igen/.test($('#rows').innerHTML), $('#rows').innerHTML);
  },
  async opret_familier(){
    const kald = (m, u) => (globalThis.__fam || []).filter(x => x[0] === m && x[1] === u), N = 'n'.repeat(43);
    Object.defineProperty(globalThis, 'location', {configurable: true, value: {hash: '', pathname: '/', search: '', origin: 'https://prove.example'}});
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    cfg.me = {authenticated: true, name: 'Mor', role: 'admin', ejer: true, email: 'm@example.dk'};
    const fam = {navn: 'Vores<i>', flere: false, kan_slettes: false, hjaelpere: [], invitationer: []};
    cfg.fam = {'GET /api/familie': fam, 'GET /api/familier': {aabent: false, familier: []}, 'POST /api/familie/invitationer': {ok: true, noegle: N, dage: 7}, 'POST /api/familier': {ok: true, id: 2, noegle: N, dage: 7}};
    const radio = {value: 'curator', checked: true}, q0 = document.querySelector; document.querySelector = x => /newUserRolle/.test(x) ? radio : q0.call(document, x);
    const t = await start(); await vent(10);
    tjek('lukket: intet om familier', $('#famHjaelpere').hidden === true && $('#familierBoks').hidden === true && $('#familieBoks').hidden === false);
    await $('#invLav').onclick(); tjek('uden navn sendes intet', !kald('POST', '/api/familie/invitationer').length && $('#invLavErr').hidden === false);
    $('#invNavn').value = 'Farfar<i>'; await $('#invLav').onclick(); await vent(5);
    tjek('linket har nøglen efter #, og navnet er kun tekst', $('#invLinkBoks').innerHTML.includes(`https://prove.example/#inv=${N}`) && $('#invLinkBoks').innerHTML.includes('Farfar&lt;i&gt;') && kald('POST', '/api/familie/invitationer')[0][2].role === 'curator');
    tjek('det siges, hvilken familie linket er til', /Til jeres egen familie: <b>Vores&lt;i&gt;<\/b>/.test($('#invLinkBoks').innerHTML) && $('#invFam').textContent === 'jeres egen familie, Vores<i>' && /ikke åbnet for/.test($('#invAndre').textContent), $('#invLinkBoks').innerHTML);
    fam.flere = true; fam.hjaelpere = [{id: 9, name: 'Dag<i>', email: 'd@example.dk'}]; fam.invitationer = [{id: 3, navn: 'Farfar<i>', role: 'curator', udloeber: '2027-01-07T10:00:00Z'}];
    cfg.fam['GET /api/familier'] = {aabent: true, familier: [{id: 2, navn: 'Berg<b>', konti: 1, din: false, siden: '2026-12-31T10:00:00Z'}]};
    await t.refreshAuth(); await vent(10);
    tjek('åbent: ses, og navne er kun tekst', $('#famHjaelpere').hidden === false && $('#famListe').innerHTML.includes('Dag&lt;i&gt;') && $('#familierListe').innerHTML.includes('Berg&lt;b&gt;') && $('#invListe').innerHTML.includes('Farfar&lt;i&gt;') && $('#invListe').innerHTML.includes('Er inviteret til jeres egen familie, Vores&lt;i&gt;') && /Familier i appen/.test($('#invAndre').textContent));
    tjek('en familie med nogen i kan ikke slettes af ejeren', !/data-sletfam/.test($('#familierListe').innerHTML) && $('#famSletBoks').hidden === true);
    const b = $('#famListe').querySelectorAll('button[data-fjern]')[0]; await b.onclick();
    tjek('ét tryk fjerner ingen', !kald('DELETE', '/api/familie/hjaelpere/9').length); await b.onclick();
    tjek('to gør, og det siges ved listen', kald('DELETE', '/api/familie/hjaelpere/9').length === 1 && $('#hjSagt').hidden === false && !$('#famSagt').textContent, $('#hjSagt').textContent);
    tjek('en, der ikke kræver noget, er foldet sammen', !/<details[^>]* open/.test($('#famListe').innerHTML));
    fam.hjaelpere[0].afventer = true; await t.refreshAuth(); await vent(10);
    const rigtig = cfg.fam['GET /api/familie']; cfg.fam['GET /api/familie'] = {status: 500, detail: 'nej'}; await t.refreshAuth(); await vent(10);
    tjek('kunne de ikke hentes, siges det', $('#famHjaelpere').hidden === false && /kunne ikke hentes/.test($('#hjSagt').textContent), $('#hjSagt').textContent);
    cfg.fam['GET /api/familie'] = rigtig; await t.refreshAuth(); await vent(10);
    tjek('og det forsvinder, når det lykkes', !$('#hjSagt').textContent && $('#hjSagt').hidden === true, $('#hjSagt').textContent);
    tjek('venter en på jeres ja, er den foldet ud', /<details[^>]* open/.test($('#famListe').innerHTML) && /class="obs">Venter på jeres ja/.test($('#famListe').innerHTML) && /data-ja="9"/.test($('#famListe').innerHTML), $('#famListe').innerHTML);
    $('#nyFamNavn').value = 'Berg'; $('#nyFamForaelder').value = 'Bo'; await $('#nyFamGo').onclick(); await vent(5);
    tjek('en ny familie giver et link, og det siges, at det er den nye', $('#nyFamKlar').innerHTML.includes('#inv=' + N) && /Til den nye familie: <b>Berg<\/b>/.test($('#nyFamKlar').innerHTML), $('#nyFamKlar').innerHTML);

    // Den, der har fået linket, uden konto
    const se = {familie: 'Berg<i>', role: 'admin', navn: 'Bo', allerede: false, kan_sige_ja: false, skal_vaelge_kode: false};
    cfg.me = {authenticated: false}; await t.refreshAuth(); await vent(10);
    tjek('linkene er væk fra skærmen efter log ud', $('#invLinkBoks').innerHTML === '' && $('#nyFamKlar').innerHTML === '');
    cfg.fam['POST /api/invitation/se'] = se; cfg.fam['POST /api/invitation/ny-konto'] = {ok: true};
    globalThis.location.hash = '#inv=' + N; let adresse = null; const rs = history.replaceState; history.replaceState = (a, c, u) => { if(u) adresse = u; rs.call(history, a); };
    globalThis.__lyttere.hashchange(); await vent(10);
    tjek('nøglen er væk fra adressen', adresse === '/');
    tjek('hun ser, hvad hun siger ja til', $('#invBoks').hidden === false && /Berg<i>/.test($('#invTekst').textContent) && /Administrator/.test($('#invTekst').textContent) && $('#invNy').hidden === false);
    $('#invMail').value = 'bo@example.dk'; $('#invKode1').value = 'kort'; await $('#invJa').onclick(); $('#invKode1').value = 'en lang ny adgangskode'; $('#invKode2').value = 'noget andet'; await $('#invJa').onclick();
    tjek('en kort eller forkert gentaget sendes ikke', !kald('POST', '/api/invitation/ny-konto').length && /ikke ens/.test($('#invErr').textContent));
    $('#invKode2').value = 'en lang ny adgangskode'; await $('#invJa').onclick(); await vent(10);
    const k = kald('POST', '/api/invitation/ny-konto')[0][2];
    tjek('kontoen laves, og koden er glemt', k.email === 'bo@example.dk' && k.noegle === N && $('#invKode1').value === '' && $('#invBoks').hidden === true);

    // En hjælper med konto, og en forælder, der ikke kan høre til to steder
    cfg.me = {authenticated: true, name: 'Dag', role: 'contributor', email: 'd@example.dk'}; await t.refreshAuth(); await vent(5);
    Object.assign(se, {role: 'contributor', kan_sige_ja: true, skal_vaelge_kode: true}); globalThis.location.hash = '#inv=' + N; globalThis.__lyttere.hashchange(); await vent(10);
    tjek('hjælperen vælger først sin egen kode', $('#invKode').hidden === false && $('#invNy').hidden === true && $('#invJa').textContent === 'Ja, jeg hjælper dem');
    $('#invKode1').value = $('#invKode2').value = 'en lang ny adgangskode'; await $('#invJa').onclick();
    tjek('den nuværende skal også skrives', $('#invNuBoks').hidden === false && /nuværende/.test($('#invErr').textContent) && !kald('POST', '/api/invitation/ja').length);
    se.kan_sige_ja = false; globalThis.__lyttere.hashchange(); await vent(10);
    tjek('ellers siges hvorfor, og der er intet ja', $('#invJa').hidden === true && /logget ind som Dag/.test($('#invTekst').textContent));
    cfg.fam['POST /api/invitation/se'] = {status: 404, detail: 'Linket virker ikke mere. Bed om et nyt.'}; globalThis.__lyttere.hashchange(); await vent(10);
    tjek('et brugt link siges', /virker ikke mere/.test($('#invTekst').textContent) && $('#invJa').hidden === true && $('#invKode').hidden === true);
  },
  async to_familier(){
    const barn = (id, navn, familie, allergener) => ({id, navn, familie, delt: true, valgt: true, allergener});
    cfg.me = {authenticated: true, name: 'Hjælper', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}], tjekker: {slugs: ['maelkeprotein', 'aeg'], spor: {}, personer: [barn(0, 'A', 'Jensen', {maelkeprotein: 'strict'}), barn(-7, 'A', 'Berg<i>', {aeg: 'strict'})]}}];
    const linje = (id, familie, result) => ({id, navn: 'A', familie, result, problemer: [], tjek: []});
    cfg.scan = {found: true, result: 'safe', hos_jer: {tilfoejet: true, bekraeftet: true}, product: {name: 'Kiks'}, fotos: {}, gentjek: [], allergens: [], personer: [linje(0, 'Jensen', 'safe'), linje(-7, 'Berg<i>', 'safe')]};
    const t = await start(); await t.lookup('5701234567890');
    const h = $('#personFarver').innerHTML;
    tjek('to børn med samme navn kan kendes fra hinanden', h.includes('A (Jensen)') && h.includes('A (Berg&lt;i&gt;)'), h);
    t.paintPrefChips();
    tjek('hun kan stoppe hos den anden, og navnet er kun tekst', /data-ud="7"/.test($('#personUd').innerHTML) && $('#personUd').innerHTML.includes('Berg&lt;i&gt;') && !/data-ud="0"/.test($('#personUd').innerHTML), $('#personUd').innerHTML);
    $('#gentjekGo').onclick(); tjek('der spørges, hvem det gælder', $('#gentjekHvemBoks').hidden === false && $('#gentjekHvem').value === '');
    const sendt = []; const f = globalThis.fetch; globalThis.fetch = (u, o) => { if(/gentjek/.test(u) && o?.method === 'POST') sendt.push(JSON.parse(o.body)); return f(u, o); };
    await $('#gentjekSend').onclick(); tjek('aldrig et gæt', !sendt.length && /hvilket barn/.test($('#gentjekErr').textContent));
    $('#gentjekHvem').value = '-7'; await $('#gentjekSend').onclick(); tjek('sendt til den rigtige', sendt[0]?.person === -7, JSON.stringify(sendt));
    // Den ene familie har nulstillet login, og den anden har ikke sagt ja endnu.
    cfg.profiler = [{...cfg.profiler[0], tjekker: {...cfg.profiler[0].tjekker, personer: [cfg.profiler[0].tjekker.personer[0]], afventer: 1, hos: ['Berg<i>']}}];
    await t.refreshAuth(); await vent(5);
    tjek('et barn mangler aldrig i stilhed', $('#afventer').hidden === false && /tjekker kun for barnet hos Berg&lt;i&gt;/.test($('#afventer').innerHTML), $('#afventer').innerHTML);
    cfg.me = {authenticated: false}; await t.refreshAuth(); await vent(5); tjek('og er væk efter log ud', $('#afventer').hidden === true);
  },
  async ny_allergi(){
    const V = (n, navn) => ({ean: '570000000000' + n, navn, mangler: ['Kiwi'], aftryk: 'a' + n, tekst: 'Mel<i>', mini_url: null});
    cfg.me = {authenticated: true, name: 'Hjælper', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    cfg.nye = {allergener: ['Kiwi'], varer: [V(1, 'A<b>'), V(2, 'B'), V(3, 'C')]};
    const t = await start(), koe = async () => { faner.find(f => f.dataset.view === 'koe').click(); await vent(10); };
    tjek('en hjælper spørger ikke', !KALD.includes('/api/nye-allergier'));
    cfg.me = {authenticated: true, name: 'Mor', role: 'admin'}; await t.refreshAuth(); await koe();
    tjek('siges, og listen er lukket', $('#nyeBoks').hidden === false && $('#nyeListe').hidden === true && $('#nyeH').textContent === 'Ny allergi: kiwi' && /Se de 3 varer/.test($('#nyeVis').textContent));
    tjek('intet er sendt', !globalThis.__nye);
    // Stubben kender kun knapper, så fluebenene laves her.
    const flueben = [1, 2, 3].map(n => ({dataset: {ean: '570000000000' + n}, checked: true}));
    const q = $('#nyeVarer').querySelectorAll; $('#nyeVarer').querySelectorAll = s => /input/.test(s) ? flueben : q.call($('#nyeVarer'), s);
    $('#nyeVis').onclick();
    const h = $('#nyeVarer').innerHTML;
    tjek('hver vare og dens ingredienser kan ses, som tekst', h.includes('A&lt;b&gt;') && h.includes('Mel&lt;i&gt;') && /Ja, 3 varer er fri/.test($('#nyeGem').textContent), h);
    $('#nyeVis').onclick(); flueben[1].checked = false; flueben[1].onchange();
    tjek('tallet følger fluebenene', /Ja, 2 varer er fri/.test($('#nyeGem').textContent), $('#nyeGem').textContent);
    await koe(); tjek('en åben liste bliver ikke malet forfra', $('#nyeListe').hidden === false && flueben[1].checked === false);
    cfg.nyeFejl = 500; await $('#nyeGem').onclick(); await vent(10);
    tjek('en fejl siges', /måske blev kun nogle gemt/.test($('#nyeSagt').textContent) && $('#nyeSagt').hidden === false);
    $('#nyeVis').onclick(); flueben[1].checked = false; cfg.nyeFejl = 0; cfg.nye = null; await $('#nyeGem').onclick(); await vent(10);
    tjek('kun de valgte sendes, med deres aftryk', JSON.stringify(globalThis.__nye.at(-1)) === '{"varer":{"5700000000001":"a1","5700000000003":"a3"}}', JSON.stringify(globalThis.__nye.at(-1)));
    tjek('det sprungne siges', /1 vare er svaret fri for kiwi. 1 vare blev ændret imens/.test($('#nyeSagt').textContent) && $('#nyeBoks').hidden === true, $('#nyeSagt').textContent);
  },
  async personer(){
    const barn = {id: 0, navn: '', delt: true, valgt: true, allergener: {maelkeprotein: 'spor_ok'}}, b = {id: 4, navn: 'B<i>', delt: true, valgt: true, allergener: {aeg: 'strict'}};
    const saet = (p, slugs, spor) => { cfg.tjekker = {personer: p, slugs, spor}; cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true, severity: 'spor_ok'}, {slug: 'aeg', active: false, severity: 'strict'}], tjekker: cfg.tjekker}]; };
    cfg.me = {authenticated: true, name: 'Hjælper', role: 'contributor'};
    saet([barn, b], ['maelkeprotein', 'aeg'], {maelkeprotein: 'spor_ok', aeg: 'strict'});
    const linje = (id, navn, result, m = {}) => ({id, navn, result, problemer: [], tjek: [], ...m});
    cfg.scan = {found: true, result: 'unsafe', product: {name: 'Kiks'}, fotos: {}, gentjek: [], allergens: [], personer: [linje(0, '', 'safe'), linje(4, 'B<i>', 'unsafe', {problemer: ['Æg']})]};
    const t = await start();
    tjek('toppen siger hvem', $('#whoLinje').innerHTML.includes('Familiens barn og B&lt;i&gt;'), $('#whoLinje').innerHTML);
    await t.lookup('5701234567890');
    tjek('spørger om begges allergener', /maelkeprotein%2Caeg/.test(scanKald().at(-1)));
    tjek('den værste farve er den store', $('#slab').dataset.r === 'unsafe');
    const h = $('#personFarver').innerHTML;
    tjek('en linje til hver', /Familiens barn: Sikker/.test(h) && /B&lt;i&gt;: Ikke sikker/.test(h) && h.includes('Indeholder: Æg'), h);
    tjek('valget om spor er med i opslaget', /spor=maelkeprotein%3Aspor_ok%2Caeg%3Astrict/.test(scanKald().at(-1)), scanKald().at(-1));
    // Den næste vare: intet fra den forrige må stå der, heller ikke mens der hentes, eller når det går galt (0.73.0).
    for(const x of ['#iStedet', '#historikListe']) $(x).innerHTML = 'fra forrige vare';
    $('#iStedet').hidden = false; cfg.scanVent = 30; const paaVej = t.lookup('5701234567891'); await vent(5);
    tjek('mens den næste hentes, står intet »Sikker« fra den forrige', $('#personFarver').hidden === true && $('#personFarver').innerHTML === '' && $('#iStedet').hidden === true && $('#iStedet').innerHTML === '' && $('#historikListe').innerHTML === '', $('#personFarver').innerHTML);
    await paaVej; cfg.scanVent = 0; tjek('og så kommer den nyes', /Ikke sikker/.test($('#personFarver').innerHTML));
    cfg.udenNet = true; await t.lookup('5701234567892');
    tjek('uden net står den forriges svar der heller ikke', $('#personFarver').innerHTML === '' && $('#personFarver').hidden === true, $('#personFarver').innerHTML);
    cfg.udenNet = false;
    // Linjen siger det samme som fladen: spor er ikke »indeholder«, og spor er ikke et svar, der mangler.
    const A = (name, state, basis) => ({slug: name, name, state, basis, evidence: []});
    cfg.scan.allergens = [A('Æg', 'contains', 'text_match'), A('Soja', 'trace_risk', 'trace_statement'), A('Mælk', 'unknown', 'not_found_in_text')];
    cfg.scan.personer = [linje(0, '', 'unsafe', {problemer: ['Æg', 'Soja']}), linje(4, 'B', 'caution', {tjek: ['Soja', 'Mælk']})]; await t.lookup('5701234567890');
    const s2 = $('#personFarver').innerHTML;
    tjek('spor hedder spor', /Indeholder: Æg<br>Kan indeholde spor af: Soja/.test(s2) && /Spor eller usikkert: Soja<br>Mangler svar på: Mælk/.test(s2), s2);
    cfg.scan.allergens = []; cfg.scan.personer = [linje(0, '', 'safe'), linje(4, 'B<i>', 'unsafe', {problemer: ['Æg']})];
    // En allergi er slået til på en anden telefon, mens appen stod åben: svaret er for det gamle sæt og må ikke vises (0.73.0).
    cfg.scan.result = 'safe'; cfg.scan.personer = []; cfg.scan.nyt_saet = true;
    const gemte = [cfg.tjekker, cfg.profiler]; saet([barn, b], ['maelkeprotein', 'aeg', 'soja'], {maelkeprotein: 'spor_ok', aeg: 'strict', soja: 'strict'});
    const foerSaet = scanKald().length; await t.lookup('5701234567890');
    tjek('den spørger igen med den nye allergi', scanKald().length === foerSaet + 2 && /soja/.test(scanKald().at(-1)) && !/soja/.test(scanKald().at(-2)), scanKald().slice(-2).join(' '));
    tjek('og kører ikke i ring, når sættet er det samme', $('#slab').dataset.r === 'safe');
    cfg.profilerStatus = 500; await t.lookup('5701234567890');
    tjek('kan sættet ikke hentes, vises ingen farve', $('#slab').dataset.r === 'error' && !/Sikker/.test($('#shout').textContent), $('#slab').dataset.r);
    cfg.profilerStatus = 200; [cfg.tjekker, cfg.profiler] = gemte; cfg.scan.nyt_saet = false; cfg.scan.result = 'unsafe'; await t.refreshAuth(); await vent(5);
    cfg.scan.personer = [linje(0, '', 'safe'), linje(4, 'B<i>', 'unsafe', {problemer: ['Æg']})];
    // Listen er rettet på en anden telefon imens: det samlede svar er for det gamle sæt.
    cfg.scan.result = 'safe'; await t.lookup('5701234567890');
    tjek('aldrig stort grønt over en rød linje', $('#slab').dataset.r === 'unsafe' && $('#shout').textContent === 'Ikke sikker');
    cfg.scan.personer = []; await t.lookup('5701234567890');
    tjek('uden flere er der ingen linjer', $('#personFarver').hidden === true && $('#slab').dataset.r === 'safe');
    tjek('hjælperen kan ikke rette', $('#personBoks').hidden === false && $('#personNy').hidden === true && !/data-ret/.test($('#personListe').innerHTML));

    // En forælder, der kun tjekker for sig selv.
    cfg.me = {authenticated: true, name: 'Mor', role: 'admin'};
    saet([{...barn, valgt: false}, b], ['aeg'], {aeg: 'strict'});
    cfg.koe = [KOEVARE('5701234567890', {name: 'Kiks'})];
    await t.refreshAuth(); await vent(5);
    tjek('der tjekkes for det valgte', t.effektivAllergener().join() === 'aeg');
    t.paintPrefChips();
    tjek('men chipsene er stadig barnets', /data-slug="maelkeprotein" aria-pressed="true"/.test($('#prefChips').innerHTML) && /data-slug="aeg" aria-pressed="false"/.test($('#prefChips').innerHTML), $('#prefChips').innerHTML.slice(0, 300));
    faner.find(f => f.dataset.view === 'koe').click(); await vent(10);
    const foer = scanKald().length; await $('#koePakke').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(10);
    tjek('»Mangler svar« åbnes ikke for de forkerte allergener', scanKald().length === foer && /kun for B/.test($('#koeBesked').textContent), $('#koeBesked').textContent);

    // Tilføj en, og fejl siges.
    $('#personNy').onclick(); $('#personNavn').value = ' '; await $('#personGem').onclick();
    tjek('intet navn', $('#personErr').hidden === false && !(globalThis.__person || []).some(x => x[0] === 'POST'));
    $('#personNavn').value = 'C'; await $('#personGem').onclick(); tjek('ingen allergi', /mindst én allergi/.test($('#personErr').textContent));
    $('#personChips').querySelectorAll('.chip')[0].onclick();
    tjek('den nye persons liste har de samme farver og tegn som barnets', /data-taaler="nej"/.test($('#personChips').innerHTML) && /data-taaler="ja"/.test($('#personChips').innerHTML) && /✕/.test($('#personChips').innerHTML) && /✓/.test($('#personChips').innerHTML), $('#personChips').innerHTML.slice(0, 400));
    $('#personSpor').value = 'spor_nej'; $('#personDelt').checked = false;
    cfg.personerFejl = 500; await $('#personGem').onclick(); tjek('en fejl siges, og formularen står der endnu', /ikke gemt/.test($('#personErr').textContent) && $('#personForm').hidden === false);
    cfg.personerFejl = 0; await $('#personGem').onclick();
    const sendt = globalThis.__person.find(x => x[0] === 'POST');
    tjek('sendt med navn, allergi og spor', sendt[2].navn === 'C' && Object.values(sendt[2].allergener).join() === 'spor_nej' && sendt[2].delt === false, JSON.stringify(sendt));
    // Barnets liste rettes, mens der tjekkes for flere, og svaret udebliver.
    cfg.scan.personer = []; await t.lookup('5701234567890'); cfg.personerFejl = 500;
    await $('#prefChips').querySelectorAll('.chip').find(c => c.dataset.slug === 'aeg').onclick(); await vent(5);
    tjek('hellere intet svar end et for det gamle sæt', t.effektivAllergener().length === 0 && $('#verdict').hidden === true);
  },
  async intro(){
    const pop = {}; for(const n of ['intro', 'installPop']){ const e = $('#' + n); pop[n] = 0; e.open = false;
      e.showModal = () => { pop[n]++; e.open = true; }; e.close = () => { if(e.open){ e.open = false; e.onclose(); } }; }
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    navigator.userAgent = 'Android'; globalThis.onbeforeinstallprompt = null;
    cfg.me = {authenticated: true, name: 'Mor', role: 'admin'}; const t = await start();
    globalThis.__lyttere.beforeinstallprompt({preventDefault(){}, prompt: async () => {}});
    tjek('forældrene får den ikke af sig selv', pop.intro === 0 && pop.installPop === 1);
    localStorage.removeItem('allergiscan.install-nej'); $('#installPop').open = false;
    cfg.me = {authenticated: true, name: 'Hjælper', role: 'contributor'}; await t.refreshAuth();
    tjek('hjælperen får den første gang', pop.intro === 1 && /1 af 3/.test($('#introNr').textContent));
    tjek('alt andet end grøn er et nej', /Alt andet: Giv den ikke/.test($('#introTxt').innerHTML));
    $('#introNaeste').onclick(); $('#introNaeste').onclick(); tjek('et dobbelttryk springer ikke en skærm over', /2 af 3/.test($('#introNr').textContent)); tjek('næste', /Giv den ikke, før den er grøn/.test($('#introTxt').innerHTML) && $('#introTilbage').hidden === false);
    $('#intro').close(); tjek('lukket for tidligt huskes ikke som set', localStorage.getItem('allergiscan.intro-set') === null);
    await t.refreshAuth(); tjek('men den spærrer ikke for appen imens', pop.intro === 1);
    $('#introVis').onclick(); tjek('kan ses igen, forfra', pop.intro === 2 && /1 af 3/.test($('#introNr').textContent));
    await vent(520); $('#introNaeste').onclick(); await vent(520); $('#introNaeste').onclick(); await vent(520); tjek('sidste', $('#introNaeste').textContent === 'Forstået');
    $('#introNaeste').onclick(); tjek('så er den set', $('#intro').open === false && localStorage.getItem('allergiscan.intro-set') === '1');
  },
  async install_pop(){
    const pop = $('#installPop'); let vist = 0;
    pop.showModal = () => { vist++; pop.open = true; }; pop.close = () => { if(pop.open){ pop.open = false; pop.onclose(); } };
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    navigator.userAgent = 'Android'; globalThis.onbeforeinstallprompt = null; $('#vaelgPanel').hidden = true;
    localStorage.setItem('allergiscan.prefs.v2', JSON.stringify({allergens: ['aeg']}));
    let spurgt = 0; const kan = () => ({preventDefault(){}, prompt: async () => { spurgt++; }});
    cfg.me = {authenticated: false};
    const t = await start(), lyt = globalThis.__lyttere.beforeinstallprompt;
    lyt(kan()); tjek('ikke uden login', vist === 0);
    navigator.mediaDevices = {getUserMedia: async () => ({getTracks: () => [{stop(){}}]})}; $('#cam').play = async () => {};
    globalThis.BarcodeDetector = class { async detect(){ return []; } }; globalThis.requestAnimationFrame = f => setTimeout(f, 5);
    cfg.me = {authenticated: true, name: 'Mor', role: 'admin'}; $('#camBtn').onclick(); await vent(30);
    await t.refreshAuth(); tjek('ikke oven i skanneren', vist === 0 && $('#camBtn').textContent === 'Stop', $('#camBtn').textContent);
    $('#camBtn').onclick(); await vent(10);
    cfg.me = {authenticated: true, name: 'Mor', role: 'admin'}; await t.refreshAuth();
    tjek('kommer efter login', vist === 1, vist);
    await t.refreshAuth(); tjek('kun én gang', vist === 1);
    $('#installPopNej').onclick();
    const nej = JSON.parse(localStorage.getItem('allergiscan.install-nej'));
    tjek('et nej huskes i 14 dage', nej.antal === 1 && nej.til > Date.now() + 13 * 864e5);
    globalThis.__lyttere.appinstalled();
    tjek('er den lagt ind, spørges der ikke mere', JSON.parse(localStorage.getItem('allergiscan.install-nej')).antal >= 2);
    $('#installPopGo').onclick(); await vent(5); tjek('knappen åbner telefonens egen', spurgt <= 1);
  },
  async gentjek(){
    const A = '5700000000901', B = '5700000000902', G = [{id: 7, af: 'Dagpl<b>', tekst: 'mælk <i>', mig: false, at: '2026-12-31T12:00:00Z'}];
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}]; cfg.ocrTekst = 'Mel';
    const vare = m => ({found: true, result: 'safe', hos_jer: {tilfoejet: true, bekraeftet: true, at: '2026-12-30T12:00:00Z'}, product: {name: 'Kiks', ingredients_text: 'Mel'}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'free', basis: 'manual'}], gentjek: [], ...m});
    cfg.me = {authenticated: false}; cfg.scan = vare(); const t = await start(); await t.lookup(A);
    tjek('ikke uden login', $('#gentjekBoks').hidden === true);
    cfg.me = {authenticated: true, name: 'D', role: 'contributor'}; await t.refreshAuth(); await t.lookup(A);
    tjek('dagplejeren kan bede om det', $('#gentjekBoks').hidden === false && $('#gentjekGo').hidden === false && $('#gentjekForm').hidden === true);
    $('#gentjekGo').onclick(); $('#gentjekTekst').value = 'der står mælk'; cfg.gentjekFejl = 500; await $('#gentjekSend').onclick();
    tjek('en fejl siges, og teksten er der endnu', /ikke sendt/.test($('#gentjekErr').textContent) && $('#gentjekErr').hidden === false && $('#gentjekForm').hidden === false && $('#gentjekTekst').value === 'der står mælk');
    cfg.gentjekFejl = 0; await $('#gentjekSend').onclick();
    tjek('sendt: det siges, hvad hun skal gøre', /der står mælk/.test($('#gentjekSagt').innerHTML) && /Vent med at give den/.test($('#gentjekSagt').innerHTML) && /Træk det tilbage/.test($('#gentjekSagt').innerHTML) && $('#gentjekGo').hidden === true, $('#gentjekSagt').innerHTML);
    tjek('også på selve farven', /Nogen er uenig/.test($('#eyebrow').textContent), $('#eyebrow').textContent);
    await $('#gentjekLuk').onclick(); tjek('trukket tilbage: kortet er som før', !/uenig/.test($('#eyebrow').textContent) && $('#eyebrow').textContent !== '' && $('#gentjekSagt').hidden === true && $('#gentjekGo').hidden === false, $('#eyebrow').textContent);
    cfg.scan = vare({hos_jer: {tilfoejet: true, bekraeftet: false}, result: 'unverified'}); await t.lookup(B); tjek('ikke på en vare uden svar', $('#gentjekBoks').hidden === true);
    // Familien: øverst på listen, med navn og grund, og videre til den næste
    cfg.me = {authenticated: true, name: 'F', role: 'curator'}; cfg.koe = [KOEVARE(B, {name: 'Pasta', kan_goeres_nu: true, hylde_nr: 1}), KOEVARE(A, {name: 'Kiks', mangler: 'gentjek', svaret: true, kan_goeres_nu: true, gentjek: G, hylde_nr: 9})];
    await t.refreshAuth(); await vent(10); const h = $('#koeGentjek').innerHTML;
    tjek('i sin egen boks', $('#koeGentjekBoks').hidden === false && /Dagpl&lt;b&gt; beder om et gentjek/.test(h) && /mælk &lt;i&gt;/.test(h) && !new RegExp(A).test($('#koeKlar').innerHTML), h);
    cfg.scan = vare({gentjek: G}); await $('#koeGentjek').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(20);
    tjek('grunden står over svarene', $('#confirmPanel').hidden === false && $('#gentjekNote').hidden === false && /mælk &lt;i&gt;/.test($('#gentjekNoteTxt').innerHTML));
    cfg.gentjekFejl = 500; await $('#gentjekOk').onclick(); tjek('en fejl er ikke et ja', $('#confirmErr').hidden === false && $('#gentjekNote').hidden === false); cfg.gentjekFejl = 0;
    cfg.scan = vare({gentjek: []}); await $('#gentjekOk').onclick(); await vent(30);
    tjek('»Svaret er rigtigt« lukker det, hun så, og går videre', KALD.includes(`/api/products/${A}/gentjek?til=7`) && scanKald().at(-1).includes(B), scanKald().at(-1)); tjek('og intet svar er sendt', GEMT.length === 0);
    cfg.koe = [KOEVARE(A, {name: 'Kiks', mangler: 'gentjek', svaret: true, kan_goeres_nu: true, gentjek: G})]; await t.hentKoe(); cfg.scan = vare({gentjek: G}); await $('#koeGentjek').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(20);
    $('#confirmChips').dataset.state = '{"soja":"contains"}'; await $('#saveConfirm').onclick(); await vent(10); tjek('et nyt svar siger, hvad hun havde set', GEMT.at(-1)[1].gentjek === 7, JSON.stringify(GEMT.at(-1)));
  },

  // Hurtige tryk, et billede, der bliver færdigt imens, og den næste vare (fundet i gennemgangen)
  async gentjek_kun_det_sete(){ const A='5700000000901',B='5700000000902',C='5700000000903',G=n=>[{id:n,af:'D',tekst:'t'+n,mig:false,at:'2026-12-31T12:00:00Z'}]; cfg.profiler=[{id:1,allergens:[{slug:'soja',active:true,severity:'strict'}]}]; cfg.ocrTekst='Mel';
    const vare=m=>({found:true,result:'safe',hos_jer:{tilfoejet:true,bekraeftet:true,at:'2026-12-30T12:00:00Z'},product:{name:'Kiks',navn_er_vores:true,ingredients_text:'Mel'},fotos:FORSIDE,allergens:[{slug:'soja',name:'Soja',state:'free',basis:'manual'}],gentjek:[],...m});
    cfg.me={authenticated:true,name:'F',email:'f@x',role:'curator'}; const K=(e,n)=>KOEVARE(e,{name:'V'+n,mangler:'gentjek',svaret:true,kan_goeres_nu:true,gentjek:G(n)}); cfg.koe=[K(A,11),K(B,12),K(C,13)]; const F=globalThis.fetch; globalThis.fetch=(u,o)=>{ const m=String(u).match(/api\/scan\/(\d+)/); if(m) cfg.scan=vare({gentjek:G({[A]:11,[B]:12,[C]:13}[m[1]]||1)}); return F(u,o); };
    const t=await start(); await vent(10); document.querySelector('nav.tabs button[data-view="koe"]').click(); await vent(10); await $('#koeGentjek').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(20);
    const luk=()=>KALD.filter(u=>/gentjek\?til/.test(u)).map(u=>u.split('/')[3].slice(-1)+u.split('=')[1]); $('#gentjekOk').onclick(); await vent(60); $('#gentjekOk').onclick(); await vent(60); $('#gentjekOk').onclick(); await vent(60); tjek('Q1 tre hurtige tryk paa »Svaret er rigtigt«: kun den foerste vare lukkes',new Set(luk().map(x=>x[0])).size===1,luk().join());
    globalThis.fetch=F; cfg.koe=[]; cfg.me={authenticated:true,name:'D',email:'d@x',role:'contributor'}; await t.refreshAuth(); cfg.scan=vare(); await t.lookup(A); cfg.fotoForsinkelse=30; const p=$('#frontFile').onchange({target:{files:[{size:5}],value:''}}); $('#gentjekGo').onclick(); $('#gentjekTekst').value='der staar maelk'; await p; await vent(20); tjek('Q2 et billede bliver faerdigt, mens hun skriver: formularen staar der endnu',$('#gentjekForm').hidden===false,'formular '+!$('#gentjekForm').hidden); cfg.fotoForsinkelse=0;
    // den naeste vare
    await t.lookup(A); $('#gentjekGo').onclick(); await $('#gentjekSend').onclick(); const u1=$('#eyebrow').textContent; cfg.scan=vare(); await t.lookup(B); const u2=$('#eyebrow').textContent; cfg.scan=vare({result:'unsafe',gentjek:G(3)}); await t.lookup(C); const u3=$('#eyebrow').textContent; cfg.scan=vare({result:'unsafe'}); await t.lookup(A); tjek('Q3 »uenig« foelger ikke med',/uenig/.test(u1)&&!/uenig/.test(u2)&&/uenig/.test(u3)&&!/uenig/.test($('#eyebrow').textContent)&&$('#gentjekSagt').hidden===true,[u1,u2,u3,$('#eyebrow').textContent].join(' | '));
    // uden net lige efter
    cfg.kopi={hvem:'d@x',slugs:['soja'],spor:{soja:'strict'},varer:[{ean:A,navn:'Kiks',maerke:null,gruppe:'Brød',loes:false,status:'safe',stale:false,problemer:[],spor:[],gentjek:false}]}; await t.hentKopi(true); await vent(20); cfg.scan=vare(); await t.lookup(A); $('#gentjekGo').onclick(); cfg.kopi.varer[0].gentjek=true; await $('#gentjekSend').onclick(); await vent(30); cfg.udenNet=true; await t.lookup(A); await vent(5); tjek('Q4 uden signal lige efter: kortet siger stadig, at nogen er uenig',/uenig/.test($('#eyebrow').textContent),$('#slab').dataset.r+' '+$('#eyebrow').textContent); await t.lookup(B); tjek('Q4b og ikke paa en anden',!/uenig/.test($('#eyebrow').textContent),$('#eyebrow').textContent); },

  // Hylde for hylde, og »næste« følger det, der står på skærmen
  async koe_sortering(){
    cfg.me = {authenticated: true, name: 'F', role: 'curator'}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    const V = (n, name, gruppe, hylde_nr, m) => KOEVARE('570000000090' + n, {name, gruppe, hylde_nr, kan_goeres_nu: true, ...m});
    cfg.koe = [V(1, 'Spaghetti', 'Pasta og ris', 6), V(2, 'Ærtepostej', 'Pålæg', 2), V(3, 'Æble', 'Frugt og grønt', 12, {loes: true}), V(4, 'Bacon<b>', 'Pålæg', 2), V(5, 'Leverpostej', 'Pålæg', 2)];
    const t = await start(); await t.hentKoe(); const orden = () => [...$('#koeKlar').innerHTML.matchAll(/data-aabn="570000000090(\d)"/g)].map(m => m[1]).join(''), hoved = () => [...$('#koeKlar').innerHTML.matchAll(/<h4>(.*?)<\/h4>/g)].map(m => m[1]).join('|');
    tjek('hylde for hylde, og efter navn på hver', orden() === '45213', orden());
    tjek('med overskrifter, og det uden stregkode for sig', hoved() === 'Pålæg|Pasta og ris|Frugt og grønt uden stregkode', hoved());
    $('#koeSort').onchange({target: {value: 'nyeste'}}); tjek('nyeste først er serverens orden', orden() === '12345' && hoved() === '', orden());
    $('#koeSort').onchange({target: {value: 'navn'}}); tjek('efter navn', orden() === '45132' || orden() === '45123' , orden());
    tjek('valget huskes', lager.get('allergiscan.koe-sortering') === 'navn' && $('#koeSort').hidden === false && $('#koeSort').value === 'navn');
    $('#koeSort').onchange({target: {value: 'hylde'}});
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Mel'}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'not_found_in_text'}]};
    await $('#koeKlar').querySelectorAll('button[data-aabn]')[1].onclick(); await vent(10); $('#springOver').onclick(); await vent(10);
    tjek('»spring over« går til den næste på skærmen', scanKald().at(-1).includes('/5700000000902?'), scanKald().at(-1));
  },

  // Varer med et billede, ingen kan læse, står for sig og er ikke med i turen
  async koe_daarlige_billeder(){
    cfg.me = {authenticated: true, name: 'F', role: 'curator'}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    const D = {name: 'Glas', mangler: 'nyt_billede', deklaration_foto_at: '2026-12-31T08:00:00Z'};
    cfg.koe = [KOEVARE('5701', {name: 'Kiks', kan_goeres_nu: true}), KOEVARE('5702', {...D, billedfejl: 'ulaeseligt', svaret: true}), KOEVARE('5703', {...D, billedfejl: 'svaert'})];
    const t = await start(); await t.hentKoe(); const h = $('#koeBillede').innerHTML;
    tjek('i sin egen boks', $('#koeBilledeBoks').hidden === false && /5702/.test(h) && /5703/.test(h) && !/5701/.test(h), h);
    tjek('grunden siges', /Billedet kan ikke læses\. Varen er besvaret/.test(h) && /Billedet er svært at læse/.test(h), h);
    tjek('og der er en genvej øverst', $('#koeTilBillede').hidden === false && /^2 varer har/.test($('#koeTilBillede').textContent), $('#koeTilBillede').textContent);
    tjek('og ingen andre steder', !/570[23]/.test($('#koeKlar').innerHTML + $('#koePakke').innerHTML) && $('#koePakkeBoks').hidden === true);
  },

  // To billeder af én liste lige efter hinanden: det første nævner soja, og det må aldrig blive »fri«, før det er læst
  async to_billeder_i_traek(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'admin', kraev_forside: true}; cfg.brugere = []; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}];
    const NY = () => ({found: true, result: 'unverified', product: {name: 'Kiks', navn_er_vores: true, ingredients_text: null}, fotos: {}, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]});
    $('#sloeret').hidden = true;
    let blobVent = 0; const gl = document.createElement; document.createElement = t => t !== 'canvas' ? gl(t) : {getContext: () => ({drawImage(){}, getImageData(){ throw new Error('x'); }}), toBlob: ok => setTimeout(() => ok({size: 9e5}), blobVent)};
    globalThis.URL.createObjectURL = () => 'blob:x'; globalThis.URL.revokeObjectURL = () => {}; globalThis.Image = class { naturalWidth = 4000; naturalHeight = 3000; async decode(){} };
    // Serveren kan kun nævne et billede, der er nået frem
    const F = globalThis.fetch; let billeder = [], plan = [], id = 100;
    globalThis.fetch = async (u, o) => { u = String(u); let m;
      if(m = u.match(/products\/(\d+)\/foto\?slags=(\w+)/)){ const p = m[2] === 'front' ? {} : plan.shift() || {}, nr = ++id; await vent(p.vent || 0); if(p.net) throw new TypeError('net'); billeder.push({nr, ean: m[1], slags: m[2], tekst: p.tekst || 'Mel'});
        const nyt = s => billeder.filter(b => b.ean === m[1] && b.slags === s).map(b => ({id: b.nr, url: '/x', taget_at: '2026-12-31T10:00:00Z'})).at(-1), fotos = {}; for(const s of ['front', 'deklaration']) if(nyt(s)) fotos[s] = nyt(s); return svar({foto_id: nr, fotos}); }
      if(m = u.match(/products\/(\d+)\/foto\/deklaration\/(\d+)\/laes/)){ await vent(5); const b = billeder.find(x => x.nr == m[2]), andre = billeder.filter(x => x.ean === m[1] && x.slags === 'deklaration' && x !== b), h = /soja/.test(b.tekst);
        return svar({ok: true, text: b.tekst, raw: b.tekst, confidence: 97, engine: 'rapidocr', found_section: true, allergens: [{slug: 'soja', name: 'Soja', state: h ? 'contains' : 'unknown', evidence: []}], aeldre: andre.length ? {naevner: andre.some(x => /soja/.test(x.tekst)) ? ['soja'] : [], venter: 0, ulaeselige: 0} : undefined}); }
      return F(u, o); };
    const t = await start(); document.visibilityState = 'visible'; await vent(10);
    const gem = async () => { if(!$('#alleFri').disabled) $('#alleFri').onclick(); await vent(2); await $('#saveConfirm').onclick(); await vent(5); return GEMT.some(([, b]) => b.verdicts?.soja === 'free'); };
    const to = async (ean, p) => { GEMT.length = 0; plan = p; cfg.scan = NY(); await t.lookup(ean); const tag = i => $(i).onchange({target: {files: [{size: 5e6}], value: ''}}); tag('#ocrFile'); await vent(15); tag('#ocrFile'); await vent(40); tag('#frontFile'); await vent(30); };
    await to('5700000000901', [{tekst: 'Mel, soja'}, {tekst: 'Mel'}]);
    tjek('begge hurtige: det første fund gælder', !await gem() && /Soja/.test($('#ocrStatus').innerHTML + $('#confirmUafgjort').textContent), $('#ocrStatus').innerHTML);
    await to('5700000000902', [{tekst: 'Mel, soja', vent: 120}, {tekst: 'Mel'}]);
    tjek('det første er længe undervejs: ikke fri', !await gem(), JSON.stringify(GEMT)); await vent(150);
    tjek('og når det er fremme, nævnes det', !await gem() && /Soja/.test($('#ocrStatus').innerHTML + $('#confirmUafgjort').textContent), $('#ocrStatus').innerHTML);
    await to('5700000000903', [{tekst: 'Mel, soja', net: true}, {tekst: 'Mel'}]);
    tjek('det første kom ikke afsted: ikke fri', !await gem() && $('#alleFri').disabled === true, JSON.stringify(GEMT));
    // »Gem« lige efter billede to er valgt
    GEMT.length = 0; plan = [{tekst: 'Mel'}, {tekst: 'Mel, soja'}]; cfg.scan = {...NY(), fotos: FORSIDE}; billeder.push({nr: 1, ean: '5700000000904', slags: 'front', tekst: ''}); await t.lookup('5700000000904'); const dekl = () => $('#ocrFile').onchange({target: {files: [{size: 5e6}], value: ''}}); dekl(); await vent(40);
    blobVent = 60; const p = dekl(); await vent(5);
    tjek('midt i billedet: ikke fri', !await gem() && /billedet bliver læst/.test($('#confirmErr').textContent), JSON.stringify(GEMT)); await p; await vent(150);
    tjek('og billedet er sendt og læst', billeder.filter(b => b.ean === '5700000000904' && b.slags === 'deklaration').length === 2 && JSON.parse($('#confirmChips').dataset.state).soja === 'contains', $('#confirmChips').dataset.state);
  },

  // Et meget sløret billede: der spørges, FØR det sendes. Og intet andet stoppes
  async sloeret_billede(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}]; cfg.ocrTekst = 'Mel';
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: {}, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]};
    // Et billede af striber: `kant` er, hvor mange punkter en kant er smurt ud over
    let kant = 1, tom = false;
    const data = (W, H) => { const d = new Uint8ClampedArray(W * H * 4); for(let y = 0; y < H; y++) for(let x = 0; x < W; x++){ const f = ((x + y) % 40) / 40, t = kant === 1 ? +((x * 7 + y * 13) % 11 < 5) : Math.min(1, Math.max(0, (Math.abs(f - .5) - .25) * 40 / kant + .5)); d.fill(tom ? 200 : 40 + 180 * t, (y * W + x) * 4, (y * W + x) * 4 + 3); } return d; };
    const gl = document.createElement; document.createElement = t => { if(t !== 'canvas') return gl(t); const c = {width: 0, height: 0, getContext: () => ({drawImage(){}, getImageData: () => ({data: mal(c.width, c.height)})}), toBlob: ok => ok({size: 10, lille: true})}; return c; }; let mal = data;
    globalThis.URL.createObjectURL = () => 'blob:x'; globalThis.URL.revokeObjectURL = () => {}; globalThis.Image = class { naturalWidth = 1200; naturalHeight = 900; async decode(){} };
    const t = await start(), foto = () => KALD.filter(u => /\/foto\?slags/.test(u)).length, tag = async () => { await $('#ocrFile').onchange({target: {files: [{size: 5e6}], value: ''}}); await vent(10); };
    await t.lookup('5700000000901'); await tag();
    tjek('skarpt: sendes uden at spørge', foto() === 1 && $('#sloeret').hidden !== false && $('#fotoKvittering').hidden === true, [foto(), $('#sloeret').hidden, $('#fotoKvittering').hidden, $('#fotoKvittering').textContent].join('|'));
    kant = 18; await tag();
    tjek('sløret: der spørges, og intet er sendt', foto() === 1 && $('#sloeret').hidden === false);
    let aabnet = 0; $('#ocrFile').click = () => aabnet++; $('#sloeretNyt').onclick();
    tjek('»Tag et nyt« åbner kameraet i selve trykket, og billedet er der endnu', aabnet === 1 && $('#sloeret').hidden === false && foto() === 1);
    await tag(); await $('#sloeretBrug').onclick(); await vent(10);
    tjek('»Brug det alligevel« sender det', foto() === 2 && $('#sloeret').hidden === true);
    await tag(); await t.lookup('5700000000902');
    tjek('spørgsmålet følger ikke med til næste vare, og det siges, at det ikke er sendt', $('#sloeret').hidden === true && /slørede billede blev ikke sendt/.test($('#scanHint').textContent), $('#scanHint').textContent);
    tom = true; await tag();
    tjek('intet at måle på er ikke sløret', foto() === 3 && $('#sloeret').hidden === true);
    // Skarpt sted, sløret baggrund
    tom = false; mal = (W, H) => { kant = 1; const skarp = data(W, H); kant = 18; const uld = data(W, H); for(let y = 0; y < H / 2; y++) uld.set(skarp.subarray(y * W * 4, (y * W + (W >> 1)) * 4), y * W * 4); return uld; };
    await tag(); tjek('en sløret baggrund er i orden', foto() === 4 && $('#sloeret').hidden === true);
    // Helt ude af fokus: ingen kant at måle på, kun bløde pletter (et glas, taget for tæt på)
    mal = (W, H) => { const d = new Uint8ClampedArray(W * H * 4); for(let y = 0; y < H; y++) for(let x = 0; x < W; x++) d.fill(120 + 70 * Math.sin(x / 90) * Math.sin(y / 90), (y * W + x) * 4, (y * W + x) * 4 + 3); return d; };
    await tag(); tjek('helt ude af fokus: der spørges også', foto() === 4 && $('#sloeret').hidden === false);
    document.createElement = t => t !== 'canvas' ? gl(t) : {getContext: () => ({drawImage(){}, getImageData(){ throw new Error('x'); }}), toBlob: ok => ok({size: 10})};
    await tag(); tjek('fejler målingen, sendes det alligevel', foto() === 5);
  },

  // Hele listen må ikke hentes igen, hver gang en rød vare slås op i butikken
  async kopi_hentes_sjaeldent(){
    const l = lager_(), A = '5700000000901'; cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}];
    cfg.kopi = {hvem: 'f@example.dk', slugs: ['soja'], spor: {soja: 'strict'}, varer: [{ean: A, navn: 'A', maerke: null, gruppe: 'Brød', loes: false, status: 'safe', stale: false, problemer: [], spor: []}]};
    cfg.scan = {result: 'unsafe', product: {name: 'A'}, fotos: FORSIDE, allergens: [{slug: 'soja', name: 'Soja', state: 'contains', basis: 'manual'}]};
    const t = await start(), n = () => KALD.filter(u => u === '/api/kopi').length; await vent(40);
    for(let i = 0; i < 5; i++){ await t.lookup(A); await vent(5); }
    tjek('én gang ved start, ikke ved hvert opslag', n() === 1, n());
    l.fuld = true; for(let i = 0; i < 5; i++){ await t.lookup(A); await vent(10); }
    tjek('heller ikke, når telefonen er fuld', n() === 1, n());
  },

  // Det rigtige lager: et billede, der venter, overlever, at appen lukkes
  async venter_i_lageret(){
    const l = lager_(); cfg.me = {authenticated: true, name: 'D', email: 'd@example.dk', role: 'contributor'}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}];
    const t = await start(); await t.lookup('5700000000901'); cfg.fotoNet = true; await $('#ocrFile').onchange({target: {files: [{size: 5}], value: ''}}); await vent(20);
    tjek('det ligger i lageret', [...l.i('allergiscan-billeder').values()].length === 1 && /gemt på telefonen/.test($('#fotoKvittering').textContent), $('#fotoKvittering').textContent);
    cfg.fotoNet = false; await $('#ventSend').onclick(); await vent(20); tjek('og er væk, når det er sendt', l.i('allergiscan-billeder').size === 0);
  },

  // »Find vare« uden signal må ikke ligne listen med signal
  async liste_uden_signal(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}];
    cfg.kopi = {hvem: 'f@example.dk', slugs: ['soja'], spor: {soja: 'strict'}, varer: [{ean: '5700000000901', navn: 'Boller', maerke: null, gruppe: 'Brød', loes: false, status: 'safe', stale: false, problemer: [], spor: []}]};
    const t = await start(); await vent(20); cfg.udenNet = true;
    document.querySelector('nav.tabs button[data-view="filter"]').click(); await vent(20);
    tjek('det siges FØR rækkerne, og på hver af dem', /^Uden signal, hentet i dag/.test($('#sCount').textContent) && /ikke tjekket nu/.test($('#sHits').innerHTML) && !/bekræftet mod/.test($('#sHits').innerHTML) && /dot free net/.test($('#sHits').innerHTML), $('#sHits').innerHTML);
    t.soegState.fri.add('gluten'); await t.soeg(); await vent(10);
    tjek('et filter, der ikke kan virke, viser ikke en liste', $('#sHits').innerHTML === '' && /Skjul varer med/.test($('#sCount').textContent), $('#sCount').textContent);
    tjek('og kan fjernes igen', $('#sUdenKnap').hidden === false && /✕/.test($('#sUdenValgt').innerHTML), $('#sUdenValgt').innerHTML);
    $('#sUdenValgt').querySelectorAll('.chip')[0].onclick(); await vent(10);
    tjek('så er listen der, og knappen er væk', /Boller/.test($('#sHits').innerHTML) && $('#sUdenKnap').hidden === true && $('#sUdenValgt').innerHTML === '');
  },

  // Serveren svarer 500: det er ikke »logget ud«
  async fejl_er_ikke_logget_ud(){
    const mig = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'}; cfg.me = mig;
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}]}];
    cfg.kopi = {hvem: 'f@example.dk', slugs: ['soja'], spor: {soja: 'strict'}, varer: []};
    const t = await start(); await vent(20);
    cfg.meFn = () => svar({detail: 'x'}, false, 500); await t.refreshAuth(); await vent(10);
    tjek('hun er der stadig', t.USER?.email === mig.email && $('#udenNet').hidden === false);
    cfg.meFn = () => svar({authenticated: false}); await t.refreshAuth(); await vent(10);
    cfg.meFn = () => { throw new TypeError('net'); }; await t.refreshAuth(); await vent(10);
    tjek('men sagt af serveren er kopien væk', !t.USER && $('#udenNet').hidden === true);
  },

  // Åbnet uden signal: kopien gælder for den, der var logget ind, og kun for det, der tjekkes for
  async kopi_ved_opstart(){
    const mig = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'}; cfg.me = mig;
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}, {slug: 'fisk', active: true, severity: 'strict'}]}];
    cfg.kopi = {hvem: 'f@example.dk', slugs: ['soja', 'fisk'], spor: {soja: 'strict', fisk: 'strict'}, varer: [{ean: '5700000000901', navn: 'X', maerke: null, gruppe: 'Brød', loes: false, status: 'safe', stale: false, problemer: [], spor: []}]};
    const t = await start(); await vent(20);
    cfg.udenNet = true; await t.refreshAuth(); await vent(10);
    tjek('hun er der stadig, og det siges', t.USER?.email === 'f@example.dk' && $('#udenNet').hidden === false && /telefonen hentede i dag/.test($('#udenNet').innerHTML) && t.effektivAllergener().join() === 'soja,fisk', $('#udenNet').innerHTML);
    await t.lookup('5700000000901'); tjek('og kan slå op', $('#slab').dataset.r === 'net-safe');
    $('#confirmBtn').onclick(); tjek('men ikke svare', $('#confirmBtn').hidden === true && $('#confirmPanel').hidden === true);
    await $('#logoutGo').onclick(); tjek('log ud uden net siger, at det ikke skete', /ikke logget ud/.test($('#logoutHint').textContent) && !!t.USER);
    // En allergi er slået til siden: så siger kopien intet
    cfg.udenNet = false; cfg.kopi = null; cfg.profiler = [{id: 1, allergens: ['soja', 'fisk', 'gluten'].map(slug => ({slug, active: true, severity: 'strict'}))}]; await t.refreshAuth(); await vent(10);
    tjek('net igen: beskeden er væk', $('#udenNet').hidden === true);
    cfg.udenNet = true; await t.lookup('5700000000901'); tjek('et svar for færre allergier bruges ikke', $('#slab').dataset.r === 'net-ukendt', $('#slab').dataset.r);
    // En anden logger ind
    cfg.udenNet = false; cfg.me = {...mig, email: 'ny@example.dk'}; await t.refreshAuth(); await vent(10); cfg.udenNet = true; await t.refreshAuth(); await vent(10);
    tjek('den næste får ikke den forriges', !t.USER && $('#udenNet').hidden === true);
  },

  // Fra »Mangler svar« går det direkte til den næste. Og et tryk, der var til den forrige, rammer ikke den nye
  async direkte_til_naeste(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}]; cfg.gemtSvar = 'unsafe';
    const V = (ean, name, mere) => KOEVARE(ean, {name, kan_goeres_nu: true, ...mere}); cfg.koe = [V('5700000000901', 'A<i>'), V('5700000000902', 'B'), V('5700000000903', 'C', {kan_goeres_nu: false})];
    cfg.scan = {result: 'unverified', fotos: FORSIDE, product: {name: 'X<i>', navn_er_vores: true, ingredients_text: 'Mel, SOJAmel og vand'}, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'not_found_in_text'}]};
    cfg.tjek = () => [{slug: 'soja', name: 'Soja', state: 'contains', basis: 'text_match', evidence: [{pattern: 'soja', start: 5, end: 9, excerpt: 'mel, sojamel og vand'}]}];
    const t = await start(); document.querySelector('nav.tabs button[data-view="koe"]').click(); await vent(10); $('#koeKlar').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(700);
    tjek('ingredienserne står over svarene, og fundet er streget under det rigtige sted', $('#listeVis').hidden === false && /Mel, <mark class="contains"[^>]*>SOJA<\/mark>mel og vand/.test($('#listeTekst').innerHTML), $('#listeTekst').innerHTML);
    const svaret = () => GEMT.filter(([u]) => u.endsWith('/confirm')).map(([u]) => u.split('/')[3]);
    await $('#saveConfirm').onclick(); await vent(30);
    tjek('den næste er åben med det samme', $('#confirmPanel').hidden === false && scanKald().at(-1).includes('5700000000902') && $('#koeVidere').hidden === true, scanKald().at(-1));
    tjek('og den forriges farve siges', $('#forrigeVare').hidden === false && /X&lt;i&gt; er gemt/.test($('#forrigeVare').innerHTML) && /Den er rød/.test($('#forrigeVare').innerHTML), $('#forrigeVare').innerHTML);
    await $('#saveConfirm').onclick(); $('#alleFri').onclick(); $('#confirmChips').querySelectorAll('.chip')[1].onclick();
    tjek('et tryk til med det samme rammer ikke den nye', svaret().join() === '5700000000901' && JSON.parse($('#confirmChips').dataset.state).soja !== 'free', JSON.stringify(GEMT));
    await vent(850); await $('#saveConfirm').onclick(); await vent(30);
    tjek('en, der kræver pakken, åbner ikke af sig selv', svaret().join() === '5700000000901,5700000000902' && $('#koeVidere').hidden === false && $('#koeNaeste').hidden === false && /kræver pakken/.test($('#koeNaeste').textContent), svaret().join() + $('#koeNaeste').textContent);
  },

  // »Jeg er i tvivl«: et grønt svar, der trykkes væk, må ikke blive stående som grønt
  async fortryd_et_svar(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}, {slug: 'fisk', active: true}]}];
    cfg.scan = {result: 'safe', product: {name: 'X', navn_er_vores: false, ingredients_text: ''}, fotos: FORSIDE,
      allergens: ['soja', 'fisk'].map(slug => ({slug, name: slug, state: 'free', basis: 'manual'}))};
    const t = await start(); await t.lookup('5700000000901');
    tjek('rækkerne siger svaret med ord, og knappen er ikke et ja', /<b>Fri<\/b>/.test($('#rows').innerHTML) && $('#confirmBtn').textContent === 'Ret svaret' && $('#tegn').textContent === '✓', $('#rows').innerHTML);
    $('#confirmBtn').onclick(); await vent(10);
    $('#confirmChips').querySelectorAll('.chip').find(b => b.dataset.slug === 'soja' && b.dataset.svar === 'free').onclick();
    tjek('appen foreslår ikke det, hun lige har taget væk', JSON.parse($('#confirmChips').dataset.state).soja === null && t.forslagTil('soja', null) !== 'free');
    await $('#saveConfirm').onclick();
    tjek('første tryk siger, hvad der sker', GEMT.length === 0 && /taget tilbage/.test($('#confirmErr').textContent) && /ikke grøn mere/.test($('#confirmErr').textContent), $('#confirmErr').textContent);
    await $('#saveConfirm').onclick(); await vent(5);
    tjek('så sendes det', GEMT.length === 1 && GEMT[0][1].fortryd.join() === 'soja' && JSON.stringify(GEMT[0][1].stod) === '{"soja":"free","fisk":"free"}' && GEMT[0][1].verdicts.fisk === 'free' && !('soja' in GEMT[0][1].verdicts), JSON.stringify(GEMT));
    // Uden at noget er trykket væk, er der intet at spørge om
    GEMT.length = 0; await t.lookup('5700000000901'); $('#confirmBtn').onclick(); await vent(10); await $('#saveConfirm').onclick(); await vent(5);
    tjek('ellers gemmes der med ét tryk', GEMT.length === 1 && GEMT[0][1].fortryd.length === 0, JSON.stringify(GEMT) + $('#confirmErr').textContent);
  },

  // Et fejltryk må ikke gøre en vare med mælk grøn på alle telefoner
  async stop_med_at_tjekke(){
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'soja', active: false}]}];
    const t = await start(); await vent(5);
    const chip = slug => $('#prefChips').querySelectorAll('.chip').find(b => b.dataset.slug === slug);
    tjek('farverne: rød for det, barnet ikke tåler, grøn for resten', chip('maelkeprotein').dataset.taaler === 'nej' && chip('soja').dataset.taaler === 'ja' && $('#prefFarver').hidden === false && /✕<\/span> Mælk/.test($('#prefChips').innerHTML), $('#prefChips').innerHTML.slice(0, 300));
    await chip('maelkeprotein').onclick();
    tjek('ét tryk ændrer intet, men spørger', VALGT.length === 0 && $('#prefSpoerg').hidden === false && /mælk/.test($('#prefSpoergHvad').textContent) && /alle telefoner/.test($('#prefSpoergTekst').textContent), $('#prefSpoergHvad').textContent);
    $('#prefBehold').onclick();
    tjek('»Behold« lukker det', VALGT.length === 0 && $('#prefSpoerg').hidden === true && t.effektivAllergener().join() === 'maelkeprotein');
    await chip('maelkeprotein').onclick(); $('#prefStop').onclick(); await vent(10);
    tjek('et ja gør det', JSON.stringify(VALGT) === '[{"slug":"maelkeprotein","active":false}]' && t.effektivAllergener().length === 0, JSON.stringify(VALGT));
    VALGT.length = 0; $('#prefStop').onclick(); await vent(10);
    tjek('er den slået fra i forvejen, slår et ja den ikke til', VALGT.length === 0, JSON.stringify(VALGT));
    await chip('soja').onclick(); await vent(5);
    tjek('at slå til er stadig ét tryk', JSON.stringify(VALGT) === '[{"slug":"soja","active":true}]', JSON.stringify(VALGT));
    await chip('soja').onclick();
    tjek('næste gang spørges der igen', VALGT.length === 1 && $('#prefSpoerg').hidden === false);
  },

  // Gælder det også spor? Et valg for hver allergi, og aldrig et, serveren ikke har
  async spor_valg(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true, severity: 'strict'}, {slug: 'fisk', active: true, severity: 'spor_nej'},
      {slug: 'lupin', active: false, severity: 'strict'}]}];
    const t = await start(); await vent(5);
    const html = $('#sporListe').innerHTML, menuer = $('#sporListe').querySelectorAll('select');
    tjek('kun dem, der tjekkes for', $('#sporBoks').hidden === false && menuer.length === 2 && !/lupin/.test(html), html);
    tjek('det gemte valg står der', /value="spor_nej" selected/.test(html) && /value="strict" selected/.test(html), html);
    await t.lookup('5701234567890');
    menuer[1].value = 'spor_ok'; await menuer[1].onchange();
    tjek('valget sendes for netop den', JSON.stringify(VALGT) === '[{"slug":"soja","active":true,"severity":"spor_ok"}]', JSON.stringify(VALGT));
    tjek('dommen på skærmen er væk, for den er regnet ud fra det gamle', $('#verdict').hidden === true);
    tjek('det siges, hvad det betyder', /Soja: spor giver ingen advarsel/.test($('#sporHint').textContent), $('#sporHint').textContent);
    cfg.valgFejl = true; menuer[1].value = 'spor_nej'; await menuer[1].onchange();
    tjek('blev det ikke gemt, viser menuen det gamle', menuer[1].value === 'spor_ok' && /Prøv igen/.test($('#sporHint').textContent));
    cfg.valgFejl = false;
    // Den anden forælder ændrer det på sin telefon
    const foer = scanKald().length; await t.lookup('5701234567890');
    cfg.profiler = [{id: 1, allergens: cfg.profiler[0].allergens.map(a => ({...a, severity: 'spor_nej'}))}];
    await t.vaagnOp(); await vent(5);
    tjek('så slås varen op igen', scanKald().length === foer + 2);
    // Ordene på varen
    const a = {slug: 'soja', name: 'Soja', state: 'contains', basis: 'trace_statement'};
    cfg.scan = {result: 'unsafe', allergens: [a]}; await t.lookup('5701234567891');
    tjek('rød for spor siger ikke »indeholder«', $('#explain').textContent === 'Kan indeholde spor af: Soja.', $('#explain').textContent);
    cfg.scan = {result: 'unsafe', allergens: [a, {slug: 'fisk', name: 'Fisk', state: 'contains', basis: 'text_match'}]}; await t.lookup('5701234567891');
    tjek('og begge dele siges hver for sig', $('#explain').textContent === 'Indeholder: Fisk. Kan indeholde spor af: Soja.', $('#explain').textContent);
    cfg.scan = {result: 'safe', allergens: [{slug: 'soja', name: 'Soja', state: 'free', basis: 'manual', spor_ok: true}]}; await t.lookup('5701234567891');
    tjek('en grøn vare med spor siger det', /Kan indeholde spor af soja; familien har sagt/.test($('#explain').textContent), $('#explain').textContent);
    cfg.me = {authenticated: true, name: 'Dagplejer', role: 'contributor'}; await t.refreshAuth(); await vent(5);
    tjek('dagplejeren kan se det, men ikke ændre det', $('#sporBoks').hidden === false && /<select[^>]*disabled/.test($('#sporListe').innerHTML));
    cfg.me = {authenticated: false}; await t.refreshAuth(); await vent(5);
    tjek('uden login er det der ikke', $('#sporBoks').hidden === true && $('#sporListe').innerHTML === '');
  },

  // Logget ind med den midlertidige: kun ét at gøre
  async vaelg_sin_egen_kode(){
    cfg.me = {authenticated: false, skal_vaelge: true, name: 'Dagplejer'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start(); await vent(5);
    tjek('hun bliver ført derhen', $('#view-prefs').hidden === false && $('#vaelgKode').hidden === false && $('#loggedOut').hidden === true && t.USER === null);
    $('#vaelgKode1').value = 'fire gode lange ord'; $('#vaelgKode2').value = 'fire gode lange or';
    await $('#vaelgKodeGem').onclick();
    tjek('tastefejl fanges', KODER.length === 0 && /ikke ens/.test($('#vaelgKodeErr').textContent));
    $('#vaelgKode2').value = 'fire gode lange ord'; cfg.kodeFejl = 'Det er den midlertidige.'; await $('#vaelgKodeGem').onclick();
    tjek('serverens grund vises', /midlertidige/.test($('#vaelgKodeErr').textContent) && $('#vaelgKode1').value !== '');
    cfg.kodeFejl = null; await $('#vaelgKodeGem').onclick(); await vent(5);
    tjek('bagefter er hun inde', t.USER?.name === 'Dagplejer' && $('#vaelgKode').hidden === true && $('#view-scan').hidden === false && $('#vaelgKode1').value === '');
  },

  // Beskeder: hver telefon for sig, og aldrig »slået til«, hvis serveren ikke ved det
  async besked_paa_telefonen(){
    cfg.me = {authenticated: true, name: 'Dagplejer', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    tjek('en bidragyder ser det ikke', $('#beskedBoks').hidden === true);
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'}; await t.refreshAuth(); await vent(5);
    tjek('en browser uden siger det', $('#beskedBoks').hidden === false && /kan ikke vise/.test($('#beskedTekst').textContent) && $('#beskedKnapper').hidden === true, $('#beskedTekst').textContent);
    navigator.userAgent = 'iPhone'; await t.refreshAuth(); await vent(5);
    tjek('iPhone får at vide hvordan', /hjemmeskærmen/.test($('#beskedTekst').textContent), $('#beskedTekst').textContent);
    navigator.userAgent = '';
    let abon = null, afmeldt = 0;
    const reg = {pushManager: {getSubscription: async () => abon, subscribe: async () => abon = {endpoint: 'https://fcm.googleapis.com/x',
      toJSON: () => ({endpoint: 'https://fcm.googleapis.com/x', keys: {p256dh: 'p', auth: 'a'}}), unsubscribe: async () => { abon = null; afmeldt++; }}}};
    navigator.serviceWorker = {register: async () => reg, ready: Promise.resolve(reg), getRegistration: async () => reg};
    globalThis.PushManager = class {}; globalThis.Notification = {permission: 'default', requestPermission: async () => cfg.lov};
    await t.refreshAuth(); await vent(5);
    tjek('kan slås til', $('#beskedTil').hidden === false && $('#beskedFra').hidden === true);
    cfg.lov = 'default'; await $('#beskedTil').onclick();
    tjek('siges der ikke ja, sker der intet', abon === null);
    cfg.lov = 'granted'; cfg.beskedFejl = true; await $('#beskedTil').onclick();
    tjek('kender serveren den ikke, er den ikke slået til', abon === null && afmeldt === 1 && $('#beskedTil').hidden === false && /lykkedes ikke/.test($('#beskedTekst').textContent), $('#beskedTekst').textContent);
    cfg.beskedFejl = false; await $('#beskedTil').onclick();
    tjek('slået til', abon !== null && $('#beskedFra').hidden === false && /Slået til/.test($('#beskedTekst').textContent), $('#beskedTekst').textContent);
    await $('#beskedProev').onclick();
    tjek('en prøve kan sendes', /Prøven er sendt/.test($('#beskedTekst').textContent), $('#beskedTekst').textContent);
    // Logget ud alle steder og ind igen: telefonen husker sit ja, serveren ikke
    const meldt = () => KALD.filter(u => u === '/api/besked').length, foer = meldt();
    await t.refreshAuth(); await vent(5);
    tjek('meldes ikke igen uden grund', meldt() === foer);
    cfg.me = {authenticated: true, name: 'Den anden', email: 'b@example.dk', role: 'curator'}; await t.refreshAuth(); await vent(5);
    tjek('men når en anden er logget ind', meldt() === foer + 1 && $('#beskedFra').hidden === false);
    abon.options = {applicationServerKey: new Uint8Array([1, 2, 3]).buffer};
    cfg.me = {...cfg.me, email: 'c@example.dk'}; await t.refreshAuth(); await vent(5);
    tjek('har serveren en anden nøgle, er den slået fra', abon === null && $('#beskedTil').hidden === false);
    await $('#beskedTil').onclick();
    // Tilmeldingen er død hos beskedtjenesten: en ny laves uden at spørge, og kun én gang
    globalThis.Notification.permission = 'granted'; const ga = abon, af = afmeldt; cfg.beskedDoed = 1; cfg.me = {...cfg.me, email: 'g@example.dk'}; await t.refreshAuth(); await vent(5);
    tjek('en død tilmelding bliver fornyet', abon !== null && abon !== ga && afmeldt === af + 1 && $('#beskedFra').hidden === false && /Slået til/.test($('#beskedTekst').textContent), [afmeldt - af, $('#beskedTekst').textContent].join());
    cfg.beskedDoed = 9; cfg.me = {...cfg.me, email: 'h@example.dk'}; await t.refreshAuth(); await vent(5);
    tjek('kan den ikke fornyes, påstår den ikke at være slået til', abon === null && $('#beskedTil').hidden === false && cfg.beskedDoed === 7, cfg.beskedDoed);
    cfg.beskedDoed = 0; globalThis.Notification.permission = 'default'; await $('#beskedTil').onclick();
    // En app, der har ligget åben i timevis, melder sig igen
    const nu = Date.now, f2 = meldt(); await t.refreshAuth(); await vent(5); const f3 = meldt(); Date.now = () => nu() + 7 * 3600e3; await t.refreshAuth(); await vent(5); Date.now = nu;
    tjek('meldes igen efter nogle timer', f3 === f2 && meldt() === f2 + 1, [f2, f3, meldt()].join());
    await $('#logoutGo').onclick(); await vent(5);
    tjek('log ud slår den fra', abon === null && KALD.indexOf('/api/besked/fra') < KALD.lastIndexOf('/api/auth/logout') && KALD.includes('/api/besked/fra'));
    // Dagplejeren logger ind på en telefon, en forælder havde slået det til på
    abon = {endpoint: 'x', unsubscribe: async () => { abon = null; }};
    cfg.me = {authenticated: false}; await t.refreshAuth(); await vent(5);
    tjek('et udløbet login er ikke et nej', abon !== null);
    cfg.me = {authenticated: true, name: 'Dagplejer', email: 'd@example.dk', role: 'contributor'}; await t.refreshAuth(); await vent(5);
    tjek('men dagplejeren får ikke familiens beskeder', abon === null);
    // Beskedtjenesten hænger: man skal stadig kunne logge ud
    cfg.me = {authenticated: true, name: 'F', email: 'f@example.dk', role: 'curator'}; await t.refreshAuth(); await vent(5);
    cfg.lov = 'granted'; await $('#beskedTil').onclick(); abon.unsubscribe = () => new Promise(() => {});
    const ud = KALD.filter(u => u === '/api/auth/logout').length, fra = KALD.filter(u => u === '/api/besked/fra').length;
    await $('#logoutGo').onclick();
    tjek('og serveren får det at vide', KALD.filter(u => u === '/api/besked/fra').length === fra + 1);
    tjek('log ud venter ikke for evigt', KALD.filter(u => u === '/api/auth/logout').length === ud + 1);
    abon = null;
    tjek('tallet i bunden er alle varer', /23 varer/.test($('#attrib').textContent), $('#attrib').textContent);
    globalThis.Notification.permission = 'denied'; cfg.me = {authenticated: true, name: 'F', role: 'admin'}; await t.refreshAuth(); await vent(5);
    tjek('sagt nej: det siges, hvor det ændres', /telefonens indstillinger/.test($('#beskedTekst').textContent) && $('#beskedKnapper').hidden === true);
  },

  // Den åbne app, et udfald midt i fornyelsen og en server, der er ved at være optaget (fundet i gennemgangen)
  async besked_fornyes(){ let abon=null,nr=0,tilm=[],af=0; const svarP={}; const lav=()=>{const e='https://fcm.googleapis.com/'+(++nr); return {endpoint:e,toJSON:()=>({endpoint:e,keys:{p256dh:'p',auth:'a'}}),unsubscribe:async()=>{abon=null;af++;}};};
    const reg={pushManager:{getSubscription:async()=>abon,subscribe:async()=>abon??=lav()}}; globalThis.PushManager=class{}; globalThis.Notification={permission:'granted',requestPermission:async()=>'granted'}; Object.defineProperty(globalThis.navigator,'serviceWorker',{configurable:true,value:{getRegistration:async()=>reg,register:async()=>reg,ready:Promise.resolve(reg),addEventListener(){}}});
    cfg.me={authenticated:true,name:'F',email:'f@x',role:'curator'}; cfg.profiler=[{id:1,allergens:[{slug:'soja',active:true}]}]; const F=globalThis.fetch; let doed=new Set(),get='ok',post='ok'; globalThis.fetch=async(u,o)=>{ u=String(u); if(u==='/api/besked'){ if(o?.method==='POST'){ if(post==='net') throw new TypeError('net'); if(+post) return {ok:false,status:+post,json:async()=>({})}; const e=JSON.parse(o.body).adresse; tilm.push(e); return {ok:true,status:200,json:async()=>({ok:true,noegle:'BAAA',...(doed.has(e)?{doed:true}:{})})}; } if(get==='net') throw new TypeError('net'); return {ok:true,status:200,json:async()=>({noegle:'BAAA'})}; } return F(u,o); };
    abon=lav(); const t=await start(); await vent(20); const til=()=>!$('#beskedFra').hidden, nu=Date.now; tjek('P0 meldt ved start',til()&&tilm.length===1,tilm.join());
    $('#confirmPanel').hidden=true; Date.now=()=>nu()+7*3600e3; doed.add(abon.endpoint); await t.vaagnOp(); await vent(30); tjek('P1 appen vaagner efter 7 timer (ikke genindlaest): den doede bliver fornyet',tilm.length===3&&til(),tilm.join()+' '+til()); 
    const gen=async()=>{ cfg.me={...cfg.me,email:'x'+Math.random()}; await t.refreshAuth(); await vent(20); };
    abon=lav(); doed.add(abon.endpoint); get='net'; await gen(); get='ok'; await gen(); tjek('P2 nettet ryger midt i fornyelsen: naeste gang er den slaaet til igen',til()&&!!abon,'abon '+!!abon);
    abon=lav(); doed.add(abon.endpoint); let F3=globalThis.fetch,n=0; globalThis.fetch=async(u,o)=>String(u)==='/api/besked'&&o?.method==='POST'&&++n===2?{ok:false,status:503,json:async()=>({})}:F3(u,o); await gen(); globalThis.fetch=F3; await gen(); tjek('P3 serveren svarer 503 paa den nye: naeste gang er den slaaet til',til()&&!!abon,'abon '+!!abon);
    for(const st of ['429','401']){ if(!abon) abon=lav(); post=st; await gen(); post='ok'; tjek('P4 '+st+' paa en levende tilmelding slaar den ikke fra',!!abon); }
    if(!abon) abon=lav(); await gen(); const p=[]; doed.add(abon.endpoint); cfg.me={...cfg.me,email:'to'}; await Promise.all([t.refreshAuth(),t.refreshAuth()]); await vent(40); tjek('P5 to paa een gang: slaaet til med en levende, og ingen ring',til()&&abon&&!doed.has(abon.endpoint)&&tilm.at(-1)===abon.endpoint,tilm.slice(-5).join()+' nu '+abon?.endpoint); Date.now=nu; },

  // Log ud på alle enheder: siges, hvis det ikke skete
  async log_ud_alle_steder(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    const mig = () => KALD.filter(u => u === '/api/auth/me').length, foer = mig();
    await t.vaagnOp();
    tjek('at vågne fornyer loginet', mig() === foer + 1);
    cfg.logudFejl = true;
    await $('#logoutAlle').onclick();
    tjek('uden net siges det, at ingen er logget ud', /Ingen er logget ud/.test($('#logoutHint').textContent) && !!t.USER, $('#logoutHint').textContent);
    cfg.logudFejl = false;
    await $('#logoutAlle').onclick(); await vent(10);
    tjek('ellers er man logget ud', t.USER === null);
    tjek('uden en advarsel', !/IKKE logget ud/.test($('#loginErr').textContent), $('#loginErr').textContent);
    // Loginet her var allerede udløbet: så er den tabte telefon stadig inde
    await $('#logoutAlle').onclick(); await vent(10);
    tjek('var man allerede ude, siges det, at de andre ikke er', $('#loginErr').hidden === false && /IKKE logget ud/.test($('#loginErr').textContent), $('#loginErr').textContent);
  },

  // Hylderne i »Find vare«
  async hylder(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const V = (ean, navn, gruppe) => ({ean, navn, gruppe, maerke: null, status: 'safe', stale: false, problemer: [], spor: [], mini_url: null});
    const varer = [V('1', 'Boller', 'Brød'), V('2', 'Rugbrød', 'Brød'), V('3', 'Saft', 'Drikkevarer')];
    cfg.soeg = {antal: 3, vist: 3, varer, facetter: {status: {alle: 3, safe: 3}, gruppe: [{navn: 'Brød', antal: 2}, {navn: 'Drikkevarer', antal: 1}]}};
    const t = await start();
    $('#view-filter').hidden = false;
    const sidst = () => KALD.filter(u => u.startsWith('/api/soeg')).at(-1);
    await t.soeg();
    const h = () => $('#sHits').innerHTML;
    tjek('hver hylde har én overskrift', (h().match(/<h4>/g) || []).length === 2 && h().indexOf('Brød</h4>') < h().indexOf('Boller'), h());
    const vaelg = async navn => { $('#sHylde').onchange({target: {value: navn}}); await vent(5); };
    tjek('alle hylder står i menuen med antal', /Alle hylder<.*Brød \(2\)<.*Drikkevarer \(1\)</.test($('#sHylde').innerHTML) && $('#sHylde').hidden === false, $('#sHylde').innerHTML);
    await vaelg('Drikkevarer');
    tjek('et tryk viser kun den', /gruppe=Drikkevarer/.test(sidst()), sidst());
    tjek('uden overskrifter', !/<h4>/.test(h()));
    tjek('hylden står ved antallet', /på hylden »Drikkevarer«/.test($('#sCount').textContent), $('#sCount').textContent);
    cfg.soeg = {antal: 0, vist: 0, varer: [], facetter: {status: {alle: 0, safe: 0}, gruppe: [{navn: 'Brød', antal: 2}, {navn: 'Drikkevarer', antal: 0}]}};
    await t.soeg();
    tjek('en tom hylde siger, at det er hylden', /Ingen varer på hylden »Drikkevarer«/.test(h()), h());
    tjek('den valgte står i menuen', $('#sHylde').value === 'Drikkevarer', $('#sHylde').value);
    await vaelg('');
    tjek('»Alle hylder« slår den fra', !/gruppe=/.test(sidst()), sidst());
    await vaelg('Brød');
    $('#sQ').oninput({target: {value: 'saft'}}); await t.soeg();
    tjek('en ny søgning er på alle hylder', !/gruppe=/.test(sidst()) && /q=saft/.test(sidst()), sidst());
    tjek('og er ikke delt op', !/<h4>/.test(h()));
  },

  // Listen igennem på et langsomt net, med halve svar og fejl undervejs
  async koe_naeste_under_pres(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const [A, B, C, D] = [1, 2, 3, 4].map(n => '570000000090' + n);
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Mel'}, fotos: FORSIDE,
      allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'unknown', basis: 'not_found_in_text'}]};
    const fuld = () => [A, B, C, D].map((e, n) => KOEVARE(e, {kan_goeres_nu: true, name: 'ABCD'[n]}));
    cfg.koe = fuld(); cfg.scanFlytter = true;
    const t = await start();
    const paa = () => scanKald().at(-1)?.split('/')[3].split('?')[0];
    const aabn = async n => { faner.find(f => f.dataset.view === 'koe').click(); await vent(5);
      await $('#koeKlar').querySelectorAll('button[data-aabn]')[n].onclick(); await vent(10); };
    const svarFri = () => { $('#confirmChips').dataset.state = '{"maelkeprotein":"free"}'; };

    await aabn(0);
    const set = [paa()];
    while(!$('#springOver').hidden && set.length < 9){ $('#springOver').onclick(); await vent(10); set.push(paa()); }
    tjek('hver vare én gang, selv om serveren flytter rundt', set.join() === [A, B, C, D].join(), set.join());
    svarFri(); await $('#saveConfirm').onclick(); await vent(10);
    tjek('til sidst siges det, at der er sprunget over', $('#koeNaeste').hidden === true
      && /hele listen igennem.*3 varer mangler svar/.test($('#koeVidereTxt').innerHTML), $('#koeVidereTxt').innerHTML);

    // Et halvt svar
    cfg.koe = fuld().slice(0, 1); cfg.halvtSvar = true;
    await aabn(0); svarFri(); await $('#saveConfirm').onclick(); await vent(10);
    tjek('et halvt svar lyder ikke som færdig', /mangler stadig svar/.test($('#koeVidereTxt').innerHTML)
      && !/ikke flere/.test($('#koeVidereTxt').innerHTML), $('#koeVidereTxt').innerHTML);
    cfg.halvtSvar = false;

    // Listen kan ikke hentes: et helt svar må ikke kaldes halvt
    cfg.koe = fuld(); await aabn(0); svarFri(); cfg.koeStatus = 500;
    await $('#saveConfirm').onclick(); await vent(10);
    tjek('uden en ny liste siges kun, at den er gemt', $('#koeVidereTxt').innerHTML === '<b>X er gemt.</b>' && $('#koeVidere').hidden === false, $('#koeVidereTxt').innerHTML);
    cfg.koeStatus = 200;

    // Kvitteringen venter ikke på listen, og en scanning imens vinder
    cfg.koe = fuld(); await aabn(0); svarFri(); cfg.koeVent = 40;
    const gem = $('#saveConfirm').onclick(); await vent(10);
    tjek('kvitteringen står der med det samme', $('#koeVidere').hidden === false && $('#koeVidereTxt').innerHTML === '<b>X er gemt.</b>', $('#koeVidereTxt').innerHTML);
    await t.lookup(D); await gem; await vent(60);
    tjek('en scanning imens beholder skærmen', $('#koeVidere').hidden === true && $('#verdict').hidden === false);
    cfg.koeVent = 0;

    // En anden vare scannes, mens listens vare åbnes: den må ikke arve turen
    cfg.koe = fuld(); faner.find(f => f.dataset.view === 'koe').click(); await vent(5);
    cfg.scanVent = 20;
    const aabning = $('#koeKlar').querySelectorAll('button[data-aabn]')[0].onclick();
    await vent(5); const scan = t.lookup('5700000000999'); await Promise.all([aabning, scan]); await vent(30);
    tjek('panelet åbner ikke på den scannede vare', $('#confirmPanel').hidden === true);
    $('#confirmBtn').onclick();
    tjek('og den er ikke del af turen', $('#springOver').hidden === true);
    cfg.scanVent = 0;

    // Spring over kan ikke bruges, mens der gemmes; fejler det, får den rigtige vare det at vide
    cfg.koe = fuld(); await aabn(0); svarFri(); cfg.gemVent = 20; cfg.gemNetFejl = true;
    const g2 = $('#saveConfirm').onclick();
    tjek('spring over er låst imens', $('#springOver').disabled === true);
    await t.lookup(B); $('#confirmBtn').onclick(); await g2;
    tjek('B får ikke at vide, at det indtastede står der', $('#confirmErr').hidden === true, $('#confirmErr').textContent);
    tjek('men at A ikke blev gemt', $('#scanHint').textContent.includes(A) && /ikke gemt/.test($('#scanHint').textContent), $('#scanHint').textContent);
    tjek('og låsen er væk igen', $('#springOver').disabled === false);
    $('#koeVidere').hidden = false; cfg.me = {authenticated: false};
    await t.refreshAuth();
    tjek('logget ud: ingen varenavne bliver stående', $('#koeVidere').hidden === true);
  },

  // Bidragyderen får at vide, hvem der kan åbne døren — og en rigtig knap
  async soeg_bidragyder(){
    cfg.me = {authenticated: true, name: 'Dagplejer', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: ALLE.map(a => ({slug: a.slug, active: false}))}];
    const t = await start();
    await t.soeg();
    const h = $('#sHits').innerHTML;
    tjek('familien navngives', /familien/.test(h), h);
    tjek('knappen er .btn', /class="btn"/.test(h), h);
    tjek('knappen lover ikke et valg', /Se indstillinger/.test(h), h);
    tjek('»Skjul varer med« er skjult', $('#sUdenKnap').hidden === true && $('#sUdenBoks').hidden === true && $('#sUdenValgt').innerHTML === '');
    tjek('ingen søgning blev sendt', KALD.filter(u => u.startsWith('/api/soeg')).length === 0);
    tjek('overskriften er spørgsmålet', $('#sCount').textContent === t.SPOERGSMAALET);
  },

  // /api/allergens fejler: appen må hverken låse eller love et valg
  async ingen_allergenliste(){
    cfg.allergensOk = false;
    const t = await start();
    tjek('porten åbnede alligevel', t.AUTH_AFKLARET === true);
    tjek('spørgsmålet vises', $('#vaelgPanel').hidden === false);
    tjek('knappen siger genindlæs', $('#vaelgGo').textContent === 'Genindlæs siden', $('#vaelgGo').textContent);
    $('#vaelgGo').click();
    tjek('og gør det', HANDLINGER.includes('reload'), HANDLINGER.join(','));
    await t.lookup('5701234567890');     // må ikke hænge for evigt
    tjek('ingen vare blev slået op', scanKald().length === 0);
  },

  // 401 fra /api/profiles er ikke "ingen allergener slået til"
  async profiler_401(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'admin'};
    cfg.profilerStatus = 401;
    const t = await start();
    tjek('sættet er ukendt, ikke tomt', t.SERVER_ALLERGENS === null, JSON.stringify(t.SERVER_ALLERGENS));
    tjek('teksten peger på serveren', /serveren/.test($('#vaelgTekst').textContent), $('#vaelgTekst').textContent);
    tjek('knappen siger genindlæs', $('#vaelgGo').textContent === 'Genindlæs siden');
  },

  // »Mangler svar«: delt i to, og et tryk på Fjern spørger først
  async koe_listen(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    cfg.koe = [KOEVARE('5700000000901', {kan_goeres_nu: true, deklaration_foto_at: '2026-12-03T10:00:00Z',
                                         name: 'Kiks <b>x</b>'}),
               KOEVARE('5700000000902')];
    const t = await start();
    tjek('fanen er synlig', $('#koeFane').hidden === false);
    tjek('tallet står på fanen', $('#koeAntal').textContent === '2', $('#koeAntal').textContent);
    tjek('den fotograferede kan gøres nu', /901/.test($('#koeKlar').innerHTML) && !/902/.test($('#koeKlar').innerHTML));
    tjek('den anden kræver pakken', /902/.test($('#koePakke').innerHTML) && !/901/.test($('#koePakke').innerHTML));
    tjek('navnet er escapet', !/<b>x<\/b>/.test($('#koeKlar').innerHTML), $('#koeKlar').innerHTML);
    tjek('ingen dom i listen', !/class="dot|Sikker/.test($('#koeKlar').innerHTML + $('#koePakke').innerHTML));

    const fjern = () => KALD.filter(u => u.endsWith('/fjern'));
    $('#koePakke').querySelectorAll('button[data-fjern]')[0].click();
    tjek('ét tryk fjerner intet', fjern().length === 0);
    $('#koePakke').querySelectorAll('button[data-nej]')[0].click();
    tjek('Fortryd fjerner intet', fjern().length === 0 && /data-fjern/.test($('#koePakke').innerHTML));
    $('#koePakke').querySelectorAll('button[data-fjern]')[0].click();
    $('#koePakke').querySelectorAll('button[data-ja]')[0].click();
    await vent(5);
    tjek('Ja fjerner netop den vare', fjern().join() === '/api/queue/5700000000902/fjern', fjern().join());
    tjek('listen er opdateret', $('#koeAntal').textContent === '1' && $('#koePakkeBoks').hidden === true);

    $('#koeKlar').querySelectorAll('button[data-aabn]')[0].click();
    await vent(5);
    tjek('Åbn slår varen op', scanKald().some(u => u.includes('5700000000901')), scanKald().join());
  },

  // En fejl må ikke læses som »alt er klaret«
  async koe_fjernede_siges(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    tjek('intet fjernet: intet siges', $('#koeFjernet').hidden === true);
    cfg.fjernet = 7; await t.hentKoe();
    tjek('syv skjulte varer nævnes', $('#koeFjernet').hidden === false && /^7 varer/.test($('#koeFjernetTxt').textContent), $('#koeFjernetTxt').textContent);
    await $('#koeGendan').onclick();
    tjek('og kan vises igen', /977/.test($('#koePakke').innerHTML) && $('#koeFjernet').hidden === true, $('#koePakke').innerHTML);
  },
  async koe_fejl(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    cfg.koeStatus = 0;
    const t = await start();
    tjek('uden net siges det', /Ingen forbindelse/.test($('#koeBesked').textContent), $('#koeBesked').textContent);
    cfg.koeStatus = 500;
    await t.hentKoe();
    tjek('en serverfejl siges', /kunne ikke hentes/.test($('#koeBesked').textContent), $('#koeBesked').textContent);
    cfg.koeStatus = 403; cfg.me = {...cfg.me, mangler_telefonlogin: true}; await t.refreshAuth(); await t.hentKoe();
    tjek('mangler telefonens login, siges det, og ikke »prøv igen«', /Slå telefonens login til/.test($('#koeBesked').textContent) && !/Prøv igen/.test($('#koeBesked').textContent), $('#koeBesked').textContent);
    cfg.me = {...cfg.me, mangler_telefonlogin: false}; await t.refreshAuth(); await t.hentKoe();
    tjek('ellers ikke', /kunne ikke hentes/.test($('#koeBesked').textContent), $('#koeBesked').textContent);
    cfg.koeStatus = 200;
    await t.hentKoe();
    tjek('kun et rigtigt tomt svar siger tomt', /Listen er tom/.test($('#koeBesked').textContent));
    cfg.koe = [KOEVARE('5700000000903')];
    await t.hentKoe();
    cfg.koeStatus = 0;
    await t.hentKoe();
    tjek('man kan prøve igen', $('#koeIgen').hidden === false);
    tjek('rækkerne overlever et udfald', /903/.test($('#koePakke').innerHTML));
    cfg.netDoerEfterFjern = true;
    $('#koePakke').querySelectorAll('button[data-fjern]')[0].click();
    $('#koePakke').querySelectorAll('button[data-ja]')[0].click();
    await vent(5);
    tjek('en fjernet række er væk, selv om genhentningen svigter', $('#koePakke').innerHTML === '');
  },

  // Familiens liste må ikke blive stående på en delt telefon
  async koe_logud(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    cfg.koe = [KOEVARE('5700000000904')];
    const t = await start();
    faner.find(f => f.dataset.view === 'koe').click();
    tjek('listen er åben', $('#view-koe').hidden === false);
    cfg.me = {authenticated: false};
    await t.refreshAuth();
    tjek('fanen er væk', $('#koeFane').hidden === true);
    tjek('rækkerne er væk', $('#koePakke').innerHTML === '', $('#koePakke').innerHTML);
    tjek('hun står på Scan', $('#view-koe').hidden === true && $('#view-scan').hidden === false);
    globalThis.__lyttere.popstate({state: {view: 'koe'}});
    tjek('tilbageknappen åbner den ikke igen', $('#view-koe').hidden === true);
  },

  // Fra listen til varen til billedet: »tilbage« går ét skridt ad gangen
  async tilbage_fra_et_billede(){
    cfg.me = {authenticated: true, name: 'F', role: 'curator'}; cfg.profiler = [{id: 1, allergens: [{slug: 'soja', active: true}]}]; cfg.ocrTekst = 'Mel';
    const D = {id: 3, url: '/dekl', taget_at: '2026-12-01T10:00:00Z'};
    cfg.koe = [KOEVARE('5700000000901', {name: 'Kiks', kan_goeres_nu: true})];
    cfg.scan = {found: true, result: 'unverified', product: {name: 'Kiks', navn_er_vores: true, ingredients_text: null}, fotos: {...FORSIDE, deklaration: D}, allergens: [{slug: 'soja', name: 'Soja', state: 'unknown', basis: 'no_text'}]};
    const t = await start(); faner.find(f => f.dataset.view === 'koe').click(); await vent(10);
    await $('#koeKlar').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(20);
    $('#confirmPanel').hidden = false; $('#declEdit').value = 'halvt skrevet';
    const H = () => globalThis.__historik.length, paaVaren = () => $('#view-scan').hidden === false && $('#view-koe').hidden === true && $('#declEdit').value === 'halvt skrevet', n = H();
    $('#seFotoLink').onclick(); tjek('billedet er fremme', $('#lup').hidden === false && H() === n + 1);
    history.back(); await vent(10); tjek('tilbage lukker kun billedet', $('#lup').hidden === true && paaVaren() && H() === n, H());
    $('#seFotoLink').onclick(); $('#lupLuk').onclick(); $('#lupLuk').onclick(); await vent(15);
    tjek('»Luk«, også to gange, efterlader intet', $('#lup').hidden === true && paaVaren() && H() === n, H());
    globalThis.scrollY = 0; let set = 0; $('#view-koe button[data-aabn="5700000000901"]').scrollIntoView = () => set++;
    history.back(); await vent(10); tjek('næste tilbage går til listen, og hen til varen', $('#view-koe').hidden === false && set === 2, set);
    // Har hun selv rullet, mens listen blev hentet, bliver hun, hvor hun er
    $('#view-koe button[data-aabn="5700000000901"]').scrollIntoView = () => { set++; queueMicrotask(() => { globalThis.scrollY = 400; }); };
    history.pushState({view: 'scan'}, ''); globalThis.__lyttere.popstate({state: {view: 'scan'}}); set = 0; history.back(); await vent(15);
    tjek('hendes egen rulning vinder', set === 1, set); globalThis.scrollY = 0;
  },

  async koe_bidragyder(){
    cfg.me = {authenticated: true, name: 'Dagplejer', role: 'contributor'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    await t.lookup('5701234567890');
    tjek('fanen er skjult', $('#koeFane').hidden === true);
    tjek('køen blev aldrig hentet', !KALD.includes('/api/queue'), KALD.join(' '));
  },

  // Et billede af A må aldrig ende på B — så kunne B blive grøn på A's etiket
  async foto_paa_rette_vare(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}};
    cfg.ocrForsinkelse = 40; cfg.ocrTekst = 'A-TEKST';
    const t = await start();
    const A = '5700000000901', B = '5700000000902';
    const fotograferer = () => $('#ocrFile').onchange({target: {files: [{}], value: ''}});

    await t.lookup(A);
    let laeser = fotograferer();
    await t.lookup(B);
    $('#confirmBtn').onclick();             // B's bekræftelse står nu åben
    $('#declEdit').value = 'B-TEKST';
    await laeser;
    const uploads = () => KALD.filter(u => /\/foto\?slags=/.test(u));
    tjek('billedet blev på A', uploads().every(u => u.includes(A)) && uploads().length === 1, uploads().join());
    tjek("A's tekst skrev ikke i B", $('#declEdit').value === 'B-TEKST', $('#declEdit').value);

    laeser = fotograferer();                // samme vare, men lukket og åbnet igen
    $('#confirmBtn').onclick();
    $('#declEdit').value = 'TASTET';
    await laeser;
    tjek('en gammel læsning overskriver ikke det tastede', $('#declEdit').value === 'TASTET', $('#declEdit').value);

    await fotograferer();
    tjek('den normale vej virker stadig', $('#declEdit').value === 'A-TEKST', $('#declEdit').value);

    tjek('»Vis hele teksten« tilbydes', $('#visHele').hidden === false);

    // »Vis hele teksten« må ikke hente forrige vares etiket ind i den næste
    await t.lookup(B);
    $('#confirmBtn').onclick();
    tjek('knappen er væk på en ny vare', $('#visHele').hidden === true && $('#tekstVaerktoej').hidden === true);
    $('#visHele').onclick();
    tjek("og A's tekst er glemt", $('#declEdit').value === '', $('#declEdit').value);
    await t.lookup(A);

    cfg.ocrNetFejl = true;
    await fotograferer();
    tjek('uden net siges det', /Ingen forbindelse/.test($('#ocrStatus').textContent), $('#ocrStatus').textContent);
  },

  // Samme billede må ikke sendes to gange over butikssignal
  async foto_sendes_een_gang(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}};
    cfg.ocrTekst = 'TEKST';
    const t = await start(), A = '5700000000901';
    const fotograferer = () => $('#ocrFile').onchange({target: {files: [{}], value: ''}});
    await t.lookup(A);
    await fotograferer();
    tjek('læser den gemte kopi', KALD.includes(`/api/products/${A}/foto/deklaration/77/laes`), KALD.join(' '));
    tjek('sender ikke billedet igen', !KALD.includes('/api/ocr'));
    tjek('teksten er der', $('#declEdit').value === 'TEKST');

    cfg.fotoStatus = 500;
    await fotograferer();
    tjek('kunne det ikke gemmes, læses det alligevel', KALD.includes('/api/ocr') && $('#declEdit').value === 'TEKST');
    tjek('og det siges', /ikke gemmes/.test($('#scanHint').textContent), $('#scanHint').textContent);

    cfg.fotoStatus = 401;
    const foer = KALD.filter(u => u === '/api/ocr').length;
    await fotograferer();
    tjek('logget ud: intet nyt forsøg', KALD.filter(u => u === '/api/ocr').length === foer);
    tjek('logget ud: det siges', /logget ud/.test($('#ocrStatus').textContent), $('#ocrStatus').textContent);
  },

  // Ukendt vare: knapperne skal være der, og intet må være forudfyldt som fri
  async ukendt_vare_bekraeftes(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'aeg', active: true}]}];
    cfg.scan = {found: false, result: 'unknown', product: undefined, allergens: []};
    const t = await start();
    await t.lookup('5700000000901');
    $('#confirmBtn').onclick();
    const st = () => JSON.parse($('#confirmChips').dataset.state);
    tjek('begge allergener står der, uafgjort', JSON.stringify(st()) === '{"maelkeprotein":null,"aeg":null}', $('#confirmChips').dataset.state);
    tjek('siger ikke, at alt er afgjort', !/er afgjort\.$/.test($('#confirmUafgjort').textContent), $('#confirmUafgjort').textContent);
    $('#declEdit').value = 'Majs, vand';
    await $('#saveConfirm').onclick();
    tjek('uden navn gemmes intet, og det siges', GEMT.length === 0 && /Skriv varens navn/.test($('#confirmErr').textContent), $('#confirmErr').textContent);
    $('#confirmNavn').value = 'Majs';
    cfg.gemNetFejl = true;
    await $('#saveConfirm').onclick();
    tjek('uden net siges det', $('#confirmErr').hidden === false && /Intet svar/.test($('#confirmErr').textContent), $('#confirmErr').textContent);
    tjek('det indtastede står der', $('#declEdit').value === 'Majs, vand' && $('#confirmPanel').hidden === false);
    tjek('man kan prøve igen', $('#saveConfirm').disabled === false);
    cfg.gemNetFejl = false;
    await $('#saveConfirm').onclick();
    tjek('uafgjorte sendes ikke som fri', GEMT.length === 2 && GEMT[0][1].name === 'Majs' && Object.keys(GEMT[1][1].verdicts).length === 0, JSON.stringify(GEMT));
  },

  // Listen igennem: næste, spring over, navne — og aldrig en forkert vare
  async koe_naeste_og_navne(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const [A, B, C, D, E, F] = [1, 2, 3, 4, 5, 6].map(n => '570000000090' + n);
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Mel'}, fotos: FORSIDE,
      allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'unknown', basis: 'not_found_in_text'}]};
    cfg.koe = [KOEVARE(D, {name: 'Pakke'}), KOEVARE(A, {kan_goeres_nu: true, name: 'A'}),
      KOEVARE(B, {kan_goeres_nu: true, name: 'B<i>'}), KOEVARE(C, {kan_goeres_nu: true, name: 'C'}),
      KOEVARE(E, {mangler: 'navn', tilfoejet: true, tekst: 'Majs', mini_url: `/api/products/${E}/foto/front/7?mini=1`}),
      KOEVARE(F, {name: 'Fremmed', tilfoejet: false})];
    const t = await start();
    tjek('fremmede opslag tæller ikke med', $('#koeAntal').textContent === '5', $('#koeAntal').textContent);
    tjek('og står for sig', /906/.test($('#koeSlaaetOp').innerHTML) && !/906/.test($('#koePakke').innerHTML));
    tjek('navnløse står kun ét sted', /905/.test($('#koeNavn').innerHTML) && !/905/.test($('#koePakke').innerHTML + $('#koeKlar').innerHTML));
    const paa = () => scanKald().at(-1)?.split('/')[3].split('?')[0];
    const koeFane = async () => { faner.find(f => f.dataset.view === 'koe').click(); await vent(5); };
    const aabn = async (ul, n = 0) => { await koeFane(); await $(ul).querySelectorAll('button[data-aabn]')[n].onclick(); await vent(10); };

    await aabn('#koeKlar', 1);
    tjek('B er åben', paa() === B && $('#confirmPanel').hidden === false && $('#springOver').hidden === false, paa());
    $('#confirmChips').dataset.state = '{"maelkeprotein":"free"}';
    await $('#saveConfirm').onclick(); await vent(10);
    tjek('B blev gemt', GEMT.length === 1 && GEMT[0][0].includes(B), JSON.stringify(GEMT));
    tjek('C er åben med det samme', paa() === C && $('#koeVidere').hidden === true && $('#confirmPanel').hidden === false, paa());
    tjek('intet er arvet fra B', JSON.parse($('#confirmChips').dataset.state).maelkeprotein === null, $('#confirmChips').dataset.state);
    $('#springOver').onclick(); await vent(10);
    tjek('spring over gemmer intet', GEMT.length === 1 && paa() === D, paa());
    tjek('der er ikke mere at springe til', $('#springOver').hidden === true || $('#confirmPanel').hidden === true);
    $('#koeVidere').hidden = false;
    await t.lookup(A);
    tjek('en almindelig scanning fjerner »næste«', $('#koeVidere').hidden === true);
    $('#confirmBtn').onclick();
    tjek('og har ingen »spring over«', $('#springOver').hidden === true);

    // Listen er tom bagefter
    cfg.koe = [KOEVARE(A, {kan_goeres_nu: true, name: '<i>A'})];
    await aabn('#koeKlar');
    $('#confirmChips').dataset.state = '{"maelkeprotein":"free"}';
    await $('#saveConfirm').onclick(); await vent(10);
    tjek('den sidste siger det', $('#koeNaeste').hidden === true && /ikke flere varer/.test($('#koeVidereTxt').innerHTML), $('#koeVidereTxt').innerHTML);
    tjek('navnet er escapet', !/<i>/.test($('#koeVidereTxt').innerHTML), $('#koeVidereTxt').innerHTML);

    // Navne på selve listen
    cfg.koe = [KOEVARE(E, {mangler: 'navn', tilfoejet: true, tekst: 'Majs', mini_url: `/api/products/${E}/foto/front/7?mini=1`})];
    cfg.forslag = ['plante', 'margarine']; GEMT.length = 0;
    await koeFane(); await vent(10);
    const ord = $('#ord-' + E).querySelectorAll('button[data-ord]');
    tjek('ordene fra forsiden kan trykkes', ord.length === 2, $('#ord-' + E).innerHTML);
    tjek('men står ikke i feltet af sig selv', $('#navn-' + E).value === '');
    ord[0].onclick(); ord[1].onclick();
    tjek('og bliver til et navn', $('#navn-' + E).value === 'Plante margarine', $('#navn-' + E).value);
    await t.hentKoe();
    tjek('det skrevne overlever en genhentning', /value="Plante margarine"/.test($('#koeNavn').innerHTML), $('#koeNavn').innerHTML);
    await $('#koeNavn').querySelectorAll('button[data-navngiv]')[0].onclick(); await vent(5);
    tjek('kun navnet gemmes', GEMT.length === 1 && GEMT[0][0].endsWith('/navn') && GEMT[0][1].name === 'Plante margarine', JSON.stringify(GEMT));
    tjek('og det kvitteres', /Plante margarine er gemt/.test($('#koeBesked').textContent), $('#koeBesked').textContent);
  },

  // Gemt billede læses af sig selv, men skriver aldrig over et menneske
  async gemt_foto_laeses(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const foto = {deklaration: {id: 9, url: '/x', taget_at: '2026-12-03T10:00:00Z'}};
    const raekke = [{slug: 'maelkeprotein', name: 'Mælk', state: 'unknown', basis: 'no_text'}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: foto, allergens: raekke};
    cfg.ocrTekst = 'LÆST'; cfg.ocrForsinkelse = 15;
    const A = '5700000000901', B = '5700000000902', laes = () => KALD.filter(u => u.endsWith('/laes'));
    cfg.koe = [KOEVARE(A, {kan_goeres_nu: true, name: 'X', mangler: 'ingrediensliste'}), KOEVARE(B)];
    const t = await start();
    await t.lookup(A);
    $('#confirmBtn').onclick(); await vent(40);
    tjek('læser det gemte billede', laes()[0] === `/api/products/${A}/foto/deklaration/9/laes` && $('#declEdit').value === 'LÆST', $('#declEdit').value);
    tjek('mælk er ikke forudfyldt som fri', JSON.parse($('#confirmChips').dataset.state).maelkeprotein === null);

    $('#confirmBtn').onclick(); $('#declEdit').value = 'TASTET'; await vent(40);
    tjek('overskriver ikke det tastede', $('#declEdit').value === 'TASTET' && /stod i forvejen/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    const fund = s => [{slug: 'maelkeprotein', name: 'Mælk', state: s, basis: 'text_match', evidence: []}];
    const chip = () => JSON.parse($('#confirmChips').dataset.state).maelkeprotein;
    cfg.ocrFund = fund('contains');
    $('#confirmBtn').onclick(); $('#alleFri').onclick();
    tjek('samleknappen virker ikke, mens der læses', $('#alleFri').disabled === true && chip() === null, chip());
    $('#confirmChips').dataset.state = '{"maelkeprotein":"free"}'; await vent(40);
    tjek('et fund slår et for tidligt »fri«', chip() === 'contains' && $('#ocrStatus').hidden === false && /Efterse på pakken.*Mælk/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    // rød fra Open Food Facts, og læsningen taber ordet
    cfg.ocrFund = fund('unknown');
    cfg.scan.allergens = [{slug: 'maelkeprotein', name: 'Mælk', state: 'contains', basis: 'off_allergen_tag'}];
    await t.lookup(A); $('#confirmBtn').onclick(); await vent(40);
    tjek('en læsning fjerner aldrig »indeholder«', chip() === 'contains', chip());
    await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(40);
    tjek('heller ikke et nyt billede', chip() === 'contains', chip());
    tjek('billedets dato siges', (await t.lookup(A), $('#confirmBtn').onclick(), await vent(40), /Læst fra billedet fra/.test($('#ocrStatus').innerHTML)), $('#ocrStatus').innerHTML);
    // nævnt på pakken, men uden for det udklippede: siges for sig og sætter ingen knap
    cfg.scan.allergens = raekke;
    cfg.ocrFund = [{slug: 'maelkeprotein', name: 'Mælk', state: 'unknown', basis: 'not_found_in_text', evidence: [], uden_for: 'nyd kiksene med ost eller'},
                   {slug: 'gluten', name: 'Gluten', state: 'unknown', basis: 'not_found_in_text', evidence: [], uden_for: 'på dit rugbrød'}];
    await t.lookup(A); $('#confirmBtn').onclick(); await vent(40);
    tjek('uden for listen siges for sig', /Nævnt andre steder på pakken:<\/b> Mælk \(«nyd kiksene med ost eller»\)/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    tjek('og påstår ikke, at intet blev fundet', !/fandt ingen af dine allergener —/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    tjek('kun de valgte allergener', !/Gluten/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    tjek('og sætter ingen knap', chip() === null, chip());
    cfg.ocrFund = null; cfg.scan.allergens = raekke;
    await t.lookup(A);
    $('#confirmBtn').onclick(); $('#confirmChips').dataset.state = '{"maelkeprotein":"contains"}'; await vent(40);
    tjek('og ikke et valg', JSON.parse($('#confirmChips').dataset.state).maelkeprotein === 'contains');
    $('#confirmBtn').onclick(); await t.lookup(B); $('#declEdit').value = ''; await vent(40);
    tjek('og ikke en anden vare', $('#declEdit').value === '');
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Mel'}, fotos: foto, allergens: raekke};
    const foer = laes().length;
    await t.lookup(A); $('#confirmBtn').onclick(); await vent(40);
    tjek('har varen en tekst, læses billedet alligevel', laes().length === foer + 1);
    tjek('men teksten bliver stående', $('#declEdit').value === 'Mel', $('#declEdit').value);
    // alt besvaret, og billedet er ældre end svaret: intet nyt at læse
    cfg.scan.hos_jer = {tilfoejet: true, bekraeftet: true, at: '2026-12-04T10:00:00Z'};
    cfg.scan.allergens = [{slug: 'maelkeprotein', name: 'Mælk', state: 'free', basis: 'manual'}];
    await t.lookup(A); $('#confirmBtn').onclick(); await vent(40);
    tjek('er alt besvaret, læses der ikke igen', laes().length === foer + 1 && $('#ocrStatus').hidden === true);
    cfg.scan.hos_jer.at = '2026-12-02T10:00:00Z';
    await t.lookup(A); $('#confirmBtn').onclick(); await vent(40);
    tjek('er billedet nyere end svaret, læses det', laes().length === foer + 2);

    // fra listen: åbner i bekræftelsen og kommer tilbage til listen
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: foto, allergens: raekke};
    faner.find(f => f.dataset.view === 'koe').click(); await vent(5);
    const aabn = [...$('#koeKlar').querySelectorAll('button[data-aabn]')][0];
    await aabn.onclick(); await vent(40);
    tjek('åbner i bekræftelsen', $('#confirmPanel').hidden === false && $('#declEdit').value === 'LÆST');
    await $('#saveConfirm').onclick(); await vent(10);
    tjek('det kvitteres', $('#koeVidere').hidden === false && /X er gemt/.test($('#koeVidereTxt').innerHTML), $('#koeVidereTxt').innerHTML);
    $('#koeTilListen').onclick(); await vent(5);
    tjek('tilbage på listen', $('#view-koe').hidden === false && $('#view-scan').hidden === true && $('#koeVidere').hidden === true);
    tjek('kortet står ikke tilbage med en gammel dom', $('#verdict').hidden === true);
  },

  // »kan indeholde spor af mælk« læst af BILLEDET, ikke af opslaget
  async samleknap_springer_billedets_spor_over(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: ['maelkeprotein', 'aeg', 'jordbaer'].map(slug => ({slug, active: true}))}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, allergens: []};
    cfg.ocrTekst = 'T';
    cfg.ocrFund = [{slug: 'maelkeprotein', name: 'Mælk', state: 'trace_risk', basis: 'trace_statement', evidence: []},
      {slug: 'jordbaer', name: 'Jordbær', state: 'unknown', basis: 'x', uden_for: 'jordgubb'},
      {slug: 'aeg', name: 'Æg', state: 'unknown', basis: 'x'}];
    const t = await start();
    await t.lookup('5700000000901');
    await $('#ocrFile').onchange({target: {files: [{}], value: ''}});
    tjek('det siges', /Nævnt på pakken.*Mælk.*Jordbær/.test($('#confirmUafgjort').textContent), $('#confirmUafgjort').textContent);
    $('#alleFri').onclick();
    const st = JSON.parse($('#confirmChips').dataset.state);
    tjek('kun æg blev fri', st.aeg === 'free' && st.maelkeprotein === null && st.jordbaer === null, JSON.stringify(st));
    cfg.ocrFund = null; await t.lookup('5700000000902'); $('#confirmBtn').onclick();
    tjek('advarslen følger ikke med til næste vare', !/Nævnt på pakken/.test($('#confirmUafgjort').textContent), $('#confirmUafgjort').textContent);
  },

  // En ny allergi kom på listen, billedet blev læst igen, og »starterkultur« skulle svares forfra (0.71.0)
  // En allergi slås til på en anden telefon, mens listen er åben: lookup() slår selv op igen, og panelet skal stadig åbne.
  async ny_allergi_midt_i_listen(){
    const A = '5700000000901', P = s => [{id: 1, allergens: s.map(slug => ({slug, active: true}))}];
    cfg.me = {authenticated: true, name: 'F', role: 'curator', email: 'f@x'}; cfg.profiler = P(['maelkeprotein']);
    cfg.koe = [{ean: A, name: 'V', mangler: 'bekraeftelse', reason: 'x', created_at: '2026-12-31T10:00:00Z', kan_goeres_nu: true, tilfoejet: true, hylde: 'Brød', hylde_nr: 1}];
    const t = await start(); await vent(30); const f = globalThis.fetch; let n = 0, altid = false;
    globalThis.fetch = (u, o) => { if(/\/api\/scan\//.test(String(u))){ n++; cfg.scan = {found: true, result: 'unverified', gemt: true, nyt_saet: altid || !/aeg/.test(String(u)), hos_jer: {}, product: {name: 'X', navn_er_vores: true, ingredients_text: 'Mel'},
      fotos: FORSIDE, gentjek: [], allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'unknown', basis: 'not_found_in_text'}]}; } return f(u, o); };
    cfg.profiler = P(['maelkeprotein', 'aeg']); faner.find(x => x.dataset.view === 'koe').onclick(); await vent(30);
    await $('#koeKlar').querySelectorAll('button[data-aabn]')[0].onclick(); await vent(60);
    tjek('panelet åbner, og det er slået op med begge', $('#confirmPanel').hidden === false && n === 2 && t.effektivAllergener().join() === 'maelkeprotein,aeg', n);
    n = 0; altid = true; await t.lookup('5700000000902'); await vent(30); tjek('aldrig i ring', n === 1 && $('#slab').dataset.r === 'unverified', n);
  },

  async samme_billede_spoerger_ikke_igen(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: ['maelkeprotein', 'kiwi'].map(slug => ({slug, active: true}))}];
    const A = '5700000000901', st = () => JSON.parse($('#confirmChips').dataset.state);
    const fund = m => [{slug: 'maelkeprotein', name: 'Mælk', state: 'trace_risk', basis: 'text_maybe', evidence: [], kun_maaske: true, ...m}, {slug: 'kiwi', name: 'Kiwi', state: 'unknown', basis: 'not_found_in_text', evidence: []}];
    const vare = (svaret, m = {}) => ({result: 'unverified', product: {name: 'Pølse', ingredients_text: 'Kød, starterkultur'}, fotos: {deklaration: {id: 9, url: '/x', taget_at: '2026-12-03T10:00:00Z'}},
      hos_jer: {tilfoejet: true, bekraeftet: true, at: '2026-12-05T10:00:00Z', ...(svaret ? {svaret: {maelkeprotein: svaret}} : {})},
      allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'free', basis: 'manual', ...m}, {slug: 'kiwi', name: 'Kiwi', state: 'unknown', basis: 'not_found_in_text'}]});
    cfg.ocrTekst = 'Kød, starterkultur';
    const t = await start(), EFTER = '2026-12-04T10:00:00Z', FOER = '2026-12-02T10:00:00Z';
    const aabn = async (scan, f) => { cfg.scan = scan; cfg.ocrFund = fund(f); await t.lookup(A); $('#confirmBtn').onclick(); await vent(40); return st(); };
    let s = await aabn(vare(EFTER));
    tjek('svaret efter billedet: det står', s.maelkeprotein === 'free' && s.kiwi === null, JSON.stringify(s));
    tjek('og der bedes ikke om et nyt, men det siges', /^Læst.*Mælk: billedet nævner noget.*gælder stadig.*fandt ellers ingen/.test($('#ocrStatus').innerHTML) && !/Spor eller usikkert/.test($('#ocrStatus').innerHTML) && !/Nævnt på pakken/.test($('#confirmUafgjort').textContent), $('#ocrStatus').innerHTML);
    s = await aabn({...vare(EFTER), product: {name: 'Pølse', ingredients_text: null}});
    tjek('også når varen ikke havde en tekst', s.maelkeprotein === 'free', JSON.stringify(s));
    s = await aabn(vare(EFTER), {state: 'unknown', basis: 'not_found_in_text', uden_for: 'starterkultur'});
    tjek('også når ordet står uden for listen', s.maelkeprotein === 'free', JSON.stringify(s));
    for(const [hvad, scan, f] of [
      ['billedet er nyere end svaret om mælk, selv om et andet svar er nyere', vare(FOER), {}],
      ['tiden kendes ikke', vare(null), {}],
      ['billedet nævner et spor', vare(EFTER), {basis: 'trace_statement', kun_maaske: false}],
      ['allergenet står uden for listen', vare(EFTER), {state: 'unknown', basis: 'x', uden_for: 'mælk', kun_maaske: false}],
      ['svaret er forældet', vare(EFTER, {stale: true}), {}],
      ['motoren har svaret, ikke et menneske', vare(EFTER, {basis: 'text_maybe', state: 'trace_risk'}), {}],
    ]){ s = await aabn(scan, f); tjek('spørges igen: ' + hvad, s.maelkeprotein === null, JSON.stringify(s)); }
    s = await aabn(vare(EFTER), {state: 'contains', basis: 'text_match', kun_maaske: false});
    tjek('nævner billedet mælk, er den rød', s.maelkeprotein === 'contains', JSON.stringify(s));
    for(const [nr, sendt] of [[12, 12], [undefined, 9]]){
      const v = vare(EFTER); v.fotos.deklaration.nr = nr; v.fotos.front = {id: 3, url: '/f', taget_at: '2026-12-03T10:00:00Z'}; await aabn(v); $('#alleFri').onclick(); await vent(720); GEMT.length = 0; await $('#saveConfirm').onclick(); await vent(10);
      tjek('det højeste nummer, skærmen kendte, sendes med', GEMT.find(g => g[1].verdicts)?.[1].foto === sendt, JSON.stringify(GEMT));
    }
    await aabn(vare(EFTER)); await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); await vent(40);
    tjek('et nyt billede er et nyt spørgsmål', st().maelkeprotein === null, JSON.stringify(st()));
  },

  // De tre veje til et forkert grønt fra »Mangler svar«, fundet 30. december
  async to_vante_tryk_goer_ikke_maelk_groen(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: ['maelkeprotein', 'aeg'].map(slug => ({slug, active: true}))}];
    const foto = {deklaration: {id: 9, url: '/x', taget_at: '2026-12-03T10:00:00Z'}};
    const fund = (m, a) => [{slug: 'maelkeprotein', name: 'Mælk', state: m, basis: 'x', evidence: []}, {slug: 'aeg', name: 'Æg', state: a, basis: 'x', evidence: []}];
    const st = () => JSON.parse($('#confirmChips').dataset.state), under = () => $('#confirmUafgjort').textContent;
    const A = '5700000000901', vante = async () => { $('#alleFri').onclick(); await vent(720); await $('#saveConfirm').onclick(); };
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: foto, allergens: []};
    cfg.ocrTekst = 'mælk'; cfg.ocrFund = fund('contains', 'unknown'); cfg.ocrForsinkelse = 900;
    const t = await start();

    await t.lookup(A); $('#confirmBtn').onclick();
    await vante();
    tjek('1: intet gemt, mens billedet læses', GEMT.length === 0 && /bliver læst/.test($('#confirmErr').textContent), JSON.stringify(GEMT));
    await vent(300);
    tjek('1: »Vent« står der ikke længere', $('#confirmErr').hidden === true);
    tjek('1: fundet står ved knappen', st().maelkeprotein === 'contains' && /Indeholder: Mælk/.test(under()), under());
    tjek('1: nu kan resten samles', $('#alleFri').disabled === false);

    cfg.ocrForsinkelse = 0; cfg.ocrFund = fund('trace_risk', 'trace_risk');
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Mel, vand'}, fotos: foto, allergens: fund('unknown', 'unknown')};
    await t.lookup(A); $('#confirmBtn').onclick(); await vent(10);
    tjek('2: spor på billedet siges, selv om varen har en tekst', /Spor eller usikkert.*Mælk, Æg/.test($('#ocrStatus').innerHTML) && !/fandt ingen/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    await vante();
    tjek('2: intet blev fri', !GEMT.some(g => Object.values(g[1].verdicts || {}).includes('free')), JSON.stringify(GEMT));

    for(const [navn, saet] of [['svag læser', {ocrMotor: 'tesseract'}], ['lav sikkerhed', {ocrSikker: 40}], ['tom', {ocrTekst: ''}], ['fejl', {ocrNetFejl: true}], ['forkert side', {ocrSektion: false}]]){
      GEMT.length = 0; Object.assign(cfg, {ocrMotor: null, ocrSikker: null, ocrSektion: true, ocrTekst: 'volapyk', ocrNetFejl: false, ocrFund: fund('unknown', 'unknown')}, saet);
      cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: foto, allergens: []};
      await t.lookup(A); $('#confirmBtn').onclick(); await vent(10);
      tjek('3 ' + navn + ': samleknappen er spærret, og det siges', $('#alleFri').disabled === true && /kunne ikke læses sikkert|ingen ingrediensliste/.test(under()), under());
      $('#alleFri').onclick();
      tjek('3 ' + navn + ': intet blev fri', Object.values(st()).every(v => v === null), JSON.stringify(st()));
    }
    // et nyere, ulæseligt billede af en besvaret vare: ét tryk er ikke et nyt svar
    GEMT.length = 0; Object.assign(cfg, {ocrSektion: true, ocrSikker: 40});
    cfg.scan = {result: 'safe', product: {name: 'X', ingredients_text: 'Mel'}, fotos: foto,
      hos_jer: {tilfoejet: true, bekraeftet: true, at: '2026-12-02T10:00:00Z', nyt_foto: true},
      allergens: ['maelkeprotein', 'aeg'].map(slug => ({slug, name: slug, state: 'free', basis: 'manual'}))};
    await t.lookup(A); $('#confirmBtn').onclick(); await vent(10);
    tjek('4: det gamle »fri« gælder ikke det nye billede', Object.values(st()).every(v => v === null), JSON.stringify(st()));
    cfg.scan.hos_jer.at = '2026-12-04T10:00:00Z'; await t.lookup(A); $('#confirmBtn').onclick(); await vent(10);
    tjek('4: men er billedet ældre end svaret, røres intet', Object.values(st()).every(v => v === 'free'), JSON.stringify(st()));
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: foto, allergens: []};
    // En vare, intet billede har nævnt noget om: A's tidligere billeder huskes
    await t.lookup('5700000000988'); $('#confirmBtn').onclick(); await vent(10);
    $('#declEdit').value = 'Mel, vand'; t.tekstRettet();
    await vent(650);        // teksten tjekkes igen
    tjek('retter hun teksten, kan hun samle', $('#alleFri').disabled === false && !/kunne ikke læses/.test(under()), under());
  },

  async intet_svar_ved_start(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    lager.set('allergiscan.logget-ind', '1');
    cfg.meNetFejl = true;
    await start();
    tjek('påstår ikke, at man er logget ud', !/logget ud/.test($('#vaelgTitel').textContent) && /Genindlæs/.test($('#vaelgGo').textContent), $('#vaelgTitel').textContent + ' ' + $('#vaelgGo').textContent);
  },

  async dobbelttryk_paa_fri(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Mel'}, fotos: FORSIDE,
      allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'unknown', basis: 'not_found_in_text'}]};
    const t = await start();
    await t.lookup('5700000000901'); $('#confirmBtn').onclick(); await vent(10);
    $('#alleFri').onclick(); $('#alleFri').onclick();        // samme finger, samme sted
    tjek('et dobbelttryk gemmer intet', GEMT.length === 0, JSON.stringify(GEMT));
    tjek('knappen er brugt, og valget kan ses', $('#alleFri').disabled === true && JSON.parse($('#confirmChips').dataset.state).maelkeprotein === 'free');
    await $('#saveConfirm').onclick();            // med det samme
    tjek('»Gem« virker første gang, uden en pause', GEMT.length === 1 && GEMT[0][1].verdicts.maelkeprotein === 'free', JSON.stringify(GEMT));
  },

  async udloebet_login(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    cfg.me = {authenticated: false};
    await t.refreshAuth();
    tjek('det siges, at man er logget ud', /logget ud/.test($('#vaelgTitel').textContent) && $('#vaelgGo').textContent === 'Log ind', $('#vaelgTitel').textContent);
    $('#vaelgGo').onclick();
    tjek('knappen fører til login', $('#view-prefs').hidden === false);
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    await $('#loginGo').onclick();
    tjek('og login fører tilbage til Scan', $('#view-scan').hidden === false);
    cfg.me = {authenticated: false};
    await $('#logoutGo').onclick(); await vent(5);
    tjek('har man selv logget ud, spørges der som første gang', /Hvad skal appen/.test($('#vaelgTitel').textContent), $('#vaelgTitel').textContent);
    tjek('og en ny hjælper får vist login', $('#vaelgLogin').hidden === false);
  },

  // »Scan ny vare« efter et billede: hurtig videre, men aldrig hen over arbejde
  async scan_ny_efter_foto(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}};
    cfg.ocrTekst = 'T'; cfg.fotoForsinkelse = 20;
    let syn; globalThis.IntersectionObserver = class { constructor(f){ syn = f; } observe(){} };
    const lyt = {}; $('#confirmPanel').addEventListener = (h, f) => { const g = lyt[h]; lyt[h] = e => { g?.(e); f(e); }; };
    const t = await start();
    await t.lookup('5700000000901'); syn([{isIntersecting: false}]);
    const tag = () => $('#ocrFile').onchange({target: {files: [{}], value: ''}});
    await tag();
    tjek('urørt: man kan gå videre', $('#scanIgen').hidden === false);
    tjek('det nye billede ses i panelet', /foto\/77/.test($('#panelFotos').innerHTML), $('#panelFotos').innerHTML);
    lyt.input();
    tjek('rørt: knappen er væk', $('#scanIgen').hidden === true);
    const sender = tag(); await vent(5); lyt.input(); await sender;
    tjek('rørt, mens der blev sendt: stadig væk', $('#scanIgen').hidden === true);
  },

  // Et halvt svar ligger på telefonen, til det er gemt, fortrudt, for gammelt, eller varen er en anden end dengang
  async halvt_svar(){
    const A = '5700000000901', N = 'allergiscan.halvt-svar';
    cfg.me = {authenticated: true, name: 'Forælder', email: 'f@example.dk', role: 'curator', kraev_forside: false};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'aeg', active: true}, {slug: 'soja', active: true}]}];
    const r = (slug, state = 'unknown', basis = 'not_found_in_text') => ({slug, name: slug, state, basis});
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Majs', aftryk: 'a1'}, allergens: [r('maelkeprotein'), r('aeg'), r('soja')]};
    cfg.tjek = () => [r('maelkeprotein'), r('aeg'), r('soja')];
    let n = 0;
    // Appen er lukket og åbnet igen: nyt modul, samme telefon.
    const aabn = async () => { $('#confirmPanel').hidden = true; $('#kladdeNote').hidden = true; await import(MODUL + '?' + ++n); await vent(10); await globalThis.__t.lookup(A); await vent(5); };
    const st = () => JSON.parse($('#confirmChips').dataset.state), gemt = () => JSON.parse(localStorage.getItem(N) || '{}')[A];
    let foer = ''; const tryk = async (slug, hvad) => { if(foer === slug + hvad) await vent(420); foer = slug + hvad; $('#confirmChips').querySelectorAll('.chip').find(b => b.dataset.slug === slug && b.dataset.svar === hvad).onclick(); };
    const fortsaet = async () => { $('#confirmBtn').onclick(); await vent(20); };
    await aabn(); await fortsaet();
    tjek('intet gjort: intet gemt', !gemt() && $('#kladdeNote').hidden);
    await tryk('maelkeprotein', 'free'); await tryk('aeg', 'contains');
    tjek('det, hun trykkede, ligger på telefonen', JSON.stringify(gemt()?.svar) === '{"maelkeprotein":"free","aeg":"contains"}', localStorage.getItem(N));
    tjek('og er ikke sendt', !GEMT.length);
    await aabn();
    tjek('knappen siger det', $('#confirmBtn').textContent === 'Fortsæt dit svar', $('#confirmBtn').textContent);
    await fortsaet();
    tjek('svarene er der igen', st().maelkeprotein === 'free' && st().aeg === 'contains' && st().soja === null, $('#confirmChips').dataset.state);
    tjek('og det siges, at de ikke er gemt', $('#kladdeNote').hidden === false && !GEMT.length);
    await aabn(); cfg.scan.allergens = [r('maelkeprotein'), r('aeg', 'free', 'manual'), r('soja')]; await globalThis.__t.lookup(A); await fortsaet();
    tjek('den anden forælder har svaret imens: forfra', st().maelkeprotein === null && st().aeg === 'free' && $('#kladdeNote').hidden, $('#confirmChips').dataset.state);
    cfg.scan.allergens = [r('maelkeprotein'), r('aeg'), r('soja')];
    for(const [hvorfor, aendr, tilbage] of [
      ['et nyt billede', () => { cfg.scan.fotos = {deklaration: {id: 9, nr: 9, url: '/9', taget_at: '2026-12-03T10:00:00Z'}}; cfg.ocrTekst = 'Majs'; }, () => { cfg.scan.fotos = {}; }],
      ['en anden liste', () => { cfg.scan.product = {...cfg.scan.product, ingredients_text: 'Majs, salt'}; }, () => { cfg.scan.product = {...cfg.scan.product, ingredients_text: 'Majs'}; }],
      ['en anden bruger', () => { cfg.me = {...cfg.me, email: 'x@example.dk'}; }, () => { cfg.me = {...cfg.me, email: 'f@example.dk'}; }],
      ['mere end et døgn', () => { const k = JSON.parse(localStorage.getItem(N)); k[A].kl -= 25 * 3600e3; localStorage.setItem(N, JSON.stringify(k)); }, () => {}],
      ['et ur, der er stillet tilbage', () => { const k = JSON.parse(localStorage.getItem(N)); k[A].kl += 9 * 3600e3; localStorage.setItem(N, JSON.stringify(k)); }, () => {}],
    ]){
      localStorage.removeItem(N); await aabn(); await fortsaet(); await tryk('maelkeprotein', 'free');
      tjek(hvorfor + ': var gemt', !!gemt());
      aendr(); await aabn(); await fortsaet();
      tjek(hvorfor + ': forfra', st().maelkeprotein === null && $('#kladdeNote').hidden, $('#confirmChips').dataset.state);
      tilbage();
    }
    localStorage.removeItem(N); await aabn(); await fortsaet(); await tryk('maelkeprotein', 'free');
    $('#cancelConfirm').onclick();
    tjek('fortryd sletter det', !gemt() && $('#confirmBtn').textContent === 'Bekræft varen', $('#confirmBtn').textContent);
    await fortsaet(); await tryk('maelkeprotein', 'free'); await tryk('maelkeprotein', 'free');
    tjek('taget tilbage igen: intet at huske', !gemt());
    await tryk('maelkeprotein', 'free'); await aabn(); await fortsaet(); $('#kladdeVaek').onclick(); await vent(10);
    tjek('begynd forfra', !gemt() && st().maelkeprotein === null && $('#kladdeNote').hidden);
    for(const s of ['maelkeprotein', 'aeg', 'soja']) await tryk(s, 'free');
    GEMT.length = 0; await $('#saveConfirm').onclick(); await vent(10);
    tjek('gemt: væk fra telefonen', GEMT.length === 1 && !gemt(), JSON.stringify(GEMT));
    await aabn(); await fortsaet(); await tryk('maelkeprotein', 'free'); await $('#logoutGo').onclick(); await vent(10);
    tjek('log ud: væk fra telefonen', localStorage.getItem(N) === null, localStorage.getItem(N));
  },

  // Det halve svar må aldrig skjule det, billedet nævner, og et billede læses igen hen over det
  // Kladden udfyldte det sidste svar, og så blev billedet slet ikke læst: »alt er besvaret«.
  async halvt_svar_foer_billedet_er_laest(){
    const A = '5700000000901', st = () => JSON.parse($('#confirmChips').dataset.state);
    cfg.me = {authenticated: true, name: 'F', role: 'curator', email: 'f@x'}; cfg.profiler = [{id: 1, allergens: ['maelkeprotein', 'aeg'].map(slug => ({slug, active: true}))}];
    cfg.scan = {found: true, result: 'unverified', gemt: true, product: {name: 'P', navn_er_vores: true, ingredients_text: 'Mel'}, gentjek: [], fotos: {...FORSIDE, deklaration: {id: 9, nr: 9, url: '/x', taget_at: '2026-12-01T10:00:00Z'}},
      hos_jer: {tilfoejet: true, bekraeftet: true, nyt_foto: false, at: '2026-12-05T10:00:00Z', svaret: {maelkeprotein: '2026-12-05T10:00:00Z'}},
      allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'free', basis: 'manual'}, {slug: 'aeg', name: 'Æg', state: 'unknown', basis: 'not_found_in_text'}]};
    cfg.ocrTekst = 'Mel, æg'; cfg.ocrForsinkelse = 3000;
    cfg.ocrFund = [{slug: 'maelkeprotein', name: 'Mælk', state: 'unknown', basis: 'not_found_in_text', evidence: []}, {slug: 'aeg', name: 'Æg', state: 'contains', basis: 'text_match', evidence: []}];
    const t = await start(); await t.lookup(A); $('#confirmBtn').onclick(); await vent(700);
    $('#confirmChips').querySelectorAll('.chip').find(x => x.dataset.slug === 'aeg' && x.dataset.svar === 'free').onclick(); await vent(10);
    tjek('hun svarede, mens billedet blev læst', st().aeg === 'free' && /"aeg":"free"/.test(lager.get('allergiscan.halvt-svar') || ''));
    cfg.ocrForsinkelse = 0; $('#confirmPanel').hidden = true; await t.lookup(A); $('#confirmBtn').onclick(); await vent(60);
    tjek('åbnet igen: billedet læses, og det vinder', st().aeg === 'contains' && st().maelkeprotein === 'free', JSON.stringify(st()));
  },

  async halvt_svar_og_billedet(){
    const A = '5700000000901', N = 'allergiscan.halvt-svar';
    cfg.me = {authenticated: true, name: 'Forælder', email: 'f@example.dk', role: 'curator', kraev_forside: false};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'aeg', active: true}]}];
    const r = (slug, state = 'unknown', basis = 'not_found_in_text') => ({slug, name: slug, state, basis});
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null, aftryk: 'a1'}, allergens: [r('maelkeprotein', 'unknown', 'no_text'), r('aeg', 'unknown', 'no_text')],
      fotos: {deklaration: {id: 9, nr: 9, url: '/9', taget_at: '2026-12-03T10:00:00Z'}}};
    cfg.ocrTekst = 'Majs'; cfg.ocrFund = [r('maelkeprotein'), r('aeg')]; cfg.tjek = () => [r('maelkeprotein'), r('aeg')];
    let n = 0;
    const aabn = async () => { $('#confirmPanel').hidden = true; $('#declEdit').value = ''; await import(MODUL + '?b' + ++n); await vent(10); await globalThis.__t.lookup(A); await vent(5); $('#confirmBtn').onclick(); await vent(25); };
    const st = () => JSON.parse($('#confirmChips').dataset.state);
    let foer = ''; const tryk = async (slug, hvad) => { if(foer === slug + hvad) await vent(420); foer = slug + hvad; $('#confirmChips').querySelectorAll('.chip').find(b => b.dataset.slug === slug && b.dataset.svar === hvad).onclick(); };
    await aabn(); await tryk('maelkeprotein', 'free'); await tryk('aeg', 'free');
    await aabn();
    tjek('billedet er læst igen, og hendes svar står', st().maelkeprotein === 'free' && st().aeg === 'free' && $('#declEdit').value === 'Majs', $('#confirmChips').dataset.state + $('#declEdit').value);
    cfg.ocrTekst = 'Majs, mælk'; cfg.ocrFund = [r('maelkeprotein', 'contains', 'text_match'), r('aeg', 'trace_risk', 'trace_statement')];
    await aabn();
    tjek('nævner billedet det, vinder det', st().maelkeprotein === 'contains' && st().aeg === null, $('#confirmChips').dataset.state);
    tjek('og det halve svar er rettet', !localStorage.getItem(N), localStorage.getItem(N));
  },

  // En liste og et navn, hun har skrevet med hånden, findes ingen andre steder
  async halvt_svar_skrevet(){
    const A = '5700000000901', N = 'allergiscan.halvt-svar';
    cfg.me = {authenticated: true, name: 'Forælder', email: 'f@example.dk', role: 'curator', kraev_forside: false};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const r = (state = 'unknown', basis = 'not_found_in_text') => [{slug: 'maelkeprotein', name: 'Mælk', state, basis}];
    cfg.scan = {result: 'unverified', product: {name: '', ingredients_text: null, aftryk: 'a1'}, allergens: r('unknown', 'no_text')};
    cfg.tjek = t => /mælk/.test(t) ? r('contains', 'text_match') : r();
    let n = 0; const lyt = {}; $('#confirmPanel').addEventListener = (h, f) => { lyt[h] = [...(lyt[h] || []), f]; };
    const aabn = async () => { lyt.input = []; $('#confirmPanel').hidden = true; $('#declEdit').value = ''; await import(MODUL + '?c' + ++n); await vent(10); $('#confirmNavn').value = ''; await globalThis.__t.lookup(A); await vent(5); $('#confirmBtn').onclick(); await vent(700); };
    await aabn();
    $('#declEdit').value = 'Majs, sødmælk'; for(const f of lyt.input) f({target: {id: 'declEdit'}});
    $('#confirmNavn').value = 'Chips'; for(const f of lyt.input) f({target: {id: 'confirmNavn'}});
    await aabn();
    tjek('begge er der igen', $('#declEdit').value === 'Majs, sødmælk' && $('#confirmNavn').value === 'Chips', $('#declEdit').value + '|' + $('#confirmNavn').value);
    tjek('og teksten er tjekket', JSON.parse($('#confirmChips').dataset.state).maelkeprotein === 'contains', $('#confirmChips').dataset.state);
    tjek('intet er sendt', !GEMT.length);
  },

  async mappe_paa_papir(){
    const P = (id, navn) => ({id, navn, familie: '', delt: true, valgt: id === 0, allergener: {aeg: 'strict'}});
    cfg.me = {authenticated: false};
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}], tjekker: {personer: [P(0, 'A'), P(3, 'B<i>')], slugs: ['aeg'], spor: {}}}];
    const v = (n, gruppe, mere = {}) => ({ean: String(5700000000000 + n), navn: 'Vare ' + n, maerke: 'M', gruppe, loes: false, mini_url: '/b' + n, butikker: [], ...mere});
    const A = (fane, nr, vs, mere = {}) => ({fane, nr, eans: vs.map(x => x.ean), aftryk: 'a' + nr, ny: false, vaek: [], nye: [], tomt: !vs.length, rettet: false, ...mere});
    const b1 = [1, 2, 3].map(n => v(n, 'Brød')), b2 = [v(4, 'Brød', {butikker: ['Netto', 'Lidl<i>']})], ost = [v(20, 'Pålæg', {navn: 'Ost <b>'})], frugt = [v(100, 'x', {loes: true, mini_url: null, navn: 'Mango'})];
    cfg.mappe = {navn: 'B<i>', allergener: ['Æg'], dato: '2027-01-01T12:00:00Z', varer: [...b1, ...b2, ...ost, ...frugt], tvivl: [v(900, 'Brød', {navn: 'Tvivl'})], mangler: [v(901, 'Brød', {navn: 'Uden navn'})],
      forside: {aftryk: 'f1', ny: true, rettet: false}, ark: [A('Brød', 1, b1, {ny: true}), A('Brød', 2, b2, {ny: true}), A('Pålæg', 1, ost, {ny: true}), A('Frisk frugt og grønt', 1, frugt, {ny: true})]};
    document.body.classList ??= {add(){}, remove(){}}; globalThis.innerWidth = 375; globalThis.print = () => { trykt++; }; let trykt = 0;
    const sider = $('#mappeSider'); sider.querySelectorAll = s => s === '.ark' ? sider.innerHTML.match(/<article /g) || [] : s !== 'img' ? [] : (sider.innerHTML.match(/<img /g) || []).map((_, i) => ({decode: async () => { if(cfg.billedVaek === i) throw 1; }}));
    const t = await start(), ark = () => sider.innerHTML.split('<article ').slice(1);
    tjek('ikke uden login', $('#mappeBoks').hidden === true);
    cfg.me = {authenticated: true, name: 'Mor', role: 'contributor'}; await t.refreshAuth(); await vent(10);
    tjek('også en hjælper kan lave den', $('#mappeBoks').hidden === false && $('#mappeHvemBoks').hidden === false);
    $('#mappeHvem').value = '3'; await $('#mappeGo').onclick(); await vent(5);
    const h = sider.innerHTML;
    tjek('der spørges om den valgte', KALD.some(u => u.startsWith('/api/mappe?person=3')), KALD.at(-1));
    tjek('første gang er det hele mappen', ark().length === 5 && $('#mappeValgBoks').hidden === true);
    tjek('alle varer er med, én gang', cfg.mappe.varer.every(x => h.split(x.loes ? `<li>${x.navn}</li>` : `>${x.ean}</small>`).length === 2 || h.split(`<br>${x.ean}</small>`).length === 2), h);
    tjek('tvivl er ikke på papiret, men siges', !/Tvivl|Uden navn/.test(h) && /Tvivl/.test($('#mappeUd').innerHTML) && /5700000000901/.test($('#mappeUd').innerHTML));
    tjek('navne kan ikke blive til kode', !/<i>|Ost <b>/.test(h) && /Ost &lt;b&gt;/.test(h));
    tjek('butikken står der', /<strong>Netto, Lidl&lt;i&gt;<\/strong>/.test(h));
    tjek('hver side kan kendes for sig', ['Forside', 'Brød, side 1', 'Brød, side 2', 'Pålæg, side 1'].every((n, i) => ark()[i].includes(`<span>${n}</span></footer>`)), ark()[1]);
    tjek('intet på en side afhænger af de andre', !/ af \d|fortsat/.test(h.replace(/er lavet af den/, '')), h);
    $('#mappePrint').onclick(); tjek('den udskriver, og spørger bagefter', trykt === 1 && $('#mappeSvar').hidden === false);
    await $('#mappeJa').onclick(); await vent(5);
    const s1 = globalThis.__skrevet.at(-1);
    tjek('hele mappen huskes', s1.hele === true && s1.person === 3 && s1.ark.length === 5 && s1.ark.some(a => a.fane === '' && a.aftryk === 'f1'), JSON.stringify(s1));

    // Næste gang: én vare er ikke grøn mere, én er ny, og en side er blevet tom
    cfg.mappe = {...cfg.mappe, varer: [...b1, ...ost, ...frugt], forside: {aftryk: 'f1', ny: false, rettet: false}, ark: [A('Brød', 1, b1, {nye: ['Ny <i>']}), A('Brød', 2, [], {vaek: ['Gammel <i>']}), A('Pålæg', 1, ost), A('Frisk frugt og grønt', 1, frugt, {rettet: true})]};
    await $('#mappeGo').onclick(); await vent(5);
    tjek('kun det, der er ændret', ark().length === 2 && /Brød, side 1</.test(ark()[0]) && /Frisk frugt og grønt, side 1</.test(ark()[1]) && !/forside/.test(ark()[0]), ark().join('|'));
    tjek('det, der skal ud, står først og med rødt', /^<ul id="mappeNyt"><li class="ud"><b>Brød, side 2: tag siden ud med det samme/.test($('#mappeUd').innerHTML) && /Gammel &lt;i&gt;/.test($('#mappeUd').innerHTML), $('#mappeUd').innerHTML);
    $('#mappePrint').onclick(); await $('#mappeJa').onclick(); await vent(5);
    const s2 = globalThis.__skrevet.at(-1);
    tjek('og kun det huskes, også den tomme', s2.hele === false && s2.ark.map(a => a.fane + a.nr).join() === 'Brød1,Frisk frugt og grønt1,Brød2' && s2.ark[2].eans.length === 0, JSON.stringify(s2));
    $('#mappeValg').value = 'hele'; await $('#mappeValg').onchange(); await vent(5);
    tjek('hele mappen kan stadig vælges', ark().length === 4, ark().length);

    cfg.mappe = {...cfg.mappe, ark: [A('Brød', 1, b1), A('Pålæg', 1, ost)]}; await $('#mappeGo').onclick(); await vent(5);
    tjek('intet er ændret', !ark().length && /Intet skal skiftes/.test($('#mappeTekst').textContent) && $('#mappePrint').hidden === true, $('#mappeTekst').textContent);
    cfg.mappe = {...cfg.mappe, ark: [A('Brød', 1, b1, {ny: true})]}; cfg.billedVaek = 2; await $('#mappeGo').onclick(); await vent(5);
    tjek('mangler et billede, udskrives der ikke', $('#mappePrint').disabled === true && /Et billede kunne ikke hentes/.test($('#mappeTekst').textContent), $('#mappeTekst').textContent);
    cfg.me = {authenticated: false}; await t.refreshAuth(); await vent(10);
    tjek('logget ud: væk fra skærmen', $('#mappe').hidden === true && sider.innerHTML === '');
    cfg.me = {authenticated: true, name: 'Mor', role: 'admin'}; cfg.mappeUd = [{navn: 'B<i>', ark: [{fane: 'Brød', nr: 2, vaek: ['Gammel <i>']}]}]; await t.refreshAuth(); await vent(20);
    tjek('det siges af sig selv, at en side skal ud', $('#mappeAdvarsel').hidden === false && /Brød, side 2: »Gammel &lt;i&gt;«/.test($('#mappeAdvarsel').innerHTML), $('#mappeAdvarsel').innerHTML);
    cfg.mappe = {...cfg.mappe, varer: [], ark: [], forside: {aftryk: 'x', ny: true, rettet: false}}; await $('#mappeGo').onclick();
    tjek('en tom mappe laves ikke', $('#mappe').hidden === true && /tom/.test($('#mappeErr').textContent), $('#mappeErr').textContent);
  },

  async soeg_i_butik(){
    localStorage.setItem('allergiscan.prefs.v2', JSON.stringify({allergens: ['aeg']}));
    cfg.me = {authenticated: true, name: 'Mor', email: 'm@example.dk', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    const V = (navn, butikker) => ({ean: '57' + navn.length, navn, status: 'safe', problemer: [], spor: [], gruppe: 'Kiks og kager', liste: true, butikker});
    cfg.soeg = {antal: 2, vist: 2, varer: [V('Kiks', ['Netto', 'x<i>']), V('Vafler', [])], facetter: {status: {alle: 2, safe: 2}, gruppe: [], butik: [{navn: 'Netto', antal: 1}]}};
    cfg.kopi = {hvem: 'm@example.dk', slugs: ['aeg'], spor: {aeg: 'strict'}, varer: [['Kiks', 'Helsekost'], ['Vafler', 'Coop'], ['Mild ost', 'Netto']].map(([navn, b], i) =>
      ({ean: '570000000095' + i, navn, maerke: null, gruppe: 'Kiks og kager', loes: false, status: 'safe', stale: false, problemer: [], spor: [], butikker: [b]}))};
    const t = await start(), sidst = () => KALD.filter(u => u.startsWith('/api/soeg')).at(-1);
    await t.soeg();
    tjek('butikken står på varen', /<b>Netto, x&lt;i&gt;<\/b>/.test($('#sHits').innerHTML), $('#sHits').innerHTML);
    tjek('og kan vælges', $('#sButik').hidden === false && /Netto \(1\)/.test($('#sButik').innerHTML));
    $('#sButik').onchange({target: {value: 'Netto'}}); await vent(10);
    tjek('der spørges om den', /butik=Netto/.test(sidst()), sidst());
    tjek('og det siges', / i Netto/.test($('#sCount').textContent), $('#sCount').textContent);
    cfg.soeg = {antal: 0, vist: 0, varer: [], facetter: {status: {alle: 0}, butik: [{navn: 'Netto', antal: 0}]}}; await t.soeg();
    tjek('ingen: så siges det, at appen ikke kender dem alle', /kender ikke butikken på alle/.test($('#sHits').innerHTML), $('#sHits').innerHTML);
    // Hun søger efter en vare, der findes, men ikke i Netto.
    $('#sQ').value = 'smør'; $('#sQ').oninput({target: {value: 'smør'}}); await t.soeg();
    tjek('det siges ikke, at varen ikke findes', !/Ingen af jeres varer hedder|loesDirekte/.test($('#sHits').innerHTML) && /»smør« i Netto/.test($('#sHits').innerHTML), $('#sHits').innerHTML);
    await $('#alleButikker').onclick(); await vent(10);
    tjek('og et tryk søger i dem alle', !/butik=/.test(sidst()) && /q=sm/.test(sidst()), sidst());
    $('#sQ').value = ''; $('#sQ').oninput({target: {value: ''}}); await t.soeg();
    // Står hun i en butik, følger listen med. Til hun selv vælger noget andet, eller butikken slutter.
    $('#sButik').onchange({target: {value: ''}}); cfg.butik = {butikker: ['Netto', 'Lidl'], fast: null, nu: null, nu_til: null}; await t.refreshAuth(); await vent(20);
    $('#butikNu').value = 'Lidl'; await $('#butikNu').onchange(); await t.soeg();
    tjek('listen viser den butik, hun står i', /butik=Lidl/.test(sidst()), sidst());
    tjek('og siger, at der kan være flere', /Der kan være flere/.test($('#sHint').textContent), $('#sHint').textContent);
    $('#sButik').onchange({target: {value: ''}}); await vent(10); await t.soeg();
    tjek('slået fra: det bliver det ved med', !/butik=/.test(sidst()), sidst());
    cfg.udenNet = true; await t.refreshAuth(); await vent(20);
    const find = async q => { $('#sQ').oninput({target: {value: q}}); await t.soeg(); return [...$('#sHits').innerHTML.matchAll(/<\/span><b>([^<]+)/g)].map(m => m[1]).join(); };
    tjek('uden signal: »ost« er ikke Helsekost, og »rug« er ikke SuperBrugsen', await find('ost') === 'Mild ost' && await find('rug') === '', $('#sHits').innerHTML);
    for(const [b, ud] of [['SuperBrugsen', 'Vafler'], ['Coop', 'Vafler'], ['Netto', 'Mild ost'], ['Bilka', '']]){
      $('#sButik').onchange({target: {value: b}}); await vent(5); tjek('uden signal i ' + b, await find('') === ud, $('#sHits').innerHTML); }
    $('#sButik').onchange({target: {value: ''}}); await vent(5);
    tjek('men butikken kan skrives', await find('brugsen') === 'Vafler' && await find('kiks helse') === 'Kiks', $('#sHits').innerHTML);
    await find(''); cfg.udenNet = false; await t.refreshAuth(); await vent(20); await t.soeg();
    tjek('også når signalet har været væk', !/butik=/.test(sidst()), sidst());
    tjek('hvilke egne varer der er med, siges', /Kun varer, appen ved kan købes i Netto, og Sallings egne varer/.test(await (async () => { $('#sButik').onchange({target: {value: 'Netto'}}); await vent(10); await t.soeg(); const s = $('#sHint').textContent; $('#sButik').onchange({target: {value: ''}}); await vent(10); return s; })()));
    $('#butikNu').value = 'Netto'; await $('#butikNu').onchange(); await t.soeg(); tjek('en ny butik følges igen', /butik=Netto/.test(sidst()));
    $('#butikNu').value = ''; await $('#butikNu').onchange(); await t.soeg(); tjek('ikke i butikken mere: hele listen', !/butik=/.test(sidst()), sidst());
    $('#sButik').onchange({target: {value: 'Netto'}}); await vent(10);
    const foer = sidst(); cfg.me = {authenticated: false}; await t.refreshAuth(); await t.soeg();
    tjek('uden login spørges der ikke om butik', sidst() !== foer && !/butik=/.test(sidst()), sidst());
  },

  async butik_paa_varen(){
    const A = '5700000000941', B = '5700000000942';
    cfg.me = {authenticated: false}; cfg.butik = {butikker: ['Netto', 'Lidl'], fast: null, nu: null, nu_til: null};
    cfg.profiler = [{id: 1, allergens: [{slug: 'aeg', active: true}]}];
    const vare = b => ({found: true, gemt: true, result: 'safe', product: {name: 'Kiks', ingredients_text: 'Mel', butikker: b}, allergens: [{slug: 'aeg', name: 'Æg', state: 'free', basis: 'manual'}]});
    const sendt = () => (globalThis.__scannet || []).length;
    localStorage.setItem('allergiscan.prefs.v2', JSON.stringify({allergens: ['aeg']}));
    cfg.scan = vare(null); const t = await start();
    $('#ean').value = A; await $('#go').onclick(); await vent(5);
    tjek('uden login: intet om butik', $('#butikLinje').hidden === true && $('#butikVare').hidden === true && sendt() === 0, [$('#butikLinje').hidden, $('#butikVare').hidden, sendt(), $('#verdict').hidden, $('#scanHint').textContent].join('|'));
    cfg.me = {authenticated: true, name: 'Mor', email: 'm@example.dk', role: 'curator'}; cfg.scan = vare([]); await t.refreshAuth(); await vent(20);
    tjek('valget er der', $('#butikLinje').hidden === false && /Netto/.test($('#butikNu').innerHTML));
    $('#ean').value = A; await $('#go').onclick(); await vent(5);
    tjek('ingen butik valgt: intet sættes', sendt() === 0 && /kendes ikke/.test($('#butikTekst').innerHTML));
    $('#butikNu').value = 'Netto'; await $('#butikNu').onchange(); await vent(5);
    await t.lookup(B); await vent(5);
    tjek('åbnet fra en liste: butikken sættes ikke', sendt() === 0);
    $('#ean').value = B; await $('#go').onclick(); await vent(5);
    tjek('scannet i butikken: den får den', globalThis.__scannet?.join() === B && /Netto/.test($('#butikTekst').innerHTML), $('#butikTekst').innerHTML);
    cfg.scan = vare(['Netto']); $('#ean').value = B; await $('#go').onclick(); await vent(5);
    tjek('har den butikken, spørges der ikke igen', sendt() === 1);
  },

  async en_linje_mangler(){
    cfg.me = {authenticated: true, name: 'Forælder', email: 'f@example.dk', role: 'curator', kraev_forside: false};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const r = (state = 'unknown', basis = 'not_found_in_text') => [{slug: 'maelkeprotein', name: 'Mælk', state, basis}];
    const FOTOS = {deklaration: {url: 'd', taget_at: '2026-12-20T10:00:00', id: 9, nr: 9}, front: {url: 'f', taget_at: '2026-12-20T10:00:00', id: 8}};
    cfg.tjek = t => /mælk/.test(t) ? r('contains', 'text_match') : r();
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: FOTOS, allergens: r('unknown', 'no_text')};
    cfg.ocrTekst = 'Majs, [???] salt.'; cfg.ocrRaa = cfg.ocrTekst; cfg.ocrFund = r(); cfg.ocrHuller = 1;
    const t = await start(), st = () => JSON.parse($('#confirmChips').dataset.state).maelkeprotein;
    const aabn = async e => { await t.lookup(e); $('#confirmBtn').onclick(); await vent(30); };
    const ret = async x => { $('#declEdit').value = x; $('#declEdit')._lyt.input(); await vent(650); };
    await aabn('5700000000911');
    tjek('det står, hvor linjen mangler', /Majs, <mark class="hul">/.test($('#listeTekst').innerHTML) && !/\?\?\?/.test($('#listeTekst').innerHTML), $('#listeTekst').innerHTML);
    tjek('og det siges', /kunne appen ikke læse/.test($('#ocrStatus').innerHTML), $('#ocrStatus').innerHTML);
    tjek('der foreslås ikke »fri«', t.forslagTil('maelkeprotein', null) === '' && $('#alleFri').disabled === true, t.forslagTil('maelkeprotein', null));
    tjek('og hvorfor', /mangler en linje/.test($('#confirmUafgjort').textContent), $('#confirmUafgjort').textContent);
    let valgt = null;
    $('#declEdit').setSelectionRange = (a, b) => { valgt = [a, b]; }; $('#declEdit').scrollIntoView = () => {};
    tjek('der er en knap hen til den', $('#hulGaa').hidden === false);
    $('#hulGaa').onclick();
    tjek('mærket er valgt, så det skrevne kommer i stedet', String(valgt) === '6,11', String(valgt));
    await ret('Majs! [???] salt.');
    tjek('rettet et andet sted: låsen er der stadig', $('#alleFri').disabled === true && t.forslagTil('maelkeprotein', null) === '');
    await ret('Majs, mælk, salt.');
    tjek('skrevet: så tjekkes den', st() === 'contains', st());
    tjek('og knappen er væk', $('#hulGaa').hidden === true);
    await aabn('5700000000912');
    await ret('Majs, vand, salt.');
    tjek('skrevet, og intet fundet: så kan der foreslås', t.forslagTil('maelkeprotein', null) === 'free' && $('#alleFri').disabled === false, t.forslagTil('maelkeprotein', null));

    // Gemt med hullet i: så gælder det også næste gang, og på selve varen
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Majs, [???] salt.', ingredients_parsed: 'majs, [???] salt.'}, fotos: {front: FOTOS.front}, allergens: r()};
    await aabn('5700000000913');
    tjek('den gemte liste låser også', $('#alleFri').disabled === true && t.forslagTil('maelkeprotein', null) === '');
    tjek('varen viser det', /class="hul"/.test($('#decl').innerHTML), $('#decl').innerHTML);

    // Listen stod i forvejen, og kun billedet har et hul
    cfg.scan = {...cfg.scan, product: {name: 'X', ingredients_text: 'Majs, vand, salt.'}, fotos: FOTOS};
    await aabn('5700000000914');
    tjek('det siges, men listen gælder', /linje på billedet/.test($('#ocrStatus').innerHTML) && $('#alleFri').disabled === false, $('#ocrStatus').innerHTML);

    // Et hul, der ikke kan placeres
    cfg.ocrTekst = cfg.ocrRaa = 'Majs, salt.'; cfg.scan = {...cfg.scan, product: {name: 'X', ingredients_text: null}, allergens: r('unknown', 'no_text')};
    await aabn('5700000000915');
    tjek('det siges, og der foreslås intet', /Hold teksten op mod pakken/.test($('#ocrStatus').innerHTML) && $('#alleFri').disabled === true, $('#ocrStatus').innerHTML);
  },

  async slet_foer_og_efter(){
    cfg.me = {authenticated: true, name: 'Forælder', email: 'f@example.dk', role: 'curator', kraev_forside: false};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const r = (state = 'unknown', basis = 'not_found_in_text') => [{slug: 'maelkeprotein', name: 'Mælk', state, basis}];
    const motor = t => /spor af mælk/.test(t) ? r('trace_risk', 'trace_statement') : /mælk/.test(t) ? r('contains', 'text_match') : r(), RAA = 'Spor af mælk? Nej. kan give spor af mælk. Majs, salt. Netto 400 g';
    cfg.tjek = motor; cfg.ocrTekst = RAA; cfg.ocrRaa = RAA; cfg.ocrFund = motor(RAA);
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: {deklaration: {url: 'd', taget_at: '2026-12-20T10:00:00', id: 9, nr: 9}}, allergens: r('unknown', 'no_text')};
    const t = await start(), d = $('#declEdit');
    await t.lookup('5700000000921'); $('#confirmBtn').onclick(); await vent(30);
    for(const [knap, sted] of [['#klipFoer', RAA.length], ['#klipHer', 0], ['#klipFoer', 0], ['#klipHer', RAA.length]]){
      d.selectionStart = d.selectionEnd = sted; $('#klipHint').hidden = true; $(knap).onclick();
      tjek(knap + ' fra ' + sted + ' sletter ikke det hele', d.value === RAA && $('#klipHint').hidden === false, d.value);
    }
    d.selectionStart = d.selectionEnd = RAA.indexOf('Majs'); $('#klipFoer').onclick();
    tjek('alt før er væk', d.value === 'Majs, salt. Netto 400 g' && $('#klipHint').hidden === true, d.value);
    tjek('markøren står forrest', d.selectionStart === 0 && d.selectionEnd === 0);
    await vent(650);
    tjek('det, der blev slettet, er stadig nævnt', t.forslagTil('maelkeprotein', null) === 'efterse', t.forslagTil('maelkeprotein', null));
    d.selectionStart = d.selectionEnd = d.value.indexOf(' Netto'); $('#klipHer').onclick(); await vent(650);
    tjek('alt efter er væk', d.value === 'Majs, salt.', d.value);
    tjek('det hele kan hentes igen', $('#visHele').hidden === false);
    $('#visHele').onclick();
    tjek('og det er der', d.value === RAA, d.value);
  },

  async intet_svar(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}, {slug: 'aeg', active: true}]}];
    cfg.scan = {found: false, result: 'error', message: 'nede', product: undefined, allergens: []};
    const t = await start();
    await t.lookup('5700000000901');
    tjek('kan prøve igen', $('#proevIgen').hidden === false);
    tjek('OFF nede: varen kan stadig tilføjes', !$('#verdict').classList.contains('uden-svar'));
    const foer = scanKald().length;
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}};
    $('#proevIgen').onclick(); await vent(5);
    tjek('slår den samme vare op', scanKald().length === foer + 1 && scanKald().at(-1).includes('5700000000901'));
    tjek('knapperne er tilbage', $('#proevIgen').hidden === true && !$('#verdict').classList.contains('uden-svar'));

    // et fund, familien ikke tjekker for, må ikke fylde — men et, de gør, skal
    const fund = slug => [{slug, name: slug, state: 'contains', basis: 'text_match', evidence: []}];
    cfg.ocrTekst = 'T';
    const tag = async () => { await $('#ocrFile').onchange({target: {files: [{}], value: ''}}); return $('#ocrStatus').innerHTML; };
    cfg.ocrFund = fund('gluten');
    let s = await tag();
    tjek('gluten nævnes ikke', !/gluten/.test(s) && /fandt ingen af dine allergener/.test(s), s);
    cfg.ocrFund = fund('aeg');
    s = await tag();
    tjek('æg nævnes', /Efterse på pakken.*aeg/.test(s), s);
  },

  // Tjekke og tilføje er samme scan: linjen siger, hvad det blev
  async ny_eller_findes(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start(), A = '5700000000901', txt = () => $('#hosJer').innerHTML;
    cfg.scan = {found: false, result: 'unknown', product: undefined, allergens: []};
    await t.lookup(A);
    tjek('ukendt: ny vare', /Ny vare/.test(txt()) && $('#hosJer').hidden === false, txt());
    cfg.scan = {hos_jer: {tilfoejet: true, bekraeftet: true, af: 'Fo<b>', at: '2026-12-03T10:00:00Z'}};
    await t.lookup(A);
    tjek('findes: hvornår og hvem', /Findes allerede.*Bekræftet.*3\. december.*Fo&lt;b&gt;/.test(txt()), txt());
    cfg.scan = {hos_jer: {tilfoejet: true, bekraeftet: true}, result: 'unverified', allergens: [
      {slug: 'maelkeprotein', name: 'Mælk', state: 'free', basis: 'manual'}, {slug: 'aeg', name: 'Æg', state: 'unknown', basis: 'no_text'}]};
    await t.lookup(A);
    tjek('bekræftet, men ikke for alt', /Sidst besvaret/.test(txt()) && !/mangler/.test(txt()), txt());
    tjek('det siges på selve farven, hvad der mangler', /Der mangler kun svar om æg\. De andre svar gælder stadig/.test($('#explain').textContent) && !/fandt ingenting/.test($('#explain').textContent), $('#explain').textContent);
    cfg.scan.result = 'caution'; cfg.scan.allergens[1].state = 'trace_risk'; await t.lookup(A);
    tjek('er den gul, siges det i linjen', /Der mangler kun svar om æg/.test(txt()), txt());
    cfg.scan.allergens[0].stale = true; await t.lookup(A);
    tjek('er et svar forældet, gælder det ikke stadig', /mangler svar på noget/.test(txt()) && !/gælder stadig/.test(txt() + $('#explain').textContent), txt());
    cfg.scan = {hos_jer: {tilfoejet: true, bekraeftet: false}, result: 'unverified'};
    await t.lookup(A);
    tjek('kun fotograferet', /ikke bekræftet endnu/.test(txt()), txt());
    cfg.scan = {hos_jer: {tilfoejet: true, bekraeftet: true, af: 'F', at: '2026-12-03T10:00:00Z'}, result: 'unsafe',
      allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'contains', basis: 'manual'}]};
    await t.lookup(A);
    tjek('en rød vare er ikke »bekræftet«', /Besvaret 3\. december/.test(txt()) && !/ekræftet/.test(txt()), txt());
    cfg.scan = {hos_jer: {tilfoejet: false, bekraeftet: false}, result: 'unverified', fotos: {front: {id: 1, url: '/x', taget_at: '2026-12-03T10:00:00Z'}}};
    await t.lookup(A);
    tjek('lige fotograferet er ikke længere ny', /Findes allerede/.test(txt()), txt());
    tjek('linjen siger intet om sikkerhed', !/sikker|fri for/i.test(txt()));
    cfg.me = {authenticated: false}; lager.set('allergiscan.prefs.v2', JSON.stringify({allergens: ['maelkeprotein']}));
    await t.refreshAuth(); await t.lookup(A);
    tjek('en fremmed ser den ikke', $('#hosJer').hidden === true);
  },

  async slet_vare(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'admin', ejer: true};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start(), A = '5700000000901', B = '5700000000902';
    await t.lookup(A);
    tjek('admin ser knappen', $('#sletVare').hidden === false);
    $('#sletStart').onclick();
    tjek('intet er slettet af første tryk', SLETTET.length === 0);
    tjek('der spørges, og varen nævnes', /kan ikke fortrydes/.test($('#sletVare').innerHTML) && /Prøve-Rugbrød/.test($('#sletVare').innerHTML));
    $('#sletNej').onclick();
    tjek('fortryd', SLETTET.length === 0 && /sletStart/.test($('#sletVare').innerHTML));

    $('#sletStart').onclick();
    await t.lookup(B);
    tjek('en ny vare arver ikke spørgsmålet', /sletStart/.test($('#sletVare').innerHTML), $('#sletVare').innerHTML);

    $('#sletStart').onclick();
    cfg.sletStatus = 500;
    cfg.underSletning = () => tjek('»Fortryd« lover ikke noget, den ikke kan holde', $('#sletNej').disabled === true);
    await $('#sletJa').onclick();
    cfg.underSletning = null;
    tjek('en fejl siges, og varen står der endnu', /blev ikke slettet/.test($('#sletFejl').textContent) && $('#verdict').hidden === false);
    cfg.sletStatus = 200;
    await $('#sletJa').onclick();
    tjek('den rigtige vare blev slettet', SLETTET.every(e => e === B) && SLETTET.length === 2, SLETTET.join());
    tjek('kortet er væk, og det siges', $('#verdict').hidden === true && /er slettet/.test($('#scanHint').textContent), $('#scanHint').textContent);

    cfg.scan = {found: false, result: 'unknown', product: undefined, allergens: []};
    await t.lookup(A);
    tjek('intet at slette på en ukendt vare', $('#sletVare').hidden === true);
    cfg.scan = {}; cfg.me = {authenticated: true, name: 'F', role: 'curator'};
    await t.refreshAuth(); await t.lookup(A);
    tjek('en curator ser den ikke', $('#sletVare').hidden === true);
  },

  // Den fyldte knap er det næste skridt
  async naeste_skridt(){
    cfg.me = {authenticated: true, name: 'Forælder', role: 'curator'};
    cfg.profiler = [{id: 1, allergens: [{slug: 'maelkeprotein', active: true}]}];
    const t = await start();
    const fyldt = () => ['#ocrBtn', '#frontBtn', '#confirmBtn'].filter(k => !$(k).classList.contains('ghost')).join(), foto = () => fyldt() === '#ocrBtn';
    const FRONT = {front: {id: 1, url: '/x', taget_at: '2026-12-03T10:00:00Z'}};
    const bekraeft = () => $('#ocrBtn').classList.contains('ghost') && !$('#confirmBtn').classList.contains('ghost');

    cfg.scan = {found: false, result: 'unknown', product: undefined, allergens: []};
    await t.lookup('5701234567890');
    tjek('opslaget opdaterer listen', KALD.filter(u => u === '/api/queue').length >= 2, KALD.join(' '));
    tjek('ukendt vare: fotografér', foto() && $('#naesteTrin').hidden === false);
    tjek('bekræft er der stadig', !$('#confirmBtn').hidden);

    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}};
    await t.lookup('5701234567890');
    tjek('kendt vare uden liste: fotografér', foto());

    for(const result of ['unsafe', 'caution']){
      cfg.scan = {result, product: {name: 'X', ingredients_text: null}, allergens: [{slug: 'maelkeprotein',
        name: 'Mælk', state: result === 'unsafe' ? 'contains' : 'trace_risk', basis: 'off_allergen_tag'}]};
      await t.lookup('5701234567890');
      tjek(result + ': fladen siger, hvad det er', /Mælk/.test($('#explain').textContent), $('#explain').textContent);
      tjek(result + ': og lover ikke, at det ikke er en ingrediens', !/ikke som ingrediens/.test($('#explain').textContent));
    }

    const billede = {id: 1, url: '/x', taget_at: '2026-12-03T10:00:00Z'};
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: {front: billede}};
    await t.lookup('5701234567890');
    tjek('forsiden er taget: så deklarationen', !$('#ocrBtn').classList.contains('ghost') && $('#frontBtn').classList.contains('ghost') && $('#frontBtn').classList.contains('gjort'));
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: {deklaration: billede}};
    await t.lookup('5701234567890');
    tjek('ingredienserne er taget: så forsiden', fyldt() === '#frontBtn' && $('#naesteTrin').hidden === false, fyldt());
    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: null}, fotos: {...FRONT, deklaration: billede}};
    await t.lookup('5701234567890');
    tjek('begge er taget: bekræft', bekraeft() && $('#naesteTrin').hidden === true);
    cfg.scan = {result: 'unsafe', product: {name: 'X', ingredients_text: 'Mælk'}, allergens: [{slug: 'maelkeprotein', name: 'Mælk', state: 'contains', basis: 'manual'}]};
    await t.lookup('5701234567890');
    tjek('også en rød vare skal have en forside', fyldt() === '#frontBtn' && /kende den på hylden/.test($('#naesteTrin').textContent), fyldt());

    cfg.scan = {result: 'unverified', product: {name: 'X', ingredients_text: 'Mel, vand'}, fotos: FRONT};
    await t.lookup('5701234567890');
    tjek('med ingrediensliste og forside: bekræft', bekraeft());

    cfg.scan = {found: false, result: 'error', product: undefined, allergens: []};
    await t.lookup('5701234567890');
    tjek('et fejlet opslag påstår ikke, at listen mangler', $('#naesteTrin').hidden === true);
  },

  // headeren skal skrive dansk og aldrig en rå slug
  async headeren(){
    lager.set('allergiscan.prefs.v2', JSON.stringify({allergens: ['maelkeprotein', 'aeg']}));
    const t = await start();
    tjek('navne, ikke slugs', $('#whoLinje').innerHTML === 'Tjekker for <b id="who">Mælk, Æg</b>',
         $('#whoLinje').innerHTML);
    t.prefs.allergens = [];
    t.paintWho();
    tjek('tomt sæt er en hel sætning', $('#whoLinje').innerHTML === '<b id="who">Intet valgt endnu</b>',
         $('#whoLinje').innerHTML);
  },
};

// Billeder sendes med XMLHttpRequest, for kun den kan sige, hvor langt de er. Her er den fetch().
globalThis.ResizeObserver = class { constructor(f){ globalThis.__maal = f; } observe(){} };
globalThis.XMLHttpRequest = class {
  upload = {};
  open(m, u){ this.u = u; }
  abort(){ this.stoppet = true; this.onabort?.(); }
  async send(body){
    for(const p of cfg.fremdrift || []){ this.upload.onprogress?.({lengthComputable: true, loaded: p, total: 100}); await vent(cfg.fremVent || 0); }
    if(cfg.gaarIStaa || this.stoppet) return;
    try {
      const r = await fetch(this.u, {method: 'POST', body});
      if(this.stoppet) return;
      this.status = r.status; this.responseText = JSON.stringify(await r.json()); this.onload();
    } catch { this.onerror(); }
  }
};
// Telefonens lager, når en scene har brug for det. `fuld`: der kan læses og slettes, men ikke gemmes
function lager_(){
  const baser = new Map(), styr = {fuld: false, i: navn => baser.get(navn)};
  globalThis.indexedDB = {open(navn){
    const q = {};
    setTimeout(() => {
      if(!baser.has(navn)) baser.set(navn, new Map());
      const d = baser.get(navn), kopi = v => v === undefined ? v : structuredClone(v);
      q.result = {createObjectStore(){}, close(){}, transaction(){
        const t = {}; let fejl = null;
        t.objectStore = () => ({get: k => ({result: kopi(d.get(k))}), getAll: () => ({result: [...d.values()].map(kopi)}),
          put: (v, k) => { if(styr.fuld) fejl = new Error('QuotaExceeded'); else d.set(k ?? v.noegle, kopi(v)); return {}; }, delete: k => { d.delete(k); return {}; }});
        setTimeout(() => { if(fejl){ t.error = fejl; t.onabort?.(); } else t.oncomplete?.(); }, 1);
        return t;
      }};
      q.onupgradeneeded?.(); q.onsuccess?.();
    }, 1);
    return q;
  }};
  return styr;
}
async function start(){
  await import(MODUL);
  await vent(5);            // opstartens tre kald
  return globalThis.__t;
}

const scene = SCENER[SCENE];
if(!scene){ console.log(JSON.stringify({fejl: 'ukendt scene: ' + SCENE})); process.exit(2); }
try {
  await scene();
} catch (e) {
  console.log(JSON.stringify({fejl: String(e && e.stack || e)}));
  process.exit(3);
}
// exit() venter ikke på et rør: over 8 kB blev svaret klippet over, og en grøn scene så ud som en rød.
process.stdout.write(JSON.stringify({paastande}) + '\n', () => process.exit(paastande.every(p => p.ok) ? 0 : 1));
