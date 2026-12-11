"""Local UX operations. Never probes or executes a product while viewing results."""
from fastapi import APIRouter, Request
from sqlalchemy import select
from app.api.routes import base, P, W, D, ok
from app import models as m
from app.repositories.scoped import one, rows
from app.services import tasks as ts
from pydantic import Field
from typing import Literal
from fastapi import HTTPException, Response
from app import schemas as s
from app.services import case_import
from app.repositories.scoped import add

router = APIRouter(prefix='/api/v1'+base)


def conversation(db, pid, rid, worker):
    run = one(db, m.Run, pid, rid)
    snap = run.snapshot
    state = 'not_applicable'
    if snap.get('kind') == 'instant':
        if run.lifecycle not in ts.TERMINAL:
            state = 'running'
        elif snap.get('request', {}).get('session_mode') == 'single':
            state = 'single_complete'
        elif run.execution != 'succeeded':
            state = 'unavailable'
        elif db.scalar(select(m.Run.id).filter_by(project_id=pid).where(m.Run.snapshot['previous'].as_string()==rid)):
            state = 'has_successor'
        else:
            cr = rows(db,m.CaseResult,pid,run_id=rid)
            turns = rows(db,m.TurnResult,pid,case_result_id=cr[0].id) if cr else []
            if any(((t.extensions or {}).get('xiyue') or {}).get('speech',{}).get('reason')=='standby' for t in turns):
                state = 'standby'
            else:
                state = worker.conversation_state((pid,run.target_id,snap['conversation']))
                if state=='active':
                    from app.adapters.registry import registry,PRODUCT_KEYS
                    from app.adapters.xiyue.bindings import BindingError
                    if snap['target']['adapter'] in PRODUCT_KEYS:
                        try:
                            # Local ledger/immutable binding only, not an online health request.
                            with registry.lease_target(pid,run.target_id,snap['target']['adapter']) as adapter:
                                if adapter.b.snapshot()!=snap['target'].get('xiyue'):
                                    state='version_changed'
                                else:
                                    adapter.book.available()
                                    adapter.book.require_continuation(rid)
                        except BindingError:
                            state='expired_or_unavailable'
    return run, dict(state=state, can_continue=state=='active', retained_results=True)


@router.get('/tasks/{rid}/conversation')
def conversation_info(rid: str, request: Request, p=P, db=D):
    _, value = conversation(db,p.id,rid,request.app.state.worker)
    return ok(value)


@router.post('/tasks/{rid}/conversation/close')
def close_conversation(rid: str, request: Request, p=W, db=D):
    run, value = conversation(db,p.id,rid,request.app.state.worker)
    if value['state'] in ('running','has_successor'):
        ts.conflict('请先等待当前任务结束，并在最后一轮结束会话。')
    key=(p.id,run.target_id,run.snapshot.get('conversation'))
    closed=request.app.state.worker.request_close(key)
    if closed:
        from app.adapters.registry import registry,PRODUCT_KEYS
        if run.snapshot['target']['adapter'] in PRODUCT_KEYS:
            # No cached session is not proof that a timed-out device cleanup succeeded.
            # Check the existing durable gate; never clear it or contact/retry the device here.
            with registry.lease_target(p.id,run.target_id,run.snapshot['target']['adapter']) as adapter:
                adapter.book.available()
    return ok(dict(closed=closed, state='closed' if closed else 'closing'))


class ImportFile(s.Body):
    filename: str = Field(min_length=1,max_length=255)
    content: str = Field(min_length=1,max_length=5592408)


class MapRows(s.Body):
    rows: list[dict] = Field(min_length=1,max_length=500)
    mapping: dict[str,str]


class ImportCases(s.Body):
    client_key: str = Field(min_length=1,max_length=128)
    mode: Literal['new','append','replace']
    name: s.Name | None = None
    dataset_id: s.Id | None = None
    base_number: int = Field(ge=0)
    duplicate_policy: Literal['skip','keep']
    cases: list[s.CaseIn] = Field(min_length=1,max_length=500)


@router.post('/dataset-import/preview')
def import_preview(body: ImportFile,p=W):
    try: return ok(case_import.parse(body.filename,body.content))
    except (ValueError,TypeError,KeyError) as exc:
        raise HTTPException(422,str(exc)) from None
    except Exception:
        raise HTTPException(422,'文件无法读取；请检查格式、工作表及文件是否损坏') from None


@router.post('/dataset-import/map')
def import_map(body: MapRows,p=W):
    if set(body.mapping)-set(case_import.ALIASES):
        raise HTTPException(422,'未知映射字段')
    return ok(case_import.mapped(body.rows,body.mapping))


