import RegressionEditor from '../components/RegressionEditor';
import { useContext, useEffect, useState } from "react";
import {
  World,
  label,
  useApi,
  useRead,
  useOptions,
  useSubmit,
  useAction,
} from "../client";
import { Button, Pick, Field, Empty, Json, Notice } from "../components/ui";
import { Evidence, pct } from "./Reports";
import { usePromptOptions } from "../components/Prompts";
const states: Record<string, string> = {
  pending: "待处理",
  verifying: "待验证",
  fixed: "已修复",
};
export function Failures({ id }: { id: string }) {
  const api = useApi(),
    a = useAction(),
    submit = useSubmit(),
    { go, dirty } = useContext(World),
    [rev, R] = useState(0),
    [planDirty,PlanDirty] = useState(false),
    [ds, D] = useState(""),
    [target, T] = useState(""),
    [prompt, P] = useState(""),
    [inference, I] = useState(""),
    opt = useOptions(),
    ps = usePromptOptions();
  const list = useRead("failures", () => api("/failures"), [], rev),
    q = useRead(id, () => api("/failures/" + id), null, rev),
    vs = useRead(ds, () => api("/datasets/" + ds + "/versions"), [], rev),
    f = q.data;
  // A report refresh must not overwrite a user's in-flight edits.
  const [edits, U] = useState<
    Partial<
      Record<"state" | "hypothesis" | "verified_cause" | "verification", string>
    >
  >({});
  useEffect(()=>{dirty(planDirty||Object.keys(edits).length>0||!!inference);return()=>dirty(false)},[planDirty,edits,inference]);
  const form = {
    state: f?.state ?? "pending",
    hypothesis: f?.hypothesis ?? "",
    verified_cause: f?.verified_cause ?? "",
    verification: f?.verification ?? "",
    ...edits,
  };
  const base = "/failures/" + id;
  return (
    <>
      <Notice
        text={
          a.message ||
          list.error ||
          q.error ||
          vs.error ||
          opt.error
        }
      />
      {!id ? (
        <>
            <section>
              <h2>失败案例库</h2>
              <p className="muted">
                汇集自动评分失败与人工标记问题，原始评分和证据保持不变。
              </p>
              {!list.data.length ? (
                <Empty>尚无已归档的失败证据</Empty>
              ) : (
                list.data.map((x: any) => (
                  <div className="row" key={x.id}>
                    <b>{x.name}</b><small>{x.source==='manual'?'人工标记':'自动评分失败'}</small>
                    <span className="badge">{states[x.state]}</span>
                    <Button onClick={() => go("failures/" + x.id)}>
                      查看案例
                    </Button>
                  </div>
                ))
              )}
            </section>
        </>
      ) : (
        f && (
          <>
            <div className="section-title">
              <h2>
                {f.name}　<span className="badge">{states[f.state]}</span>
              </h2>
              <Button onClick={() => go("failures")}>返回案例库</Button>
            </div>
            <section>
              <h2>修复前证据</h2><p>{f.source==='manual'?'人工标记（未改变评分）':'自动评分失败'} · {f.reason||'原因见原始评分'}</p>
              <Evidence c={f.original.case} snapshot={f.original.snapshot} />
              <div className="actions">
                <Button onClick={() => go("report/" + f.run_id)}>
                  原始任务报告
                </Button>
                {f.experiments.map((e: any) => (
                  <span className="badge" key={e.id}>
                    实验 · {e.name}
                  </span>
                ))}
              </div>
              <details>
                <summary>历史指标、配置与证据快照</summary>
                <Json data={f.original} />
              </details>
            </section>
            <section>
              <h2>原因与处理状态</h2>
              <div className="columns">
                {(
                  [
                    ["hypothesis", "推测原因"],
                    ["verified_cause", "已验证根因"],
                    ["verification", "核验证据"],
                  ] as const
                ).map(([k, v]) => (
                  <Field title={v} key={k}>
                    <textarea
                      value={form[k]}
                      onChange={(e) => U({ ...edits, [k]: e.target.value })}
                    />
                  </Field>
                ))}
              </div>
              <div className="line">
                <Field title="处理状态">
                  <select
                    aria-label="处理状态"
                    value={form.state}
                    onChange={(e) => U({ ...edits, state: e.target.value })}
                  >
                    {Object.entries(states).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </Field>
                <Button
                  disabled={a.busy}
                  onClick={() =>
                    a.act(async () => {
                      await api(base, form, "PATCH");
                      U({});
                      R(rev + 1);
                    })
                  }
                >
                  保存处理记录
                </Button>
              </div>
            </section>
            <section className="ux-regression">
              <h2>回归验证</h2>
              {!f.regression_case_id ? (
                <>
                  <RegressionEditor key={id} failure={f} metrics={opt.data.metrics} onSaved={()=>R(x=>x+1)} onDirty={PlanDirty}/><p>发布新版本会保留原数据集的所有用例，不会自动执行。</p>
                  <Pick
                    title="回归数据集"
                    list={opt.data.datasets}
                    value={ds}
                    onChange={D}
                  />
                  <Button
                    disabled={planDirty || a.busy || !ds || vs.loading || !!vs.error}
                    onClick={() =>
                      a.act(async () => {
                        await api(base + "/publish", {
                          dataset_id: ds,
                          base_number: vs.data.at(-1)?.number || 0,
                        });
                        R(rev + 1);
                      }, "已发布新版本")
                    }
                  >
                    加入回归集新版本
                  </Button>
                </>
              ) : (
                <>
                  <p className="muted">
                    保留原指标版本。以下配置留空时沿用修复前配置。
                  </p>
                  <div className="columns">
                    <Pick
                      title="回归目标"
                      list={opt.data.targets}
                      value={target}
                      onChange={T}
                    />
                    <Pick
                      title="回归 Prompt"
                      list={ps.data}
                      value={prompt}
                      onChange={P}
                    />
                    <Field title="回归推理参数 JSON">
                      <input
                        value={inference}
                        onChange={(e) => I(e.target.value)}
                      />
                    </Field>
                  </div>
                  <Button
                    variant="primary"
                    disabled={a.busy}
                    onClick={() =>
                      a.act(async () => {
                        await submit(base + "/regressions", {
                          target_id: target || null,
                          prompt_version_id: prompt || null,
                          inference: inference.trim()
                            ? JSON.parse(inference)
                            : null,
                        });
                        R(rev + 1);
                      }, "已手动提交回归任务")
                    }
                  >
                    手动执行回归
                  </Button>
                </>
              )}
              <div className="section-title">
                <h3>修复后历史</h3>
                <Button onClick={() => R(rev + 1)}>刷新回归结果</Button>
              </div>
              {f.regressions.map((r: any) => (
                <div key={r.run.id} className="row">
                  <code>{r.run.id.slice(0, 10)}</code>
                  <span>
                    {label(r.run.lifecycle)} · {label(r.run.assessment)} ·
                    覆盖率 {pct(r.stats.coverage)}
                  </span>
                  <Button onClick={() => go("report/" + r.run.id)}>
                    回归报告
                  </Button>
                </div>
              ))}
            </section>
          </>
        )
      )}
    </>
  );
}
