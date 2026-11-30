"""Local integration checks; never contacts a deployed service."""
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ['DATA_DIR'] = tmp.name
from main import app


class OnlineTest(unittest.TestCase):
    def test_hybrid_consent(self):
        c=TestClient(app)
        a,b,d=[c.post('/register',json={'name':n}).json() for n in ('HybridA','HybridB','HybridC')]
        def h(u):return {'Authorization':'Bearer '+u['token']}
        def post(u,path,body):return c.post(path,json=body,headers=h(u))
        for p in (b,d):
            self.assertEqual(post(a,'/request',{'peer':p['id']}).status_code,200)
            self.assertEqual(post(p,'/accept',{'peer':a['id']}).status_code,200)
        gid=post(a,'/groups',{'name':'Hybrid','peers':[b['id'],d['id']]}).json()['id'];base='/groups/'+gid
        for p in (b,d):self.assertEqual(post(p,base+'/accept',{}).status_code,200)
        self.assertEqual(post(a,base+'/send',{'nonce':'pre-consent-00001','content':'private before consent'}).status_code,200)
        bot=post(a,base+'/ai/invite',{'name':'Test AI'}).json();bp=base+'/ai/'+bot['id']
        self.assertEqual(post(b,bp+'/claim',{}).status_code,403)
        for p in (a,b):self.assertEqual(post(p,base+'/ai/consent',{'allowed':True}).status_code,200)
        self.assertIsNone(post(a,bp+'/claim',{}).json()['job'])
        self.assertEqual(post(d,base+'/ai/consent',{'allowed':True}).status_code,200)
        self.assertEqual(post(b,base+'/send',{'nonce':'post-consent-0001','content':'hello group'}).status_code,200)
        job=post(a,bp+'/claim',{}).json()['job'];self.assertEqual([m['content'] for m in job['messages']],['hello group'])
        self.assertIsNone(post(a,bp+'/claim',{}).json()['job'])
        self.assertEqual(post(a,bp+'/reply',{'token':job['token'],'content':'hello from AI'}).status_code,200)
        rows=c.get(base+'/messages',headers=h(b)).json()['messages'];self.assertEqual(rows[-1]['bot_id'],bot['id']);self.assertEqual(rows[-1]['sender_name'],'Test AI')
        self.assertEqual(post(a,bp+'/reply',{'token':job['token'],'content':'duplicate'}).status_code,403)
        self.assertFalse(c.get(bp+'/memory',headers=h(a)).json()['allowed'])
        for p in (a,b,d):self.assertEqual(post(p,base+'/ai/memory-consent',{'allowed':True}).status_code,200)
        self.assertEqual(post(b,base+'/send',{'nonce':'memory-consent-001','content':'remember this group event'}).status_code,200)
        memory=c.get(bp+'/memory',headers=h(a)).json();self.assertTrue(memory['allowed']);self.assertEqual([m['content'] for m in memory['messages']],['remember this group event'])
        self.assertEqual(c.get(bp+'/memory',headers=h(b)).status_code,403)
        self.assertEqual(post(b,base+'/ai/memory-consent',{'allowed':False}).status_code,200)
        self.assertFalse(c.get(bp+'/memory',headers=h(a)).json()['allowed'])
        self.assertEqual(post(b,bp+'/relay',{'prompt':'not owner'}).status_code,403)
        self.assertEqual(post(a,bp+'/relay',{'prompt':'Shared, friendly character'}).status_code,200)
        self.assertIsNone(post(b,bp+'/claim',{}).json()['job'])
        for p in (a,b,d):self.assertEqual(post(p,base+'/ai/relay-consent',{'allowed':True}).status_code,200)
        self.assertEqual(post(d,base+'/send',{'nonce':'relay-consent-0001','content':'hello relay'}).status_code,200)
        from main import db
        with db() as con:con.execute('UPDATE group_bots SET last_claim=0 WHERE gid=?',(gid,))
        relay=post(b,bp+'/claim',{}).json()['job'];self.assertEqual(relay['shared_prompt'],'Shared, friendly character');self.assertEqual([m['content'] for m in relay['messages']],['hello relay'])
        self.assertEqual(post(d,bp+'/reply',{'token':relay['token'],'content':'wrong driver'}).status_code,403)
        self.assertEqual(post(b,bp+'/reply',{'token':relay['token'],'content':'reply via another player'}).status_code,200)
        rows=c.get(base+'/messages',headers=h(d)).json()['messages'];self.assertEqual(rows[-1]['sender'],a['id']);self.assertEqual(rows[-1]['bot_id'],bot['id'])
        self.assertEqual(post(d,base+'/ai/relay-consent',{'allowed':False}).status_code,200)
        self.assertIsNone(post(b,bp+'/claim',{}).json()['job'])
        self.assertEqual(post(d,base+'/ai/consent',{'allowed':False}).status_code,200)
        self.assertFalse(c.get(base+'/ai',headers=h(a)).json()['ready'])
        self.assertIsNone(post(a,bp+'/claim',{}).json()['job'])

    def test_groups(self):
        c=TestClient(app)
        a,b,d,x=[c.post('/register',json={'name':n}).json() for n in ('GroupA','GroupB','GroupC','Outsider')]
        def h(u):return {'Authorization':'Bearer '+u['token']}
        def post(u,path,body):return c.post(path,json=body,headers=h(u))
        for p in (b,d):
            self.assertEqual(post(a,'/request',{'peer':p['id']}).status_code,200)
            self.assertEqual(post(p,'/accept',{'peer':a['id']}).status_code,200)
        g=post(a,'/groups',{'name':'Friends','peers':[b['id'],d['id']]});self.assertEqual(g.status_code,200);gid=g.json()['id'];base='/groups/'+gid
        self.assertEqual(c.get(base+'/messages',headers=h(b)).status_code,403)
        self.assertEqual(c.get(base+'/messages',headers=h(x)).status_code,403)
        self.assertEqual(post(a,base+'/send',{'nonce':'before-accept-000','content':'private before join'}).status_code,200)
        for p in (b,d):self.assertEqual(post(p,base+'/accept',{}).status_code,200)
        self.assertEqual(c.get(base+'/messages',headers=h(b)).json()['messages'],[])
        img='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+XfxsAAAAASUVORK5CYII='
        msg=post(a,base+'/send',{'nonce':'after-accept-0000','content':'hello','image':img,'sticker':True});self.assertEqual(msg.status_code,200)
        rows=c.get(base+'/messages',headers=h(b)).json()['messages'];self.assertEqual(rows[0]['image'],img);self.assertEqual(rows[0]['sender_name'],'GroupA');self.assertEqual(rows[0]['sticker'],1)
        self.assertTrue(any(r['cursor']>=msg.json()['id'] for r in c.get(base+'/receipts',headers=h(a)).json()['readers']))
        self.assertEqual(post(b,'/block',{'peer':a['id']}).status_code,200)
        self.assertEqual(c.get(base+'/messages',headers=h(b)).json()['messages'],[])
        self.assertEqual(post(b,base+'/leave',{}).status_code,200)
        self.assertEqual(post(b,base+'/send',{'nonce':'after-leave-00000','content':'no'}).status_code,403)

    def test_friend_permissions(self):
        c = TestClient(app)
        def register(name):
            r = c.post('/register', json={'name': name})
            self.assertEqual(r.status_code, 200)
            return r.json()
        a, b, x = [register(n) for n in ('Alice', 'Bob', 'Other')]
        def h(u): return {'Authorization': 'Bearer '+u['token']}
        def post(u, path, p, **fields): return c.post(path, json={'peer':p['id'], **fields}, headers=h(u))
        self.assertEqual(post(a,'/request',b).status_code,200)
        self.assertEqual(post(a,'/send',b,nonce='a'*16,content='before').status_code,403)
        self.assertEqual(post(b,'/accept',a).status_code,200)
        first=post(a,'/send',b,nonce='b'*16,content='hello')
        self.assertEqual(first.status_code,200);self.assertEqual(first.json()['sticker'],0)
        self.assertEqual(first.json()['id'],post(a,'/send',b,nonce='b'*16,content='hello').json()['id'])
        self.assertEqual(c.get('/messages/'+a['id'],headers=h(x)).status_code,403)
        self.assertEqual(c.get('/messages/'+a['id'],headers=h(b)).json()['messages'][0]['content'],'hello')
        self.assertGreater(c.get('/receipts/'+b['id'],headers=h(a)).json()['read_through'],0)
        self.assertEqual(post(b,'/block',a).status_code,200)
        self.assertEqual(post(a,'/send',b,nonce='c'*16,content='blocked').status_code,403)
        self.assertEqual(post(a,'/request',b).status_code,404)
        self.assertEqual(post(a,'/remove',b).status_code,200)
        self.assertEqual(post(a,'/request',b).status_code,404)

if __name__ == '__main__':unittest.main()