@router.get('/dataset-import/template/{fmt}')
def import_template(fmt: Literal['csv','json','jsonl'],p=P):
    import json,csv,io
    item=dict(name='多轮示例（请替换）',turns=['第一轮问题','第二轮追问'],references=[None,None],category='多轮对话',spec={'entry':'any','tags':['示例']})
    if fmt=='csv':
        out=io.StringIO(); writer=csv.writer(out);writer.writerow(['名称','问题','参考答案','能力类别','标签','入口类型']);writer.writerow([item['name'],json.dumps(item['turns'],ensure_ascii=False),'','多轮对话','示例','any']); raw=out.getvalue().encode('utf-8-sig'); mime='text/csv'
    else:
        raw=json.dumps({'format':'eval-cases-v1','cases':[item]} if fmt=='json' else item,ensure_ascii=False,indent=2 if fmt=='json' else None).encode(); mime='application/json'
    return Response(raw,media_type=mime,headers={'Content-Disposition':f'attachment; filename="eval-template.{fmt}"','Cache-Control':'no-store'})


@router.post('/dataset-import/confirm',status_code=201)
def confirm_import(body: ImportCases,p=W,db=D):
    # Deterministic receipts use existing immutable version rows; no second dataset store.
    import hashlib,json
    ts.lock(db)
    key=lambda suffix: hashlib.sha256((p.id+body.client_key+suffix).encode()).hexdigest()[:32]
    did=key('dataset') if body.mode=='new' else body.dataset_id
    if not did or (body.mode=='new' and (not body.name or body.base_number!=0)):
        raise HTTPException(422,'新建需要名称和基版 0；追加/替换需要数据集')
    dataset=db.get(m.Dataset,did) if body.mode=='new' else one(db,m.Dataset,p.id,did)
    versions=rows(db,m.DatasetVersion,p.id,dataset_id=did,order=m.DatasetVersion.number)
    prior=next((v for v in versions if v.number==body.base_number),None)
    if body.base_number and not prior: ts.conflict('基版不存在，请刷新')
    old=rows(db,m.TestCase,p.id,version_id=prior.id) if prior and body.mode=='append' else []
    keys=('name','turns','references','category','spec')
    merged=[{k:getattr(c,k) for k in keys} for c in old]
    signature=lambda c: json.dumps(c['turns'],ensure_ascii=False)
    seen={signature(c) for c in merged}; skipped=0
    for case in body.cases:
        value=case.model_dump(); sig=signature(value)
        for mid in (value.get('spec') or {}).get('metric_version_ids',[]): one(db,m.MetricVersion,p.id,mid)
        if body.duplicate_policy=='skip' and sig in seen: skipped+=1;continue
        seen.add(sig); merged.append(value)
    if len(merged)>500: raise HTTPException(422,'合并后超过每版 500 条用例上限')
    if len(merged)==len(old): raise HTTPException(422,'没有可导入的新用例')
    vid=key('version'); receipt=db.get(m.DatasetVersion,vid)
    if receipt:
        existing=[{k:getattr(c,k) for k in keys} for c in rows(db,m.TestCase,p.id,version_id=vid)]
        normalize=lambda cs: sorted(json.dumps(c,sort_keys=True,ensure_ascii=False) for c in cs)
        if receipt.project_id!=p.id or receipt.dataset_id!=did or receipt.number!=body.base_number+1 or normalize(existing)!=normalize(merged) or (body.mode=='new' and dataset.name!=body.name): ts.conflict('导入请求键冲突')
        return ok(dict(dataset_id=did,id=vid,number=receipt.number,count=len(existing),skipped=skipped))
    if (versions[-1].number if versions else 0)!=body.base_number: ts.conflict('数据集已发布新版本，请刷新预览后确认')
    if dataset is None: add(db,m.Dataset,p.id,id=did,name=body.name)
    v=add(db,m.DatasetVersion,p.id,id=vid,dataset_id=did,number=body.base_number+1)
    for case in merged: add(db,m.TestCase,p.id,version_id=v.id,**case)
    db.commit()
    return ok(dict(dataset_id=did,id=v.id,number=v.number,count=len(merged),skipped=skipped))


@router.get('/regression-datasets')
def regression_datasets(p=P,db=D):
    return ok(list(db.scalars(select(m.DatasetVersion.dataset_id).join(m.TestCase,m.TestCase.version_id==m.DatasetVersion.id).join(m.FailureCase,m.FailureCase.regression_case_id==m.TestCase.id).where(m.FailureCase.project_id==p.id).distinct())))
