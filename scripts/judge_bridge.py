"""One JSON request, one SDK evaluation. No account discovery or outbound SDK telemetry."""
import json
import os
import socket
import sys
from contextlib import redirect_stdout

os.environ.update(DEEPEVAL_DISABLE_DOTENV='1', DEEPEVAL_DISABLE_LEGACY_KEYFILE='1',
                  DEEPEVAL_FILE_SYSTEM='READ_ONLY', DEEPEVAL_TELEMETRY_OPT_OUT='1',
                  OPIK_TRACK_DISABLE='true', OPIK_DISABLE_VERSION_CHECK='true')

def main(data, fixture=False):
    # Allow only the explicitly configured local judge port; SDKs cannot phone home.
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
    from app.evaluation.transport import resolve, api_path
    endpoint=data.get('endpoint'); target=resolve(endpoint) if endpoint and not fixture else None
    allowed = (target[2],target[1]) if target else None if fixture else ('127.0.0.1', int(os.environ['AI_EVAL_JUDGE_PORT']))
    def audit(event, args):
        if event == 'socket.connect' and args[1][:2] != allowed:
            raise PermissionError('External connections disabled')
        if event == 'socket.getaddrinfo' and args[0] not in ('127.0.0.1', allowed[0] if allowed else None, None):
            raise PermissionError('External resolution disabled')
    sys.addaudithook(audit)
    if data.get('probe') == 'opik' and fixture:
        from opik.evaluation.metrics.heuristics.equals import Equals
        return {'source':'synthetic_probe','values':[Equals(track=False).score(output='A', reference=x).value for x in ('A','B')]}
    from importlib.metadata import version
    if version('deepeval') != '4.3.7': raise RuntimeError('Unsupported DeepEval version')
    from deepeval.metrics import GEval
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.test_case import LLMTestCase, SingleTurnParams
    import http.client
    class Model(DeepEvalBaseLLM):
        def load_model(self): return self
        def get_model_name(self): return 'synthetic-fixture' if fixture else data['model']
        def generate(self, prompt, schema=None):
            if fixture:
                value={'score':8,'reason':'synthetic SDK fixture; not model judgment'}
            else:
                if getattr(self, '_dispatched', False): raise RuntimeError('No automatic replay')
                self._dispatched = True
                if target:
                    u,port,ip=target; cls=http.client.HTTPSConnection if u.scheme=='https' else http.client.HTTPConnection
                    conn=cls(u.hostname,port,timeout=20);conn._create_connection=lambda address,timeout,source_address: socket.create_connection((ip,port),timeout,source_address)
                else: conn=http.client.HTTPConnection(*allowed, timeout=20)
                try:
                    request = {'model':data['model'],'messages':[{'role':'user','content':prompt}], 'temperature':0}
                    # G-Eval already specifies the JSON schema in its prompt. Not all compatible gateways accept response_format.
                    if not endpoint:
                        request['response_format']={'type':'json_object'}
                    conn.request('POST',api_path(endpoint, 'chat/completions') if endpoint else '/v1/chat/completions',json.dumps(request),{'Content-Type':'application/json',**({'Authorization':'Bearer '+data['credential']} if data.get('credential') else {})})
                    r=conn.getresponse()
                    if r.status in (429,503): raise BlockingIOError('busy')
                    if r.status!=200: raise ValueError('Judge request failed')
                    raw=r.read(262145)
                    if len(raw)>262144: raise ValueError('Oversized response')
                    value=json.loads(json.loads(raw)['choices'][0]['message']['content'])
                finally: conn.close()
            return schema(**value) if schema else json.dumps(value)
        async def a_generate(self,*args,**kwargs): return self.generate(*args,**kwargs)
    extras=data.get('materials',{}); params=[SingleTurnParams.INPUT,SingleTurnParams.ACTUAL_OUTPUT]; fields={}
    if 'reference' in extras: params.append(SingleTurnParams.EXPECTED_OUTPUT);fields['expected_output']=extras['reference']
    ctx=[json.dumps({k:extras[k]},ensure_ascii=False) for k in ('history','evidence') if k in extras]
    if ctx: params.append(SingleTurnParams.CONTEXT);fields['context']=ctx
    metric=GEval(name=data['kind'],evaluation_steps=[data['criteria']], evaluation_params=params,model=Model(),async_mode=False)
    metric.measure(LLMTestCase(input=data['input'],actual_output=data['output'],**fields),_show_indicator=False)
    return {'value':metric.score,'reason':metric.reason,'source':'fixture' if fixture else 'authorized_local_model'}

if __name__=='__main__':
    try:
        with redirect_stdout(sys.stderr): result=main(json.load(sys.stdin),sys.argv[1:]==['--fixture'])
    except BlockingIOError:
        result={'error':'busy'}
    except TimeoutError:
        result = {'error': 'timeout'}
    print(json.dumps(result,allow_nan=False))
