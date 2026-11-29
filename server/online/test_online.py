"""Local integration checks; never contacts a deployed service."""
import os
import tempfile
import unittest

from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ['DATA_DIR'] = tmp.name
from main import app


class OnlineTest(unittest.TestCase):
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
        self.assertEqual(first.status_code,200)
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
