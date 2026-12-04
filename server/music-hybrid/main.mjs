// Isolated preview service. Keep the existing Python service in production until verified.
import { createServer } from 'node:http';
import { timingSafeEqual } from 'node:crypto';
import handleRequest from '@yakult-green-tea/qq-music-api/serverless';
import { createMqttListenOver } from '@yakult-green-tea/qq-music-api/mqtt';

const secret = process.env.MIO_QQ_SESSION_SECRET;
const access = process.env.MIO_HYBRID_TEST_ACCESS;
const origin = 'https://jyu94838-sketch.github.io';
const sessions = new Map();
const allowed = new Set(['/login/channels', '/login/qr/key', '/login/qr/create', '/login/qr/check', '/login/qr/cancel']);
const connect = (url, protocol, handlers) => new Promise((resolve, reject) => {
  const ws = new WebSocket(url, protocol);
  ws.binaryType = 'arraybuffer';
  const timer = setTimeout(() => { ws.close(); reject(new Error('Connection timeout')); }, 10000);
  ws.addEventListener('open', () => {
    clearTimeout(timer);
    resolve({ send: data => ws.send(data), close: () => ws.close() });
  }, { once: true });
  ws.addEventListener('message', e => handlers.message(e.data));
  ws.addEventListener('close', () => { clearTimeout(timer); reject(new Error('Connection closed')); handlers.close(); });
  ws.addEventListener('error', () => { clearTimeout(timer); const err = new Error('Connection error'); reject(err); handlers.error(err); });
});
const listen = createMqttListenOver(connect);
const relay = {
  async open(id, image, ttlMs) {
    const old = sessions.get(id);
    if (old) return old.listener.ready;
    if (sessions.size >= 20) throw new Error('Too many pending sign-ins');
    const events = [];
    const lifetime = Math.min(Math.max(Number(ttlMs) || 180000, 1000), 240000);
    const listener = listen(id, event => { if (events.length < 40) events.push(event); }, lifetime);
    const expiry = setTimeout(() => { listener.close(); sessions.delete(id); }, lifetime + 60000);
    sessions.set(id, { image, events, listener, expiry });
    try { await listener.ready; } catch (e) { await this.close(id); throw e; }
  },
  async image(id) { const s = sessions.get(id); if (!s) throw new Error('QR expired'); return s.image; },
  async poll(id) { return sessions.get(id)?.events.slice() ?? []; },
  async close(id) { const s = sessions.get(id); if (s) { clearTimeout(s.expiry); s.listener.close(); sessions.delete(id); } }
};
function authorized(value) {
  if (!access || !value) return false;
  const a = Buffer.from(value), b = Buffer.from(access);
  return a.length === b.length && timingSafeEqual(a, b);
}
function send(res, status, body) {
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'private, no-store', 'Access-Control-Allow-Origin': origin, 'Access-Control-Allow-Headers': 'X-Mio-Preview-Access', 'Access-Control-Allow-Methods': 'GET, OPTIONS', 'Vary': 'Origin' });
  res.end(JSON.stringify(body));
}
createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'https://qr-preview.invalid');
    if (req.headers.origin && req.headers.origin !== origin) return send(res, 403, { detail: 'Origin not allowed' });
    if (req.method === 'OPTIONS') return send(res, 200, { ok: true });
    if (req.method !== 'GET') return send(res, 405, { detail: 'Method not allowed' });
    if (url.pathname === '/health') return send(res, 200, { ok: true, configured: !!(access && secret) });
    if (!allowed.has(url.pathname)) return send(res, 404, { detail: 'Not found' });
    if (!access || !secret) return send(res, 503, { detail: 'Preview not configured' });
    if (!authorized(req.headers['x-mio-preview-access'])) return send(res, 401, { detail: 'Unauthorized' });
    if (url.pathname === '/login/qr/key' && url.searchParams.get('channel') !== 'qqmusic') return send(res, 400, { detail: 'Unsupported channel' });
    const response = await handleRequest(new Request(url), {
      QQ_SESSION_SECRET: secret,
      QQ_PLAYBACK_HINTS_ENABLED: '0', QQ_PLAYBACK_FALLBACK_ENABLED: '0', QQ_UNVERIFIED_WRITES_ENABLED: '0'
    }, { qqRelay: relay });
    return send(res, response.status, await response.json());
  } catch (error) {
    console.error('QR preview request failed', error instanceof Error ? error.name : 'unknown');
    return send(res, 502, { detail: 'QR preview temporarily unavailable' });
  }
}).listen(Number(process.env.PORT || 8789), '0.0.0.0');
