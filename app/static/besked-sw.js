/* To ting: beskeder, og at appen kan ÅBNES uden signal (0.48.0).

   Her gemmes kun skallen: selve siden og stregkodelæseren. ALDRIG et svar fra /api, for
   et gemt svar ville ligne et nyt. Det, telefonen ved om varerne uden net, gemmer siden
   selv, med dato på, se KOPI i index.html. Siden hentes frisk, når der er net, så en
   rettelse, eller en version, der er rullet tilbage, når ud med det samme. */
const SKAL = 'skal-1', VENT = 5000;
const FAST = ['/', '/static/icon.svg', '/static/app.webmanifest', '/static/ikon-192.png'];

self.addEventListener('install', e => {
  self.skipWaiting();
  // Slår det fejl, virker beskederne stadig.
  e.waitUntil(caches.open(SKAL).then(c => c.addAll(FAST)).catch(() => {}));
});
self.addEventListener('activate', e => e.waitUntil((async () => {
  for(const n of await caches.keys()) if(n !== SKAL) await caches.delete(n);
  await self.clients.claim();
})()));

async function gem(noegle, svar){
  const c = await caches.open(SKAL), sti = new URL(noegle.url || noegle, location.origin).pathname;
  // Én udgave af hver fil: ?v= skifter, når stregkodelæseren opdateres.
  for(const k of await c.keys()) if(new URL(k.url).pathname === sti) await c.delete(k);
  await c.put(noegle, svar);
}
async function frisk(e, noegle){
  const hent = fetch(e.request).then(r => {
    if(r.ok) e.waitUntil(gem(noegle, r.clone()).catch(() => {}));
    return r;
  });
  hent.catch(() => {});
  const r = await Promise.race([hent, new Promise(ok => setTimeout(ok, VENT))]).catch(() => null);
  if(r && r.status < 500) return r;
  return await (await caches.open(SKAL)).match(noegle) || r || hent;
}
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if(e.request.method !== 'GET' || u.origin !== location.origin) return;
  if(e.request.mode === 'navigate' && u.pathname === '/') e.respondWith(frisk(e, '/'));
  else if(u.pathname.startsWith('/static/vendor/') && u.search)
    e.respondWith(caches.open(SKAL).then(c => c.match(e.request)).then(r => r || frisk(e, e.request)));
  // Ikoner: vis det gemte med det samme, og hent et nyt til næste gang.
  else if(u.pathname.startsWith('/static/'))
    e.respondWith(caches.open(SKAL).then(c => c.match(e.request)).then(r => { const ny = frisk(e, e.request); ny.catch(() => {}); return r || ny; }));
});

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data.json(); } catch { /* vis den alligevel: telefonen kræver det */ }
  const n = Number(d.antal) || 0;
  e.waitUntil(self.registration.showNotification(
    d.proev ? 'Det virker' : n === 1 ? '1 vare venter på svar' : n > 1 ? `${n} varer venter på svar` : 'Der er noget, der venter på svar',
    {
      body: d.proev ? 'Du får besked her, når nogen har sendt en vare, I skal svare på.' : 'Åbn AllergiScan for at svare.',
      icon: '/static/ikon-192.png', badge: '/static/ikon-192.png', lang: 'da',
      tag: d.proev ? 'proev' : 'mangler-svar', renotify: true,
    }));
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil((async () => {
    const aabne = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    if(aabne.length){
      await aabne[0].focus();
      aabne[0].postMessage({vis: 'koe'});
    }else await self.clients.openWindow('/?vis=koe');
  })());
});
