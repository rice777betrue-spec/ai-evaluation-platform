"""Provider boundary: evaluations have no database session or target adapter."""
import json
import math
import os
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from typing import Protocol

from . import rules

ROOT = Path(__file__).resolve().parents[3]
SLOTS = BoundedSemaphore(1)


@dataclass(frozen=True)
class Decision:
    status: str
    reason: str
    score: float | None = None
    duration_ms: float | None = None
    error_code: str | None = None


class JudgeProvider(Protocol):
    def evaluate(self, rule, question, response, trace, config) -> Decision: ...


class RuleProvider:
    def evaluate(self, rule, question, response, trace, config):
        state, reason = rules.score(rule, response, trace)
        return Decision(state, reason, {'passed': 1.0, 'failed': 0.0}.get(state))


def snapshot(rule, settings=None):
    if rule.kind != 'ai_geval':
        return {'provider': 'rules', 'version': 'v1', 'kind': rule.kind, 'criterion': rule.value}
    model = os.getenv('AI_EVAL_JUDGE_MODEL', '')
    port = os.getenv('AI_EVAL_JUDGE_PORT', '')
    valid = bool(re.fullmatch(r'[A-Za-z0-9._:/-]{1,128}', model) and re.fullmatch(r'[0-9]{1,5}', port) and 1 <= int(port) <= 65535)
    cfg = {'provider': 'deepeval', 'version': '4.3.7', 'metric': 'GEval', 'criterion': rule.value,
            'threshold': rule.threshold, 'model': model if valid else None,
            'port': int(port) if valid else None, 'authorized': valid and os.getenv('AI_EVAL_JUDGE_AUTHORIZED') == '1',
            'temperature': 0, 'deadline_s': 60}


    if not settings and os.getenv('AI_EVAL_PROJECT_JUDGE_ONLY')=='1': cfg.update(model=None,port=None,authorized=False)
    if settings:
        cfg.update({k:v for k,v in settings.items() if k not in ('display_name','note','models','website')});cfg['port']=None
    return cfg


class DeepEvalProvider:
    def evaluate(self, rule, question, response, trace, config, material=None):
        from . import judge_settings as js
        from .transport import origin,public_payload
        selected={k:(material or {}).get(k) for k in rule.materials}
        missing=[k for k,v in selected.items() if not v or (k in ('history','evidence') and not config.get('allow_'+k))]
        if missing: return Decision('insufficient_evidence','缺少必要或获准材料：'+', '.join(missing),error_code='missing_material')
        if not config['authorized'] or not (js.current(config) if 'revision' in config else config == snapshot(rule)):
            return Decision('unscored', '未配置已授权的本机裁判模型，或裁判配置与快照不一致。', error_code='judge_unavailable')
        if response.output is None:
            return Decision('insufficient_evidence', '无可供裁判评分的输出。')
        exe = ROOT / 'artifacts/judge-env' / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
        if not exe.is_file():
            return Decision('unscored', '未安装独立 DeepEval 裁判运行环境。', error_code='sdk_unavailable')
        if not SLOTS.acquire(blocking=False):
            return Decision('unscored', '本机裁判正忙，未发出请求。', error_code='judge_busy')
        start = monotonic()
        elapsed = lambda: round((monotonic() - start) * 1000, 2)
        try:
            payload = dict(model=config['model'], kind='GEval', criteria=rule.value, input=question, output=response.output)
            if selected: payload['materials']=selected
            if 'revision' in config:
                try: u,_=origin(config['endpoint'])
                except ValueError: return Decision('unscored','当前端点未获批准。',error_code='judge_unavailable')
                if u.hostname!='127.0.0.1' and not public_payload(payload): return Decision('unscored','外发材料未经管理员逐包审核。',error_code='materials_not_approved')
                payload.update(endpoint=config['endpoint'],credential=js.SECRETS.get(config['revision']))
            proc = subprocess.run([str(exe), str(ROOT / 'scripts/judge_bridge.py')], input=json.dumps(payload),
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding='utf-8',
                                  env={**os.environ, 'PYTHONUTF8':'1', 'AI_EVAL_JUDGE_PORT':str(config['port'])},
                                  cwd=ROOT, timeout=config['deadline_s'], check=True)
            result = json.loads(proc.stdout)
            if result.get('error') == 'busy': return Decision('unscored','裁判服务繁忙。',duration_ms=elapsed(),error_code='remote_busy')
            if result.get('error') == 'timeout':
                return Decision('judge_unknown', '裁判请求超时；结果未知，不自动重试。', duration_ms=elapsed(), error_code='judge_timeout')
            value, reason = result['value'], result['reason']
            if (result['source'] != 'authorized_local_model' or type(value) not in (int, float)
                    or not math.isfinite(value) or not 0 <= value <= 1 or not isinstance(reason,str) or not reason.strip()):
                raise ValueError('invalid judge response')
            if payload.get('credential'): reason=reason.replace(payload['credential'],'[redacted]')
            return Decision('passed' if value >= rule.threshold else 'failed', reason, value, elapsed())
        except subprocess.TimeoutExpired:
            return Decision('judge_unknown', '裁判超时；结果未知，不自动重试。', duration_ms=elapsed(), error_code='judge_timeout')
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            return Decision('scoring_error', '裁判进程调用失败或返回无效评分。', duration_ms=elapsed(), error_code='judge_error')
        finally:
            SLOTS.release()


PROVIDERS: dict[str, JudgeProvider] = {'rules': RuleProvider(), 'deepeval': DeepEvalProvider()}


def evaluate(rule, question, response, trace, config, material=None):
    if response.status != 'succeeded' or rule.turn not in (None, response.turn_id):
        result = Decision('not_applicable', '执行未成功或不适用于此轮次。')
    else:
        try:
            result = PROVIDERS[config['provider']].evaluate(rule, question, response, trace, config,*([material] if rule.kind=='ai_geval' else []))
        except Exception:
            result = Decision('scoring_error', '评分提供方异常；未取得可信分数。', error_code='provider_error')
    return dict(**asdict(result), judge_config=config, provider=config['provider'])
