import os
from playwright.sync_api import expect, sync_playwright
from test_http import ROOT, migrated, server


def test_no_project_action_is_centered_and_navigates(migrated):
    with server(*migrated) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('AI_EVAL_BROWSER'))
        page = browser.new_page()
        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 900})
            page.goto(str(client.base_url).rstrip('/') + '/#overview')
            action = page.get_by_role('button', name='前往项目管理', exact=True)
            expect(action).to_be_visible()
            group = page.locator('main .empty'); text = group.locator('p').bounding_box()
            def center(box): return box['x'] + box['width'] / 2
            button = action.bounding_box(); icon = group.locator('svg').bounding_box()
            assert abs(center(button) - center(text)) <= 1
            assert abs(center(button) - center(icon)) <= 1
            assert button['y'] >= text['y'] + text['height']
            if width == 1440:
                shots=ROOT/'artifacts/qa/screens-d'; shots.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(shots/'01c-no-project.png'))
            action.click(); expect(page).to_have_url(str(client.base_url).rstrip('/') + '/#projects')
        browser.close()
