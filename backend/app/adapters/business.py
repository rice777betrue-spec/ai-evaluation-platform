from dataclasses import replace
from datetime import datetime, timezone, timedelta
from time import perf_counter
from app.adapters.contract import AdapterCapabilities, Mode, Source, Span
from .common import StatefulMock


class MockBusinessAdapter(StatefulMock):
    def get_capabilities(self):
        return AdapterCapabilities(
            Mode.BUSINESS,
            Source.MOCK,
            sessions=True,
            isolated_sessions=True,
            reset=True,
            trace=True,
        )

    def _perform(self, q, state):
        timed=q.extensions.get('platform.span_timing') is True
        root_clock=(datetime.now(timezone.utc),perf_counter()) if timed else None
        def mark():
            if not root_clock: return None
            tick=perf_counter();return root_clock[0]+timedelta(seconds=tick-root_clock[1]),tick
        text = q.input
        memory = state.setdefault("memory", {})
        last = state.get("last", "(none)")
        def measured(key,parent,name,detail,clock):
            return Span(key,parent,name,"completed","observed",detail,started_at=clock[0] if clock else None,duration_ms=(perf_counter()-clock[1])*1000 if clock else None)
        clock=mark()
        route='write' if text.startswith('remember ') else {'recall':'read','previous':'context'}.get(text,'chat')
        routing=measured('route','root','route',{'input':text,'output':route,'decision':route},clock)
        if route in ('write','read'):
            clock=mark()
            if route=='write': memory['note']=text[9:]; answer='stored'
            else: answer=memory.get('note','(empty)')
            lookup=measured('memory','route','memory',{'input':route,'output':answer},clock)
        else: lookup=Span('memory','route','memory','skipped','observed',{'reason':'route did not request memory'})
        clock=mark()
        if route=='context': answer=last
        elif route=='chat': answer='fixed: '+text
        state['last']=text
        reply=measured('reply','root','reply',{'output':answer},clock)
        spans=[measured('root',None,'business',{'input':text,'output':answer},root_clock),routing,lookup,reply]
        spans = [replace(s, span_type=s.name) for s in spans]
        return self._result(
            q,
            answer,
            spans=spans,
            ext={"mock.business": {"policy": "fixed-v1", "route": route}},
        )
