"""Secrets are held only in server memory. Replacing settings revokes their previous revision."""
import re
from fastapi import HTTPException
from app import models as m
from app.core.db import Session
from .transport import origin
SECRETS={}

def settings(db,pid): return db.get(m.Project,pid).judge_settings or {}

def secret_for(old, b):
    if b.credential: return b.credential.get_secret_value()
    if not b.reuse_revision: return None
    if old.get('revision')!=b.reuse_revision or old.get('endpoint')!=b.endpoint or b.reuse_revision not in SECRETS:
        raise HTTPException(409,'连接已更改或服务已重启。请重新输入 API Key。')
    return SECRETS[b.reuse_revision]

def configure(db,pid,b):
    if b.endpoint:
        try: origin(b.endpoint)
        except ValueError as exc: raise HTTPException(422,str(exc)) from None
    elif b.authorized: raise HTTPException(422,'授权前须指定白名单服务地址')
    old=settings(db,pid); secret=secret_for(old,b); key=m.new_id(); cfg=dict(project=pid,revision=key,number=old.get('number',0)+1,model=b.model,endpoint=b.endpoint,authorized=b.authorized,credential_required=bool(secret),allow_history=b.allow_history,allow_evidence=b.allow_evidence)
    rows={row.id:row.label for row in b.models}
    rows.setdefault(b.model,'')
    if len(rows)>100: raise HTTPException(422,'最多保存 100 个模型。')
    if b.website:
        from urllib.parse import urlsplit
        try:
            site=urlsplit(b.website)
            if site.scheme not in ('http','https') or not site.hostname or site.username is not None or site.password is not None or site.query or site.fragment: raise ValueError()
        except ValueError: raise HTTPException(422,'官网链接请填写不含账号或密钥的网址。') from None
    cfg.update(website=b.website,display_name=b.display_name,note=b.note,models=[dict(id=i,label=v) for i,v in rows.items()])
    db.get(m.Project,pid).judge_settings=cfg;db.commit()
    if secret: SECRETS[key]=secret
    SECRETS.pop(old.get('revision'),None);return cfg

def current(config):
    with Session() as db: live=settings(db,config['project'])
    return bool(live and live['revision']==config['revision'] and live['authorized'] and (not live['credential_required'] or live['revision'] in SECRETS))
