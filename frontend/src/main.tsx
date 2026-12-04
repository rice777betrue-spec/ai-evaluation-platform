import {useState,useRef,useEffect} from 'react';
import {createRoot} from 'react-dom/client';
import {Activity, MessagesSquare, Database, ListChecks, SlidersHorizontal, GitCompare, ListFilter, Settings2, PanelLeft, Layers} from 'lucide-react';
import {World,type Project} from './client';
import {Button,Empty} from './components/ui';
import Overview from './pages/Overview';import Bench from './pages/Bench';import Datasets from './pages/Datasets';import Tasks from './pages/Tasks';import Projects from './pages/Projects';
import Metrics from './pages/Metrics';
import Traces from './pages/Traces';
import {Experiments,Compare} from './pages/Experiments';import {TaskReport} from './pages/Reports';import {Failures} from './pages/Failures';import './style.css';
const groups=[
 ['工作空间',[['overview','评测总览',Activity]]],
 ['评测中心',[['bench','评测工作台',MessagesSquare],['tasks','评测任务',ListChecks],['experiments','实验对比',GitCompare]]],
 ['数据中心',[['datasets','数据集管理',Database],['metrics','指标管理',SlidersHorizontal]]],
 ['分析中心',[['traces','全链路追踪',Activity],['failures','评测报告与失败案例',ListFilter]]],
 ['配置中心',[['projects','项目与模型',Settings2]]]
] as const;
function locationRoute(){return location.hash.slice(1)||'overview'}
function App(){const [route,R]=useState(locationRoute),[known,K]=useState<Project[]>([]),[pid,P]=useState(''),[collapsed,C]=useState(false);const unsaved=useRef(false);const project=known.find(p=>p.id===pid)||null;
 const allow=()=>!unsaved.current||confirm('离开将丢弃尚未保存的内容。继续？');function go(path:string){if(path===route||!allow())return;unsaved.current=false;location.hash=path}
 useEffect(()=>{function sync(){if(!allow()){history.replaceState(null,'','#'+route);return}unsaved.current=false;R(locationRoute())}function warn(e:BeforeUnloadEvent){if(unsaved.current){e.preventDefault();e.returnValue=''}}window.addEventListener('hashchange',sync);window.addEventListener('beforeunload',warn);return()=>{window.removeEventListener('hashchange',sync);window.removeEventListener('beforeunload',warn)}},[route]);
 function authorize(p:Project){K(old=>[...old.filter(v=>v.id!==p.id),p]);P(p.id)}
 const [key,id='',right='']=route.split('/');const item=groups.flatMap(([,items])=>[...items]).find(([k])=>k===key);const pages:Record<string,()=>React.ReactNode>={experiments:()=> <Experiments/>,compare:()=> <Compare l={id} r={right}/>,report:()=> <TaskReport id={id}/>,failures:()=> <Failures id={id}/>,metrics:()=> <Metrics/>,traces:()=> <Traces id={id}/>,overview:()=> <Overview/>,bench:()=> <Bench/>,tasks:()=> <Tasks id={id}/>,projects:()=> <Projects/>,datasets:()=> <Datasets/>};return <World.Provider value={{project,authorize,go,dirty:v=>{unsaved.current=v}}}><div className={'shell '+(collapsed?'compact':'')}><aside><div className="brand"><Layers size={22}/>{!collapsed&&<b>评测中台</b>}</div><nav>{groups.map(([group,items])=><div key={group}><small>{collapsed?'·':group}</small>{items.map(([k,name,Icon])=><button aria-label={name} aria-current={(key===k||(key==='compare'&&k==='experiments')||(key==='report'&&k==='failures'))?'page':undefined} key={k} title={name} onClick={()=>go(k)}><Icon size={17}/>{!collapsed&&name}</button>)}</div>)}</nav><button className="collapse" onClick={()=>C(!collapsed)} aria-label="切换侧栏"><PanelLeft size={17}/>{!collapsed&&'收起侧栏'}</button></aside><main><header><span>AI Evaluation Platform</span><label>当前项目 <select aria-label="当前项目" value={pid} onChange={e=>{if(allow()){unsaved.current=false;P(e.target.value);if(id)go(key==='compare'?'experiments':key==='report'?'failures':key)}}}><option value="">未选择</option>{known.map(p=><option key={p.id} value={p.id}>{p.name}{p.archived?'（归档）':''}</option>)}</select></label></header><div className="content"><h1>{item?.[1]||(key==='report'?'任务评测报告':key==='compare'?'实验对比':'页面不存在')}</h1><div key={pid+':'+key+(['failures','report','compare'].includes(key)?':'+id+right:'')}>{!pages[key]?<Empty>{item?'此页面待开发，本轮尚未提供功能。':'未找到此路由。'}</Empty>:!project&&key!=='projects'?<Empty action={<Button onClick={()=>go('projects')}>前往项目与模型</Button>}>先创建或重新授权一个本机项目，以查看该项目的数据。</Empty>:pages[key]()}</div></div></main></div></World.Provider>}
createRoot(document.getElementById('root')!).render(<App/>);

