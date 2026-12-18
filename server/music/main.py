"""QQ 音乐后端（给小手机用）。

每个访问密钥对应一份独立的 QQ 登录态：一个人用就设一个密钥，想给朋友用就多设几个，
每个人各自扫码、各自一份歌单，互不影响。

环境变量：
  ACCESS_KEY       访问密钥，必填。多个密钥用英文逗号隔开，例如 key1,key2
  ALLOWED_ORIGINS  允许的网页来源，逗号分隔，例如 https://你的名字.github.io。不设置则允许所有来源
  DATA_DIR         登录凭证目录，默认 private-data（里面是登录状态，不要公开）
  PUBLIC_ENROLLMENT  设为 1 才允许玩家自动获得独立访问密钥；默认关闭
  PUBLIC_MAX_USERS   自动注册总名额，默认 35；0 表示不设固定人数上限

启动：
  ACCESS_KEY=你的密钥 uvicorn main:app --host 127.0.0.1 --port 8788
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
import time
import tempfile
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from qqmusic_api import Client, Credential
from qqmusic_api.models.login import QRLoginType
from qqmusic_api.modules.login_utils import QRCodeLoginSession
from qqmusic_api.modules.search import SearchType
from qqmusic_api.modules.song import SongFileInfo, SongFileType

DATA = Path(os.environ.get("DATA_DIR", "private-data"))
DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
PUBLIC_ENROLLMENT = os.environ.get("PUBLIC_ENROLLMENT", "0") == "1"
PUBLIC_MAX_USERS = max(0, int(os.environ.get("PUBLIC_MAX_USERS", "35")))
PUBLIC_PENDING_TTL = 24 * 3600
PUBLIC_PENDING_MAX = 100  # Bound unfinished anonymous enrollments, not registered players.
MIN_FREE_BYTES = 10 * 1024 * 1024

KEYS = []
for _k in os.environ.get("ACCESS_KEY", "").split(","):
    _k = _k.strip()
    if _k and _k not in KEYS:
        KEYS.append(_k)
if not KEYS:
    raise SystemExit("请先设置环境变量 ACCESS_KEY")

# 用来给播放地址签名的服务器密钥（只由你的 ACCESS_KEY 派生，不对外暴露）
SECRET = hashlib.sha256("\n".join(KEYS).encode()).digest()

QUALITIES = (SongFileType.MP3_320, SongFileType.MP3_128, SongFileType.ACC_96)


def khash(key):
    return hashlib.sha256(key.encode()).hexdigest()


class User:
    """一个访问密钥 = 一个用户 = 一份独立的 QQ 登录态。服务器只存密钥的哈希。"""

    def __init__(self, kh, folder, public_created=0):
        self.kh = kh
        self.uid = kh[:16]
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.cred_file = folder / "credential.json"
        self.device = str(folder / "device.json")
        self.client = None
        self.cred = None
        self.last_check = 0.0
        self.reauth_required = False
        self.refresh_lock = asyncio.Lock()
        self.login_task = None
        self.login_state = "idle"  # idle / starting / waiting / connected / error
        self.login_qr = ""
        self.login_err = ""
        self.public_created = public_created
        self.restore_lock = asyncio.Lock()


USERS = []
BY_ID = {}


def add_user(kh, public_created=0):
    if any(u.kh == kh for u in USERS):
        return None
    u = User(kh, DATA / "users" / kh[:16], public_created)
    USERS.append(u)
    BY_ID[u.uid] = u
    return u


for _k in KEYS:
    add_user(khash(_k))

PUBLIC_DB = DATA / "public-users.sqlite3"
# Only hashes are persisted. The raw browser token is returned once.
def public_db():
    fd = os.open(PUBLIC_DB, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    db = sqlite3.connect(PUBLIC_DB, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS public_users (kh TEXT PRIMARY KEY, created INTEGER NOT NULL)")
    return db


with public_db() as _db:
    for _kh, _created in _db.execute("SELECT kh, created FROM public_users"):
        if len(_kh) == 64 and all(c in "0123456789abcdef" for c in _kh):
            add_user(_kh, _created)
_db.close()

URL_CACHE = {}  # token -> (url, expire_ts)

# Account-scoped metadata only; never cache credentials or playable audio.
METADATA_CACHE = OrderedDict()
METADATA_INFLIGHT = {}
METADATA_SLOTS = asyncio.Semaphore(8)
METADATA_MAX = 512
METADATA_WAIT_MAX = 64

async def metadata_request(u, key, ttl, fetch):
    await need(u)
    identity = (u.uid, id(u.client), key)
    now = time.monotonic()
    cached = METADATA_CACHE.get(identity)
    if cached and cached[0] > now:
        METADATA_CACHE.move_to_end(identity)
        return cached[1]
    if identity in METADATA_INFLIGHT:
        return await asyncio.shield(METADATA_INFLIGHT[identity])
    if len(METADATA_INFLIGHT) >= METADATA_WAIT_MAX:
        raise HTTPException(503, "音乐服务正在处理较多请求，请稍后重试")
    client = u.client
    async def run():
        try:
            async with asyncio.timeout(20):
                async with METADATA_SLOTS:
                    if u.client is not client or u.reauth_required:
                        raise HTTPException(401, "not_logged_in")
                    for attempt in range(2):
                        try:
                            result = await asyncio.wait_for(fetch(client), timeout=8)
                            break
                        except (TimeoutError, httpx.TransportError):
                            if attempt:
                                raise
                            await asyncio.sleep(0.3)
                    if u.client is not client or u.reauth_required:
                        raise HTTPException(401, "not_logged_in")
                    METADATA_CACHE[identity] = (time.monotonic()+ttl, result)
                    METADATA_CACHE.move_to_end(identity)
                    while len(METADATA_CACHE)>METADATA_MAX:
                        METADATA_CACHE.popitem(last=False)
                    return result
        except (TimeoutError, httpx.TransportError) as exc:
            print("music metadata temporary failure:", key[0], type(exc).__name__)
            raise HTTPException(504, "QQ 音乐暂时响应超时，请稍后重试") from exc
        except HTTPException:
            raise
        except Exception as exc:
            print("music metadata upstream failure:", key[0], type(exc).__name__, flush=True)
            raise HTTPException(502, "QQ 音乐接口暂时异常，请稍后重试") from exc
        finally:
            METADATA_INFLIGHT.pop(identity,None)
    task=asyncio.create_task(run())
    METADATA_INFLIGHT[identity]=task
    task.add_done_callback(lambda finished: None if finished.cancelled() else finished.exception())
    return await asyncio.shield(task)


# ---------------------------------------------------------------- 凭证 / 客户端
def load_cred(u):
    if not u.cred_file.exists():
        return None
    try:
        return Credential.model_validate(json.loads(u.cred_file.read_text(encoding="utf-8")))
    except Exception:
        return None


def save_cred(u, value):
    fd, temp = tempfile.mkstemp(prefix=".credential-", dir=u.cred_file.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value.model_dump(), handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, u.cred_file)
    finally:
        if os.path.exists(temp):os.unlink(temp)


async def close_client(u):
    for key in list(METADATA_CACHE):
        if key[0]==u.uid:METADATA_CACHE.pop(key,None)
    if u.client is not None:
        try:
            await u.client.__aexit__(None, None, None)
        except Exception:
            pass
    u.client = None


async def open_client(u, cred):
    await close_client(u)
    cli = Client(credential=cred, device_path=u.device)
    await cli.__aenter__()
    u.client, u.cred = cli, cred
    u.reauth_required = False
    u.last_check = 0.0


async def ensure_fresh(u):
    """登录态过期就自动刷新，最多每 30 分钟检查一次。"""
    if not u.client or u.reauth_required:return
    async with u.refresh_lock:
        if not u.client or u.reauth_required or time.time()-u.last_check<1800:return
        cli=u.client
        try:
            expired=await asyncio.wait_for(cli.login.check_expired(),timeout=8)
        except Exception as e:
            u.last_check=time.time()-1740
            print("credential check failed:",type(e).__name__)
            return
        if u.client is not cli:return
        u.last_check=time.time()
        if not expired:return
        try:
            fresh=await asyncio.wait_for(cli.login.refresh_credential(),timeout=12)
            if u.client is not cli:return
            save_cred(u,fresh)
            await open_client(u,fresh)
            u.last_check=time.time()
        except (TimeoutError, httpx.TransportError) as e:
            u.last_check=time.time()-1740
            print("credential refresh temporarily unavailable:",type(e).__name__)
        except Exception as e:
            if u.client is cli or u.client is None:u.reauth_required=True
            print("credential refresh failed:",type(e).__name__)


@asynccontextmanager
async def lifespan(app):
    for u in USERS:
        if u.public_created:
            continue  # Restore player sessions on demand; don't block startup on many QQ calls.
        cred = load_cred(u)
        if cred:
            try:
                await open_client(u, cred)
                u.login_state = "connected"
            except Exception as e:
                print("open client failed:", u.uid, type(e).__name__, e)
    yield
    for u in USERS:
        await close_client(u)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGINS or ["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    max_age=600,
)


HITS = {}


def throttle(ident, bucket, limit, window):
    now = time.time()
    k = bucket + ":" + ident
    arr = [t for t in HITS.get(k, []) if now - t < window]
    if len(arr) >= limit:
        HITS[k] = arr
        raise HTTPException(429, "操作太频繁，请稍后再试")
    arr.append(now)
    HITS[k] = arr


async def auth(x_access_key: str = Header(default="")):
    """校验密钥并返回对应的用户；每个请求只会碰到自己那份登录态。"""
    given = khash(x_access_key)
    found = None
    for u in USERS:
        if hmac.compare_digest(given, u.kh):
            found = u
    if found is None:
        raise HTTPException(401, "bad access key")
    if found.public_created:
        throttle("all", "public-api", 360, 60)
        throttle(found.uid, "public-api-user", 80, 60)
    throttle(found.uid, "api", 240, 60)
    if found.public_created and found.client is None and found.cred_file.exists():
        async with found.restore_lock:
            if found.client is None and (not found.login_task or found.login_task.done()):
                cred = load_cred(found)
                if cred:
                    try:
                        await asyncio.wait_for(open_client(found, cred), timeout=8)
                        found.login_state = "connected"
                    except Exception as exc:
                        print("public session restore failed:", type(exc).__name__, flush=True)
                        raise HTTPException(503, "音乐登录状态暂时无法恢复，请稍后重试") from exc
    return found


def prune_pending_public(now, db):
    """Only reclaim unused QR enrollments; never discard a saved QQ login."""
    expired = [
        u for u in USERS
        if u.public_created and now - u.public_created >= PUBLIC_PENDING_TTL
        and u.client is None and not u.cred_file.exists()
        and (u.login_task is None or u.login_task.done())
    ]
    for u in expired:
        db.execute("DELETE FROM public_users WHERE kh = ?", (u.kh,))
    return expired


@app.post("/api/music/enroll")
async def enroll(request: Request):
    if not PUBLIC_ENROLLMENT:
        raise HTTPException(403, "自动连接暂未开放")
    # CORS alone is not authentication; the global rate and persisted quota
    # bound anonymous provisioning even if a non-browser forges Origin.
    origin = request.headers.get("origin", "")
    if not origin or origin not in ORIGINS or origin == "*":
        raise HTTPException(403, "请从小手机网站打开音乐")
    throttle("all", "enroll", 5, 60)
    now = int(time.time())
    key = secrets.token_urlsafe(32)
    kh = khash(key)
    db = public_db()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            expired = prune_pending_public(now, db)
            count = db.execute("SELECT COUNT(*) FROM public_users").fetchone()[0]
            if PUBLIC_MAX_USERS and count >= PUBLIC_MAX_USERS:
                raise HTTPException(429, "音乐连接名额已满，请联系站长")
            expired_hashes={u.kh for u in expired}
            pending=sum(1 for u in USERS if u.public_created and u.kh not in expired_hashes and not u.cred_file.exists())
            if pending >= PUBLIC_PENDING_MAX:
                raise HTTPException(429, "等待扫码人数较多，请稍后重试")
            if shutil.disk_usage(DATA).free < MIN_FREE_BYTES:
                raise HTTPException(503, "音乐服务存储空间不足，请联系站长")
            db.execute("INSERT INTO public_users (kh, created) VALUES (?, ?)", (kh, now))
        for u in expired:
            USERS.remove(u)
            BY_ID.pop(u.uid, None)
        add_user(kh, now)
    finally:
        db.close()
    return {"key": key}


async def need(u):
    if u.client is None:
        raise HTTPException(401, "not_logged_in")
    await ensure_fresh(u)
    if u.reauth_required or u.client is None:
        raise HTTPException(401, "not_logged_in")
    return u.client


# ---------------------------------------------------------------- 数据整理
def dump(obj):
    try:
        return obj.model_dump()
    except Exception:
        return obj


def norm_song(s):
    singer = s.get("singer") or []
    album = s.get("album") or {}
    f = s.get("file") or {}
    pay = s.get("pay") or {}
    am = album.get("mid") or str(album.get("pmid", "")).split("_")[0]
    return {
        "mid": s.get("mid", ""),
        "id": s.get("id", 0),
        "title": s.get("title") or s.get("name", ""),
        "artist": "、".join((x.get("name") or x.get("title") or "") for x in singer),
        "album": album.get("title") or album.get("name", ""),
        "art": f"https://y.gtimg.cn/music/photo_new/T002R300x300M000{am}.jpg" if am else "",
        "duration": s.get("interval", 0),
        "type": s.get("type", 0),
        "mediaMid": f.get("media_mid", ""),
        "vip": bool(pay.get("pay_play") or pay.get("pay_month")),
    }


def find_songs(obj):
    """在任意结构里找出像歌曲的字典（搜索结果的层级不固定，所以递归找）。"""
    out = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("mid") and (x.get("title") or x.get("name")) and "singer" in x:
                out.append(x)
                return
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(obj)
    return out


# ---------------------------------------------------------------- 基础接口
@app.get("/api/music/health")
async def health():
    return {"ok": True}


@app.get("/api/music/status")
async def status(u: User = Depends(auth)):
    # Status is a local snapshot; actual music requests still validate credentials.
    return {"connected": u.client is not None and not u.reauth_required, "musicid": str(getattr(u.cred, "musicid", "")) if u.cred and not u.reauth_required else ""}


# ---------------------------------------------------------------- 扫码登录
async def login_job(u):
    try:
        async with Client(device_path=u.device) as c:
            sess = QRCodeLoginSession(c.login, QRLoginType.MOBILE, timeout_seconds=180)
            qr = await sess.get_qrcode()
            u.login_qr = "data:image/png;base64," + base64.b64encode(qr.data).decode()
            u.login_state = "waiting"
            cred = await sess.wait_qrcode_login()
            save_cred(u, cred)
        await open_client(u, cred)
        u.login_state = "connected"
    except asyncio.CancelledError:
        u.login_state = "idle"
        raise
    except Exception as e:
        u.login_state = "error"
        u.login_err = type(e).__name__


@app.post("/api/music/login/start")
async def login_start(u: User = Depends(auth)):
    if u.login_task and not u.login_task.done() and u.login_qr:
        return {"qr": u.login_qr}
    if u.public_created:
        throttle("all", "public-qr", 20, 60)
        active = sum(bool(x.public_created and x.login_task and not x.login_task.done()) for x in USERS)
        if active >= 6 and not (u.login_task and not u.login_task.done()):
            raise HTTPException(429, "同时扫码人数较多，请稍后重试")
    throttle(u.uid, "ls", 5, 600)
    if not u.login_task or u.login_task.done():
        u.login_state, u.login_qr, u.login_err = "starting", "", ""
        u.login_task = asyncio.create_task(login_job(u))
    for _ in range(60):
        if u.login_qr or u.login_state == "error":
            break
        await asyncio.sleep(0.25)
    if not u.login_qr:
        raise HTTPException(502, "获取二维码失败：" + (u.login_err or "超时"))
    return {"qr": u.login_qr}


@app.get("/api/music/login/status")
async def login_status(u: User = Depends(auth)):
    if u.login_state in ("starting","waiting"):
        return {"state":u.login_state,"error":u.login_err}
    state = "error" if u.reauth_required else "connected" if u.client is not None else u.login_state
    return {"state": state, "error": "登录已过期，请重新扫码" if u.reauth_required else u.login_err}


@app.post("/api/music/logout")
async def logout(u: User = Depends(auth)):
    if u.login_task and not u.login_task.done():
        u.login_task.cancel()
    await close_client(u)
    for token in list(URL_CACHE):
        try:
            if read_token(token)["u"] == u.uid:
                URL_CACHE.pop(token, None)
        except HTTPException:
            URL_CACHE.pop(token, None)
    u.cred = None
    u.reauth_required = False
    u.last_check = 0.0
    u.login_state = "idle"
    try:
        u.cred_file.unlink()
    except FileNotFoundError:
        pass
    return {"ok": True}


# ---------------------------------------------------------------- 歌单 / 搜索 / 歌词
@app.get("/api/music/playlists")
async def playlists(u: User = Depends(auth)):
    res = await metadata_request(u,("playlists",),45,lambda cli:cli.user.get_created_songlist(int(u.cred.musicid)))
    out = []
    for p in res.playlists:
        d = dump(p)
        out.append({
            "id": d.get("id"),
            "title": d.get("title") or d.get("name") or "",
            "songnum": d.get("songnum", 0),
            "cover": d.get("picurl") or d.get("cover") or "",
        })
    return {"playlists": out}


@app.get("/api/music/playlist")
async def playlist(id: int, page: int = 1, num: int = 30, u: User = Depends(auth)):
    res = await metadata_request(u,("playlist",id,page,num),60,lambda cli:cli.songlist.get_detail(id,num=num,page=page))
    d = dump(res)
    info = d.get("info") or {}
    songs = [norm_song(s) for s in (d.get("songs") or [])]
    total = int(info.get("songnum", 0) or 0)
    return {
        "title": info.get("title", ""),
        "cover": info.get("picurl", ""),
        "total": total,
        "page": page,
        "songs": songs,
        "hasMore": bool(songs) and page * num < total,
    }


@app.get("/api/music/search")
async def search(q: str, page: int = 1, num: int = 20, u: User = Depends(auth)):
    res = await metadata_request(u,("search",q,page,num),60,lambda cli:cli.search.search_by_type(q,SearchType.SONG,num=num,page=page))
    seen, songs = set(), []
    for s in find_songs(dump(res)):
        n = norm_song(s)
        if n["mid"] and n["mid"] not in seen:
            seen.add(n["mid"])
            songs.append(n)
    return {"songs": songs, "page": page}


@app.get("/api/music/lyric")
async def lyric(mid: str, u: User = Depends(auth)):
    res = await metadata_request(u,("lyric",mid),600,lambda cli:cli.lyric.get_lyric(mid,trans=True))
    d = dump(res)
    return {"lrc": d.get("lyric", ""), "trans": d.get("trans", "")}


# ---------------------------------------------------------------- 播放
PLAYBACK_SLOTS = asyncio.Semaphore(6)

async def upstream_url(u, mid, media_mid=None, song_type=0, standard=False):
    try:
        async with asyncio.timeout(24):
            async with PLAYBACK_SLOTS:
                for attempt in range(2):
                    try:
                        return await asyncio.wait_for(_upstream_url(u, mid, media_mid, song_type, standard), timeout=10)
                    except (TimeoutError, httpx.TransportError):
                        if attempt:
                            raise
                        await asyncio.sleep(0.3)
    except (TimeoutError, httpx.TransportError) as exc:
        print("music playback temporary failure:", type(exc).__name__)
        raise HTTPException(504, "QQ 音乐播放地址请求超时，请重试") from exc
    except HTTPException:
        raise
    except Exception as exc:
        print("music playback upstream failure:", type(exc).__name__, flush=True)
        raise HTTPException(502, "QQ 音乐音源接口暂时异常，请稍后重试") from exc

async def _upstream_url(u, mid, media_mid=None, song_type=0, standard=False):
    cli = await need(u)
    if not media_mid:
        detail = await cli.song.get_detail(mid)
        track = getattr(detail, "track", None)
        if track is None:
            many = getattr(detail, "tracks", None)
            track = many[0] if many else None
        if track is None:
            raise HTTPException(404, "song not found")
        media_mid = getattr(getattr(track, "file", None), "media_mid", "") or None
        song_type = getattr(track, "type", 0)
    info = SongFileInfo(mid=mid, media_mid=media_mid or None, song_type=song_type or 0)
    # TwT can request a mobile-friendly stream. Only use URLs granted by QQ.
    qualities = (SongFileType.MP3_128, SongFileType.ACC_96, SongFileType.MP3_320) if standard else QUALITIES
    for quality in qualities:
        res = await cli.song.get_song_urls(file_info=[info], file_type=quality, credential=u.cred)
        for row in getattr(res, "data", []):
            purl = getattr(row, "purl", "")
            if purl and getattr(row, "result", 0) == 0:
                if purl.startswith("http"):
                    url = purl
                else:
                    sip = getattr(res, "sip", None) or []
                    base = str(sip[0]) if sip else "https://isure.stream.qqmusic.qq.com/"
                    url = base.rstrip("/") + "/" + purl.lstrip("/")
                return url, quality.name
    raise HTTPException(403, "没有可播放的地址（可能需要会员，或该歌曲不可用）")


def make_token(u, mid, media_mid, typ, ttl=6 * 3600, standard=False):
    payload = json.dumps(
        {"u": u.uid, "m": mid, "mm": media_mid, "t": typ, "std": standard, "e": int(time.time()) + ttl},
        separators=(",", ":"),
    )
    b = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    sig = hmac.new(SECRET, b.encode(), hashlib.sha256).hexdigest()[:32]
    return b + "." + sig


def read_token(token):
    try:
        b, sig = token.split(".", 1)
        good = hmac.new(SECRET, b.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, good):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)))
        if data["e"] < time.time() or data["u"] not in BY_ID:
            raise ValueError
        return data
    except Exception:
        raise HTTPException(403, "bad or expired token")


class SongReq(BaseModel):
    standard: bool = False
    mid: str
    mediaMid: str = ""
    type: int = 0


@app.post("/api/music/song")
async def song(req: SongReq, u: User = Depends(auth)):
    url, quality = await upstream_url(u, req.mid, req.mediaMid or None, req.type, req.standard)
    token = make_token(u, req.mid, req.mediaMid, req.type, standard=req.standard)
    now = time.time()
    for k in [k for k, v in URL_CACHE.items() if v[1] <= now]:
        URL_CACHE.pop(k, None)
    if len(URL_CACHE) >= 512:
        URL_CACHE.pop(next(iter(URL_CACHE)), None)
    URL_CACHE[token] = (url, now + 120)
    # direct：让手机直接向 QQ 的音源服务器取音频（手机在国内，不受海外 IP 限制）；url：经本服务器转发（备用）
    return {"url": f"/api/music/stream/{token}", "direct": variants(url)[0], "quality": quality}


UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")


def fetch_headers(range_header=None):
    h = {"User-Agent": UA, "Referer": "https://y.qq.com/", "Origin": "https://y.qq.com"}
    if range_header:
        h["Range"] = range_header
    return h


def variants(url):
    base = url.split("://", 1)[1] if "://" in url else url
    return ["https://" + base]


@app.get("/api/music/stream/{token}")
async def stream(token: str, request: Request):
    data = read_token(token)
    u = BY_ID[data["u"]]  # 播放地址只用签发它的那个用户的登录态去取
    if u.client is None or u.reauth_required:
        raise HTTPException(401, "not_logged_in")
    if u.public_created:
        throttle("all", "public-stream", 240, 60)
        throttle(u.uid, "public-stream-user", 40, 60)
    now = time.time()
    hit = URL_CACHE.get(token)
    if hit and hit[1] > now:
        url = hit[0]
    else:
        url, _ = await upstream_url(u, data["m"], data.get("mm") or None, data.get("t", 0), data.get("std", False))
        URL_CACHE[token] = (url, now + 120)
        for k in [k for k, v in URL_CACHE.items() if v[1] < now]:
            URL_CACHE.pop(k, None)
    rng = request.headers.get("range")
    last = "no upstream"
    for v in variants(url):
        http = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10), follow_redirects=True)
        try:
            r = await http.send(http.build_request("GET", v, headers=fetch_headers(rng)), stream=True)
        except Exception as e:
            last = type(e).__name__
            print("stream connect fail", v.split("?")[0], last)
            await http.aclose()
            continue
        if r.status_code >= 400:
            last = f"upstream {r.status_code}"
            print("stream upstream status", r.status_code, v.split("?")[0])
            await r.aclose()
            await http.aclose()
            if r.status_code in (401,403):
                URL_CACHE.pop(token,None)
                raise HTTPException(403,"QQ 音乐音源服务拒绝播放，请确认账号授权或在 QQ 音乐官方客户端播放")
            continue
        out = {k: r.headers[k] for k in ("content-length", "content-range", "accept-ranges") if k in r.headers}
        out.setdefault("accept-ranges", "bytes")
        ct = r.headers.get("content-type", "")
        if ct.lower().startswith(("text/", "application/json", "application/xml", "application/xhtml")):
            print("music stream returned non-audio response", flush=True)
            await r.aclose()
            await http.aclose()
            URL_CACHE.pop(token, None)
            raise HTTPException(502, "QQ 音乐音源未返回有效音频，请稍后重试")
        if not ct or ct.startswith("application/") or "octet" in ct:
            ct = "audio/mp4" if ".m4a" in v.split("?")[0] else "audio/mpeg"
        out["content-type"] = ct

        async def gen(r=r, http=http):
            try:
                async for chunk in r.aiter_raw():
                    yield chunk
            finally:
                await r.aclose()
                await http.aclose()

        return StreamingResponse(gen(), status_code=r.status_code, headers=out, media_type=ct)
    URL_CACHE.pop(token, None)
    raise HTTPException(502, last)
