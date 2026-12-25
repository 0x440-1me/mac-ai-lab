"""Forwarded browser requests must retain the exact dashboard port in Host and Origin.

No SSH daemon, additional packages, network access, or changes to user settings
are needed for this portable HTTP-boundary test. Actual SSH forwarding was
separately tested with ephemeral keys on two Linux loopback addresses.
"""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import studio


class ForwardedHostTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="ribbon-forwarded-host-qa-")
        self.app=studio.Studio(Path(self.tmp.name))
        self.http=studio.ThreadingHTTPServer(("127.0.0.1",0),studio.Handler)
        self.http.app=self.app
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True)
        self.thread.start()
        self.port=self.http.server_address[1]

    def tearDown(self):
        self.app.unload()
        self.http.shutdown()
        self.http.server_close()
        self.tmp.cleanup()

    def call(self, path="/api/state", headers=None, body=None):
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=5)
        headers=headers or {}
        if body is not None:
            headers={"Content-Type":"application/json",**headers}
        try:
            conn.request("GET" if body is None else "POST",path,
                         body=json.dumps(body) if body is not None else None,
                         headers=headers)
            response=conn.getresponse()
            return response.status,json.loads(response.read())
        finally:
            conn.close()

    def test_exact_matching_forwarded_headers(self):
        for host in ("127.0.0.1","localhost"):
            address=f"{host}:{self.port}"
            headers={"Host":address,"Origin":"http://"+address}
            status,state=self.call(headers=headers)
            self.assertEqual(status,200)
            headers["X-Lab-Token"]=state["csrf"]
            self.assertEqual(self.call("/api/unload",headers,{"engine":"llama"})[0],200)
            headers.pop("X-Lab-Token")
            self.assertEqual(self.call("/api/unload",headers,{"engine":"llama"})[0],403)

    def test_mismatched_forwarded_and_cross_site_headers(self):
        exact=f"127.0.0.1:{self.port}"
        wrong=f"127.0.0.1:{self.port-1}"
        for headers in (
            {"Host":wrong},
            {"Host":"127.0.0.2:"+str(self.port)},
            {"Host":"localhost.attacker.example:"+str(self.port)},
            {"Host":exact,"Origin":"http://"+wrong},
            {"Host":exact,"Origin":"https://attacker.example"},
            {"Host":exact,"Sec-Fetch-Site":"cross-site"},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.call(headers=headers)[0],403)

if __name__=="__main__":
    unittest.main()
