import { useEffect, useState } from "react";
import { api, send } from "./api";
import { t } from "./i18n";
import { fmtDateTime, lineCodes, lineLabel } from "./labels";

type Answer = { width_mm?: number; height_mm?: number; pixel_pitch_mm?: number };
type Sample = { id: number; filename: string; kind: string; answer: Answer; source_file_id: number | null; by: string | null; at: string };
type Cell = { right: number; asked: number; wrong: number[] };
type Read = { values: Record<string, number>; skipped?: string };
type Run = {
  id: number; at: string; trigger: string; version: string | null; model: string | null; by: string | null;
  summary: Record<string, Record<string, Cell>>; results: Record<string, Record<string, Read>>;
  worse: { mode: string; field: string; before: number; now: number; samples: number[] }[];
};
type Data = { kinds: string[]; fields: string[]; modes: string[]; items: Sample[]; runs: Run[]; running: boolean };

// CR-19：读图样本库——样本 + 正确答案；每次升级（新版本、换视觉模型、写法库新版本）自动重跑，和上一次比有没有变差。
export default function Samples() {
  const [line, setLine] = useState(lineCodes()[0]);
  const [data, setData] = useState<Data | null>(null);
  const [kind, setKind] = useState("cad_screenshot");
  const [answer, setAnswer] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const load = () => api<Data>(`/samples?line=${line}`).then(setData);
  useEffect(() => { load(); }, [line]);
  useEffect(() => {
    if (!data?.running) return;
    const id = setTimeout(load, 3000);
    return () => clearTimeout(id);
  }, [data]);

  async function upload(f: File) {
    setError("");
    const body = new FormData();
    body.append("file", f);
    body.append("line", line);
    body.append("kind", kind);
    Object.entries(answer).forEach(([k, v]) => v !== "" && body.append(k, v));
    const r = await fetch("/api/samples", { method: "POST", body });
    if (!r.ok) setError((await r.json()).detail);
    else setAnswer({});
    load();
  }
  async function run() {
    setError("");
    try {
      await send("POST", `/samples/run?line=${line}`, {});
    } catch (e) {
      setError((e as Error).message);
    }
    load();
  }
  if (!data) return null;
  const last = data.runs[0];
  return (
    <section className="card" id="samples">
      <div className="page-head">
        <div>
          <h2>{t("samples.title")}</h2>
          <p className="muted small">{t("samples.intro")}</p>
        </div>
        <div className="row tight">
          {lineCodes().map((x) => (
            <button key={x} className={`pill ${line === x ? "active" : ""}`} onClick={() => setLine(x)}>{lineLabel(x)}</button>
          ))}
          <button className="btn-outline" onClick={run} disabled={data.running || !data.items.length}>{data.running ? t("samples.running") : t("samples.run")}</button>
        </div>
      </div>

      <div className="row tight">
        <select aria-label={t("samples.kind")} value={kind} onChange={(e) => setKind(e.target.value)}>
          {data.kinds.map((k) => <option key={k} value={k}>{t(`samples.kinds.${k}`)}</option>)}
        </select>
        {data.fields.map((f) => (
          <input key={f} type="number" step="any" className="num" placeholder={t(`samples.f.${f}`)} aria-label={t(`samples.f.${f}`)}
            value={answer[f] ?? ""} onChange={(e) => setAnswer({ ...answer, [f]: e.target.value })} />
        ))}
        <label className="btn-primary">
          {t("samples.add")}
          <input type="file" hidden onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
        </label>
      </div>
      {error && <p className="error small">{error}</p>}

      {last && <Summary run={last} modes={data.modes} fields={data.fields} items={data.items} />}

      {data.items.length === 0 ? <p className="muted">{t("samples.none")}</p> : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t("samples.file")}</th>
                <th>{t("samples.kind")}</th>
                {data.fields.map((f) => <th key={f}>{t(`samples.f.${f}`)}</th>)}
                {last && data.modes.map((m) => <th key={m}>{t(`samples.modes.${m}`)}</th>)}
                <th />
              </tr>
            </thead>
            <tbody>
              {data.items.map((s) => (
                <Row key={s.id} s={s} data={data} last={last} onChange={load} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Summary({ run, modes, fields, items }: { run: Run; modes: string[]; fields: string[]; items: Sample[] }) {
  const name = (id: number) => items.find((s) => s.id === id)?.filename ?? `#${id}`;
  return (
    <div className="small">
      <p className="muted">
        {t("samples.last", { at: fmtDateTime(run.at), trigger: t(`samples.triggers.${run.trigger}`), version: run.version ?? "—", model: run.model ?? t("samples.noModel") })}
      </p>
      <table className="compact">
        <thead>
          <tr><th />{fields.map((f) => <th key={f}>{t(`samples.f.${f}`)}</th>)}</tr>
        </thead>
        <tbody>
          {modes.map((m) => (
            <tr key={m}>
              <td>{t(`samples.modes.${m}`)}</td>
              {fields.map((f) => {
                const c = run.summary[m][f];
                const bad = run.worse.some((w) => w.mode === m && w.field === f);
                return <td key={f} className={bad ? "err-focus" : ""}>{c.asked ? `${c.right} / ${c.asked}` : "—"}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {run.worse.length > 0 && (
        <p className="error">
          <b>{t("samples.worse")}</b>
          {run.worse.map((w) => t("samples.worseLine", {
            mode: t(`samples.modes.${w.mode}`), field: t(`samples.f.${w.field}`), before: w.before, now: w.now,
            files: w.samples.map(name).join(", ") || "—",
          })).join("; ")}
        </p>
      )}
    </div>
  );
}

function Row({ s, data, last, onChange }: { s: Sample; data: Data; last?: Run; onChange: () => void }) {
  const [answer, setAnswer] = useState<Record<string, string>>(
    Object.fromEntries(data.fields.map((f) => [f, String(s.answer[f as keyof Answer] ?? "")])));
  const dirty = data.fields.some((f) => answer[f] !== String(s.answer[f as keyof Answer] ?? ""));
  async function save() {
    const body = Object.fromEntries(data.fields.map((f) => [f, answer[f] === "" ? null : Number(answer[f])]));
    await send("PUT", `/samples/${s.id}`, { answer: body });
    onChange();
  }
  async function remove() {
    if (!confirm(t("samples.removeAsk", { name: s.filename }))) return;
    await fetch(`/api/samples/${s.id}`, { method: "DELETE" });
    onChange();
  }
  const reads = last?.results[String(s.id)];
  return (
    <tr className={Object.keys(s.answer).length ? "" : "warn-focus"}>
      <td>
        <a href={`/api/samples/${s.id}/file`} target="_blank" rel="noreferrer">{s.filename}</a>
        <div className="muted small">{s.source_file_id ? t("samples.fromUnread") : s.by}</div>
      </td>
      <td className="small">{t(`samples.kinds.${s.kind}`)}</td>
      {data.fields.map((f) => (
        <td key={f}>
          <input type="number" step="any" className="num" aria-label={t(`samples.f.${f}`)} value={answer[f]}
            onChange={(e) => setAnswer({ ...answer, [f]: e.target.value })} />
        </td>
      ))}
      {last && data.modes.map((m) => {
        const r = reads?.[m];
        if (!r) return <td key={m} className="muted small">—</td>;
        if (r.skipped) return <td key={m} className="muted small">{t("samples.skipped")}</td>;
        return (
          <td key={m} className="small">
            {data.fields.map((f) => {
              const want = s.answer[f as keyof Answer];
              const got = r.values[f];
              if (want === undefined) return null;
              const ok = got !== undefined && Math.abs(got - want) < (f === "pixel_pitch_mm" ? 0.01 : 0.5);
              return <div key={f} className={ok ? "" : "error"}>{ok ? "✓" : "✗"} {got ?? "—"}</div>;
            })}
          </td>
        );
      })}
      <td className="row tight">
        {dirty && <button className="small" onClick={save}>{t("samples.save")}</button>}
        <button className="btn-link small" onClick={remove}>{t("samples.remove")}</button>
      </td>
    </tr>
  );
}
