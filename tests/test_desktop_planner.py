"""桌面事项解析契约。全部使用临时账号和虚构内容。"""
import json
from pathlib import Path
import secrets
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import desktop_planner as dp
from app.auth import Auth, COOKIE_NAME, CSRF_HEADER
from app.chat_api import create_router

ROW = dict(title="开会", time="明天", priority="")
BODY = dict(request_id="a"*32, operation="single", text="明天开会", now="2027-01-04T10:00:00.0000000+08:00",
            zone="中国标准时间", pick="local", model_ref="ref", allow_external=False)


class Contract(unittest.TestCase):
    def test_input(self):
        for text in ("明天开会\r\n周五开会", "引号“测试”", "今天" * 2000):
            self.assertEqual(dp.decode(json.dumps(dict(BODY, text=text)).encode())["text"], text.replace("\r\n","\n"))
        for change in (dict(allow_external=0), dict(text=" "), dict(text="开"*4001),
                       dict(text="\u200b"), dict(now="2027-01-01"), dict(now="2027-01-01T10:00:00+09:61"),
                       dict(zone=""), dict(model_ref="x"*257), dict(operation="stream"), dict(request_id="A"*32),
                       dict(url="https://invalid.invalid"), dict(attachments=[]), dict(user_id=1), dict(pick="local:x")):
            with self.assertRaises(dp.Failure):
                dp.decode(json.dumps(dict(BODY, **change)).encode())

    def test_output(self):
        def read(rows, op="single"):
            return dp.validate(json.dumps(rows,ensure_ascii=False),dict(BODY,operation=op))
        self.assertEqual(read([ROW]),[ROW])
        self.assertEqual(len(read([ROW]*24,"extract")),24)
        for bad in (dict(tool="open"),dict(title=""),dict(title="😀"*151),dict(title="会议\n"),
                    dict(time="周二"),dict(time="\0"),dict(priority="重要"),dict(priority="低"),dict(time=0)):
            with self.assertRaises(dp.Failure):
                read([ROW,dict(ROW,**bad)],"extract")
        for rows,op in (([], "single"),([ROW]*2,"single"),([ROW]*25,"extract"),([ROW],"subtasks"),
                        ([dict(ROW,title="<"*300)]*24,"extract")):
            with self.assertRaises(dp.Failure):
                read(rows,op)
        for raw in ('[{"title":"一","title":"二","time":"","priority":""}]','{}','[1]','[null]','~~~[]~~~',
                    '说明[]','[{"title":"\\ud800","time":"","priority":""}]'):
            with self.assertRaises(dp.Failure):
                dp.validate(raw,BODY)


class Engine:
    model_dir=Path.cwd()
    is_loaded=True
    load_count=1
    revision=0
    device="cpu"
    ready=True
    answer=json.dumps([ROW])
    busy=False

    def available(self):
        return self.ready,""

    def chat_stream(self, messages, **kw):
        self.last = messages,kw
        self.entered.set()
        if self.busy:
            kw["cancel_event"].wait(2)
            self.released.set()
            raise TimeoutError()
        yield dict(done=True, answer=self.answer)


