// CR-16：历史案例库（公司统计表，每行一块屏）与「相似案例」。案例只作参考：套用只填建议值，数量照旧由规则算。
import { useEffect, useState } from "react";
import { api, send, WorkspaceView } from "./api";
import { t } from "./i18n";
import { fmtDateTime, lineCodes, lineLabel } from "./labels";

export type CaseRow = {
  id: number; line: string; source: string; status: string | null; ref_no: string | null; year: number | null;
  name: string | null; client: string | null; address: string | null; width_mm: number | null; height_mm: number | null;
  sqm: number | null; pitch: number | null; cabinet: string | null; modules: number | null; kw: number | null;
  power_cable: string | null; data_cable: string | null; product: string | null; remarks: string | null;
  proposal_id: number | null; score?: number;
};
type CaseList = { total: number; items: CaseRow[]; imported: { from: string; by: string | null; at: string } | null };

const size = (c: CaseRow) => (c.width_mm && c.height_mm ? `${c.width_mm} × ${c.height_mm}` : "—");

/** 资料库 · 历史案例：导入统计表、筛选、排序。 */
export function CaseLibrary() {
  const [line, setLine] = useState(lineCodes()[0]);
  const [data, setData] = useState<CaseList | null>(null);
  const [q, setQ] = useState({ q: "", status: "", pitch_min: "", pitch_max: "", area_min: "", area_max: "", sort: "sqm", desc: "true" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => {
    const qs = new URLSearchParams(Object.entries(q).filter(([, v]) => v !== "")).toString();
    api<CaseList>(`/cases/${line}?${qs}`).then(setData);
  };
  useEffect(load, [line, q.sort, q.desc, q.status]);

  async function upload(f: File) {
    setBusy(true);
    setError("");
    const body = new FormData();
    body.append("file", f);
    try {
      const r = await fetch(`/api/cases/${line}/import`, { method: "POST", body });
      if (!r.ok) throw new Error((await r.json()).detail);
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const num = (k: keyof typeof q) => (
    <input type="number" step="any" className="num" aria-label={t(`cases.f.${k}`)} placeholder={t(`cases.f.${k}`)}
      value={q[k]} onChange={(e) => setQ({ ...q, [k]: e.target.value })} />
  );
  return (
    <section className="card" id="cases">
      <div className="page-head">
        <div>
          <h2>{t("cases.title")}</h2>
          <p className="muted small">
            {data?.imported ? t("cases.imported", { n: data.total, file: data.imported.from, by: data.imported.by ?? "—", at: fmtDateTime(data.imported.at) })
              : t("cases.none")}
          </p>
        </div>
        <div className="row tight">
          {lineCodes().length > 1 && (
            <select aria-label={t("cases.line")} value={line} onChange={(e) => setLine(e.target.value)}>
              {lineCodes().map((x) => <option key={x} value={x}>{lineLabel(x)}</option>)}
            </select>
          )}
          <label className={`btn-primary ${busy ? "disabled" : ""}`}>
            {busy ? t("cases.importing") : t("cases.import")}
            <input type="file" accept=".xlsx,.xlsm" hidden disabled={busy} onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
          </label>
        </div>
      </div>
      <p className="muted small">{t("cases.intro")}</p>
      {error && <p className="error">{error}</p>}
      <form className="row" onSubmit={(e) => { e.preventDefault(); load(); }}>
        <input aria-label={t("cases.f.q")} placeholder={t("cases.f.q")} value={q.q} onChange={(e) => setQ({ ...q, q: e.target.value })} />
        <select aria-label={t("cases.f.status")} value={q.status} onChange={(e) => setQ({ ...q, status: e.target.value })}>
          <option value="">{t("cases.all")}</option>
          {["ongoing", "completed", "approved"].map((s) => <option key={s} value={s}>{t(`cases.status.${s}`)}</option>)}
        </select>
        {num("pitch_min")}{num("pitch_max")}{num("area_min")}{num("area_max")}
        <button className="btn-outline">{t("cases.search")}</button>
      </form>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {(["name", "client", "year"] as const).map((k) => <Sort key={k} k={k} q={q} setQ={setQ} />)}
              <th>{t("cases.c.size")}</th>
              <Sort k="sqm" q={q} setQ={setQ} />
              <Sort k="pitch" q={q} setQ={setQ} />
              <th>{t("cases.c.cabinet")}</th>
              <Sort k="kw" q={q} setQ={setQ} />
              <th>{t("cases.c.power")}</th>
              <th>{t("cases.c.data")}</th>
              <th>{t("cases.c.remarks")}</th>
            </tr>
          </thead>
          <tbody>
            {(data?.items ?? []).slice(0, 300).map((c) => (
              <tr key={c.id}>
                <td className="strong">{c.name ?? "—"}{c.source === "platform" && <span className="tag ck-PASS"> {t("cases.fromPlatform")}</span>}
                  {c.ref_no && <div className="muted small">{c.ref_no}</div>}</td>
                <td>{c.client ?? "—"}</td>
                <td>{c.year ?? "—"}</td>
                <td>{size(c)}</td>
                <td>{c.sqm ?? "—"}</td>
                <td>{c.pitch ? `P${c.pitch}` : "—"}</td>
                <td>{c.cabinet ?? "—"}</td>
                <td>{c.kw ?? "—"}</td>
                <td>{c.power_cable ?? "—"}</td>
                <td>{c.data_cable ?? "—"}</td>
                <td className="small muted">{c.remarks ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data && <p className="muted small">{t("cases.count", { n: data.items.length })}</p>}
    </section>
  );
}

function Sort({ k, q, setQ }: { k: string; q: { sort: string; desc: string }; setQ: (v: never) => void }) {
  const on = q.sort === k;
  return (
    <th>
      <button type="button" className="btn-link" onClick={() => (setQ as (v: unknown) => void)({ ...q, sort: k, desc: on && q.desc === "true" ? "false" : "true" })}>
        {t(`cases.c.${k}`)} {on ? (q.desc === "true" ? "↓" : "↑") : "⇅"}
      </button>
    </th>
  );
}

/** 02–04 / 05：历史案例里最像的屏。step 05 时和本项目规则算出的电源线、网线对照。 */
export function SimilarCases({ view, onApply, step }: {
  view: WorkspaceView; onApply: (p: Promise<WorkspaceView>) => void; step: "04" | "05";
}) {
  const list = view.similar_cases ?? [];
  if (list.length === 0) return null;
  const id = view.proposal.id;
  const pitch = view.rev.inputs.pixel_pitch_mm as number | undefined;
  const values = view.result?.values ?? {};
  const use = (p: number) => onApply(step === "05"
    ? send<WorkspaceView>("PUT", `/proposals/${id}/config`, { inputs: { pixel_pitch_mm: p } })
    : send<WorkspaceView>("PUT", `/proposals/${id}/inputs`, { inputs: { ...view.rev.inputs, pixel_pitch_mm: p }, cabinet_id: view.rev.cabinet_id }));
  const [w, h] = view.proposal.line.dims;
  return (
    <section className="card similar-cases">
      <h3>{t("cases.similar")}</h3>
      <p className="muted small">{t("cases.similarIntro")}</p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t("cases.c.name")}</th><th>{t("cases.c.size")}</th><th>{t("cases.c.pitch")}</th><th>{t("cases.c.cabinet")}</th>
              <th>{t("cases.c.power")}</th><th>{t("cases.c.data")}</th><th />
            </tr>
          </thead>
          <tbody>
            {step === "05" && view.result && (
              <tr className="strong">
                <td>{t("cases.mine")}</td>
                <td>{String(view.rev.inputs[w] ?? "—")} × {String(view.rev.inputs[h] ?? "—")}</td>
                <td>{pitch ? `P${pitch}` : "—"}</td><td />
                <td>{String(values.power_cables ?? "—")}</td><td>{String(values.data_cables ?? "—")}</td><td />
              </tr>
            )}
            {list.map((c) => (
              <tr key={c.id}>
                <td>{c.name}<div className="muted small">{c.client ?? ""}{c.year ? ` · ${c.year}` : ""}</div></td>
                <td>{size(c)}</td>
                <td>{c.pitch ? `P${c.pitch}` : "—"}</td>
                <td>{c.cabinet ?? "—"}</td>
                <td>{c.power_cable ?? "—"}</td>
                <td>{c.data_cable ?? "—"}</td>
                <td>
                  {c.pitch && c.pitch !== pitch && !view.readonly && (
                    <button className="btn-outline small" onClick={() => use(c.pitch!)}>{t("cases.usePitch", { p: c.pitch })}</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
