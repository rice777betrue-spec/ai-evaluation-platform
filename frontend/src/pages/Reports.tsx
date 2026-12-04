import { useContext, useState } from "react";
import { World, useApi, useRead, useAction, label } from "../client";
import { Button, Empty, Json, Notice } from "../components/ui";
export const pct = (v: number | null) =>
  v == null ? "—" : (v * 100).toFixed(1) + "%";
export function Toolbar({ path }: { path: string }) {
  const { project } = useContext(World),
    api = useApi(),
    act = useAction(),
    [summary, S] = useState("");
  async function download(fmt: string) {
    const r = await fetch(
      `/api/v1/projects/${project!.id}${path}/export/${fmt}`,
      {
        headers: { Authorization: "Bearer " + project!.token },
        cache: "no-store",
        redirect: "error",
      },
    );
    if (!r.ok) throw Error("导出失败：" + r.status);
    const url = URL.createObjectURL(await r.blob()),
      a = document.createElement("a");
    a.href = url;
    a.download = "评测报告." + fmt;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 15000);
  }
  return (
    <section>
      <div className="section-title">
        <h2>分析与导出</h2>
        <span className="muted">摘要不参与评分</span>
      </div>
      <div className="actions">
        <Button
          disabled={act.busy}
          onClick={() =>
            act.act(async () => {
              S("");
              const r = await api(path + "/summary", {});
              S(r.available ? `${r.model} · ${r.summary}` : r.reason);
            }, "")
          }
        >
          生成 AI 摘要
        </Button>
        {["pdf", "xlsx", "json"].map((f) => (
          <Button
            key={f}
            disabled={act.busy}
            onClick={() => act.act(() => download(f), "文件已生成")}
          >
            导出 {f === "xlsx" ? "Excel" : f.toUpperCase()}
          </Button>
        ))}
      </div>
      <Notice text={summary || act.message} />
    </section>
  );
}
export function Evidence({ c }: { c: any }) {
  const { go } = useContext(World);
  if (!c) return <Empty>此侧没有匹配结果</Empty>;
  return (
    <div className="evidence">
      <p>
        {label(c.execution)} · {label(c.assessment)}
      </p>
      {(c.plan?.turns || []).map((q: string, i: number) => {
        const t = c.turns.find((x: any) => x.turn_id === i + 1);
        return (
          <article key={i}>
            <b>
              第 {i + 1} 轮 · {q}
            </b>
            <p>预期：{c.plan.references?.[i] ?? "未提供"}</p>
            <p>实际：{t?.output ?? "无回复证据"}</p>
            {t?.scores.map((s: any) => (
              <p key={s.metric_version_id}>
                <span className="badge">
                  {label(s.status)} · {s.score ?? "—"}
                </span>{" "}
                {s.reason}
              </p>
            ))}
            {t && (
              <Button onClick={() => go("traces/" + t.id)}>
                查看第 {i + 1} 轮链路
              </Button>
            )}
          </article>
        );
      })}
    </div>
  );
}
export function MetricTable({ d }: { d: any }) {
  return (
    <table className="ctable">
      <thead>
        <tr>
          <th>指标 / 版本</th>
          <th>有效评分数</th>
          <th>平均分</th>
          <th>状态分布</th>
        </tr>
      </thead>
      <tbody>
        {Object.entries(d.metrics).map(([k, v]: [string, any]) => (
          <tr key={k}>
            <td>
              {v.kind} · {k.slice(0, 8)}
            </td>
            <td>{v.n}</td>
            <td>{v.mean?.toFixed(3) ?? "—"}</td>
            <td>
              {Object.entries(v.states)
                .map(([s, n]) => `${label(s)} ${n}`)
                .join(" · ") || "尚无评分"}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
export function Cards({ items }: { items: [string, string | number][] }) {
  return (
    <div className="ckpis">
      {items.map(([k, v]) => (
        <div key={k}>
          <small>{k}</small>
          <strong>{v}</strong>
        </div>
      ))}
    </div>
  );
}
export function TaskReport({ id }: { id: string }) {
  const api = useApi(),
    { go } = useContext(World),
    a = useAction(),
    [rev, R] = useState(0);
  const q = useRead(id, () => api("/reports/tasks/" + id), null, rev),
    d = q.data;
  return (
    <>
      <div className="section-title">
        <p className="muted">
          基于执行时的配置与逐轮记录 · 不将执行异常计为质量失败
        </p>
        <Button onClick={() => R(rev + 1)}>刷新报告</Button>
      </div>
      <Notice text={q.error || a.message} />
      {d && (
        <>
          <h2>
            {d.snapshot.target?.name || "历史对象"} · {label(d.run.lifecycle)}
          </h2>
          <p className="muted">
            {d.run.source} / {id} · 数据集 v
            {d.snapshot.dataset_version ?? "未知"} · 执行引擎{" "}
            {d.snapshot.implementation_version ?? "未知"}
          </p>
          <Cards
            items={[
              ["有效通过率", pct(d.stats.pass_rate)],
              ["有效覆盖率", pct(d.stats.coverage)],
              ["完成执行", `${d.stats.executed} / ${d.stats.planned}`],
              ["质量失败", d.stats.failed],
            ]}
          />
          <div className="columns">
            <section>
              <h2>执行分布</h2>
              {Object.entries(d.execution).map(([s, n]) => (
                <p key={s}>
                  {label(s)}　{String(n)}
                </p>
              ))}
            </section>
            <section>
              <h2>失败类型</h2>
              {Object.entries(d.failure_types).map(([s, n]) => (
                <p key={s}>
                  {s}　{String(n)}
                </p>
              ))}
              <small>同一用例可涉及多类规则，不等同于已验证根因。</small>
            </section>
          </div>
          <p className="muted">
            评分分布（仅执行成功）：
            {Object.entries(d.assessments || {})
              .map(([s, n]) => `${label(s)} ${n}`)
              .join(" · ") || "暂无"}
          </p>
          <section>
            <h2>各指标表现</h2>
            <MetricTable d={d} />
          </section>
          <details>
            <summary>对象、数据、指标与裁判配置快照</summary>
            <Json data={d.snapshot} />
          </details>
          <section>
            <h2>逐条评测结果</h2>
            {d.cases.map((c: any) => (
              <details key={c.id}>
                <summary>
                  {c.plan.name || c.id}　·　{label(c.assessment)}
                </summary>
                <Evidence c={c} />
                {c.execution === "succeeded" && c.assessment === "failed" && (
                  <Button
                    disabled={a.busy}
                    onClick={() =>
                      a.act(async () => {
                        const f = await api("/failures", { result_id: c.id });
                        go("failures/" + f.id);
                      })
                    }
                  >
                    生成失败案例
                  </Button>
                )}
              </details>
            ))}
          </section>
          <Toolbar path={"/reports/tasks/" + id} />
        </>
      )}
    </>
  );
}
