import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .extract.jobs import read_files
from .extract.run import method_label
from . import lines
from .i18n import LANGS, stored, tr
from .models import ExtractedField, Project, Proposal, Revision, SourceFile, User, utcnow
from .storage import original_name, safe_name, save_original

router = APIRouter()
COOKIE = "avp_user"


def get_db(request: Request):
    with request.app.state.Session() as db:
        yield db


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    uid = request.cookies.get(COOKIE)
    return db.get(User, int(uid)) if uid and uid.isdigit() else None


def require_user(user: User | None = Depends(current_user)) -> User:
    if user is None:
        raise HTTPException(401, tr("请先选择名字登录", "Please choose your name first"))
    return user


def iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=timezone.utc).isoformat() if dt else None


def user_out(u: User) -> dict:
    return {"id": u.id, "name": u.name, "role": u.role, "lang": u.lang}


def file_out(f: SourceFile) -> dict:
    return {
        "id": f.id, "filename": f.filename, "file_type": f.file_type, "grade": f.grade,
        "size": f.size, "sha256": f.sha256, "uploaded_by": f.uploader.name, "uploaded_at": iso(f.uploaded_at),
        "read_status": f.read_status, "read_method": method_label(f.read_method),
        "read_note": stored(f.read_note), "fields_found": len(f.extracted),
        # CR-14：视觉模型判读（技术细节只在设置页「检测」里看，这里不给）
        "vision": {k: v for k, v in f.vision.items() if k != "detail"} if f.vision else None, "intent": f.intent,
        "removed_at": iso(f.removed_at), "removed_by": f.remover.name if f.remover else None,
    }


def proposal_out(p: Proposal) -> dict:
    rev = p.revisions[-1]
    return {
        "id": p.id, "name": p.name, "business_line": p.business_line, "mode": p.mode,
        "rev_no": rev.rev_no, "status": rev.status, "author": rev.author.name, "created_at": iso(p.created_at),
        "reached": p.reached, "line": lines.get(p.business_line).out(),
    }


def project_out(p: Project) -> dict:
    return {
        "id": p.id, "name": p.name, "client": p.client, "project_no": p.project_no,
        "location": p.location, "delivery": p.delivery, "notes": p.notes, "owner": user_out(p.owner),
        "created_at": iso(p.created_at),
        "files": [file_out(f) for f in p.files],
        "removed_files": [file_out(f) for f in p.removed_files],
        "proposals": [proposal_out(x) for x in p.proposals],
    }


def get_project(db: Session, project_id: int) -> Project:
    p = db.get(Project, project_id)
    if p is None:
        raise HTTPException(404, tr("项目不存在", "Project not found"))
    return p


def _check_line(code: str) -> str:
    if not lines.valid(code):
        raise ValueError(tr(f"没有这条业务线：{code}", f"Unknown business line: {code}"))
    return code


class Stripped(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def _strip(cls, v):
        return v.strip() if isinstance(v, str) else v


# ---- 轻账号 ----

class UserIn(Stripped):
    name: str = Field(min_length=1, max_length=80)
    role: str = Field("", max_length=40)


class SessionIn(BaseModel):
    user_id: int


@router.get("/capabilities")
def capabilities(request: Request):
    """服务器上装了哪些可选组件（界面据此决定按钮能不能点）。"""
    from .drawing_export import oda_available
    return {"dwg": oda_available(request.app.state.oda)}


@router.get("/lines")
def list_lines():
    """注册的业务线（CR-21）：界面的业务线列表、名称、功能开关都从这里读。"""
    return [lines.get(c).out() for c in lines.codes()]


@router.get("/users")
def list_users(db: Session = Depends(get_db)):
    return [user_out(u) for u in db.scalars(select(User).order_by(User.name))]


@router.post("/users", status_code=201)
def add_user(body: UserIn, db: Session = Depends(get_db)):
    u = User(name=body.name, role=body.role)
    db.add(u)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, tr("这个名字已经存在", "This name already exists"))
    return user_out(u)


@router.get("/session")
def get_session(user: User | None = Depends(current_user)):
    return user_out(user) if user else None


