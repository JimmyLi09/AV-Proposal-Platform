import re
import threading
from pathlib import Path

import yaml
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker

from . import annotate, api, flow, i18n, import3000, recognition, requirement_form, review, server_import, settings, unread, workspace
from .db import make_engine, migrate
from .knowledge import api as knowledge_api
from .knowledge import cases as knowledge_cases
from .knowledge import samples as knowledge_samples
from .knowledge.scan import ensure_folders
from .products import api as products_api
from .rules import api as rules_api
from .templates import api as templates_api

ROOT = Path(__file__).resolve().parent.parent
WEB_DIST = ROOT / "web" / "dist"


def load_config() -> dict:
    """deploy.yaml 是默认值；服务器自己的设置写在 deploy.local.yaml（不进 git，更新代码时不会被覆盖）。"""
    folder = Path(__file__).parent / "config"
    cfg = yaml.safe_load((folder / "deploy.yaml").read_text(encoding="utf-8"))
    local = folder / "deploy.local.yaml"
    if local.exists():
        cfg |= yaml.safe_load(local.read_text(encoding="utf-8")) or {}
    return cfg


def create_app(data_dir: Path | None = None) -> FastAPI:
    cfg = load_config()
    data_dir = Path(data_dir or ROOT / cfg["data_dir"]).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    engine = make_engine(data_dir / "avp.db")
    migrate(engine)

    app = FastAPI(title="AV Proposal Platform")

    @app.middleware("http")
    async def language(request: Request, call_next):
        """界面语言（CR-4）：浏览器每个请求都带 X-Lang。"""
        with i18n.use(request.headers.get("x-lang")):
            return await call_next(request)

    app.state.data_dir = data_dir
    app.state.oda = cfg.get("oda_converter") or None
    app.state.deck_template = Path(cfg["deck_template"]) if cfg.get("deck_template") else None
    app.state.kb_dir = Path(cfg.get("knowledge_dir") or data_dir / "knowledge").resolve()
    # 服务器上的项目文件夹（例：D:\LED Projects），01 立项可以从这里导入文件；留空 = 不用
    app.state.import_dir = Path(cfg["project_import_dir"]).resolve() if cfg.get("project_import_dir") else None
    app.state.kb_lock, app.state.kb_progress = threading.Lock(), None
    # 设置页（服务器与存储、立即备份）
    app.state.port = cfg.get("port")
    app.state.project_platform = cfg.get("project_platform_url") or ""
    # 3000 的数据目录（有 audax.db 和 av-files 的那个），一次性迁入 AV 记录用；留空 = 在设置页里填
    app.state.pm3000_dir = cfg.get("project_platform_data_dir") or ""
    app.state.backup_dir = Path(cfg.get("backup_dir") or data_dir / "backups").resolve()
    app.state.backup_lock, app.state.backup_progress = threading.Lock(), None
    version = Path(__file__).parent / "VERSION"  # 安装包构建时写入；源码运行没有
    app.state.version = version.read_text(encoding="utf-8").strip() if version.exists() else None
    scan_at = str(cfg.get("knowledge_scan_at") or "")
    app.state.kb_scan_at = scan_at if re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", scan_at) else "02:00"
    try:
        ensure_folders(app.state.kb_dir)
    except OSError:  # 文件夹建不了（例如盘符不存在）：资料库页会显示文件夹不存在，其它功能照常
        pass
    app.state.Session = sessionmaker(engine, expire_on_commit=False)
    with app.state.Session() as db:
        for module in (rules_api, products_api, templates_api, recognition):
            module.ensure_seed(db)
        knowledge_samples.on_release(db, app.state)  # CR-19：新版本第一次启动 → 读图样本重跑
    for module in (api, rules_api, products_api, templates_api, workspace, review, annotate, flow, knowledge_api, knowledge_cases, knowledge_samples, settings,
                   server_import, requirement_form, unread, recognition, import3000):
        app.include_router(module.router, prefix="/api")
    if WEB_DIST.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    return app
