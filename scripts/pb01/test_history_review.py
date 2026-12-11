"""Local policy-only tests. No server, equipment, credentials or inference."""
import asyncio
import pytest
from pb01_host import InspectionOnly
from pb01_lab import BASE
import pb01_review as review


def check(mode, method, path):
    seen, events = [], []
    async def app(scope, receive, send):
        seen.append(scope)
    async def send(e):
        events.append(e)
    asyncio.run(InspectionOnly(app, history=mode)({'type':'http','method':method,'path':path}, None, send))
    return seen, events


@pytest.mark.parametrize('path', sorted(review.READ_PATHS))
def test_exact_history_views_are_opt_in_gets(path):
    scope = {'run_id':review.RUN, 'turn_id':review.TURN}
    seen, _ = check(scope, 'GET', path)
    assert seen[0]['state']['history_review'] == scope
    assert check(None, 'GET', path)[1][0]['status'] == 423
    for method in ('POST','PUT','DELETE','PATCH','HEAD'):
        assert check(scope, method, path)[1][0]['status'] == 423


@pytest.mark.parametrize('path', [review.REPORT_PATH+'/export/json',review.REPORT_PATH+'/summary',
    review.REPORT_PATH.replace(review.RUN,'a'*32),review.TURN_PATH.replace(review.TURN,'a'*32),
    review.INFO_PATH.replace(BASE,'/api/v1/projects/another'),BASE+'/targets/id/health',BASE+'/targets/id/capabilities'])
def test_review_never_calls_unapproved_views(path):
    assert check({}, 'GET', path)[1][0]['status'] == 423


def test_review_does_not_authorize_normal_writes():
    for path in (BASE+'/tasks', BASE+'/targets', BASE+'/judge-settings/check'):
        assert check({}, 'POST', path)[1][0]['status'] == 423
