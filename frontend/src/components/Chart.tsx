import {useEffect,useRef} from 'react';
import * as echarts from 'echarts/core';
import {BarChart,LineChart} from 'echarts/charts';
import {GridComponent,TooltipComponent,LegendComponent,AriaComponent} from 'echarts/components';
import {CanvasRenderer} from 'echarts/renderers';
echarts.use([BarChart,LineChart,GridComponent,TooltipComponent,LegendComponent,AriaComponent,CanvasRenderer]);
export default function Chart({option,label,onSelect}:{option:any,label:string,onSelect?:(v:any)=>void}) {
 const ref=useRef<HTMLDivElement>(null),handler=useRef(onSelect);handler.current=onSelect;
 useEffect(()=>{if(!ref.current)return;const c=echarts.init(ref.current);c.setOption({color:['#303030','#a0a0a0','#777777'],animation:false,textStyle:{fontFamily:getComputedStyle(ref.current).fontFamily},...option,legend:{top:0,bottom:null,...(option.legend||{})},aria:{enabled:false}});c.on('click',e=>handler.current?.(e));const ro=new ResizeObserver(()=>c.resize());ro.observe(ref.current);return()=>{ro.disconnect();c.dispose()}},[option]);
 // Keep the accessible name outside ECharts' mutable rendering container.
 return <div role="img" aria-label={label}><div className="ux-chart" ref={ref} aria-hidden="true"/></div>
}
