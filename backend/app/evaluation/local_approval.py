"""Local operator pairing. Project tokens alone cannot add an API base to the allow-list."""
import hashlib
import os
import secrets
import time
from pathlib import Path
from fastapi import HTTPException
from .transport import base_parts, lan_ip

_pending = None  # Single-worker service; API writes are serialized. Never log the code.


def _target(endpoint):
    from urllib.parse import urlsplit
    try:
        host, prefix = base_parts(endpoint)
        u = urlsplit(host)
        if u.scheme != 'https' and u.hostname != '127.0.0.1' and not lan_ip(u.hostname):
            raise ValueError('公网服务必须使用 HTTPS。')
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return host + prefix


def _files():
    grant, ticket = (os.getenv(key) for key in ('AI_EVAL_JUDGE_APPROVAL_FILE','AI_EVAL_JUDGE_PAIR_FILE'))
    if not grant or not ticket: raise HTTPException(409,'此实例未开启本机确认，请联系启动服务的人。')
    return Path(grant), Path(ticket)


def begin(pid, endpoint):
    global _pending
    _, ticket = _files(); base = _target(endpoint)
    if _pending and time.monotonic() < _pending[3]-170:
        raise HTTPException(429,'刚刚生成过确认码，请稍后再试。')
    code = secrets.token_hex(6).upper()
    ticket.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with open(ticket,'w',encoding='utf-8-sig',opener=lambda p,f:os.open(p,f,0o600)) as out:
        out.write(f'只在本机模型配置页输入，勿转发。\n确认该实例可以连接以下精确 API 地址：\n{base}\n三分钟内输入一次性确认码：\n{code}\n不批准评测内容外发。\n')
    _pending=(pid,base,hashlib.sha256(code.encode()).digest(),time.monotonic()+180)
    return {'file':str(ticket),'endpoint':base}


def finish(pid, endpoint, code):
    global _pending
    grant,ticket = _files();base = _target(endpoint); p=_pending
    if not p or (pid,base)!=p[:2] or time.monotonic()>=p[3]:
        raise HTTPException(409,'请为当前地址重新生成确认码。')
    if not secrets.compare_digest(p[2],hashlib.sha256(code.strip().upper().encode()).digest()):
        raise HTTPException(403,'确认码不正确。')
    _pending=None
    if grant.exists() and grant.stat().st_size>64000: raise HTTPException(409,'地址清单已满，请管理员整理。')
    with grant.open('a',encoding='utf-8') as out: out.write('\n'+base+'\n')
    try: ticket.unlink(missing_ok=True)
    except OSError: pass  # Already consumed even if the file is open in an editor.
    return {'approved':True}
