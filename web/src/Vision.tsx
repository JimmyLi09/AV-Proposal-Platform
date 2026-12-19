// CR-14：图片智能判读面板（02–04）。视觉模型先猜「这是什么图、拿来做什么」，人确认用途；读到的值在下面的确认表里逐项确认。
import { useState } from "react";
import { send, SourceFile, VisionJudgement } from "./api";
import { t } from "./i18n";

const SCREENSHOTS = ["drawing_screenshot", "screenshot"];

export default function VisionPanels({ files, onChanged }: { files: SourceFile[]; onChanged: () => void }) {
  const judged = files.filter((f) => f.vision?.engine === "vision");
  const fellBack = files.filter((f) => f.vision && f.vision.engine !== "vision" && f.vision.fallback);
  return (
    <>
      {judged.map((f) => (
        <Panel key={f.id} file={f} v={f.vision!} onChanged={onChanged} />
      ))}
      {fellBack.length > 0 && (
        <p className="muted small">
          {t(`vision.fallback.${fellBack[0].vision!.fallback}`)} {t("vision.ocrUsed", { n: fellBack.length })}
        </p>
      )}
    </>
  );
}

function Panel({ file, v, onChanged }: { file: SourceFile; v: VisionJudgement; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const intent = file.intent ?? null;
  async function pick(x: string) {
    setBusy(true);
    try {
      await send("PUT", `/files/${file.id}/intent`, { intent: x });
      onChanged();
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card vision">
      <div className="page-head">
        <h3>
          {t("vision.whatIsIt")} · {file.filename}{" "}
          {v.kind && <span className="tag">{t(`vision.kind.${v.kind}`)} · {t("vision.sure", { n: Math.round(v.kind_confidence * 100) })}</span>}
        </h3>
        <span className="tag ok">{t("vision.engine", { model: v.model ?? "", s: v.seconds ?? 0 })}</span>
      </div>
      <div className="vision-body">
        <img src={`/api/files/${file.id}`} alt={file.filename} className="vision-thumb" />
        <div className="vision-facts">
          <dl className="facts">
            {v.space && (<><dt>{t("vision.space")}</dt><dd>{v.space}</dd></>)}
            {v.description && (<><dt>{t("vision.description")}</dt><dd>{v.description}</dd></>)}
            {v.other_text.length > 0 && (<><dt>{t("vision.otherText")}</dt><dd>{v.other_text.join(" · ")}</dd></>)}
            {v.info.map((i) => (
              <span key={i.key} style={{ display: "contents" }}>
                <dt>{t(`vision.info.${i.key}`)}</dt>
                <dd>{i.value} {i.unit} <span className="muted small">{i.source}</span></dd>
              </span>
            ))}
          </dl>
          {v.kind && SCREENSHOTS.includes(v.kind) && <p className="warn small">{t("vision.screenshotWarn")}</p>}
          <fieldset className="vision-intent" disabled={busy}>
            <legend>{t("vision.intent")}</legend>
            {["site", "ref", "other"].map((x) => (
              <label key={x} className={intent === x ? "picked" : ""}>
                <input type="radio" name={`intent-${file.id}`} checked={intent === x} onChange={() => pick(x)} />
                <span>
                  <b>{t(`vision.intents.${x}`)}</b>
                  {v.intent_guess === x && <span className="tag">{t("vision.aiGuess")}</span>}
                  <br />
                  <span className="muted small">{t(`vision.intentHelp.${x}`)}</span>
                </span>
              </label>
            ))}
          </fieldset>
          {intent === null && v.intent_reason && <p className="muted small">{t("vision.why")} {v.intent_reason}</p>}
          {v.dropped.length > 0 && (
            <p className="muted small">
              {t("vision.dropped")} {v.dropped.map((d) => `${d.raw} (${t(`vision.why_${d.why}`)})`).join(" · ")}
            </p>
          )}
          <p className="muted small">{t("vision.confirmBelow")}</p>
        </div>
      </div>
    </section>
  );
}
