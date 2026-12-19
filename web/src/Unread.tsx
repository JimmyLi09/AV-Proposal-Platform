import { Fragment, useEffect, useState } from "react";
import { api, send } from "./api";
import { t } from "./i18n";
import { lineCodes, lineLabel } from "./labels";

type Item = {
  id: number; project: string; project_id: number; proposal_id: number | null; filename: string; file_type: string;
  status: string; method: string; note: string; uploaded_at: string; text: string; hints: string[];
};
type Data = { counts: Record<string, number>; items: Item[] };

// 开发清单 R1（2026-12-04）：「没认出来」清单——读完却一个尺寸都没认出（C 级）或读取失败的项目文件。
// 读到的原文和里面像尺寸的写法列出来，用来决定给识别加哪些写法。
export default function Unread() {
  const [line, setLine] = useState(lineCodes()[0]);
  const [data, setData] = useState<Data | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [added, setAdded] = useState<number[]>([]);
  // CR-19：一键加进读图样本库（复制一份），答案到样本库里补
  async function toSample(id: number) {
    await send("POST", `/samples/from-file/${id}?line=${line === "all" ? lineCodes()[0] : line}`, {});
    setAdded([...added, id]);
  }

  useEffect(() => {
    api<Data>(`/unread?line=${line}`).then(setData).catch(() => setData(null));
  }, [line]);

  const total = data ? Object.values(data.counts).reduce((a, b) => a + b, 0) : 0;
  return (
    <section className="card">
      <div className="row">
        <h2 className="grow">{t("unread.title")}</h2>
        {[...lineCodes(), "all"].map((x) => (
          <button key={x} className={`pill ${line === x ? "active" : ""}`} onClick={() => setLine(x)}>{x === "all" ? t("unread.lines.all") : lineLabel(x)}</button>
        ))}
      </div>
      <p className="muted small">{t("unread.intro")}</p>
      {data && (
        <p className="small">
          {t("unread.counts", { total, a: data.counts.A ?? 0, b: data.counts.B ?? 0, c: data.counts.C ?? 0 })}
        </p>
      )}
      {data && data.items.length === 0 && <p className="muted">{t("unread.none")}</p>}
      {data && data.items.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t("unread.file")}</th>
                <th>{t("unread.project")}</th>
                <th>{t("unread.method")}</th>
                <th>{t("unread.hints")}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.items.map((f) => (
                <Fragment key={f.id}>
                  <tr className={f.status === "failed" ? "err-focus" : "warn-focus"}>
                    <td>
                      <a href={`/api/files/${f.id}`} target="_blank" rel="noreferrer">{f.filename}</a>
                      <div className="muted small">{f.uploaded_at?.slice(0, 10)}</div>
                    </td>
                    <td>
                      {f.proposal_id ? <a href={`#/proposals/${f.proposal_id}/02-04`}>{f.project}</a> : f.project}
                    </td>
                    <td className="small">{f.method}{f.note && <div className="muted">{f.note}</div>}</td>
                    <td className="small">
                      {f.hints.length ? f.hints.map((h) => <span key={h} className="tag">{h}</span>) : <span className="muted">{t(f.text.trim() ? "unread.noNumbers" : "unread.noText")}</span>}
                    </td>
                    <td>
                      {added.includes(f.id) ? <span className="muted small">{t("unread.added")}</span>
                        : <button className="btn-link small" onClick={() => toSample(f.id)}>{t("unread.toSample")}</button>}
                      {f.text.trim() && (
                        <button className="btn-link small" onClick={() => setOpen(open === f.id ? null : f.id)}>
                          {open === f.id ? t("unread.hide") : t("unread.show")}
                        </button>
                      )}
                    </td>
                  </tr>
                  {open === f.id && (
                    <tr>
                      <td colSpan={5}><pre className="read-text">{f.text}</pre></td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
