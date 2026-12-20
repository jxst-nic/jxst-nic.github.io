import io, os, tempfile, unittest, sqlite3
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import app
import pyotp

class Studio(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        path=base/'studio.sqlite'
        with sqlite3.connect(app.DB) as source, sqlite3.connect(path) as target:
            for sql, in source.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                target.execute(sql)
        source.close()
        target.close()
        patches=patch.multiple(app, DB=path,DATA_DIR=base)
        patches.start()
        self.addCleanup(patches.stop)
        self.c=app.app.test_client()
        self.assertEqual(self.c.get('/admin').status_code,200)
        self.assertEqual(self.c.get('/admin/qr').status_code,200)
        with app.app.app_context(): self.totp=pyotp.TOTP(app.get("seed"))
        self.pw='test-account-only'
        self.code=self.totp.now()
        self.assertEqual(self.post(self.c,"/admin",password=self.pw,confirm=self.pw,otp=self.code).status_code,302)

        self.c.get("/admin")
    def post(self,c,path,**data):
        with c.session_transaction() as s:data["csrf"]=s["csrf"]
        return c.post(path,data=data)

    def test_studio(self):
        for t in app.TABS:
            self.assertEqual(self.c.get('/admin?tab='+t).status_code,200)
        self.assertEqual(self.c.get('/admin/qr').status_code,404)
        self.assertEqual(self.c.post('/admin').status_code,403)
        self.post(self.c,'/admin?area=private',action='text',t9='Private <test>')
        self.assertIn(b'Private &lt;test&gt;',self.c.get('/room/').data)
        self.assertNotIn(b'Private &lt;test&gt;',self.c.get('/').data)
        self.post(self.c,'/logout')
        self.c.get('/admin')
        self.assertEqual(self.post(self.c,'/admin',password=self.pw,otp=self.code).status_code,200)
        self.assertEqual(self.c.get('/api/messages').status_code,403)
        self.assertEqual(self.post(self.c,'/admin',password=self.pw,otp=self.totp.at(app.time.time()+30)).status_code,302)

    def test_pass(self):
        self.post(self.c,'/admin',action="entrance",enabled="on",taps='5')
        self.post(self.c,'/admin',action="pass",password='private-guest',label='Test',limit='1')
        guests=[app.app.test_client() for i in range(2)]
        for c in guests:
            self.assertEqual(c.get('/enter').status_code,200)
            for url in ['/room/','/room/api/music','/room/content/projects.json','/data/studio.sqlite','/app.py','/api/messages']:
                self.assertIn(c.get(url).status_code,[302,403,404])
        with ThreadPoolExecutor(2) as pool:
            codes=list(pool.map(lambda c:self.post(c,'/enter',password='private-guest').status_code,guests))
        self.assertEqual(sorted(codes),[200,302])
        c=guests[codes.index(302)]
        for pg in app.PAGES:self.assertEqual(c.get('/room/'+pg).status_code,200)
        self.post(self.c,'/admin',action='revoke',id='1')
        self.assertEqual(c.get('/room/').status_code,302)

    def test_upload(self):
        self.post(self.c,'/admin/upload?area=private',files=(io.BytesIO(b'invalid'),'bad.mp3'))
        self.assertEqual(self.c.get('/room/api/music').json['count'],0)
        self.post(self.c,'/admin/upload?area=private',files=(io.BytesIO(b'0000ftypisom'),'sample.mp4'))
        url=self.c.get('/room/api/background-videos').json['videos'][0]['src']
        self.assertEqual(self.c.get('/api/background-videos').json['count'],0)
        self.assertEqual(app.app.test_client().get('/'+url).status_code,404)
        with self.c.get('/room/'+url) as r:self.assertEqual(r.status_code,200)
