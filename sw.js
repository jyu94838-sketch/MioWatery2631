/* Miao: cache only the public application shell, never user data or APIs. */
const SHELL_CACHE='miao-public-shell-v33';
const ROOT=new URL('./',self.registration.scope);
const INDEX_URL=new URL('index.html',ROOT);
const ONLINE_URL=new URL('online.js?v=17',ROOT);
const THREADS_URL=new URL('threads.html?v=3',ROOT);
function isShell(url){return url.origin===ROOT.origin&&(url.pathname===ROOT.pathname||url.pathname===INDEX_URL.pathname)}
async function cacheResponse(cache,key,res,kind){if(!res.ok||res.type==='opaque')return;const type=res.headers.get('content-type')||'';if(kind==='html'&&!type.includes('text/html'))return;if(kind==='js'&&!/javascript|ecmascript/i.test(type))return;await cache.put(key,res.clone())}
self.addEventListener('install',event=>{self.skipWaiting();event.waitUntil((async()=>{const cache=await caches.open(SHELL_CACHE);await Promise.allSettled([[ROOT.href,'html'],[ONLINE_URL.href,'js'],[THREADS_URL.href,'html']].map(async([url,kind])=>{const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),4000);try{const res=await fetch(url,{cache:'no-cache',signal:controller.signal});await cacheResponse(cache,url,res,kind)}finally{clearTimeout(timer)}}))})().catch(()=>{}))});
self.addEventListener('activate',event=>event.waitUntil((async()=>{for(const name of await caches.keys())if(name.startsWith('miao-public-shell-')&&name!==SHELL_CACHE)await caches.delete(name);await self.clients.claim()})()));
self.addEventListener('fetch',event=>{const req=event.request;if(req.method!=='GET')return;const url=new URL(req.url),nav=req.mode==='navigate'&&isShell(url),js=url.origin===ROOT.origin&&url.pathname===ONLINE_URL.pathname;if(!nav&&!js&&url.href!==THREADS_URL.href)return;
 if(nav&&url.searchParams.has('miao_update')){event.respondWith(fetch(req,{cache:'reload'}));return;}
 const key=nav?ROOT.href:url.href,kind=js?'js':'html';const cachePromise=caches.open(SHELL_CACHE).catch(()=>null);const network=fetch(req,{cache:'no-store'});const update=network.then(async res=>{const copy=res.clone();const cache=await cachePromise;if(cache)await cacheResponse(cache,key,copy,kind)}).catch(()=>{});event.waitUntil(update);
 event.respondWith((async()=>{const cache=await cachePromise,cached=cache&&await cache.match(key);if(!cached)return network;try{const res=await Promise.race([network,new Promise(resolve=>setTimeout(()=>resolve(null),3500))]);return res&&res.ok?res:cached}catch(_){return cached}})());
});

// 点通知：回到小手机，并打开对应聊天
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const pid = (e.notification.data || {}).pid || '';
  e.waitUntil((async () => {
    const list = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const c of list) {
      if ('focus' in c) { await c.focus(); c.postMessage({ type: 'open-chat', pid }); return; }
    }
    if (self.clients.openWindow) await self.clients.openWindow('./' + (pid ? '?openChat=' + encodeURIComponent(pid) : ''));
  })());
});

// 预留：以后做服务器 Web Push 时，推送内容在这里显示
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) {}
  e.waitUntil(self.registration.showNotification(d.title || '水汪汪Miao版', {
    body: d.body || '', tag: d.tag || 'push', data: d.data || {}, icon: d.icon, renotify: true
  }));
});
