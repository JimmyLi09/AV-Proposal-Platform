import { useEffect, useState } from "react";
import { api, send } from "./api";
import { t } from "./i18n";
import { fmtDateTime, fmtSize, lineLabel } from "./labels";

type Line = { code: string; line: string | null; inputs: Record<string, number | string>; config_by: string | null; draft: boolean };
type Item = {
  id: string; name: string; client: string; project_no: string | null; location: string; lines: Line[];
  files: { id: number; name: string; size: number }[]; usage: Record<string, string>;
  exists: boolean; importable: boolean; imported?: { project_id: number; proposal_id: number | null; at: string; by: string };
};
type Data = { folder: string; items: Item[]; missing?: boolean };

// 2026-12-19：3000 的「AV 方案成本」隐藏，AV 记录一次性迁进来（只读 3000 的数据库，不改 3000）。
export default function Import3000() {
  const [folder, setFolder] = useState("");
  const [data, setData] = useState<Data | null>(null);
  const [pick, setPick] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [result, setResult] = useState("");
  const [busy, setBusy] = useState(false);

  async function load(f?: string) {
    setError("");
    try {
      const d = await api<Data>(`/import3000${f ? `?folder=${encodeURIComponent(f)}` : ""}`);
      setData(d);
      setFolder(d.folder);
      setPick(d.items.filter((x) => x.importable && !x.exists && !x.imported).map((x) => x.id));
    } catch (e) {
      setError((e as Error).message);
    }
  }
  useEffect(() => { load(); }, []);

  async function run() {
    setBusy(true);
    setError("");
    try {
      const r = await send<{ count: number }>("POST", "/import3000", { folder, ids: pick });
      setResult(t("import3000.done", { n: r.count }));
      await load(folder);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const toggle = (id: string) => setPick(pick.includes(id) ? pick.filter((x) => x !== id) : [...pick, id]);

  return (
    <section className="card" id="import3000">
      <h2>{t("import3000.title")}</h2>
      <p className="muted small">{t("import3000.intro")}</p>
      <form className="row tight" onSubmit={(e) => { e.preventDefault(); load(folder); }}>
        <input className="grow" aria-label={t("import3000.folder")} placeholder={t("import3000.folder")} value={folder}
          onChange={(e) => setFolder(e.target.value)} />
        <button className="btn-outline" type="submit">{t("import3000.read")}</button>
      </form>
      {error && <p className="error small">{error}</p>}
      {result && <p className="ok small">{result}</p>}
      {data && data.folder && data.items.length === 0 && <p className="muted">{t(data.missing ? "import3000.missing" : "import3000.none")}</p>}
      {data && data.items.length > 0 && (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th />
                  <th>{t("import3000.project")}</th>
                  <th>{t("import3000.lines")}</th>
                  <th>{t("import3000.inputs")}</th>
                  <th>{t("import3000.files")}</th>
                  <th>{t("import3000.state")}</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((x) => (
                  <tr key={x.id} className={x.imported || !x.importable ? "decided" : x.exists ? "warn-focus" : ""}>
                    <td>
                      <input type="checkbox" aria-label={x.name} checked={pick.includes(x.id)}
                        disabled={!x.importable || !!x.imported} onChange={() => toggle(x.id)} />
                    </td>
                    <td>
                      <b>{x.name}</b>
                      <div className="muted small">{[x.project_no, x.client, x.location].filter(Boolean).join(" · ")}</div>
                    </td>
                    <td className="small">
                      {x.lines.map((l) => (
                        <div key={l.code} className={l.line ? "" : "muted"}>
                          {l.line ? lineLabel(l.line) : `${l.code.toUpperCase()} · ${t("import3000.noLine")}`}
                        </div>
                      ))}
                    </td>
                    <td className="small">
                      {x.lines.filter((l) => l.line).map((l) => (
                        <div key={l.code}>
                          {Object.keys(l.inputs).length
                            ? `${Object.keys(l.inputs).length} ${t("import3000.values")}${l.draft ? ` · ${t("import3000.draft")}` : ""}`
                            : <span className="muted">{t("import3000.noConfig")}</span>}
                        </div>
                      ))}
                    </td>
                    <td className="small">
                      {x.files.length ? `${x.files.length} · ${fmtSize(x.files.reduce((a, f) => a + f.size, 0))}` : "—"}
                    </td>
                    <td className="small">
                      {x.imported ? (
                        <a href={`#/proposals/${x.imported.proposal_id}`}>{t("import3000.imported", { at: fmtDateTime(x.imported.at), by: x.imported.by })}</a>
                      ) : x.exists ? t("import3000.exists") : !x.importable ? t("import3000.skip") : t("import3000.ready")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row">
            <button className="btn-primary" disabled={!pick.length || busy} onClick={run}>
              {busy ? t("import3000.running") : t("import3000.run", { n: pick.length })}
            </button>
            <span className="muted small">{t("import3000.note")}</span>
          </div>
        </>
      )}
    </section>
  );
}
