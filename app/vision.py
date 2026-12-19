"""CR-14：图片智能判读——本机视觉模型（Ollama + qwen2.5vl:7b，3000 的 AV-015 已在同一台服务器上用）。

图片不出内网：服务地址只能是本机或公司内网；模型 Apache-2.0，免费。模型只做两件事：判断这是什么图；读出图上**写着**的信息。
之后全部是确定性的（这里）：单位换算、范围检查、置信度上限（C 级 ≤ 75%，推算的 ≤ 40%）、同一个数不进两个字段。
读到的值都是候选值，一律要在确认关逐项确认（置信度只给 medium / low，从不给 high）；数量照旧只由规则引擎算。
视觉模型用不上（关了、连不上、没装模型、超时、输出不对）时，照旧走 OCR，流程不卡。
"""
import base64
import io
import ipaddress
import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from .i18n import tr

KEY = "vision"
# Qwen2.5-VL 7B：Apache-2.0（3B 是研究许可、72B 有自己的许可，都不能用）
DEFAULTS = {"enabled": True, "model": "qwen2.5vl:7b", "url": "http://127.0.0.1:11434", "timeout_s": 240, "keep_alive_min": 10}
C_GRADE_CAP = 0.75
ESTIMATE_CAP = 0.4
MAX_SIDE_PX = 1600  # 送给模型的图片最长边（CPU 上图越大越慢）

KINDS = ["drawing", "drawing_screenshot", "site_photo", "render", "screenshot", "unrelated"]
INTENTS = ["site", "ref", "other"]
READINGS = ["width", "height", "mount_height", "control_distance", "power_distance", "viewing_distance", "pitch"]

READING = {"type": "object", "properties": {"text": {"type": "string"}, "confidence": {"type": "number"},
                                             "source": {"type": "string"}, "estimated": {"type": "boolean"}},
           "required": ["text", "confidence", "source", "estimated"]}
