"""Local integration checks; never contacts a deployed service."""
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ['DATA_DIR'] = tmp.name
from main import app, db


class OnlineTest(unittest.TestCase):
    def test_performance_indexes_and_profile(self):
        with db() as c:
            indexes={r['name'] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            self.assertTrue({'unread_pair_messages','read_pair_messages','links_by_b','group_members_by_uid'} <= indexes)
        c=TestClient(app,client=('profile-test',50000))
        registered=c.post('/register',json={'name':'Profile check'})
        self.assertEqual(registered.status_code,200)
        u=registered.json()
        r=c.get('/me',headers={'Authorization':'Bearer '+u['token']})
        self.assertEqual(r.json(),{'id':u['id'],'name':'Profile check','avatar':''})
        r=c.options('/friends',headers={'Origin':'https://jyu94838-sketch.github.io','Access-Control-Request-Method':'GET','Access-Control-Request-Headers':'Authorization'})
        self.assertEqual(r.headers.get('access-control-max-age'),'3600')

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
        reply=post(a,bp+'/reply',{'token':job['token'],'content':'hello from AI\n\n第二条。第三条！'});self.assertEqual(reply.status_code,200);self.assertEqual(reply.json()['count'],3)
        rows=c.get(base+'/messages',headers=h(b)).json()['messages'];self.assertEqual([r['content'] for r in rows[-3:]],['hello from AI','第二条。','第三条！']);self.assertTrue(all(r['bot_id']==bot['id'] and r['sender_name']=='Test AI' for r in rows[-3:]))
        self.assertEqual(post(a,bp+'/reply',{'token':job['token'],'content':'duplicate'}).status_code,403)
        self.assertFalse(c.get(bp+'/memory',headers=h(a)).json()['allowed'])
        for p in (a,b,d):self.assertEqual(post(p,base+'/ai/memory-consent',{'allowed':True}).status_code,200)
        self.assertEqual(post(b,base+'/send',{'nonce':'memory-consent-001','content':'remember this group event'}).status_code,200)
        memory=c.get(bp+'/memory',headers=h(a)).json();self.assertTrue(memory['allowed']);self.assertEqual([m['content'] for m in memory['messages']],['remember this group event'])
        self.assertEqual(c.get(bp+'/memory',headers=h(b)).status_code,403)
        self.assertEqual(post(b,base+'/ai/memory-consent',{'allowed':False}).status_code,200)
        self.assertFalse(c.get(bp+'/memory',headers=h(a)).json()['allowed'])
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
        anonymous=post(a,base+'/send',{'nonce':'anonymous-test-000','content':'匿名消息','anonymous':True});self.assertEqual(anonymous.status_code,200)
        self.assertEqual(anonymous.json()['sender'],a['id'])
        hidden=c.get(base+'/messages',headers=h(b)).json()['messages'][-1]
        self.assertEqual(hidden['sender_name'],'匿名成员');self.assertEqual(hidden['sender_avatar'],'');self.assertEqual(hidden['anonymous'],1)
        self.assertNotEqual(hidden['sender'],a['id']);self.assertEqual(hidden['nonce'],'')
        self.assertEqual(post(b,base+'/mute',{'peer':d['id'],'seconds':600}).status_code,403)
        self.assertEqual(post(x,base+'/mute',{'peer':d['id'],'seconds':600}).status_code,403)
        self.assertEqual(post(b,base+'/admin',{'peer':d['id'],'admin':True}).status_code,403)
        self.assertEqual(post(a,base+'/admin',{'peer':b['id'],'admin':True}).status_code,200)
        self.assertEqual(post(b,base+'/mute',{'peer':a['id'],'seconds':600}).status_code,403)
        self.assertEqual(post(b,base+'/mute',{'peer':d['id'],'seconds':600}).status_code,200)
        self.assertTrue(c.get(base+'/messages',headers=h(d)).json()['muted'])
        self.assertEqual(c.get(base+'/members',headers=h(b)).json()['role'],'admin')
        self.assertEqual(post(d,base+'/send',{'nonce':'muted-message-000','content':'no'}).status_code,403)
        self.assertEqual(post(d,base+'/send',{'nonce':'muted-sticker-000','image':img,'sticker':True,'anonymous':True}).status_code,403)
        self.assertEqual(post(b,base+'/mute',{'peer':d['id'],'seconds':0}).status_code,200)
        self.assertFalse(c.get(base+'/messages',headers=h(d)).json()['muted'])
        self.assertEqual(post(d,base+'/send',{'nonce':'unmuted-message-0','content':'yes'}).status_code,200)
        self.assertEqual(post(b,base+'/mute',{'peer':d['id'],'seconds':600}).status_code,200)
        with db() as conn:conn.execute('UPDATE group_members SET muted_until=1 WHERE gid=? AND uid=?',(gid,d['id']))
        self.assertFalse(c.get(base+'/messages',headers=h(d)).json()['muted'])
        self.assertEqual(post(d,base+'/send',{'nonce':'expired-mute-0000','content':'yes'}).status_code,200)
        self.assertEqual(post(a,base+'/admin',{'peer':b['id'],'admin':False}).status_code,200)
        self.assertEqual(post(b,base+'/mute',{'peer':d['id'],'seconds':600}).status_code,403)
        self.assertEqual(post(b,'/block',{'peer':a['id']}).status_code,200)
        self.assertTrue(all(m['sender']==d['id'] for m in c.get(base+'/messages',headers=h(b)).json()['messages']))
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
