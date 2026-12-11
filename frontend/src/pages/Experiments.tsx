import ComparisonCharts from '../components/ComparisonCharts';
import Trends from '../components/Trends';
import { useContext, useState } from "react";
import {
  World,
  useAction,
  useApi,
  useOptions,
  useRead,
  useSubmit,
  terminal,
  label,
} from "../client";
import { Button, Empty, Field, Pick, Json, Notice } from "../components/ui";
import { usePromptOptions } from "../components/Prompts";
import { Cards, Evidence, MetricTable, Toolbar, pct } from "./Reports";
const vars = {
  model: "模型 / 目标",
  prompt: "Prompt 版本",
  inference: "推理参数",
  business: "业务版本（声明值）",
};
const changes: Record<string, string> = {
  passed_passed: "通过 → 通过",
  failed_passed: "不通过 → 通过",
  passed_failed: "通过 → 不通过",
  failed_failed: "不通过 → 不通过",
  other: "非质量结果 / 缺少配对",
};
const arm = (name: string) => ({
  name,
  target_id: "",
  prompt_version_id: "",
  inference: "",
  business_version: "",
});
type Side = ReturnType<typeof arm>;
function Arm({
  v,
  set,
  opts,
  ps,
}: {
  v: Side;
  set: (x: Side) => void;
  opts: any;
  ps: any;
}) {
  const input = (k: keyof Side, title: string) => (
    <Field title={title}>
      <input
        value={v[k]}
        onChange={(e) => set({ ...v, [k]: e.target.value })}
      />
    </Field>
  );
  return (
    <div>
      {input("name", "实验名称")}
      <Pick
        title="评测对象"
        list={opts.targets}
        value={v.target_id}
        onChange={(x) => set({ ...v, target_id: x })}
      />
      <Pick
        title="Prompt 快照"
        list={ps}
        value={v.prompt_version_id}
        onChange={(x) => set({ ...v, prompt_version_id: x })}
      />
      {input("inference", "推理参数 JSON（可留空）")}
      {input("business_version", "声明的业务版本（可留空）")}
    </div>
  );
}
export function Experiments() {
  const api = useApi(),
    submit = useSubmit(),
    a = useAction(),
    { go } = useContext(World),
    opt = useOptions(),
    ps = usePromptOptions(),
    [rev, R] = useState(0),
    [mode, F] = useState(""),
    [sel, S] = useState<string[]>([]),
    [ds, D] = useState(""),
    [vid, V] = useState(""),
    [mid, M] = useState(""),
    [variable, Z] = useState("inference"),
    [left, L] = useState(arm("基线 A")),
    [right, H] = useState(arm("候选 B")),
    [rid, T] = useState(""),
    [name, N] = useState(""),
    [business, G] = useState("");
  const list = useRead("list", () => api("/experiments"), [], rev),
    tasks = useRead("tasks", () => api("/tasks"), [], rev),
    vs = useRead(ds, () => api(`/datasets/${ds}/versions`), []);
  function payload(v: Side) {
    return {
      ...v,
      inference: v.inference.trim() ? JSON.parse(v.inference) : {},
      prompt_version_id: v.prompt_version_id || null,
      business_version: v.business_version || null,
    };
  }
  return (
    <>
      <div className="section-title">
        <p className="muted">固定数据与评分标准，在独立任务中比较一个变量。</p>
        <div className="actions">
          <Button onClick={() => F(mode === "history" ? "" : "history")}>
            关联历史任务
          </Button>
          <Button
            variant="primary"
            onClick={() => F(mode === "pair" ? "" : "pair")}
          >
            新建 A/B 实验
          </Button>
        </div>
      </div>
      <Notice
        text={
          a.message ||
          list.error ||
          opt.error ||
          vs.error ||
          tasks.error ||
          ps.error
        }
      />
      {mode && (
        <section>
          <h2>{mode === "pair" ? "创建关联任务" : "保存历史实验"}</h2>
          <Field title="研究变量">
            <select
              aria-label="研究变量"
              value={variable}
              onChange={(e) => Z(e.target.value)}
            >
              {Object.entries(vars).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </Field>
          {mode === "pair" ? (
            <>
              <div className="columns">
                <Pick
                  title="共同数据集"
                  list={opt.data.datasets}
                  value={ds}
                  onChange={(x) => {
                    D(x);
                    V("");
                  }}
                />
                <Pick
                  title="共同数据版本"
                  list={vs.data.map((v: any) => ({
                    ...v,
                    name: "版本 " + v.number,
                  }))}
                  value={vid}
                  onChange={V}
                />
                <Pick
                  title="共同指标版本"
                  list={opt.data.metrics}
                  value={mid}
                  onChange={M}
                />
              </div>
              <div className="columns">
                <div>
                  <h3>A · 基线配置</h3>
                  <Arm v={left} set={L} opts={opt.data} ps={ps.data} />
                </div>
                <div>
                  <h3>B · 候选配置</h3>
                  <Arm v={right} set={H} opts={opt.data} ps={ps.data} />
                </div>
              </div>
              <Button
                disabled={
                  a.busy || !vid || !mid || !left.target_id || !right.target_id
                }
                onClick={() =>
                  a.act(async () => {
                    const e = await submit("/experiment-pairs", {
                      variable,
                      dataset_version_id: vid,
                      metric_version_ids: [mid],
                      a: payload(left),
                      b: payload(right),
                    });
                    S(e.map((x: any) => x.id));
                    F("");
                    R(rev + 1);
                  }, "两个任务已提交")
                }
              >
                创建一对任务
              </Button>
            </>
          ) : (
            <>
              <Pick
                title="已结束任务"
                list={tasks.data
                  .filter((x: any) => terminal(x.lifecycle))
                  .map((x: any) => ({
                    ...x,
                    name: x.id + " · " + label(x.assessment),
                  }))}
                value={rid}
                onChange={T}
              />
              <Field title="历史实验名称">
                <input value={name} onChange={(e) => N(e.target.value)} />
              </Field>
              <Field title="声明的业务版本">
                <input value={business} onChange={(e) => G(e.target.value)} />
              </Field>
              <Button
                disabled={!rid || !name || a.busy}
                onClick={() =>
                  a.act(async () => {
                    await api("/experiments", {
                      name,
                      run_id: rid,
                      variable,
                      business_version: business || null,
                    });
                    F("");
                    R(rev + 1);
                  })
                }
              >
                冻结并关联
              </Button>
            </>
          )}
        </section>
      )}
      <section>
        <div className="section-title">
          <h2>历史实验</h2>
          <Button onClick={() => R(rev + 1)}>刷新列表</Button>
        </div>
        {!list.data.length ? (
          <Empty>尚无实验。可以创建 A/B 任务，也可以关联已完成的评测。</Empty>
        ) : (
          <table className="ctable">
            <thead>
              <tr>
                <th>选择</th>
                <th>实验</th>
                <th>变量</th>
                <th>有效通过率 / 覆盖率</th>
                <th>关联任务</th>
              </tr>
            </thead>
            <tbody>
              {list.data.map((x: any) => (
                <tr key={x.id}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={"选择 " + x.name}
                      checked={sel.includes(x.id)}
                      disabled={!sel.includes(x.id) && sel.length >= 2}
                      onChange={(e) =>
                        S(
                          e.target.checked
                            ? [...sel, x.id]
                            : sel.filter((k) => k !== x.id),
                        )
                      }
                    />
                  </td>
                  <td>
                    <b>{x.name}</b>
                    <br />
                    <small>{x.business_version || "未声明业务版本"}</small>
                  </td>
                  <td>{vars[x.variable as keyof typeof vars]}</td>
                  <td>
                    {pct(x.stats.pass_rate)} / {pct(x.stats.coverage)}
                  </td>
                  <td><div className="actions actions-inline">
                    <Button disabled={a.busy} onClick={()=>confirm('使用此实验的数据、目标、指标和参数创建新任务？裁判权限按当前配置重新检查。')&&a.act(async()=>{await submit(`/experiments/${x.id}/repeat`,{});R(rev+1)},'已提交新的复跑实验')}>复跑实验</Button>
                    <Button onClick={() => go("report/" + x.run_id)}>
                      任务报告
                    </Button></div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="section-title">
          <small>已选 {sel.length} / 2 · 首选为基线</small>
          <Button
            variant="primary"
            disabled={sel.length !== 2}
            onClick={() => go("compare/" + sel.join("/"))}
          >
            对比所选实验
          </Button>
        </div>
      </section>
      <Trends/>
    </>
  );
}
export function Compare({ l, r }: { l: string; r: string }) {
  const api = useApi(),
    { go } = useContext(World),
    [rev, R] = useState(0),
    [filter, F] = useState(""),
    [metricFilter,MetricFilter]=useState(""),
    [categoryFilter,CategoryFilter]=useState(""),
    q = useRead(
      l && r ? l + r : "",
      () => api(`/comparisons/${l}/${r}`),
      null,
      rev,
    ),
    d = q.data;
  if (!l || !r)
    return (
      <Button onClick={() => go("experiments")}>前往历史实验选择两项</Button>
    );
  return (
    <>
      <Notice text={q.error} />
      {d && (
        <>
          <div className="section-title">
            <div>
              <small>基线 A → 候选 B</small>
              <h2>
                {d.baseline.name} → {d.candidate.name}
              </h2>
            </div>
            <div className="actions">
              <Button onClick={() => go(`compare/${r}/${l}`)}>切换基线</Button>
              <Button onClick={() => R(rev + 1)}>刷新结果</Button>
            </div>
          </div>
          <Cards
            items={[
              ["基线通过率", pct(d.left.stats.pass_rate)],
              ["候选通过率", pct(d.right.stats.pass_rate)],
              ["基线覆盖率", pct(d.left.stats.coverage)],
              ["候选覆盖率", pct(d.right.stats.coverage)],
            ]}
          />
          <p className={"control " + (d.attributable ? "ok" : "warn")}>
            {d.attributable
              ? "已检查：观测到的控制条件一致"
              : "不可直接归因：" + d.warnings.join("；")}
          </p>
          <details>
            <summary>控制变量与配置快照</summary>
            <div className="chips">
              {d.checks.map((x: any) => (
                <span key={x.field}>
                  {x.field} · {x.same ? "一致" : "不同"}
                </span>
              ))}
            </div>
            <Json data={{ 基线: d.left.snapshot, 候选: d.right.snapshot }} />
          </details>
          <ComparisonCharts d={d} onMetric={id=>{MetricFilter(id);CategoryFilter('')}} onCategory={id=>{CategoryFilter(id);MetricFilter('')}}/>
          <div className="columns">
            {[d.left, d.right].map((v: any, i: number) => (
              <section key={i}>
                <h2>{i ? "候选" : "基线"}指标表现</h2>
                <MetricTable d={v} />
              </section>
            ))}
          </div>
          <section>
            <div className="section-title">
              <h2>逐条用例差异</h2>
              <select
                className="fit"
                aria-label="筛选质量转移"
                value={filter}
                onChange={(e) => F(e.target.value)}
              >
                <option value="">全部结果</option>
                {Object.entries(changes).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </div>
            {(metricFilter||categoryFilter)&&<p>当前筛选：{categoryFilter||metricFilter}<Button onClick={()=>{MetricFilter('');CategoryFilter('')}}>清除指标筛选</Button></p>}
            {d.rows
              .filter((v:any)=>(!categoryFilter||(v.left?.plan.category||'未分类')===categoryFilter||(v.right?.plan.category||'未分类')===categoryFilter)&&(!metricFilter||[v.left,v.right].some(c=>c?.turns.some((t:any)=>t.scores.some((s:any)=>s.metric_version_id===metricFilter)))))
              .filter((v: any) => !filter || v.transition === filter)
              .map((v: any) => (
                <details key={v.key} open={metricFilter||categoryFilter?true:undefined}>
                  <summary>
                    {v.left?.plan.name || v.right?.plan.name || v.key}　·　
                    {changes[v.transition]}{" "}
                    {v.transition === "other" &&
                      v.states
                        .map((s: string) =>
                          s === "unmatched"
                            ? "未配对"
                            : s.startsWith("execution:")
                              ? "执行：" + label(s.slice(10))
                              : label(s),
                        )
                        .join(" → ")}
                  </summary>
                  <div className="columns">
                    <Evidence c={v.left} snapshot={d.left.snapshot} />
                    <Evidence c={v.right} snapshot={d.right.snapshot} />
                  </div>
                </details>
              ))}
          </section>
          <Toolbar key={l + r} path={`/reports/comparisons/${l}/${r}`} />
        </>
      )}
    </>
  );
}
