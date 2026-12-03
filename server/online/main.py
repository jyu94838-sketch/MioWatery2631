"""Independent human-to-human messaging service. No AI or music credentials."""
import base64
import hashlib
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

DATA = Path(os.environ.get('DATA_DIR', os.environ.get('RAILWAY_VOLUME_MOUNT_PATH','./data')))
DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
DB = DATA / 'online.sqlite3'
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get('ALLOWED_ORIGINS', 'https://jyu94838-sketch.github.io').split(','), allow_methods=['GET','POST'], allow_headers=['Authorization','Content-Type'], max_age=3600)

@app.middleware('http')
async def limits(request, call_next):
    if (DATA / 'online-maintenance.flag').exists() and request.url.path != '/health' and request.method != 'OPTIONS':
        return JSONResponse({'detail':'联机服务维护中，请稍后重试'}, status_code=503, headers={'Retry-After':'60','Cache-Control':'no-store'})
    if request.method == 'POST':
        try:
            n=int(request.headers.get('content-length','0'))
        except ValueError:
            n=0
        if n<=0 or n>1000000:
            return JSONResponse({'detail':'请求内容过大或长度无效'},status_code=413)
    response=await call_next(request)
    response.headers['Cache-Control']='no-store'
    return response

@contextmanager
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    try:
        with c:
            yield c
    finally:
        c.close()

class PgRow(dict):
    def __getitem__(self, key):
        return tuple(self.values())[key] if isinstance(key, int) else super().__getitem__(key)

def pg_row_factory(cursor):
    names = [col.name for col in cursor.description] if cursor.description else []
    return lambda values: PgRow(zip(names, values))

def pg_connect():
    import psycopg
    return psycopg.connect(os.environ['DATABASE_URL'], password=os.environ['DATABASE_PASSWORD'],
                           connect_timeout=10, sslmode='require', row_factory=pg_row_factory)

class PgAdapter:
    def __init__(self, conn):
        self.conn = conn
    def execute(self, sql, params=()):
        if sql == 'BEGIN IMMEDIATE':
            return self.conn.execute('SELECT pg_advisory_xact_lock(62483101)')
        if sql == 'PRAGMA page_count':
            return self.conn.execute("SELECT coalesce(sum(pg_total_relation_size(c.oid)),0) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='mio_online_private' AND c.relkind='r'")
        if sql == 'PRAGMA page_size':
            return self.conn.execute('SELECT 1')
        if sql.startswith('INSERT OR IGNORE INTO '):
            sql = sql.replace('INSERT OR IGNORE INTO ', 'INSERT INTO ', 1) + ' ON CONFLICT DO NOTHING'
        sql = sql.replace('ORDER BY is_admin DESC,rowid', 'ORDER BY is_admin DESC,legacy_order')
        sql = sql.replace('max(read_cursor,?)', 'greatest(read_cursor,?)')
        sql = sql.replace('CASE WHEN ? THEN', 'CASE WHEN ? <> 0 THEN')
        sql = sql.replace('WHEN bucket=excluded.bucket THEN n+1', 'WHEN limits.bucket=excluded.bucket THEN limits.n+1')
        return self.conn.execute(sql.replace('?', '%s'), params)

SQLITE_DB = db
USE_POSTGRES = os.environ.get('ONLINE_DB_BACKEND') == 'postgres'

@contextmanager
def db():
    if not USE_POSTGRES:
        with SQLITE_DB() as c:
            yield c
        return
    with pg_connect() as conn:
        conn.execute('SET LOCAL search_path TO mio_online_private, pg_catalog')
        conn.execute('SELECT pg_advisory_xact_lock(62483101)')
        yield PgAdapter(conn)

