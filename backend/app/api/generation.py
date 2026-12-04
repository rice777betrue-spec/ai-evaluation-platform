"""Explicit per-project, loopback-only data generator. Never reads project content."""
import json
import os
import re
from typing import Literal
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError
from app.api.routes import W, base, ok
from app.schemas import Body, CaseIn

router = APIRouter(prefix='/api/v1'+base,tags=['数据集草稿'])
class Generate(Body):
    category: Literal['业务路由','模型能力','Prompt 效果','记忆能力','多轮对话']
    count: int = Field(ge=1,le=10)

@router.post('/dataset-candidates')
def candidates(body: Generate,p=W):
    model=os.environ.get('AI_EVAL_GENERATOR_MODEL','');port=os.environ.get('AI_EVAL_GENERATOR_PORT','')
    if p.id!=os.environ.get('AI_EVAL_GENERATOR_PROJECT') or not re.fullmatch(r'[\w.:-]{1,128}',model) or not re.fullmatch(r'[0-9]{1,5}',port) or not 1<=int(port)<=65535:
        raise HTTPException(409,'未配置本项目已授权的本机数据生成模型；未发送请求。')
    msg=f'生成 {body.count} 条中文合成测试用例，类别：{body.category}。只输出 JSON 对象，cases 数组，每项为 name、turns（问题字符串数组）和可选 references（等长参考答案数组）。不包含个人数据。'
    try:
        with httpx.Client(trust_env=False,follow_redirects=False,timeout=15) as client,client.stream('POST',f'http://127.0.0.1:{port}/v1/chat/completions',json={'model':model,'messages':[{'role':'user','content':msg}]}) as r:
            r.raise_for_status();buf=bytearray()
            for part in r.iter_bytes(32768):
                if len(buf)+len(part)>256*1024:raise ValueError('size')
                buf.extend(part)
        items=json.loads(json.loads(buf)['choices'][0]['message']['content'])['cases']
        if not isinstance(items,list) or not 1<=len(items)<=body.count:raise ValueError('count')
        valid=[CaseIn.model_validate(v) for v in items];unique={tuple(v.turns):dict(v.model_dump(),category=body.category) for v in valid}
    except (httpx.HTTPError,ValueError,KeyError,IndexError,TypeError,ValidationError):
        raise HTTPException(502,'生成服务未返回有效候选；未保存任何用例。') from None
    return ok({'model':model,'cases':list(unique.values())})