SCHEMA = {
    "type": "object",
    "properties": {
        "image_type": {"type": "string", "enum": KINDS},
        "image_type_confidence": {"type": "number"},
        "environment": {"type": "string", "enum": ["indoor", "outdoor", "unknown"]},
        "space": {"type": "string"},
        "description": {"type": "string"},
        "intent_guess": {"type": "string", "enum": INTENTS},
        "intent_reason": {"type": "string"},
        "shape": {"type": "string", "enum": ["flat", "concave", "convex", "corner", "irregular", "unknown"]},
        "mount": {"type": "string", "enum": ["recessed", "wall", "floor", "hanging", "truss", "unknown"]},
        "mount_source": {"type": "string"},
        **{k: READING for k in READINGS},
        "other_text": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["image_type", "image_type_confidence", "environment", "space", "description", "intent_guess",
                 "intent_reason", "shape", "mount", "mount_source", *READINGS, "other_text"],
}

# 读图规则写进提示词，也在下面的代码里强制——提示词是请求，代码是保证。
PROMPT = """你是 AV 工程公司（LED 显示屏、投影融合墙）的读图助手。看这张图片，只做两件事：判断它是什么；读出图上**写着**的信息。严格按 JSON 输出。

规则：
1. image_type：drawing=施工图/CAD 出图；drawing_screenshot=施工图的截图或手机拍的图纸；site_photo=现场照片（可带手写或画上去的标注）；render=效果图/概念图；screenshot=聊天、表格、网页等其他截图；unrelated=与屏幕或投影无关。
2. 数字只能来自图上看得见的标注或文字，原样抄进 text（例如 "2400m m"、"5760"、"FFL+900"、"APPROX. 12m"），不要换算单位，不要补单位。看不见就 text 留空 ""、confidence 0。不许编造。
3. 如果某个值是按比例推算的（例如按门高推屏离地高度），estimated=true，text 写推算出的数并带单位，source 写清按什么推算。效果图没有标注时，宽和高必须留空。
4. width=屏宽（或投影墙宽），height=屏高（或投影墙高），mount_height=屏底离地高度，control_distance=到控制室距离，power_distance=到配电箱/强电井距离，viewing_distance=观众最近观看距离，pitch=图上写的点间距或型号（如 "P1.86"）。
5. shape：flat 平面、concave 内凹弧、convex 外凸弧、corner 转角、irregular 异形。mount：recessed 嵌墙、wall 挂墙、floor 落地、hanging 吊装、truss 桁架。
6. intent_guess：site=要施工的现场；ref=客户想要类似效果的参考；other=只是资料。
7. source 用中文一句话说明依据，例如「读自图上手写标注 2400m m」「看图判断：屏面向内弯」。space、description、intent_reason 用中文。
8. confidence 取 0 到 1。other_text 列出图上其他可能有用的文字（如 "DB AT CORRIDOR"）。
9. 图上同一条标注只能填进一个字段：一个数字已经当作屏宽或屏高，就不要再填到离地高度、距离等其他字段（那些字段留空）。"""

# 读数 → 本平台的字段（宽高是通用字段名，投影方案在 workspace 里按业务线别名换成墙宽墙高）
FIELD_OF = {"width": "width_mm", "height": "height_mm", "pitch": "pixel_pitch_mm",
            "viewing_distance": "nearest_viewing_m", "control_distance": "signal_run_m"}
# 只显示、不进字段（本平台还没有这些输入）
INFO_ONLY = {"mount_height": "mm", "power_distance": "m"}
RANGE = {"width_mm": (200, 50_000), "height_mm": (200, 50_000), "pixel_pitch_mm": (0.5, 20),
         "nearest_viewing_m": (0.3, 200), "signal_run_m": (0.5, 500), "mount_height": (0, 30_000), "power_distance": (0.5, 500)}
MOUNT = {"recessed": "embedded", "wall": "wall", "floor": "floor", "hanging": "hanging"}


class VisionError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


# ---------- 设置（设置页 · 视觉模型） ----------

def is_local_url(url: str) -> bool:
    """只许本机或公司内网地址：别的地址会把图片送出内网。"""
    try:
        u = urlparse(url)
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    if u.hostname == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(u.hostname)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def get_settings(db: Session) -> dict:
    from .models import AppSetting
    row = db.scalar(select(AppSetting).where(AppSetting.key == KEY))
    return DEFAULTS | ((row.value if row else {}) or {})


def check(body: dict, current: dict) -> dict:
    s = current | {k: v for k, v in body.items() if k in DEFAULTS and v is not None}
    s["model"], s["url"] = str(s["model"]).strip(), str(s["url"]).strip().rstrip("/")
    if not re.fullmatch(r"[\w.\-/:]{1,100}", s["model"]):
        raise ValueError(tr("模型名只能有字母、数字和 . - / : _", "Model name: letters, digits and . - / : _ only"))
    if not is_local_url(s["url"]):
        raise ValueError(tr("服务地址只能是本机（127.0.0.1）或公司内网地址，图片不能出内网",
                            "The service must be on this server (127.0.0.1) or the company network; pictures may not leave it"))
    if not 30 <= int(s["timeout_s"]) <= 900:
        raise ValueError(tr("超时要在 30–900 秒之间", "Timeout must be 30–900 s"))
    if not 0 <= int(s["keep_alive_min"]) <= 720:
        raise ValueError(tr("空闲卸载要在 0–720 分钟之间", "Unload after idle must be 0–720 min"))
    s["timeout_s"], s["keep_alive_min"], s["enabled"] = int(s["timeout_s"]), int(s["keep_alive_min"]), bool(s["enabled"])
    return s


def save_settings(db: Session, s: dict, user_id: int) -> None:
    from .models import AppSetting, utcnow
    row = db.scalar(select(AppSetting).where(AppSetting.key == KEY))
    if row is None:
        row = AppSetting(key=KEY)
        db.add(row)
    row.value, row.updated_by, row.updated_at = s, user_id, utcnow()
    db.commit()


# ---------- Ollama ----------

def _http(s: dict, path: str, body: dict | None, timeout: float) -> dict:
    req = urllib.request.Request(s["url"] + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 地址已限定本机 / 内网
        return json.loads(r.read().decode("utf-8"))


def _same(a: str, b: str) -> bool:
    return a == b or a == f"{b}:latest" or f"{a}:latest" == b


def ready(s: dict) -> tuple[bool, str, str]:
    """几秒内知道能不能用：服务在不在、模型装了没有。(能用, 原因代码, 技术细节)"""
    if not s["enabled"]:
        return False, "vision_off", "disabled in settings"
    if not is_local_url(s["url"]):
        return False, "vision_off", f"{s['url']} is not local"
    try:
        tags = _http(s, "/api/tags", None, 3)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return False, "vision_down", f"{s['url']}: {e}"
    names = [m.get("name", "") for m in tags.get("models") or []]
    if not any(_same(n, s["model"]) for n in names):
        return False, "model_missing", f"{s['model']} not in {names}"
    return True, "", ""


def _image_b64(path) -> str:
    from PIL import Image, ImageOps

    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:
        pass
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        scale = MAX_SIDE_PX / max(img.size)
        if scale < 1:
            img = img.resize((int(img.width * scale), int(img.height * scale)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode()


def chat(s: dict, image_b64: str) -> dict:
    """一张图过一次模型（不流式，后台线程里等）。测试里替换掉这个函数。"""
    body = {"model": s["model"], "stream": False, "format": SCHEMA, "keep_alive": f"{s['keep_alive_min']}m",
            "options": {"temperature": 0, "num_predict": 1500},
            "messages": [{"role": "user", "content": PROMPT, "images": [image_b64]}]}
    try:
        out = _http(s, "/api/chat", body, s["timeout_s"])
    except TimeoutError as e:
        raise VisionError("vision_timeout", f"> {s['timeout_s']} s") from e
    except urllib.error.HTTPError as e:
        raise VisionError("model_missing" if e.code == 404 else "vision_failed", f"HTTP {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        raise VisionError("vision_failed", str(e)) from e
    content = (out.get("message") or {}).get("content") or ""
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.S)
        try:
            return json.loads(m[0]) if m else {}
        except json.JSONDecodeError:
            pass
    raise VisionError("bad_output", content[:300])


# ---------- 确定性的部分 ----------

def parse_length(text: str, want: str) -> float | None:
    """图上写的长度 → mm 或 m。认 "2400m m"、"2,400"、"2.4m"、"240cm"、"FFL+900"、"约12米"。
    没写单位时：长度类大数按 mm、小数按 m；距离类反过来。"""
    if not text:
        return None
    s = re.sub(r"[，,](?=\d{3}(?!\d))", "", text)
    s = re.sub(r"m\s+m\b", "mm", s, flags=re.I)
    s = s.replace("毫米", "mm").replace("厘米", "cm").replace("公尺", "m").replace("米", "m")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(mm|cm|m)?(?![a-z])", s, re.I)
    if not m:
        return None
    n, unit = float(m[1]), (m[2] or "").lower()
    if unit == "mm":
        mm = n
    elif unit == "cm":
        mm = n * 10
    elif unit == "m":
        mm = n * 1000
    else:
        mm = (n * 1000 if n < 100 else n) if want == "mm" else (n if n > 200 else n * 1000)
    return round(mm) if want == "mm" else round(mm / 1000, 2)


def parse_pitch(text: str) -> float | None:
    if not text:
        return None
    m = re.search(r"P\s*(\d+(?:\.\d+)?)", text, re.I) or re.search(r"(\d+(?:\.\d+)?)\s*mm", text, re.I) \
        or re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", text)
    return float(m[1]) if m else None


def _num(x) -> float:
    return x if isinstance(x, (int, float)) and x == x else 0.0


def _clean(v):
    return int(v) if isinstance(v, float) and v.is_integer() else v


def level(conf: float) -> str:
    """数值置信度 → 本平台的等级；视觉模型从不给 high，都要逐项确认。"""
    return "medium" if conf >= 0.5 else "low"


def normalise(raw: dict) -> dict:
    """模型原始输出 → 判读结果。读数里的数字都在这里解析、查范围、封顶；同一个数不进两个字段。"""
    raw = raw if isinstance(raw, dict) else {}
    kind = raw.get("image_type") if raw.get("image_type") in KINDS else None
    out = {
        "kind": kind, "kind_confidence": round(min(_num(raw.get("image_type_confidence")), C_GRADE_CAP), 2),
        "environment": raw.get("environment") if raw.get("environment") in ("indoor", "outdoor") else None,
        "space": str(raw.get("space") or "")[:200], "description": str(raw.get("description") or "")[:300],
        "intent_guess": raw.get("intent_guess") if raw.get("intent_guess") in INTENTS else None,
        "intent_reason": str(raw.get("intent_reason") or "")[:200],
        "shape": raw.get("shape") if raw.get("shape") in ("flat", "concave", "convex", "corner", "irregular") else None,
        "mount": raw.get("mount") if raw.get("mount") in MOUNT or raw.get("mount") == "truss" else None,
        "mount_source": str(raw.get("mount_source") or "")[:200],
        "other_text": [str(t)[:80] for t in (raw.get("other_text") or []) if str(t).strip()][:10],
        "readings": [], "info": [], "dropped": [],
    }
    used: set[str] = set()
    for key in READINGS:
        r = raw.get(key) if isinstance(raw.get(key), dict) else {}
        text = str(r.get("text") or "").strip()[:60]
        if not text:
            continue
        estimated = bool(r.get("estimated"))
        conf = min(_num(r.get("confidence")), ESTIMATE_CAP if estimated else C_GRADE_CAP)
        field = FIELD_OF.get(key) or key
        if key == "pitch":
            value = parse_pitch(text)
        else:
            want = "mm" if key in ("width", "height", "mount_height") else "m"
            value = parse_length(text, want)
        lo, hi = RANGE[field]
        if value is None or not lo <= value <= hi:
            out["dropped"].append({"key": key, "raw": text, "why": "range"})
            continue
        if key in ("width", "height"):
            used.add(re.sub(r"\D", "", text))
        elif re.sub(r"\D", "", text) in used:  # 规则 9：屏宽 / 屏高用过的数不再进别的字段
            out["dropped"].append({"key": key, "raw": text, "why": "reused"})
            continue
        item = {"key": key, "value": _clean(value), "confidence": round(conf, 2), "raw": text,
                "source": str(r.get("source") or "")[:120], "estimated": estimated}
        if key in INFO_ONLY:
            out["info"].append(item | {"unit": INFO_ONLY[key]})
        else:
            out["readings"].append(item | {"field": field})
    return out


def fields_of(judged: dict) -> list[dict]:
    """判读结果 → 候选字段（和 OCR 读到的同样进确认关）。"""
    out = []
    for r in judged["readings"]:
        out.append({"field": r["field"], "value": r["value"], "confidence": level(r["confidence"]),
                    "snippet": r["raw"], "location": "视觉模型" + (f" · {r['source']}" if r["source"] else "")})
    if judged.get("environment"):
        out.append({"field": "environment", "value": judged["environment"], "confidence": "low", "snippet": "",
                    "location": "视觉模型 · 看图判断"})
    if judged.get("mount") in MOUNT:
        out.append({"field": "installation", "value": MOUNT[judged["mount"]], "confidence": "low", "snippet": "",
                    "location": "视觉模型" + (f" · {judged['mount_source']}" if judged["mount_source"] else " · 看图判断")})
    return out


def judge(path, s: dict) -> dict:
    """一张图：能用视觉模型就判读；用不上就返回原因（照旧走 OCR）。"""
    ok, code, detail = ready(s)
    if not ok:
        return {"engine": "ocr", "fallback": code, "detail": detail}
    t0 = time.monotonic()
    try:
        raw = chat(s, _image_b64(path))
    except VisionError as e:
        return {"engine": "ocr", "fallback": e.code, "detail": str(e)}
    return {"engine": "vision", "model": s["model"], "seconds": round(time.monotonic() - t0), "fallback": None,
            **normalise(raw)}


def status(s: dict) -> dict:
    """设置页「检测」：服务、模型、许可、是否在 CPU 上跑。"""
    out = {"settings": s, "local": is_local_url(s["url"]), "service": False, "version": "", "installed": False,
           "size_gb": None, "params": "", "error": ""}
    if not out["local"]:
        out["error"] = "not local"
        return out
    try:
        out["version"] = _http(s, "/api/version", None, 3).get("version", "")
        out["service"] = True
        m = next((m for m in _http(s, "/api/tags", None, 3).get("models") or [] if _same(m.get("name", ""), s["model"])), None)
        if m:
            out["installed"], out["size_gb"] = True, round(m.get("size", 0) / 1e9, 1)
            out["params"] = (_http(s, "/api/show", {"model": s["model"]}, 5).get("details") or {}).get("parameter_size", "")
    except (urllib.error.URLError, OSError, ValueError) as e:
        out["error"] = str(e)
    return out
