"""Actual glyph faces, same-origin font files and the shared heading scale in Edge."""
import os
from playwright.sync_api import sync_playwright, expect
from test_http import migrated, server


def test_offline_bilingual_typography(migrated):
    with server(*migrated) as c, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER']); p=browser.new_page()
        base=str(c.base_url).rstrip('/'); external=[]; fonts=[]
        def route(r):
            if r.request.url.startswith(base+'/'):r.continue_()
            else:external.append(r.request.url);r.abort()
        p.route('**/*',route);p.on('response', lambda r: fonts.append(r.status) if r.url.endswith('.woff2') else None)
        p.goto(base+'/#projects');expect(p.get_by_role('heading',level=1)).to_have_text('项目管理');p.evaluate('document.fonts.ready.then(()=>true)');cdp=p.context.new_cdp_session(p);cdp.send('DOM.enable');cdp.send('CSS.enable');root=cdp.send('DOM.getDocument')['root']['nodeId']
        for selector,expected in [('h1','Noto Sans SC'),('header > span','Inter')]:
            node=cdp.send('DOM.querySelector',{'nodeId':root,'selector':selector})['nodeId']; faces=cdp.send('CSS.getPlatformFontsForNode',{'nodeId':node})['fonts'];print(selector,faces)
            assert any(expected in face['familyName'] and face['isCustomFont'] and face['glyphCount'] for face in faces)
        assert p.locator('h1').evaluate('e=>[Math.round(parseFloat(getComputedStyle(e).fontSize)*100)/100,getComputedStyle(e).fontWeight]')==[24,'550']
        assert p.locator('header select').evaluate('e=>getComputedStyle(e).fontFamily')==p.locator('nav button').first.evaluate('e=>getComputedStyle(e).fontFamily');assert not external and fonts and all(s==200 for s in fonts);print('Same-origin font responses:',len(fonts));browser.close()