@router.post("/session")
def login(body: SessionIn, response: Response, db: Session = Depends(get_db)):
    u = db.get(User, body.user_id)
    if u is None:
        raise HTTPException(404, tr("名字不存在", "Name not found"))
    response.set_cookie(COOKIE, str(u.id), httponly=True, samesite="lax", max_age=180 * 24 * 3600)
    return user_out(u)


class LangIn(BaseModel):
    lang: Literal[LANGS]


@router.put("/session/lang")
def set_lang(body: LangIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """界面语言按用户保存：换页、刷新、下次登录都保持。"""
    user.lang = body.lang
    db.commit()
    return user_out(user)


@router.delete("/session", status_code=204)
def logout(response: Response):
    response.delete_cookie(COOKIE)


# ---- 项目 ----

class ProjectIn(Stripped):
    name: str = Field(min_length=1, max_length=200)
    client: str = Field(min_length=1, max_length=200)
    project_no: str | None = Field(None, max_length=40)
    location: str = Field("", max_length=200)
    delivery: str = Field("", max_length=40)
    notes: str = ""
    owner_id: int | None = None
    # CR-9 · 01 立项询价：建项时一起建第一个方案（选业务线），绑定当时最新的规则 / 产品库 / 模板版本
    business_line: str | None = None

    @field_validator("business_line")
    @classmethod
    def _line(cls, v):
        return _check_line(v) if v is not None else v


class ProjectPatch(Stripped):
    name: str | None = Field(None, min_length=1, max_length=200)
    client: str | None = Field(None, min_length=1, max_length=200)
    project_no: str | None = Field(None, max_length=40)
    location: str | None = Field(None, max_length=200)
    delivery: str | None = Field(None, max_length=40)
    notes: str | None = None
    owner_id: int | None = None


def check_owner(db: Session, owner_id: int) -> None:
    if db.get(User, owner_id) is None:
        raise HTTPException(422, tr("负责人不存在", "Owner not found"))


@router.get("/projects")
def list_projects(db: Session = Depends(get_db)):
    rows = db.scalars(select(Project).order_by(Project.id.desc()))
    return [{k: v for k, v in project_out(p).items() if k != "files"} | {"file_count": len(p.files)} for p in rows]


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    owner_id = body.owner_id or user.id
    check_owner(db, owner_id)
    p = Project(**body.model_dump(exclude={"project_no", "owner_id", "business_line"}), project_no=body.project_no or None,
                owner_id=owner_id, created_by=user.id)
    db.add(p)
    if body.business_line:
        db.flush()
        new_proposal(db, p, body.business_line, None, user)
    db.commit()
    db.refresh(p)
    return project_out(p)


@router.get("/projects/{project_id}")
def read_project(project_id: int, db: Session = Depends(get_db)):
    return project_out(get_project(db, project_id))


@router.patch("/projects/{project_id}")
def update_project(project_id: int, body: ProjectPatch, _: User = Depends(require_user), db: Session = Depends(get_db)):
    p = get_project(db, project_id)
    changes = body.model_dump(exclude_unset=True)
    if "owner_id" in changes:
        if changes["owner_id"] is None:
            raise HTTPException(422, tr("负责人不能为空", "Owner is required"))
        check_owner(db, changes["owner_id"])
    for key in ("name", "client"):
        if key in changes and changes[key] is None:
            raise HTTPException(422, tr(f"{key} 不能为空", f"{key} is required"))
    if "project_no" in changes:
        changes["project_no"] = changes["project_no"] or None  # 清空 = 未关联
    for key, value in changes.items():
        setattr(p, key, value)
    db.commit()
    return project_out(p)


# ---- 原件 ----

@router.post("/projects/{project_id}/files", status_code=201)
def upload_files(project_id: int, files: list[UploadFile], request: Request, background: BackgroundTasks,
                 user: User = Depends(require_user), db: Session = Depends(get_db)):
    p = get_project(db, project_id)
    root = request.app.state.data_dir
    created = []
    for up in files:
        name = original_name(up.filename)
        # 每个文件一个新目录：同名文件再传也是新的一份，原件不动
        rel = f"files/{p.id}/{uuid.uuid4().hex}/{safe_name(name)}"
        sha, size = save_original(root, rel, up.file)
        ext = name.rpartition(".")[2].lower() if "." in name else ""
        f = SourceFile(project_id=p.id, filename=name, file_type=ext[:20], stored_path=rel,
                       sha256=sha, size=size, uploaded_by=user.id, read_status="reading")
        db.add(f)
        created.append(f)
    db.commit()
    background.add_task(read_files, request.app.state, [f.id for f in created])  # 上传完成 → 提取中
    return [file_out(f) for f in created]


@router.post("/projects/{project_id}/read")
def reread_files(project_id: int, request: Request, background: BackgroundTasks,
                 _: User = Depends(require_user), db: Session = Depends(get_db)):
    """重新读取项目里的全部文件（例如装好 ODA 转换器之后）。原件不动，只替换读取结果和截图副本。"""
    p = get_project(db, project_id)
    for f in p.files:
        f.read_status = "reading"
    db.commit()
    background.add_task(read_files, request.app.state, [f.id for f in p.files])
    return [file_out(f) for f in p.files]


@router.get("/extracted/{field_id}/crop")
def extracted_crop(field_id: int, request: Request, db: Session = Depends(get_db)):
    x = db.get(ExtractedField, field_id)
    if x is None or not x.crop_path:
        raise HTTPException(404, tr("没有原文截图", "No crop of the source"))
    return FileResponse(request.app.state.data_dir / x.crop_path)


def _source(db: Session, file_id: int) -> SourceFile:
    f = db.get(SourceFile, file_id)
    if f is None:
        raise HTTPException(404, tr("文件不存在", "File not found"))
    return f


@router.delete("/files/{file_id}")
def remove_file(file_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """从项目里移除一个原件：不再列出、不再给候选值。磁盘上的原件不删，可以恢复；已确认的输入值不变。"""
    f = _source(db, file_id)
    if f.removed_at is None:
        f.removed_at, f.removed_by = utcnow(), user.id
        db.commit()
    return project_out(db.get(Project, f.project_id))


@router.post("/files/{file_id}/restore")
def restore_file(file_id: int, _: User = Depends(require_user), db: Session = Depends(get_db)):
    f = _source(db, file_id)
    f.removed_at, f.removed_by = None, None
    db.commit()
    return project_out(db.get(Project, f.project_id))


@router.get("/files/{file_id}")
def download_file(file_id: int, request: Request, db: Session = Depends(get_db)):
    f = db.get(SourceFile, file_id)
    if f is None:
        raise HTTPException(404, tr("文件不存在", "File not found"))
    return FileResponse(request.app.state.data_dir / f.stored_path, filename=f.filename)


class IntentIn(BaseModel):
    intent: Literal["site", "ref", "other"] | None


@router.put("/files/{file_id}/intent")
def set_intent(file_id: int, body: IntentIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """CR-14：这张图的用途（AI 先猜，人确认）。参考效果的图尺寸不进候选值；只是资料的图整张不进方案。"""
    f = db.get(SourceFile, file_id)
    if f is None:
        raise HTTPException(404, tr("文件不存在", "File not found"))
    f.intent = body.intent
    db.commit()
    return file_out(f)


# ---- Proposal 与 Rev ----

class ProposalIn(Stripped):
    name: str | None = Field(None, max_length=200)  # 空 = LED-1、PJ-2 …
    business_line: str

    @field_validator("business_line")
    @classmethod
    def _line(cls, v):
        return _check_line(v)


def new_proposal(db: Session, project: Project, line: str, name: str | None, user: User) -> Proposal:
    """新方案从 v1 草稿开始（CR-9：保存为正式版本才算 v1），绑定当时最新的规则、产品库、模板版本。"""
    from .workspace import bind_latest
    if not name:
        n = sum(1 for x in project.proposals if x.business_line == line) + 1
        name = f"{line}-{n}"
    prop = Proposal(project_id=project.id, name=name, business_line=line, created_by=user.id,
                    reached=1, updated_at=utcnow(), editor=user)
    prop.revisions.append(Revision(rev_no=1, author_id=user.id, **bind_latest(db, line)))
    db.add(prop)
    return prop


@router.post("/projects/{project_id}/proposals", status_code=201)
def create_proposal(project_id: int, body: ProposalIn, user: User = Depends(require_user),
                    db: Session = Depends(get_db)):
    prop = new_proposal(db, get_project(db, project_id), body.business_line, body.name, user)
    db.commit()
    return proposal_out(prop)