if not USE_POSTGRES:
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, name TEXT NOT NULL, avatar TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS links(a TEXT NOT NULL REFERENCES users(id), b TEXT NOT NULL REFERENCES users(id), sender TEXT NOT NULL, accepted INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(a,b));
        CREATE TABLE IF NOT EXISTS blocks(owner TEXT NOT NULL, peer TEXT NOT NULL, PRIMARY KEY(owner,peer));
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT NOT NULL, recipient TEXT NOT NULL, nonce TEXT NOT NULL, content TEXT NOT NULL, image TEXT NOT NULL DEFAULT '', t INTEGER NOT NULL, read_at INTEGER, UNIQUE(sender,nonce));
        CREATE INDEX IF NOT EXISTS pair_messages ON messages(sender,recipient,id);
        CREATE INDEX IF NOT EXISTS unread_pair_messages ON messages(sender,recipient,id) WHERE read_at IS NULL;
        CREATE INDEX IF NOT EXISTS read_pair_messages ON messages(sender,recipient,id) WHERE read_at IS NOT NULL;
        CREATE INDEX IF NOT EXISTS links_by_b ON links(b,a);
        CREATE TABLE IF NOT EXISTS limits(k TEXT PRIMARY KEY, bucket INTEGER NOT NULL, n INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS chat_groups(id TEXT PRIMARY KEY, name TEXT NOT NULL, creator TEXT NOT NULL REFERENCES users(id));
        CREATE TABLE IF NOT EXISTS group_members(gid TEXT NOT NULL REFERENCES chat_groups(id), uid TEXT NOT NULL REFERENCES users(id), inviter TEXT NOT NULL REFERENCES users(id), accepted INTEGER NOT NULL DEFAULT 0, joined_after INTEGER NOT NULL DEFAULT 0, read_cursor INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(gid,uid));
        CREATE TABLE IF NOT EXISTS group_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, gid TEXT NOT NULL REFERENCES chat_groups(id), sender TEXT NOT NULL REFERENCES users(id), nonce TEXT NOT NULL, content TEXT NOT NULL, image TEXT NOT NULL DEFAULT '', t INTEGER NOT NULL, UNIQUE(gid,sender,nonce));
        CREATE INDEX IF NOT EXISTS group_msg_idx ON group_messages(gid,id);
        CREATE INDEX IF NOT EXISTS group_members_by_uid ON group_members(uid,gid);
        CREATE TABLE IF NOT EXISTS group_bots(id TEXT PRIMARY KEY,gid TEXT NOT NULL REFERENCES chat_groups(id),owner TEXT NOT NULL REFERENCES users(id),name TEXT NOT NULL,avatar TEXT NOT NULL DEFAULT '',active INTEGER NOT NULL DEFAULT 1,last_trigger INTEGER NOT NULL DEFAULT 0,last_claim INTEGER NOT NULL DEFAULT 0,claim_token TEXT NOT NULL DEFAULT '',claim_fingerprint TEXT NOT NULL DEFAULT '');
        ''')
        # NULL identifies older rows that predate the photo/sticker distinction.
        for table in ('messages','group_messages'):
            if 'sticker' not in {r['name'] for r in c.execute('PRAGMA table_info('+table+')')}:
                c.execute('ALTER TABLE '+table+' ADD COLUMN sticker INTEGER')
        for column,kind in [('ai_allowed','INTEGER NOT NULL DEFAULT 0'),('ai_since','INTEGER NOT NULL DEFAULT 0'),('memory_allowed','INTEGER NOT NULL DEFAULT 0'),('memory_since','INTEGER NOT NULL DEFAULT 0'),('is_admin','INTEGER NOT NULL DEFAULT 0'),('muted_until','INTEGER NOT NULL DEFAULT 0')]:
            if column not in {r['name'] for r in c.execute('PRAGMA table_info(group_members)')}:
                c.execute('ALTER TABLE group_members ADD COLUMN '+column+' '+kind)
        if 'bot_id' not in {r['name'] for r in c.execute('PRAGMA table_info(group_messages)')}:
            c.execute('ALTER TABLE group_messages ADD COLUMN bot_id TEXT')
        if 'anonymous' not in {r['name'] for r in c.execute('PRAGMA table_info(group_messages)')}:
            c.execute('ALTER TABLE group_messages ADD COLUMN anonymous INTEGER NOT NULL DEFAULT 0')
    
else:
    with db() as c:
        if not c.execute("SELECT to_regclass('mio_online_private.users')").fetchone()[0]:
            raise RuntimeError('PostgreSQL schema not initialized')

def fail(code, msg):
    raise HTTPException(code, msg)

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def rate(c, key, maximum, seconds=60):
    bucket = int(time.time()) // seconds
    c.execute('INSERT INTO limits VALUES(?,?,1) ON CONFLICT(k) DO UPDATE SET n=CASE WHEN bucket=excluded.bucket THEN n+1 ELSE 1 END,bucket=excluded.bucket', (key,bucket))
    if c.execute('SELECT n FROM limits WHERE k=?',(key,)).fetchone()[0] > maximum:
        fail(429,'操作太频繁，请稍后重试')

def auth(c, authorization, include_profile=False):
    if not authorization or not re.fullmatch(r'Bearer [\w-]{43}', authorization):
        fail(401,'请先创建联机身份')
    sql='SELECT id,name,avatar FROM users WHERE token=?' if include_profile else 'SELECT id FROM users WHERE token=?'
    u = c.execute(sql,(digest(authorization[7:]),)).fetchone()
    if not u:
        fail(401,'联机身份无效')
    return u

def safe_image(s, limit=850000):
    if not s:
        return ''
    if len(s)>limit or not re.fullmatch(r'data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+',s):
        fail(400,'仅支持压缩后的 JPEG、PNG 或 WebP 图片')
    try:
        raw=base64.b64decode(s.split(',',1)[1],validate=True)
    except ValueError:
        fail(400,'图片格式无效')
    if not (raw.startswith(b'\xff\xd8\xff') or raw.startswith(b'\x89PNG\r\n\x1a\n') or (raw.startswith(b'RIFF') and raw[8:12]==b'WEBP')):
        fail(400,'图片内容无效')
    return s

class Profile(BaseModel):
    name: str = Field(min_length=1,max_length=40)
    avatar: str = Field(default='',max_length=170000)

class Peer(BaseModel):
    peer: str = Field(min_length=16,max_length=16)

class Send(Peer):
    nonce: str = Field(min_length=16,max_length=64)
    content: str = Field(default='',max_length=4000)
    image: str = Field(default='',max_length=850000)
    sticker: bool = False

class GroupCreate(BaseModel):
    name: str = Field(min_length=1,max_length=40)
    peers: list[str] = Field(min_length=2,max_length=11)

class GroupInvite(BaseModel):
    peers: list[str] = Field(min_length=1,max_length=11)

class GroupMute(Peer):
    seconds: int = Field(ge=0,le=2592000)

class GroupAdmin(Peer):
    admin: bool

class GroupSend(BaseModel):
    nonce: str = Field(min_length=16,max_length=64)
    content: str = Field(default='',max_length=4000)
    image: str = Field(default='',max_length=850000)
    sticker: bool = False
    anonymous: bool = False

class AIConsent(BaseModel):
    allowed: bool

class BotInvite(Profile):
    pass

class BotReply(BaseModel):
    token: str = Field(min_length=32,max_length=64)
    content: str = Field(min_length=1,max_length=1200)

def pair(a,b):
    return tuple(sorted((a,b)))

def blocked(c,a,b):
    return c.execute('SELECT 1 FROM blocks WHERE (owner=? AND peer=?) OR (owner=? AND peer=?)',(a,b,b,a)).fetchone()

def require_friend(c,a,b):
    if blocked(c,a,b) or not c.execute('SELECT 1 FROM links WHERE a=? AND b=? AND accepted=1',pair(a,b)).fetchone():
        fail(403,'对方不是好友或当前无法联系')

@app.get('/health')
def health():
    return {'ok':True,'service':'mio-online','anonymous_groups':True,'group_moderation':True}

@app.post('/register')
def register(p:Profile, request:Request):
    avatar=safe_image(p.avatar,170000)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        rate(c,'register:'+digest(request.client.host),10,3600)
        if c.execute('SELECT count(*) FROM users').fetchone()[0]>=int(os.environ.get('MAX_USERS','100')):
            fail(429,'联机名额已满')
        token=secrets.token_urlsafe(32); code=secrets.token_hex(8).upper()
        c.execute('INSERT INTO users VALUES(?,?,?,?)',(code,digest(token),p.name.strip() or '玩家',avatar))
        return {'id':code,'token':token,'name':p.name.strip() or '玩家','avatar':avatar}

@app.get('/me')
def me(authorization:str=Header(default='')):
    with db() as c:
        return dict(auth(c,authorization,include_profile=True))

@app.post('/profile')
def profile(p:Profile, authorization:str=Header(default='')):
    with db() as c:
        u=auth(c,authorization);rate(c,'profile:'+u['id'],10)
        c.execute('UPDATE users SET name=?,avatar=? WHERE id=?',(p.name.strip() or '玩家',safe_image(p.avatar,170000),u['id']))
        return {'ok':True}

@app.get('/friends')
def friends(authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id']
        rows=c.execute('''SELECT u.id,u.name,u.avatar,l.sender,l.accepted,
        (SELECT count(*) FROM messages m WHERE m.sender=u.id AND m.recipient=? AND m.read_at IS NULL) unread
        FROM links l JOIN users u ON u.id=CASE WHEN l.a=? THEN l.b ELSE l.a END WHERE l.a=? OR l.b=?''',(a,a,a,a)).fetchall()
        return {'links':[dict(r) for r in rows if not blocked(c,a,r['id'])], 'blocked':[dict(r) for r in c.execute('SELECT u.id,u.name FROM blocks b JOIN users u ON u.id=b.peer WHERE b.owner=?',(a,))]}

@app.post('/request')
def request_friend(p:Peer,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];b=p.peer.upper();rate(c,'request:'+a,10,3600)
        if a==b or blocked(c,a,b) or not c.execute('SELECT 1 FROM users WHERE id=?',(b,)).fetchone():
            fail(404,'无法添加该好友')
        c.execute('INSERT OR IGNORE INTO links(a,b,sender) VALUES(?,?,?)',(*pair(a,b),a))
        return {'ok':True}

@app.post('/accept')
def accept(p:Peer,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];b=p.peer.upper()
        if blocked(c,a,b) or not c.execute('UPDATE links SET accepted=1 WHERE a=? AND b=? AND sender=? AND accepted=0',(*pair(a,b),b)).rowcount:
            fail(403,'没有待处理的好友申请')
        return {'ok':True}

@app.post('/remove')
def remove(p:Peer,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];c.execute('DELETE FROM links WHERE a=? AND b=?',pair(a,p.peer.upper()))
        return {'ok':True}

@app.post('/block')
def block(p:Peer,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];b=p.peer.upper()
        if a==b or not c.execute('SELECT 1 FROM users WHERE id=?',(b,)).fetchone():fail(404,'无法操作')
        c.execute('INSERT OR IGNORE INTO blocks VALUES(?,?)',(a,b));c.execute('DELETE FROM links WHERE a=? AND b=?',pair(a,b))
        return {'ok':True}

@app.post('/unblock')
def unblock(p:Peer,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];c.execute('DELETE FROM blocks WHERE owner=? AND peer=?',(a,p.peer.upper()))
        return {'ok':True}

@app.get('/messages/{peer}')
def messages(peer:str,after:int=0,before:int=0,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];b=peer.upper();require_friend(c,a,b)
        cap=20
        if after:
            rows=c.execute('SELECT * FROM messages WHERE ((sender=? AND recipient=?) OR (sender=? AND recipient=?)) AND id>? ORDER BY id LIMIT ?',(a,b,b,a,after,cap)).fetchall()
        else:
            rows=c.execute('SELECT * FROM messages WHERE ((sender=? AND recipient=?) OR (sender=? AND recipient=?)) AND (?=0 OR id<?) ORDER BY id DESC LIMIT ?',(a,b,b,a,before,before,cap)).fetchall()[::-1]
        if rows and not before:
            c.execute('UPDATE messages SET read_at=? WHERE sender=? AND recipient=? AND id<=? AND read_at IS NULL',(int(time.time()*1000),b,a,rows[-1]['id']))
        return {'messages':[dict(r) for r in rows],'more':len(rows)==cap}

@app.get('/receipts/{peer}')
def receipts(peer:str,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];b=peer.upper();require_friend(c,a,b)
        return {'read_through':c.execute('SELECT coalesce(max(id),0) FROM messages WHERE sender=? AND recipient=? AND read_at IS NOT NULL',(a,b)).fetchone()[0]}

@app.post('/send')
def send(p:Send,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];b=p.peer.upper();require_friend(c,a,b);rate(c,'send:'+a,50)
        text=p.content.strip();image=safe_image(p.image)
        if not (text or image):fail(400,'不能发送空消息')
        existing=c.execute('SELECT * FROM messages WHERE sender=? AND nonce=? AND recipient=?',(a,p.nonce,b)).fetchone()
        if existing:return dict(existing)
        if c.execute('PRAGMA page_count').fetchone()[0]*c.execute('PRAGMA page_size').fetchone()[0]>65000000:
            fail(429,'服务器储存空间不足，请联系站长')
        if c.execute('SELECT (SELECT count(*) FROM messages WHERE sender=?)+(SELECT count(*) FROM group_messages WHERE sender=?)',(a,a)).fetchone()[0]>=10000:
            fail(429,'该账号消息储存已达上限')
        if image:
            if c.execute('SELECT (SELECT coalesce(sum(length(image)),0) FROM messages WHERE sender=?)+(SELECT coalesce(sum(length(image)),0) FROM group_messages WHERE sender=?)',(a,a)).fetchone()[0]+len(image)>10000000:
                fail(429,'该账号图片储存已达上限')
            if c.execute('SELECT (SELECT coalesce(sum(length(image)),0) FROM messages)+(SELECT coalesce(sum(length(image)),0) FROM group_messages)').fetchone()[0]+len(image)>40000000:
                fail(429,'服务器图片储存已达上限')
        c.execute('INSERT OR IGNORE INTO messages(sender,recipient,nonce,content,image,t,sticker) VALUES(?,?,?,?,?,?,?)',(a,b,p.nonce,text,image,int(time.time()*1000),int(bool(image and p.sticker))))
        row=c.execute('SELECT * FROM messages WHERE sender=? AND nonce=? AND recipient=?',(a,p.nonce,b)).fetchone()
        if not row:fail(409,'请重试发送')
        return dict(row)

# Human groups use distinct membership and message tables. Invitations require consent;
# blocked users' messages are excluded in both directions, including in shared groups.
def group_member(c,gid,a):
    m=c.execute('SELECT * FROM group_members WHERE gid=? AND uid=? AND accepted=1',(gid,a)).fetchone()
    if not m:fail(403,'你尚未加入此群聊')
    return m

def group_role(c,gid,a,member):
    owner=c.execute('SELECT creator FROM chat_groups WHERE id=?',(gid,)).fetchone()[0]
    return 'owner' if owner==a else 'admin' if member['is_admin'] else 'member'

def require_unmuted(member):
    if member['muted_until']>int(time.time()):fail(403,'你已被群管理员禁言')

def invite_group(c,gid,a,peers):
    ids=list(dict.fromkeys(str(x).upper() for x in peers))
    if not ids or a in ids:fail(400,'请选择其他好友')
    existing={m[0] for m in c.execute('SELECT uid FROM group_members WHERE gid=?',(gid,))}
    fresh=[b for b in ids if b not in existing]
    if len(existing)+len(fresh)>12:fail(400,'群聊最多 12 人（含邀请）')
    for b in fresh:
        require_friend(c,a,b)
        if c.execute('SELECT count(*) FROM group_members WHERE uid=?',(b,)).fetchone()[0]>=30:fail(429,'对方群聊数量已达上限')
        if any(blocked(c,b,x) for x in existing):fail(403,'该好友暂时无法加入群聊')
        c.execute('INSERT INTO group_members(gid,uid,inviter) VALUES(?,?,?)',(gid,b,a))
        existing.add(b)

@app.get('/groups')
def groups(authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id']
        rows=c.execute('''SELECT g.id,g.name,m.accepted,m.inviter,u.name inviter_name,
        (SELECT count(*) FROM group_members x WHERE x.gid=g.id AND x.accepted=1) member_count,
        (SELECT count(*) FROM group_messages x WHERE x.gid=g.id AND x.id>m.read_cursor AND x.sender!=m.uid AND NOT EXISTS(SELECT 1 FROM blocks b WHERE (b.owner=m.uid AND b.peer=x.sender) OR (b.peer=m.uid AND b.owner=x.sender))) unread
        FROM group_members m JOIN chat_groups g ON g.id=m.gid JOIN users u ON u.id=m.inviter WHERE m.uid=?''',(a,)).fetchall()
        return {'groups':[dict(r) for r in rows if r['accepted'] or not blocked(c,a,r['inviter'])]}

@app.post('/groups')
def create_group(p:GroupCreate,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];rate(c,'group-create:'+a,5,3600)
        if len(set(x.upper() for x in p.peers))<2:fail(400,'至少选择两位好友')
        if c.execute('SELECT count(*) FROM group_members WHERE uid=?',(a,)).fetchone()[0]>=30:fail(429,'群聊数量已达上限')
        gid='G'+secrets.token_hex(12).upper();name=p.name.strip() or '联机群聊'
        c.execute('INSERT INTO chat_groups VALUES(?,?,?)',(gid,name,a))
        c.execute('INSERT INTO group_members(gid,uid,inviter,accepted) VALUES(?,?,?,1)',(gid,a,a))
        invite_group(c,gid,a,p.peers)
        return {'id':gid,'name':name,'accepted':1}

@app.get('/groups/{gid}/members')
def group_members(gid:str,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];member=group_member(c,gid,a)
        owner=c.execute('SELECT creator FROM chat_groups WHERE id=?',(gid,)).fetchone()[0]
        rows=c.execute('SELECT u.id,u.name,u.avatar,m.accepted,m.is_admin,m.muted_until FROM group_members m JOIN users u ON u.id=m.uid WHERE m.gid=? AND (m.accepted=1 OR m.inviter=?)',(gid,a)).fetchall()
        return {'role':group_role(c,gid,a,member),'members':[{**dict(r),'role':'owner' if r['id']==owner else 'admin' if r['is_admin'] else 'member'} for r in rows if not blocked(c,a,r['id'])]}

@app.post('/groups/{gid}/mute')
def group_mute(gid:str,p:GroupMute,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];actor=group_member(c,gid,a);role=group_role(c,gid,a,actor)
        if role=='member':fail(403,'只有群主或管理员可以禁言')
        target=group_member(c,gid,p.peer.upper());target_role=group_role(c,gid,p.peer.upper(),target)
        if a==p.peer.upper() or target_role=='owner' or (role=='admin' and target_role=='admin'):fail(403,'不能禁言该成员')
        rate(c,'group-mute:'+a,60)
        until=int(time.time())+p.seconds if p.seconds else 0
        c.execute('UPDATE group_members SET muted_until=? WHERE gid=? AND uid=?',(until,gid,p.peer.upper()))
        return {'ok':True,'muted_until':until}

@app.post('/groups/{gid}/admin')
def group_admin(gid:str,p:GroupAdmin,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];actor=group_member(c,gid,a)
        if group_role(c,gid,a,actor)!='owner' or a==p.peer.upper():fail(403,'只有群主可以设置其他管理员')
        group_member(c,gid,p.peer.upper());rate(c,'group-admin:'+a,30)
        c.execute('UPDATE group_members SET is_admin=?,muted_until=CASE WHEN ? THEN 0 ELSE muted_until END WHERE gid=? AND uid=?',(int(p.admin),int(p.admin),gid,p.peer.upper()))
        return {'ok':True}

@app.post('/groups/{gid}/invite')
def group_invite(gid:str,p:GroupInvite,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];group_member(c,gid,a);rate(c,'group-invite:'+a,15,3600);invite_group(c,gid,a,p.peers);return {'ok':True}

@app.post('/groups/{gid}/accept')
def group_accept(gid:str,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];m=c.execute('SELECT * FROM group_members WHERE gid=? AND uid=? AND accepted=0',(gid,a)).fetchone()
        if not m:fail(403,'没有待处理的群邀请')
        require_friend(c,a,m['inviter'])
        group_member(c,gid,m['inviter'])
        if any(blocked(c,a,x[0]) for x in c.execute('SELECT uid FROM group_members WHERE gid=? AND accepted=1',(gid,))):fail(403,'当前无法加入此群')
        cursor=c.execute('SELECT coalesce(max(id),0) FROM group_messages WHERE gid=?',(gid,)).fetchone()[0]
        c.execute('UPDATE group_members SET accepted=1,joined_after=?,read_cursor=? WHERE gid=? AND uid=?',(cursor,cursor,gid,a));return {'ok':True}

@app.post('/groups/{gid}/leave')
def group_leave(gid:str,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];c.execute('DELETE FROM group_members WHERE gid=? AND uid=?',(gid,a));c.execute('DELETE FROM group_members WHERE gid=? AND inviter=? AND accepted=0',(gid,a));c.execute('UPDATE group_bots SET active=0,claim_token=\'\' WHERE gid=? AND owner=?',(gid,a))
        if c.execute('SELECT 1 FROM chat_groups WHERE id=? AND creator=?',(gid,a)).fetchone():
            successor=c.execute('SELECT uid FROM group_members WHERE gid=? AND accepted=1 ORDER BY is_admin DESC,rowid LIMIT 1',(gid,)).fetchone()
            if successor:
                c.execute('UPDATE chat_groups SET creator=? WHERE id=?',(successor['uid'],gid));c.execute('UPDATE group_members SET is_admin=0,muted_until=0 WHERE gid=? AND uid=?',(gid,successor['uid']))
        return {'ok':True}

def group_visible_sql():
    return 'NOT EXISTS(SELECT 1 FROM blocks b WHERE (b.owner=? AND b.peer=m.sender) OR (b.peer=? AND b.owner=m.sender))'

def public_group_message(row, viewer):
    result=dict(row)
    if result.get('anonymous'):
        result['sender_name']='匿名成员'
        result['sender_avatar']=''
        if result['sender']!=viewer:
            result['sender']='anonymous-'+str(result['id'])
            result['nonce']=''
    return result

@app.get('/groups/{gid}/messages')
def group_messages(gid:str,after:int=0,before:int=0,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];member=group_member(c,gid,a);joined=member['joined_after'];cap=20
        sql='SELECT m.*,coalesce(b.name,u.name) sender_name,coalesce(b.avatar,u.avatar) sender_avatar FROM group_messages m JOIN users u ON u.id=m.sender LEFT JOIN group_bots b ON b.id=m.bot_id WHERE m.gid=? AND m.id>? AND '+group_visible_sql()
        if after:rows=c.execute(sql+' AND m.id>? ORDER BY m.id LIMIT ?',(gid,joined,a,a,after,cap)).fetchall()
        else:rows=c.execute(sql+' AND (?=0 OR m.id<?) ORDER BY m.id DESC LIMIT ?',(gid,joined,a,a,before,before,cap)).fetchall()[::-1]
        if rows and not before and rows[-1]['id']>member['read_cursor']:c.execute('UPDATE group_members SET read_cursor=max(read_cursor,?) WHERE gid=? AND uid=?',(rows[-1]['id'],gid,a))
        return {'messages':[public_group_message(r,a) for r in rows],'more':len(rows)==cap,'muted':member['muted_until']>int(time.time()),'muted_until':member['muted_until']}

@app.get('/groups/{gid}/receipts')
def group_receipts(gid:str,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];group_member(c,gid,a)
        return {'readers':[{'joined_after':r['joined_after'],'cursor':r['read_cursor']} for r in c.execute('SELECT * FROM group_members WHERE gid=? AND accepted=1 AND uid!=?',(gid,a)) if not blocked(c,a,r['uid'])]}

@app.post('/groups/{gid}/send')
def group_send(gid:str,p:GroupSend,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];require_unmuted(group_member(c,gid,a));rate(c,'send:'+a,50)
        text=p.content.strip();image=safe_image(p.image)
        if not (text or image):fail(400,'不能发送空消息')
        row=c.execute('SELECT * FROM group_messages WHERE gid=? AND sender=? AND nonce=?',(gid,a,p.nonce)).fetchone()
        if row:return public_group_message(row,a)
        if c.execute('PRAGMA page_count').fetchone()[0]*c.execute('PRAGMA page_size').fetchone()[0]>65000000:fail(429,'服务器储存空间不足，请联系站长')
        if c.execute('SELECT (SELECT count(*) FROM messages WHERE sender=?)+(SELECT count(*) FROM group_messages WHERE sender=?)',(a,a)).fetchone()[0]>=10000:fail(429,'该账号消息储存已达上限')
        if image:
            if c.execute('SELECT (SELECT coalesce(sum(length(image)),0) FROM messages WHERE sender=?)+(SELECT coalesce(sum(length(image)),0) FROM group_messages WHERE sender=?)',(a,a)).fetchone()[0]+len(image)>10000000:fail(429,'该账号图片储存已达上限')
            if c.execute('SELECT (SELECT coalesce(sum(length(image)),0) FROM messages)+(SELECT coalesce(sum(length(image)),0) FROM group_messages)').fetchone()[0]+len(image)>40000000:fail(429,'服务器图片储存已达上限')
        c.execute('INSERT INTO group_messages(gid,sender,nonce,content,image,t,sticker,anonymous) VALUES(?,?,?,?,?,?,?,?)',(gid,a,p.nonce,text,image,int(time.time()*1000),int(bool(image and p.sticker)),int(p.anonymous)))
        return public_group_message(c.execute('SELECT * FROM group_messages WHERE gid=? AND sender=? AND nonce=?',(gid,a,p.nonce)).fetchone(),a)

def ai_state(c,gid):
    members=c.execute('SELECT uid,ai_allowed,ai_since FROM group_members WHERE gid=? AND accepted=1 ORDER BY uid',(gid,)).fetchall()
    ready=bool(members) and all(m['ai_allowed'] for m in members)
    since=max((m['ai_since'] for m in members),default=0)
    fingerprint=digest('|'.join(f"{m['uid']}:{m['ai_allowed']}:{m['ai_since']}" for m in members))
    return members,ready,since,fingerprint

def owned_bot(c,gid,bid,a):
    group_member(c,gid,a)
    b=c.execute('SELECT * FROM group_bots WHERE gid=? AND id=? AND owner=? AND active=1',(gid,bid,a)).fetchone()
    if not b:fail(403,'角色不属于当前账号或已退出群聊')
    return b

@app.get('/groups/{gid}/ai')
def group_ai(gid:str,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];m=group_member(c,gid,a);members,ready,_,_=ai_state(c,gid)
        bots=c.execute('SELECT id,owner,name,avatar FROM group_bots WHERE gid=? AND active=1 AND owner IN(SELECT uid FROM group_members WHERE gid=? AND accepted=1)',(gid,gid)).fetchall()
        memory_count=c.execute('SELECT count(*) FROM group_members WHERE gid=? AND accepted=1 AND memory_allowed=1',(gid,)).fetchone()[0]
        return {'allowed':bool(m['ai_allowed']),'ready':ready,'consented':sum(bool(x['ai_allowed']) for x in members),'total':len(members),'memory_allowed':bool(m['memory_allowed']),'memory_ready':ready and memory_count==len(members),'memory_consented':memory_count,'bots':[dict(b) for b in bots if not blocked(c,a,b['owner'])]}

@app.post('/groups/{gid}/ai/consent')
def group_ai_consent(gid:str,p:AIConsent,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];m=group_member(c,gid,a)
        if bool(m['ai_allowed'])!=p.allowed:
            cursor=c.execute('SELECT coalesce(max(id),0) FROM group_messages WHERE gid=?',(gid,)).fetchone()[0]
            c.execute('UPDATE group_members SET ai_allowed=?,ai_since=? WHERE gid=? AND uid=?',(int(p.allowed),cursor,gid,a))
            c.execute('UPDATE group_bots SET claim_token=\'\' WHERE gid=?',(gid,))
        return {'ok':True}

@app.post('/groups/{gid}/ai/memory-consent')
def group_memory_consent(gid:str,p:AIConsent,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];m=group_member(c,gid,a)
        if bool(m['memory_allowed'])!=p.allowed:
            cursor=c.execute('SELECT coalesce(max(id),0) FROM group_messages WHERE gid=?',(gid,)).fetchone()[0]
            c.execute('UPDATE group_members SET memory_allowed=?,memory_since=? WHERE gid=? AND uid=?',(int(p.allowed),cursor,gid,a))
        return {'ok':True}

@app.get('/groups/{gid}/ai/{bid}/memory')
def group_bot_memory(gid:str,bid:str,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];owned_bot(c,gid,bid,a);members,ready,since,_=ai_state(c,gid)
        memory=c.execute('SELECT uid,memory_allowed,memory_since FROM group_members WHERE gid=? AND accepted=1',(gid,)).fetchall()
        if not ready or not all(m['memory_allowed'] for m in memory) or any(blocked(c,a,m['uid']) for m in members):return {'allowed':False,'messages':[]}
        since=max(since,max((m['memory_since'] for m in memory),default=0))
        rows=c.execute('''SELECT CASE WHEN m.anonymous=1 THEN '匿名成员' ELSE coalesce(b.name,u.name) END name,m.content,m.bot_id FROM group_messages m JOIN users u ON u.id=m.sender LEFT JOIN group_bots b ON b.id=m.bot_id WHERE m.gid=? AND m.id>? AND length(trim(m.content))>0 AND m.sender IN (SELECT uid FROM group_members WHERE gid=? AND accepted=1 AND ai_allowed=1 AND memory_allowed=1) ORDER BY m.id DESC LIMIT 16''',(gid,since,gid)).fetchall()[::-1]
        name=c.execute('SELECT name FROM chat_groups WHERE id=?',(gid,)).fetchone()[0]
        return {'allowed':True,'group':name,'messages':[{'name':r['name'],'content':r['content'][:160],'ai':bool(r['bot_id'])} for r in rows]}

@app.post('/groups/{gid}/ai/invite')
def group_bot_invite(gid:str,p:BotInvite,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];group_member(c,gid,a);rate(c,'bot-invite:'+a,10,3600)
        if c.execute('SELECT count(*) FROM group_bots WHERE gid=? AND active=1',(gid,)).fetchone()[0]>=6:fail(400,'群内最多 6 位 AI 角色')
        bid='B'+secrets.token_hex(12).upper();avatar=safe_image(p.avatar,170000);name=p.name.strip() or 'AI 角色';cursor=c.execute('SELECT coalesce(max(id),0) FROM group_messages WHERE gid=?',(gid,)).fetchone()[0]
        c.execute('INSERT INTO group_bots(id,gid,owner,name,avatar,last_trigger) VALUES(?,?,?,?,?,?)',(bid,gid,a,name,avatar,cursor))
        return {'id':bid,'owner':a,'name':name,'avatar':avatar}

@app.post('/groups/{gid}/ai/{bid}/remove')
def group_bot_remove(gid:str,bid:str,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];owned_bot(c,gid,bid,a);c.execute('UPDATE group_bots SET active=0,claim_token=\'\' WHERE id=?',(bid,));return {'ok':True}

@app.post('/groups/{gid}/ai/{bid}/claim')
def group_bot_claim(gid:str,bid:str,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];owned_bot(c,gid,bid,a);members,ready,since,fingerprint=ai_state(c,gid)
        if not ready or any(blocked(c,a,m['uid']) for m in members):return {'job':None}
        now=int(time.time());last=c.execute('SELECT coalesce(max(last_trigger),0),coalesce(max(last_claim),0) FROM group_bots WHERE gid=?',(gid,)).fetchone()
        trigger=c.execute('SELECT coalesce(max(id),0) FROM group_messages WHERE gid=? AND bot_id IS NULL AND length(trim(content))>0 AND sender IN (SELECT uid FROM group_members WHERE gid=? AND accepted=1 AND ai_allowed=1)',(gid,gid)).fetchone()[0]
        if trigger<=max(since,last[0]) or now-last[1]<20 or c.execute('SELECT 1 FROM group_bots WHERE gid=? AND claim_token!=\'\' AND last_claim>?',(gid,now-120)).fetchone():return {'job':None}
        # One active reply at a time, and only for a new human message. No bot-to-bot loops.
        token=secrets.token_urlsafe(32);c.execute('UPDATE group_bots SET claim_token=\'\' WHERE gid=?',(gid,));c.execute('UPDATE group_bots SET last_trigger=?,last_claim=?,claim_token=?,claim_fingerprint=? WHERE id=?',(trigger,now,token,fingerprint,bid))
        rows=c.execute('''SELECT CASE WHEN m.anonymous=1 THEN '匿名成员' ELSE coalesce(b.name,u.name) END name,m.content,m.bot_id FROM group_messages m JOIN users u ON u.id=m.sender LEFT JOIN group_bots b ON b.id=m.bot_id WHERE m.gid=? AND m.id>? AND length(trim(m.content))>0 AND m.sender IN (SELECT uid FROM group_members WHERE gid=? AND accepted=1 AND ai_allowed=1) ORDER BY m.id DESC LIMIT 20''',(gid,since,gid)).fetchall()[::-1]
        return {'job':{'token':token,'messages':[{'name':r['name'],'content':r['content'][:600],'ai':bool(r['bot_id'])} for r in rows]}}

@app.post('/groups/{gid}/ai/{bid}/reply')
def group_bot_reply(gid:str,bid:str,p:BotReply,authorization:str=Header(default='')):
    with db() as c:
        c.execute('BEGIN IMMEDIATE');a=auth(c,authorization)['id'];b=owned_bot(c,gid,bid,a);members,ready,_,fingerprint=ai_state(c,gid)
        if not ready or any(blocked(c,a,m['uid']) for m in members) or fingerprint!=b['claim_fingerprint'] or not secrets.compare_digest(b['claim_token'],p.token) or int(time.time())-b['last_claim']>120:fail(403,'授权或回复任务已失效')
        text=p.content.strip()
        if not text:fail(400,'回复不能为空')
        if c.execute('PRAGMA page_count').fetchone()[0]*c.execute('PRAGMA page_size').fetchone()[0]>65000000:fail(429,'服务器储存空间不足，请联系站长')
        parts=[part.strip() for line in text.splitlines() for part in re.split(r'(?<=[。！？])\s*(?=[^。！？\s」』”’）】])',line) if part.strip()]
        if len(parts)>6:parts=parts[:5]+['\n'.join(parts[5:])]
        c.execute('UPDATE group_bots SET claim_token=\'\' WHERE id=?',(bid,))
        for i,part in enumerate(parts):
            c.execute('INSERT INTO group_messages(gid,sender,nonce,content,t,sticker,bot_id) VALUES(?,?,?,?,?,0,?)',(gid,a,p.token+'-'+str(i),part,int(time.time()*1000),bid))
        return {'ok':True,'count':len(parts)}

@app.post('/groups/{gid}/ai/{bid}/skip')
def group_bot_skip(gid:str,bid:str,p:BotReply,authorization:str=Header(default='')):
    with db() as c:
        a=auth(c,authorization)['id'];b=owned_bot(c,gid,bid,a)
        if secrets.compare_digest(b['claim_token'],p.token):c.execute('UPDATE group_bots SET claim_token=\'\' WHERE id=?',(bid,))
        return {'ok':True}