class Routes(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg=type("Cfg",(),{"db_path":Path(tmp.name)/"test.db"})()
        self.auth=Auth(cfg.db_path)
        self.auth.init()
        self.pwd=secrets.token_hex(18)
        for name in ("alpha","beta"):
            self.auth.create_user(name,self.pwd,"admin")
        self.eng=Engine()
        self.eng.entered=threading.Event()
        self.eng.released=threading.Event()
        self.models=[dict(model=""),dict(model="test",base_url="http://127.0.0.1:1",api_key="fake")]
        mocks=[patch("app.apimodels.items_for",return_value=self.models),
               patch("app.apimodels.expand",side_effect=lambda x:x),
               patch("app.dbreload.register"),patch.object(dp,"enabled",return_value=True)]
        for m in mocks:
            m.start()
            self.addCleanup(m.stop)
        app=FastAPI()
        app.include_router(create_router(cfg,object(),local_chat_engine=lambda:self.eng))
        self.client=TestClient(app)
        self.addCleanup(self.client.close)
        self.login("alpha")

    def login(self,name):
        auth=self.auth.login(name,self.pwd)
        self.client.cookies.set(COOKIE_NAME,auth["token"])
        self.client.headers[CSRF_HEADER]=auth["csrf"]

    def refs(self):
        res=self.client.get("/api/chat2/models")
        self.assertEqual(res.headers["cache-control"],"no-store")
        self.assertEqual(res.json()["models"][0]["id"],"api:1")
        return res.json()["desktop_planner"]["refs"]

    def post(self,ref,**fields):
        data={**BODY,"request_id":secrets.token_hex(16),"model_ref":ref,**fields}
        return self.client.post(dp.PATH,json=data)

    def test_success_and_scope(self):
        refs=self.refs()
        self.assertEqual(set(refs),{"local"})
        ref=refs["local"]
        res=self.post(ref,request_id=BODY["request_id"])
        self.assertEqual(res.json(),dict(request_id=BODY["request_id"],items=[ROW]))
        messages,kw=self.eng.last
        self.assertEqual([x["role"] for x in messages],["system","user"])
        self.assertEqual(messages[1]["content"],BODY["text"])
        self.assertEqual(kw["expected_model_dir"],Path.cwd())
        self.assertLessEqual(kw["timeout"],4)
        self.assertEqual(self.post(ref,request_id=BODY["request_id"]).status_code,409)
        self.login("beta")
        self.assertEqual(self.post(ref).status_code,409)
        self.login("alpha")
        self.assertEqual(self.post(ref).status_code,409)
        ref=self.refs()["local"]
        self.eng.revision+=1
        self.assertEqual(self.post(ref).status_code,409)
        ref=self.refs()["local"]
        self.eng.model_dir=Path.cwd().parent
        self.assertEqual(self.post(ref).status_code,409)
        with patch.object(dp,"TTL",0):
            expired=self.refs()["local"]
            self.assertEqual(self.post(expired).status_code,409)

    def test_errors(self):
        ref=self.refs()["local"]
        self.client.headers["Origin"]="https://example.invalid"
        self.assertEqual(self.post(ref).status_code,403)
        del self.client.headers["Origin"]
        self.assertEqual(self.client.post(dp.PATH,content=b"{}").status_code,400)
        self.assertEqual(self.client.post(dp.PATH,content=b"x"*33000,headers={"content-type":"application/json"}).status_code,413)
        self.assertEqual(self.post(ref,allow_external=True).status_code,403)
        self.models.reverse()
        self.assertEqual(self.post(ref,pick="api:1",allow_external=True).status_code,403)
        self.models.clear()
        self.assertEqual(self.post(ref,pick="api:0",allow_external=True).status_code,403)
        self.models.extend([{},dict(model="new",base_url="http://127.0.0.1:1")])
        self.assertFalse(self.eng.entered.is_set())
        self.eng.answer="私密输出"
        response=self.post(ref,text="私密输入")
        self.assertEqual(response.status_code,502)
        self.assertNotIn("私密",response.text)
        self.eng.answer="[]"
        self.assertEqual(self.post(ref).status_code,422)
        self.eng.is_loaded=False
        self.assertEqual(self.post(ref).status_code,503)
        self.eng.ready=False
        self.assertEqual(self.refs(),{})
        self.client.headers[CSRF_HEADER]="wrong"
        self.assertEqual(self.post(ref).status_code,403)
        self.client.cookies.clear()
        self.assertEqual(self.post(ref).status_code,401)

    def test_timeout_and_pause(self):
        ref=self.refs()["local"]
        self.eng.busy=True
        with patch.object(dp,"BUDGET",.25):
            self.assertEqual(self.post(ref).status_code,504)
        self.assertTrue(self.eng.released.wait(.5))
        self.eng.busy=False
        self.assertEqual(self.post(ref).status_code,200)
        with patch.object(dp, "enabled", return_value=False):
            self.assertEqual(self.refs(),{})
            self.assertEqual(self.post(ref).status_code,503)

    def test_retry_after_lock_timeout(self):
        ref = self.refs()["local"]
        def wait_for_lock(messages, **kwargs):
            time.sleep(kwargs["timeout"])
            raise TimeoutError
        with patch.object(dp, "BUDGET", .6), patch.object(self.eng, "chat_stream", wait_for_lock):
            self.assertEqual(self.post(ref).status_code, 504)
        self.assertEqual(self.post(ref).status_code, 200)

    def test_midflight_switch(self):
        ref = self.refs()["local"]
        original = self.eng.chat_stream
        def switch(messages, **kwargs):
            self.eng.revision += 1
            yield from original(messages, **kwargs)
        self.eng.chat_stream = switch
        self.assertEqual(self.post(ref).status_code, 409)

    def test_engine_queue_deadline(self):
        from app.chat import ChatEngine
        engine = ChatEngine(None, Path.cwd())
        start = time.monotonic()
        with engine._lock:
            with self.assertRaises(TimeoutError):
                list(engine.chat_stream([], expected_revision=0, timeout=.14))
        self.assertLess(time.monotonic() - start, .7)
        engine.switch_to(Path.cwd())
        with self.assertRaises(ValueError):
            list(engine.chat_stream([], expected_revision=0, expected_model_dir=Path.cwd()))
        self.assertFalse(engine.is_loaded)

    def test_concurrency(self):
        ref=self.refs()["local"]
        self.eng.busy=True
        with patch.object(dp,"BUDGET",.6):
            thread=threading.Thread(target=self.post,args=(ref,))
            thread.start()
            self.assertTrue(self.eng.entered.wait(.3))
            self.assertEqual(self.post(ref).status_code,429)
            thread.join(2)
        with patch.object(dp,"RATE",1):
            self.assertEqual(self.post(ref).status_code,429)

