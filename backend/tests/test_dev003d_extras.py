from test_http import migrated,API,server
from test_dev003c_experiments import fixture_pair,ready,until


def test_rerun_and_new_rule_kinds(migrated):
    with server(*migrated) as c:
        a=API(c);l,r=ready(a,fixture_pair(a));path='/experiments/'+l['id']+'/repeat';old=a.do('GET','/reports/tasks/'+l['run_id']);x=a.post(path,{'client_key':'same'});assert a.post(path,{'client_key':'same'})==x and x['run_id']!=l['run_id'];API(c).do('POST',path,{'client_key':'same'},404);until(lambda:a.do('GET',f"/tasks/{x['run_id']}/progress")['lifecycle']=='completed');assert a.do('GET','/reports/tasks/'+l['run_id'])==old
        for kind,operand,output,state in [('not_equal','a','b','passed'),('boolean','true','false','failed'),('boolean','true','yes','insufficient_evidence'),('number_ge','2','2.01','passed'),('number_le','3','4','failed'),('number_le','3','NaN','insufficient_evidence')]:
            assert a.do('POST','/metric-trial',{'rule':{'kind':kind,'value':operand},'question':'fixture','output':output})['status']==state

def test_simulated_batch_200_cases_10_turn_script(migrated):
    import time
    with server(*migrated) as c:
        a=API(c);t=a.post('/targets',dict(name='量级模拟',adapter='mock.llm'));d=a.post('/datasets',dict(name='合成压力样本'))
        cases=[dict(name=f'场景 {i}',turns=([f'合成步骤 {j}' for j in range(10)] if i==0 else ['合成步骤']),category='多轮对话' if i==0 else '模型能力') for i in range(200)]
        v=a.post('/datasets/'+d['id']+'/versions',dict(cases=cases));m=a.post('/metrics',dict(name='输出版式',rule=dict(kind='contains',value='previous=')));r=a.do('POST','/tasks',dict(client_key='capacity',target_id=t['id'],dataset_version_id=v['id'],metric_version_ids=[m['id']]),202)
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            stats=a.do('GET','/tasks/'+r['id']+'/progress');
            if stats['lifecycle']=='completed':break
            time.sleep(.3)
        assert (stats['executed'],stats['passed'],stats['coverage'])==(200,200,1);o=a.do('GET','/overview');assert o['published_cases']==200 and o['capabilities']['多轮对话']['passed']==1 and o['capabilities']['模型能力']['passed']==199
        cr=next(x for x in a.do('GET','/runs/'+r['id']+'/case-results') if x['case_id']==v['cases'][0]['id']);turns=a.do('GET','/case-results/'+cr['id'])['turns'];assert len(turns)==10 and 'previous=合成步骤 8' in turns[-1]['output'];print('200 synthetic cases; 10 ordered turns in the first case; 209 turns total.')
