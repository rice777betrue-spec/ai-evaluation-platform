import type {ReactNode} from 'react';

/** Only for controls that exist to run simulations or seed demos, never for ordinary reports. */
export function SimulationPanel({title,children}:{title:string;children:ReactNode}) {
  return <section className="simulation-panel" aria-label={title}>
    <div className="simulation-heading"><h2>{title}</h2><span className="simulation-label">仅测试</span></div>
    {children}
  </section>;
}

/** A simulated record does not make the surrounding product feature test-only. */
export const sourceText=(source:string)=>source==='mock'?'模拟数据 · mock':source==='real'?'真实产品 · real':source;
