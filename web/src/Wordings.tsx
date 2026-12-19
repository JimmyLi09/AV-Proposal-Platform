import { useEffect, useState } from "react";
import { api, send } from "./api";
import { t } from "./i18n";
import { lineCodes, lineLabel } from "./labels";

type Data = {
  id: number; version: string; content: { labels: Record<string, string[]> };
  fields: { name: string; label: string }[];
  versions: { id: number; version: string; reason: string; created_by: string | null; created_at: string }[];
};

// 开发清单 R3（2026-12-04）：识别写法库——内置写法之外，每个字段额外认得的栏名写法（例「LED 屏宽度」→ 屏宽）。
// 界面直接改，每次保存另存新版本；用这些写法读到的值照样要在确认关确认。从确认中学到的写法在「学到的内容」里采用后加进来（R2）。
export default function Wordings() {
  const [line, setLine] = useState(lineCodes()[0]);
  const [data, setData] = useState<Data | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [msg, setMsg] = useState("");

  async function load(l = line) {
    const d = await api<Data>(`/recognition/${l}`);
    setData(d);
    setDraft(Object.fromEntries(d.fields.map((f) => [f.name, (d.content.labels[f.name] ?? []).join(" | ")])));
  }
  useEffect(() => { load(line).catch(() => setData(null)); }, [line]);

  const split = (s: string) => s.split(/[|,\uFF0C\u3001]/).map((w) => w.trim()).filter(Boolean);
  const changed = data && data.fields.some((f) => split(draft[f.name] ?? "").join("|") !== (data.content.labels[f.name] ?? []).join("|"));

  async function save() {
    if (!data) return;
    setMsg("");
    try {
      const labels = Object.fromEntries(data.fields.map((f) => [f.name, split(draft[f.name] ?? "")]).filter(([, w]) => w.length));
      const v = await send<{ version: string }>("POST", `/recognition/${line}`, { base_id: data.id, content: { labels }, reason });
      setMsg(t("wordings.saved", { version: v.version }));
      setReason("");
      await load();
    } catch (err) {
      setMsg((err as Error).message);
    }
  }

  return (
    <section className="card">
      <div className="row">
        <h2 className="grow">{t("wordings.title")}</h2>
        {data && <span className="tag">{data.version}</span>}
        {lineCodes().map((x) => (
          <button key={x} className={`pill ${line === x ? "active" : ""}`} onClick={() => setLine(x)}>{lineLabel(x)}</button>
        ))}
      </div>
      <p className="muted small">{t("wordings.intro")}</p>
      {data && (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("wordings.field")}</th>
                  <th>{t("wordings.words")}</th>
                </tr>
              </thead>
              <tbody>
                {data.fields.map((f) => (
                  <tr key={f.name}>
                    <td className="strong">{f.label}</td>
                    <td>
                      <input aria-label={f.label} style={{ width: "100%" }} value={draft[f.name] ?? ""} placeholder={t("wordings.placeholder")}
                        onChange={(e) => setDraft({ ...draft, [f.name]: e.target.value })} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row">
            <input aria-label={t("wordings.reason")} placeholder={t("wordings.reason")} value={reason}
              onChange={(e) => setReason(e.target.value)} />
            <button className="btn-primary" disabled={!changed} onClick={save}>{t("wordings.save")}</button>
            {msg && <span className="small">{msg}</span>}
          </div>
          <details>
            <summary className="small">{t("wordings.history", { n: data.versions.length })}</summary>
            <ul className="small">
              {data.versions.map((v) => (
                <li key={v.id}>{v.version} · {v.created_by ?? "—"} · {v.created_at?.slice(0, 10)} · {v.reason}</li>
              ))}
            </ul>
          </details>
        </>
      )}
    </section>
  );
}
