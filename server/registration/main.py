import hashlib, hmac, os, re, secrets, sqlite3, time
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response

OPEN = int(datetime(2026,12,4,21,tzinfo=timezone(timedelta(hours=8))).timestamp())
CAP, MAX_UPLOAD, MAX_APPLICATIONS = 33, 10*1024*1024, 500
DATA = Path(os.environ.get('DATA_DIR','/data')); DATA.mkdir(parents=True,exist_ok=True)
DB = DATA/'registration.sqlite3'
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

@contextmanager
def db():
    c=sqlite3.connect(DB,timeout=20); c.row_factory=sqlite3.Row
    try:
        with c: yield c
    finally: c.close()

with db() as c:
    c.execute('PRAGMA journal_mode=WAL')
    c.executescript("""CREATE TABLE IF NOT EXISTS applications(id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL,nickname TEXT NOT NULL,image BLOB NOT NULL,mime TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',created INTEGER NOT NULL,reviewed INTEGER); CREATE TABLE IF NOT EXISTS rate(k TEXT PRIMARY KEY,bucket INTEGER NOT NULL,n INTEGER NOT NULL);""")

@app.middleware('http')
async def guard(request,call_next):
    if request.method=='POST':
        try: n=int(request.headers.get('content-length','0'))
        except ValueError: n=0
        if n<=0 or n>MAX_UPLOAD+1024*1024: return JSONResponse({'detail':'请求过大或格式无效'},status_code=413)
    r=await call_next(request);r.headers['Cache-Control']='no-store';r.headers['X-Content-Type-Options']='nosniff';r.headers['Referrer-Policy']='no-referrer';r.headers['X-Frame-Options']='DENY';return r

def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def auth(req):
    key=os.environ.get('ADMIN_CODE',''); value=req.headers.get('x-admin-code','')
    if not key or not hmac.compare_digest(digest(key),digest(value)): raise HTTPException(401,'管理密钥错误')
def counts(c):
    return dict(c.execute("SELECT count(*) total,coalesce(sum(status='approved'),0) approved FROM applications").fetchone())
def state(c):
    n=counts(c);return {**n,'now':int(time.time()*1000),'opensAt':OPEN*1000,'open':time.time()>=OPEN and n['approved']<CAP and n['total']<MAX_APPLICATIONS,'full':n['approved']>=CAP,'capacity':CAP}
def rate(c,k,maximum,seconds=60):
    bucket=int(time.time())//seconds;c.execute('INSERT INTO rate VALUES(?,?,1) ON CONFLICT(k) DO UPDATE SET n=CASE WHEN bucket=excluded.bucket THEN n+1 ELSE 1 END,bucket=excluded.bucket',(k,bucket))
    if c.execute('SELECT n FROM rate WHERE k=?',(k,)).fetchone()[0]>maximum: raise HTTPException(429,'操作太频繁，请稍后再试')

@app.get('/',include_in_schema=False)
@app.get('/admin',include_in_schema=False)
def page(): return FileResponse(Path(__file__).with_name('index.html'))
@app.get('/health')
def health():
    with db() as c: c.execute('SELECT 1').fetchone()
    return {'ok':True,'configured':bool(os.environ.get('ADMIN_CODE') and os.environ.get('GROUP_NUMBER'))}
@app.get('/api/state')
def get_state():
    with db() as c:return state(c)
@app.post('/api/apply')
async def apply(nickname:str=Form(...),image:UploadFile=File(...)):
    if time.time()<OPEN:raise HTTPException(403,'报名尚未开始')
    nickname=nickname.strip()[:40];raw=await image.read(MAX_UPLOAD+1)
    if not nickname or not raw or len(raw)>MAX_UPLOAD:raise HTTPException(400,'请填写昵称并上传10MB以内图片')
    mime='image/jpeg' if raw.startswith(b'\xff\xd8\xff') else 'image/png' if raw.startswith(b'\x89PNG\r\n\x1a\n') else 'image/webp' if raw.startswith(b'RIFF') and raw[8:12]==b'WEBP' else ''
    if not mime:raise HTTPException(400,'仅支持 JPG、PNG、WebP 图片')
    with db() as c:
        c.execute('BEGIN IMMEDIATE');n=state(c)
        if not n['open']:raise HTTPException(409,'报名已关闭')
        if c.execute('SELECT coalesce(sum(length(image)),0) FROM applications').fetchone()[0]+len(raw)>380*1024*1024:raise HTTPException(409,'报名材料存储已满，请联系管理员')
        rate(c,'apply-global',90);token=secrets.token_hex(32);id=secrets.token_hex(16)
        c.execute('INSERT INTO applications(id,token_hash,nickname,image,mime,created) VALUES(?,?,?,?,?,?)',(id,digest(token),nickname,raw,mime,int(time.time()*1000)))
        return {'token':token,'status':'pending','id':id}
@app.get('/api/status')
def lookup(req:Request):
    token=req.headers.get('x-application-token','')
    if not re.fullmatch('[a-f0-9]{64}',token):raise HTTPException(400,'查询码无效')
    with db() as c:
        row=c.execute('SELECT id,nickname,status,created FROM applications WHERE token_hash=?',(digest(token),)).fetchone()
        if not row:raise HTTPException(404,'没有找到报名记录')
        result=dict(row)
        if row['status']=='approved':result['group']=os.environ.get('GROUP_NUMBER','')
        return result
@app.get('/api/admin/list')
def list_applications(req:Request):
    auth(req)
    with db() as c:return {'rows':[dict(r) for r in c.execute('SELECT id,nickname,status,created FROM applications ORDER BY created DESC')],**counts(c)}
@app.get('/api/admin/image/{id}')
def view_image(id:str,req:Request):
    auth(req)
    with db() as c:
        row=c.execute('SELECT image,mime FROM applications WHERE id=?',(id,)).fetchone()
        if not row:raise HTTPException(404,'图片不存在')
        return Response(row['image'],media_type=row['mime'],headers={'Content-Security-Policy':"default-src 'none'"})
@app.post('/api/admin/review')
async def review(req:Request):
    auth(req);p=await req.json();id=p.get('id','');status=p.get('status','')
    if status not in ('approved','rejected') or not re.fullmatch('[a-f0-9]{32}',id):raise HTTPException(400,'无效审核')
    with db() as c:
        c.execute('BEGIN IMMEDIATE');n=counts(c)
        if status=='approved' and n['approved']>=CAP:raise HTTPException(409,'通过名额已满')
        r=c.execute("UPDATE applications SET status=?,reviewed=? WHERE id=? AND status='pending'",(status,int(time.time()*1000),id))
        if not r.rowcount:raise HTTPException(409,'记录已审核或不存在')
        return {'ok':True}
