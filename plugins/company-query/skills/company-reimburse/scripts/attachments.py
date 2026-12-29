"""Name temporary copies, verify actual file formats and check Feishu round trips."""
from email.message import Message
from pathlib import Path
from urllib.parse import unquote, urlsplit
import hashlib
import http.client
import re
import ssl
import unicodedata

LABELS={"substitute":"替票","invoice":"发票","paid":"付款记录","usage":"使用截图"}
LIMIT=50*1024**2

def check(ok,reason):
    if not ok:
        raise ValueError(reason)

def title(text):
    value=re.sub(r"[^\w\u4e00-\u9fff-]+","-",unicodedata.normalize("NFC",text)).strip("_-")
    check(value and not re.search(r"\d{7,}",value),"姓名或类别需核对")
    return value[:16]

def label(employee,category,lines,indices,role,number,suffix):
    if role=="substitute":
        return f"替票_{title(employee)}_{number:02d}{suffix}"
    shared=len(indices)>1
    line=lines[indices[0]]
    item="共用" if shared else f'{indices[0]+1:02d}'
    date="多日" if len({lines[j]["date"] for j in indices})>1 else line["date"]
    amount="" if shared else "_"+line["cny"]+"元"
    return f'{LABELS[role]}_{title(employee)}_{date}_{title(category)}_{item}{amount}_{number:02d}{suffix}'

def format_ok(data,suffix):
    ext=suffix.lower()
    if ext==".pdf":return data.startswith(b"%PDF-") and b"%%EOF" in data[-2048:]
    if ext in (".jpg",".jpeg"):return data.startswith(b"\xff\xd8\xff") and b"\xff\xd9" in data[-2048:]
    if ext==".png":return data.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in data[-16:]
    return ext==".heic" and data[4:12] in (b"ftypheic",b"ftypheix",b"ftypmif1")

def local(path,sha):
    check(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=LIMIT,"文件大小不符")
    data=path.read_bytes()
    check(hashlib.sha256(data).hexdigest()==sha and format_ok(data,path.suffix),"原件变化或格式与后缀不符")
    return data

def disposition(header):
    msg=Message()
    msg["Content-Disposition"]=header
    name=msg.get_filename() or ""
    if "unknown-file" in unquote(header).casefold() or not name:
        raise ValueError("飞书未保留文件名")
    try:
        name=name.encode("latin1").decode("utf8")
    except UnicodeError:
        pass
    name=unicodedata.normalize("NFC",unquote(name,errors="strict"))
    check(Path(name).name==name and "/" not in name and "\\" not in name,"附件名称不符")
    return name

def download(link,*,upload=False,history_only=False):
    check(not (upload and history_only),"上传必须完整回验")
    # Feishu may append a browser-only fragment to a signed CDN link.
    # Only the path and query are sent over HTTPS.
    url=urlsplit(link)._replace(fragment="")
    signed=bool(re.fullmatch(r"lf[0-9]{1,3}-approval-sign\.feishucdn\.com",url.netloc) and url.query)
    stream=url.netloc=="internal-api-drive-stream.feishu.cn" and url.path.startswith("/space/api/")
    allowed=signed or (not upload and stream)
    check(url.scheme=="https" and allowed and url.path.startswith("/") and not url.path.startswith("//")
          and not any(ord(c)<32 for c in link),"附件地址不符")
    conn=http.client.HTTPSConnection(url.hostname,timeout=45,context=ssl.create_default_context())
    try:
        conn.request("GET",url.path+("?"+url.query if url.query else ""))
        resp=conn.getresponse()
        check(resp.status==200,"飞书下载失败")
        length=resp.getheader("Content-Length")
        if length:check(0<int(length)<=LIMIT,"文件过大")
        name="" if history_only else disposition(resp.getheader("Content-Disposition",""))
        data=resp.read(LIMIT+1)
        valid=any(format_ok(data,ext) for ext in (".pdf",".jpg",".png",".heic")) if history_only else format_ok(data,Path(name).suffix)
        check(0<len(data)<=LIMIT and (not length or int(length)==len(data)) and valid,"下载文件格式、后缀或大小不符")
        return name,hashlib.sha256(data).hexdigest()
    finally:
        conn.close()
