"""Secrets are held only in server memory. Replacing settings revokes their previous revision."""
import re
from fastapi import HTTPException
from app import models as m
from app.core.db import Session
from .transport import origin
SECRETS={}

def settings(db,pid): return db.get(m.Project,pid).judge_settings or {}

def configure(db,pid,b):
    if b.endpoint:
        try: origin(b.endpoint)
        except ValueError: raise HTTPException(422,'需要管理员批准的精确服务地址') from None
    elif b.authorized: raise HTTPException(422,'授权前须指定白名单服务地址')
    old=settings(db,pid); key=m.new_id(); cfg=dict(project=pid,revision=key,number=old.get('number',0)+1,model=b.model,endpoint=b.endpoint,authorized=b.authorized,credential_required=bool(b.credential),allow_history=b.allow_history,allow_evidence=b.allow_evidence)
    db.get(m.Project,pid).judge_settings=cfg;db.commit()
    if b.credential: SECRETS[key]=b.credential.get_secret_value()
    SECRETS.pop(old.get('revision'),None);return cfg

def current(config):
    with Session() as db: live=settings(db,config['project'])
    return bool(live and live['revision']==config['revision'] and live['authorized'] and (not live['credential_required'] or live['revision'] in SECRETS))
