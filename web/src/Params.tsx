// CR-15：05 一页式——左边直接改参数，右边结果、带载预算、接线图即时重算，不用回 02–04。
// 改的值同时写进 04 的输入（两边一致），记为手填，历史里留「05 改了 …」，审核页能看到。
import { useEffect, useState } from "react";
import { send, WorkspaceView } from "./api";
import { InputField } from "./Calc";
import { t } from "./i18n";

export default function Params({ view, apply, hidden }: {
  view: WorkspaceView;
  apply: (p: Promise<WorkspaceView>) => Promise<boolean>;
  hidden: string[]; // 多面屏：每面的尺寸在分面里改
}) {
  const used: Record<string, unknown> = view.rev.inputs;
  const [draft, setDraft] = useState<Record<string, unknown>>(used);
  useEffect(() => setDraft(view.rev.inputs), [view.rev.inputs]);
  const defs = view.input_defs.filter((d) => !view.product_fed.includes(d.name) && !hidden.includes(d.name));
  const meta = view.rev.input_meta;

  function commit(name: string, value: unknown) {
    if (JSON.stringify(value ?? null) === JSON.stringify(used[name] ?? null)) return;
    apply(send<WorkspaceView>("PUT", `/proposals/${view.proposal.id}/config`, { inputs: { [name]: value } }));
  }

  return (
    <aside className="card five-params">
      <h2>{t("params.title")}</h2>
      <p className="muted small">{t("params.intro")}</p>
      <div className="five-fields">
        {defs.map((d) => {
          const m = meta[d.name];
          const from04 = m && m.source !== "manual";
          const in05 = m?.step === "05";
          const wide = d.type === "range" || d.type === "sizes";
          return (
            <div key={d.name} className={`five-field ${wide ? "wide" : ""}`}
              onBlur={() => d.type !== "choice" && commit(d.name, draft[d.name])}
              onKeyDown={(e) => e.key === "Enter" && commit(d.name, draft[d.name])}>
              <label>
                {d.label}
                {d.unit ? <span className="muted"> ({d.unit})</span> : null}
              </label>
              <InputField def={d} value={draft[d.name]}
                onChange={(v) => {
                  setDraft({ ...draft, [d.name]: v });
                  if (d.type === "choice") commit(d.name, v === "" ? null : v);
                }} />
              {from04 && <span className="small ok">{t("params.from04")}</span>}
              {in05 && <span className="small warn">{t("params.edited", { was: String(m.was ?? "—") })}</span>}
            </div>
          );
        })}
      </div>
      <p className="muted small">{t("params.company")} <a href="#/rules">{t("nav.rules")} →</a></p>
    </aside>
  );
}
