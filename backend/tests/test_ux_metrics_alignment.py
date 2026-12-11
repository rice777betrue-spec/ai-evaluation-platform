"""Metrics headings and first fields share a baseline across actual UI states."""
import os
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from test_http import migrated, server  # noqa: F401


def layout(page):
    return page.locator('.metrics-workspace > section').evaluate_all('''els => els.map(e => {
      const rect = x => x.getBoundingClientRect().toJSON();
      const field = e.querySelector('.field');
      return {section:rect(e), header:rect(e.querySelector('.metric-panel-title')),
        title:rect(e.querySelector('h2')), label:rect(field.querySelector('span')),
        input:rect(field.querySelector('input'))};
    })''')


def assert_aligned(page, stacked=False):
    left, right = layout(page)
    if stacked:
        assert right['section']['y'] >= left['section']['bottom']
        for key in ('section', 'header', 'title', 'label', 'input'):
            assert abs(left[key]['x'] - right[key]['x']) < 1, (key, left, right)
    else:
        for key in ('section', 'header', 'title', 'label', 'input'):
            assert abs(left[key]['y'] - right[key]['y']) < 1, (key, left, right)
    assert abs(left['header']['height'] - right['header']['height']) < 1
    for dimension in ('height', 'width'):
        assert abs(left['input'][dimension] - right['input'][dimension]) < 1
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')


def template_layout(page):
    # Document coordinates remain comparable when keyboard focus scrolls the page.
    return page.locator('.metrics-workspace').evaluate('''e => {
      const box = x => {const r=x.getBoundingClientRect(); return {
        x:r.x+scrollX,y:r.y+scrollY,width:r.width,height:r.height};};
      return {workspace:box(e), library:box(e.querySelector('.metric-library-body')),
        editor:box(e.children[1]), trial:box(e.nextElementSibling)};
    }''')


def check_template_stability(page, width, height):
    page.set_viewport_size({'width':width,'height':height})
    summary = page.locator('.metric-templates > summary')
    library = page.get_by_role('region',name='评分标准与模板',exact=True)
    summary.focus()
    baseline = template_layout(page)
    assert 180 <= baseline['library']['height'] <= 240
    summary.press('Enter')
    templates = page.locator('.metric-template-list button')
    expect(templates).to_have_count(11)
    assert template_layout(page) == baseline
    assert_aligned(page, stacked=width <= 760)
    # All eleven choices remain keyboard accessible inside the fixed-height region.
    for template in templates.all():
        page.keyboard.press('Tab')
        expect(template).to_be_focused()
    assert templates.last.evaluate('''e => {
      const r=e.getBoundingClientRect(), p=e.closest('.metric-library-body').getBoundingClientRect();
      return r.top>=p.top-1 && r.bottom<=p.bottom+1;
    }''')
    assert library.evaluate('e=>e.scrollHeight>e.clientHeight && e.scrollTop>0')
    assert template_layout(page) == baseline
    # Return to the native summary with the keyboard; Space still collapses it.
    for _ in range(11):
        page.keyboard.press('Shift+Tab')
    expect(summary).to_be_focused()
    output = Path(os.environ.get('AI_EVAL_LAYOUT_SHOTS','artifacts/qa/global-layout'))/'templates'
    output.mkdir(parents=True,exist_ok=True)
    page.screenshot(path=str(output/f'{width}x{height}-expanded.png'),full_page=True)
    summary.press('Space')
    expect(page.locator('.metric-templates')).not_to_have_attribute('open','')
    assert template_layout(page) == baseline
    page.screenshot(path=str(output/f'{width}x{height}-collapsed.png'),full_page=True)
    (output/f'{width}x{height}.json').write_text(json.dumps(baseline,indent=2),encoding='utf-8')


def test_metrics_alignment_empty_saved_filtered_and_templates(migrated):
    with server(*migrated) as c, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ['AI_EVAL_BROWSER'])
        page = browser.new_page(viewport={'width':1440,'height':960}, locale='zh-CN')
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(str(c.base_url).rstrip('/') + '/#projects')
        page.get_by_label('项目名称', exact=True).fill('评分标准对齐测试')
        page.get_by_role('button', name='创建项目', exact=True).click()
        expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text('评分标准对齐测试')
        page.get_by_role('button', name='评分标准', exact=True).click()
        expect(page.get_by_text('还没有项目标准。可新建，也可从模板开始。')).to_be_visible()
        expect(page.get_by_text('搜索标准', exact=True)).to_be_visible()
        assert_aligned(page)
        for width in (1440,1280,1049,900,760,640,390):
            page.set_viewport_size({'width':width,'height':960})
            assert_aligned(page, stacked=width <= 760)
            check_template_stability(page,width,960)
        for width in (1440,390):
            check_template_stability(page,width,720)
        page.set_viewport_size({'width':1440,'height':960})
        baseline = layout(page)
        summary = page.locator('.metric-templates > summary')
        summary.focus(); summary.press('Enter')
        expect(page.get_by_role('button', name='包含文本', exact=True)).to_be_visible()
        assert_aligned(page)
        for before, after in zip(baseline, layout(page)):
            for key in ('header', 'title', 'label', 'input'):
                assert after[key] == before[key]
        page.get_by_role('button', name='包含文本', exact=True).click()
        expect(page.get_by_label('指标名称', exact=True)).to_be_focused()
        expect(page.locator('.metric-templates')).not_to_have_attribute('open','')
        page.get_by_label('指标名称', exact=True).fill('布局回归标准')
        page.get_by_label('评分标准或匹配值', exact=True).fill('示例')
        page.get_by_role('button', name='保存指标草稿', exact=True).click()
        expect(page.get_by_role('button', name='编辑草稿', exact=True)).to_be_visible()
        assert_aligned(page)
        page.get_by_label('搜索指标', exact=True).fill('不匹配')
        expect(page.get_by_text('没有匹配的项目标准。')).to_be_visible()
        assert_aligned(page)
        page.get_by_label('搜索指标', exact=True).fill('')
        expect(page.get_by_text('布局回归标准', exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_text('布局回归标准', exact=True)).to_be_visible()
        expect(page.get_by_label('当前项目').locator('option:checked')).to_have_text('评分标准对齐测试')
        assert_aligned(page)
        assert not errors
        browser.close()
