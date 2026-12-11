"""Dedicated, non-dispatching PRE-002B history grant. No device client or key access."""
import sqlite3
from contextlib import closing

from pb01_lab import BASE, DB, LAB, PROJECT, REVISION, TARGET, need, read

MODE = 'history-review'
RUN = '39abf6123ee748a298ee2a97b02ea1c9'
TURN = '07bfadfeac0f4bca8759b55a4deab0bc'
TRACE = '5b2c1dc4e0ce4e78b13aa472eeed6caf'
WINDOW = 'PRE002B-20261210-091500-model-02'
DIST = LAB / 'ui-review' / 'dist'
REPORT_PATH = BASE + '/reports/tasks/' + RUN
TURN_PATH = BASE + '/trace-turns/' + TURN
INDEX_PATH = BASE + '/trace-search'
INFO_PATH = BASE + '/history-connection'
READ_PATHS = frozenset((REPORT_PATH, TURN_PATH, INDEX_PATH, INFO_PATH))


def review_grant():
    # Check before releasing the old slot and again under the managed host lock. Do not
    # publish a historical binding into the actual registry, even for a capabilities GET.
    need(DIST.resolve() == DIST and (DIST / 'index.html').is_file(), 'Missing review UI build')
    w = LAB / 'approved-windows' / WINDOW
    need(w.resolve(strict=True) == w and (w / 'STOP').is_file()
         and (w / 'phase').read_text('ascii').strip() == 'hold', 'Field window is not sealed')
    binding, = read(w / 'field-bindings.json')
    verified = read(w / 'verified.json')
    need((binding['project_id'], binding['target_id'], binding['adapter'], binding['revision'],
          binding['base_url']) == (PROJECT, TARGET, 'xiyue.model', REVISION,
          'https://192.168.1.180:18443/eval/v1'), 'Unexpected historical binding')
    # Compare the actual terminal run and turn, not the saved report or a replay fixture.
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True, timeout=2)) as conn:
        conn.execute('PRAGMA query_only=ON')
        rows = conn.execute('''SELECT t.id, tr.id, r.lifecycle, r.source, a.adapter,
               json_extract(r.snapshot,'$.target.xiyue.binding_stamp'),
               json_extract(r.snapshot,'$.target.xiyue.manifest.manifest_id') FROM runs r
               JOIN targets a ON a.project_id=r.project_id AND a.id=r.target_id
               JOIN case_results c ON c.project_id=r.project_id AND c.run_id=r.id
               JOIN turn_results t ON t.project_id=r.project_id AND t.case_result_id=c.id
               JOIN traces tr ON tr.project_id=r.project_id AND tr.turn_result_id=t.id AND tr.run_id=r.id
               WHERE r.project_id=? AND r.id=? AND r.target_id=?''', (PROJECT, RUN, TARGET)).fetchall()
    need(rows == [(TURN, TRACE, 'completed', 'real', 'xiyue.model', verified['binding_stamp'],
                  verified['manifest']['manifest_id'])] and binding['environment'] == verified['environment']
         and verified['revision'] == REVISION, 'Reviewed record or version does not match; deny')
    # Positive list of PUBLIC historical fields; never send credentials or local file paths.
    return dict(window=WINDOW, base_url=binding['base_url'], adapter=binding['adapter'],
                environment=binding['environment'], revision=verified['revision'],
                manifest_id=verified['manifest']['manifest_id'], authentication='mTLS',
                run_id=RUN, turn_id=TURN, device_enabled=False)
