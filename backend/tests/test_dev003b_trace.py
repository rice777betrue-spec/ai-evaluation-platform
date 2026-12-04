from test_http import API, migrated, server
from test_dev003a_hybrid import instant

def test_trace_query(migrated):
    env,path=migrated
    with server(env,path) as c:
        a=API(c); rid,_=instant(a); item,=a.do('GET','/trace-search?q='+rid); detail=a.do('GET','/trace-turns/'+item['id']); assert detail['input']=='Synthetic question' and detail['spans']==[] and detail['session']==rid
        assert len(detail['scores'])==2 and a.do('GET','/trace-search?session=nope')==[]
        API(c).do('GET','/trace-turns/'+item['id'],expect=404)
