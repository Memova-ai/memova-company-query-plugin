"""No-network contract tests for receipt names, verified uploads, and CLI selection."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, MagicMock
from urllib.parse import quote

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'plugins/company-query/skills/company-reimburse/scripts'))
import cli_path
import approval_api as api
import attachments as a

class AttachmentTest(unittest.TestCase):
    data=b"%PDF-1.4\n%fixture\n%%EOF"
    name="发票_测试_交通费_01.pdf"
    url="https://lf2-approval-sign.feishucdn.com/files/synthetic?test=1#client"

    def test_download(self):
        with patch.object(a.http.client,'HTTPSConnection') as C:
            c=C.return_value
            r=c.getresponse.return_value
            r.status=200
            r.read.return_value=self.data
            def header(k,default=None):
                return {"Content-Disposition":"attachment; filename*=UTF-8''"+quote(self.name),
                        "Content-Length":str(len(self.data))}.get(k,default)
            r.getheader.side_effect=header
            self.assertEqual(a.download(self.url,upload=True),(self.name,hashlib.sha256(self.data).hexdigest()))
            c.request.assert_called_once_with("GET","/files/synthetic?test=1")
            self.assertEqual(a.download(self.url)[0],self.name)
            r.status=302
            self.assertRaises(ValueError,a.download,self.url)
            r.status=200
            r.read.return_value=b"<html>login</html>"
            self.assertRaises(ValueError,a.download,self.url)

    def test_unknown_or_invalid(self):
        for name in ("unknown-file","unknown-file.jpg","../x.pdf",""):
            self.assertRaises(ValueError,a.disposition,"attachment; filename="+name)
        with patch.object(a.http.client,'HTTPSConnection',side_effect=AssertionError):
            for link in ("http://example.org/a","https://lf2-approval-sign.feishucdn.com.example.org/f?test",
                         "https://evil@lf2-approval-sign.feishucdn.com/f?test"):
                self.assertRaises(ValueError,a.download,link,upload=True)
        self.assertFalse(a.format_ok(self.data,'.jpg'))

    def test_mismatched_remote_file(self):
        with TemporaryDirectory(dir=HERE) as folder:
            p=Path(folder)/self.name
            p.write_bytes(self.data)
            trial=dict(identity="bot",dry_run=True,data=dict(api=[dict(body=dict(
                file=dict(path="./"+self.name),form_fields=dict(name=self.name,type="attachment")))]))
            real=dict(urls_detail=[dict(url=self.url,code="00000000-0000-4000-8000-000000000000")])
            good=hashlib.sha256(self.data).hexdigest()
            for result in [('unknown-file',good),('altered.pdf',good),(self.name,'bad')]:
                with patch.object(api,'call',side_effect=[trial,real]),patch.object(a,'download',return_value=result):
                    self.assertRaises(api.Stop,api.upload,p)

    def test_shared_name(self):
        rows=[dict(date="2026-01-02",cny="1.23"),dict(date="2026-01-03",cny="2.34")]
        name=a.label("示例","交通费",rows,[0,1],"usage",3,".JPEG")
        self.assertIn("共用",name)
        self.assertNotIn("1.23",name)
        self.assertTrue(name.endswith(".JPEG"))

    def test_version_locked(self):
        for v,ok in (("1.0.59",False),("1.0.101",True),("1.0.1010",False)):
            r=subprocess.CompletedProcess([],0,("lark-cli version "+v).encode(),b"")
            with patch.object(subprocess,'run',return_value=r):
                self.assertEqual(cli_path.supported("example"),ok)
        lines=Path(cli_path.__file__).with_name('cli-sha256.txt').read_text().splitlines()
        self.assertEqual(len(lines),7)
        for line in lines:
            h,name=line.split()
            self.assertIn("lark-cli-"+cli_path.VERSION+"-",name)
            self.assertEqual(len(base64.b64decode(h)),32)

    def test_legacy_unknown_filename_only_for_history(self):
        with patch.object(a.http.client,"HTTPSConnection") as conn:
            r=conn.return_value.getresponse.return_value
            r.status=200
            r.getheader.side_effect=lambda k,*args: ("attachment; filename=unknown-file"
                                                     if k=="Content-Disposition" else None)
            r.read.return_value=self.data
            self.assertEqual(a.download(self.url,history_only=True)[1],hashlib.sha256(self.data).hexdigest())
            self.assertRaises(ValueError,a.download,self.url,upload=True)
            self.assertRaises(ValueError,a.download,self.url)
            self.assertRaises(ValueError,a.download,self.url,history_only=True,upload=True)
            r.read.return_value=b"<html>login</html>"
            self.assertRaises(ValueError,a.download,self.url,history_only=True)
