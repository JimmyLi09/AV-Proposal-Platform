import { lang, t, tOr } from "./i18n";

import type { LineInfo } from "./api";

// 业务线（CR-21）：启动时从 /api/lines 读一次，换语言时重读。界面不写死 LED / 投影。
let lineList: LineInfo[] = [];
export function setLines(list: LineInfo[]) {
  lineList = list;
}
export const LINES = {
  map<T>(fn: (code: string) => T): T[] {
    return lineList.map((l) => fn(l.code));
  },
};
export function lineCodes() {
  return lineList.map((l) => l.code);
}
export function lineInfo(code: string): LineInfo | undefined {
  return lineList.find((l) => l.code === code);
}
export function hasFeature(code: string, feature: string) {
  return !!lineInfo(code)?.features.includes(feature);
}
export function lineLabel(line: string) {
  return tOr(`lines.${line}`, lineInfo(line)?.name ?? line);
}

/** 库类页面（产品库 / 规则 / 模板）顶部的业务线切换。 */
export function LineTabs({ page, line }: { page: string; line: string }) {
  return (
    <span className="row tight" role="tablist" aria-label={t("project.line")}>
      {LINES.map((l) => (
        <a key={l} href={`#/${page}/${l}`} className={`pill ${l === line ? "active" : ""}`}>
          {lineLabel(l)}
        </a>
      ))}
    </span>
  );
}

export function StatusTag({ status, rev }: { status: string; rev: number }) {
  return (
    <span className="tag">
      {tOr(`status.${status}`, status)} · Rev {rev}
    </span>
  );
}

export function fmtDate(iso: string) {
  return new Date(iso).toLocaleDateString(lang() === "zh" ? "zh-CN" : "en-GB", { day: "numeric", month: "short", year: "numeric" });
}

/** 日期 + 时间（工作台和顶栏的「最近更新」）。 */
export function fmtDateTime(iso: string) {
  return new Date(iso).toLocaleString(lang() === "zh" ? "zh-CN" : "en-GB",
    { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function fmtSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

// 当前方案的输入名 → 界面名（「缺少：」那类提示用；换方案时更新）
const inputLabels: Record<string, string> = {};

export function setInputLabels(defs: { name: string; label: string }[]) {
  for (const k of Object.keys(inputLabels)) delete inputLabels[k];
  for (const d of defs) inputLabels[d.name] = d.label;
}

export function inputLabel(name: string) {
  return inputLabels[name] ?? name;
}
