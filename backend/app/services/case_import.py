"""Bounded, non-executing dataset parsers; preview never writes a dataset."""
import base64
import csv
import io
import json
import zipfile
from pathlib import Path
from pydantic import ValidationError
from app.schemas import CaseIn

MAX_FILE = 4*1024*1024
ALIASES = {
    'name': ['name','名称','用例名称','标题'],
    'turns': ['turns','问题','question','input','输入','测试问题','多轮问题'],
    'references': ['references','参考答案','参考回答','expected','reference','answer','预期结果'],
    'category': ['category','能力类别','能力分类','类别'],
    'tags': ['tags','标签'], 'entry': ['entry','入口类型','入口','适用入口'],
}


def parse(filename, encoded):
    try:
        raw=base64.b64decode(encoded,validate=True)
    except ValueError:
        raise ValueError('文件编码无效') from None
    if not raw or len(raw)>MAX_FILE:
        raise ValueError('请选择非空文件，文件上限为 4 MiB')
    suffix=Path(filename).suffix.lower()
    if suffix=='.xlsx':
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if len(z.infolist())>200 or sum(i.file_size for i in z.infolist())>20*1024*1024:
                raise ValueError('Excel 解压内容超过 20 MiB 或包含过多文件')
        from openpyxl import load_workbook
        wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)
        try:
            if len(wb.worksheets)!=1:
                raise ValueError('请仅保留一个工作表，避免遗漏其他表的数据')
            sheet=wb.active
            matrix=[]
            for n,row in enumerate(sheet.iter_rows(),1):
                if n>501 or len(row)>64:
                    raise ValueError('最多 500 条用例、64 列')
                if any(c.data_type=='f' for c in row):
                    raise ValueError(f'第 {n} 行包含公式；请转换为文本值后导入')
                matrix.append([c.value for c in row])
        finally:
            wb.close()
        records=tabular(matrix)
    elif suffix=='.csv':
        text=decode(raw)
        try: dialect=csv.Sniffer().sniff(text[:8192],delimiters=',;\t')
        except csv.Error: dialect=csv.excel
        records=tabular(csv.reader(io.StringIO(text),dialect))
    elif suffix in ('.json','.jsonl'):
        text=decode(raw)
        if suffix=='.jsonl':
            records=[]
            for n,line in enumerate(text.splitlines(),1):
                if not line.strip(): continue
                try: row=json.loads(line)
                except ValueError: raise ValueError(f'第 {n} 行 JSON 无效') from None
                if not isinstance(row,dict): raise ValueError(f'第 {n} 行必须是对象')
                records.append(dict(row,_row=n))
        else:
            doc=json.loads(text)
            if isinstance(doc,dict):
                if doc.get('format') not in (None,'eval-cases-v1'):
                    raise ValueError('不支持的用例格式版本')
                doc=doc.get('cases',doc.get('data'))
            if not isinstance(doc,list) or any(not isinstance(r,dict) for r in doc):
                raise ValueError('JSON 需要对象数组或 eval-cases-v1.cases')
            records=[dict(r,_row=n) for n,r in enumerate(doc,1)]
    else:
        raise ValueError('支持 .xlsx、.csv、.json、.jsonl；旧版 .xls 请另存为 .xlsx')
    if not 0<len(records)<=500: raise ValueError('需要 1 至 500 条用例')
    if any(len(r)>65 for r in records): raise ValueError('最多 64 列')
    fields=list(dict.fromkeys(k for r in records for k in r if k!='_row'))
    if len(fields)>64: raise ValueError('所有用例合计最多 64 个字段')
    mapping={key:next((f for f in fields if f.lower().strip() in aliases),'') for key,aliases in ALIASES.items()}
    return dict(rows=records,fields=fields,mapping=mapping,count=len(records))


def decode(raw):
    for enc in ('utf-8-sig','gb18030'):
        try: return raw.decode(enc)
        except UnicodeDecodeError: pass
    raise ValueError('文件不是 UTF-8 或 GB18030 文本')


def tabular(matrix):
    matrix=iter(matrix)
    first=next(matrix,None)
    if first is None: raise ValueError('文件没有表头')
    header=[str(v).strip() if v is not None else '' for v in first]
    if not header or len(header)>64 or any(not x for x in header) or len(set(header))!=len(header):
        raise ValueError('表头必须非空、不重复，且不超过 64 列')
    records=[]
    for n,row in enumerate(matrix,2):
        if n>1001: raise ValueError('表格超过 1000 个数据行（含空行），请移除空白行并分批导入')
        if not any(v is not None and str(v).strip() for v in row): continue
        if len(records)>=500: raise ValueError('最多 500 条用例')
        if len(row)>len(header): raise ValueError(f'第 {n} 行列数多于表头')
        records.append(dict(zip(header,[str(v) if v is not None else '' for v in row]),_row=n))
    return records


def array(value):
    if isinstance(value,list): return value
    if isinstance(value,str) and value.strip().startswith('['): return json.loads(value)
    return [str(value)] if value is not None and str(value).strip() else []


def mapped(records,mapping):
    cases=[]; errors=[]; duplicates=[]; seen={}
    for pos,row in enumerate(records,1):
        n=row.get('_row',pos)
        get=lambda k: row.get(mapping.get(k,''))
        try:
            turns=array(get('turns'))
            if not turns: raise ValueError('缺少问题；请选择问题或多轮字段')
            refs=array(get('references')) or [None]*len(turns)
            refs=[None if v=='' else v for v in refs]
            spec=dict(row.get('spec') or {})
            tags=get('tags'); entry=get('entry')
            if tags: spec['tags']=array(tags) if isinstance(tags,list) or str(tags).startswith('[') else [x.strip() for x in str(tags).replace('，',',').split(',') if x.strip()]
            if entry: spec['entry']={'模型':'model','独立模型':'model','业务':'business','完整业务':'business','不限':'any'}.get(str(entry),entry)
            c=CaseIn(name=str(get('name') or turns[0])[:120],turns=turns,references=refs,category=get('category') or None,spec=spec or None).model_dump()
            signature=json.dumps(c['turns'],ensure_ascii=False,separators=(',',':'))
            if signature in seen: duplicates.append(dict(row=n,duplicate_of=seen[signature]))
            else: seen[signature]=n
            cases.append(dict(row=n,case=c))
        except (ValueError,TypeError,ValidationError) as exc:
            message='；'.join('.'.join(str(v) for v in e['loc'])+': '+e['msg'] for e in exc.errors()) if isinstance(exc,ValidationError) else str(exc)
            errors.append(dict(row=n,message=message))
    return dict(cases=cases,errors=errors,duplicates=duplicates)
