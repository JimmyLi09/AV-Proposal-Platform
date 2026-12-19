"""数据对象（方案「数据对象、Rev 锁定与状态流转」）。第 1 步只建项目、原件、Proposal 与 Rev 骨架。"""
from datetime import datetime, timezone

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    # SQLite 不存时区，一律存 UTC
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


def mapped_name(name: str, type_: str, _parent) -> bool:
    """结构比对时跳过资料库的全文索引（FTS5 虚拟表和它自带的几张表，迁移 0011 用 SQL 建，没有对应的模型）。"""
    return not (type_ == "table" and name.startswith("kb_fts"))


class User(Base):
    """轻账号：只选名字，无密码无权限；用来记录谁做了什么。"""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    role: Mapped[str] = mapped_column(String(40), default="")  # Sales / PM / 工程，只是标签
    lang: Mapped[str] = mapped_column(String(2), default="zh", server_default="zh")  # 界面语言（CR-4），zh / en
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    client: Mapped[str] = mapped_column(String(200))
    project_no: Mapped[str | None] = mapped_column(String(40))  # Project Platform 编号，可后补
    location: Mapped[str] = mapped_column(String(200), default="")
    delivery: Mapped[str] = mapped_column(String(40), default="", server_default="")  # 期望交付（CR-9，01 立项询价）
    notes: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    owner: Mapped[User] = relationship(foreign_keys=[owner_id])
    # 只算没移除的原件；移除的文件仍在磁盘上，见 removed_files
    files: Mapped[list["SourceFile"]] = relationship(
        primaryjoin="and_(Project.id == SourceFile.project_id, SourceFile.removed_at.is_(None))",
        order_by="SourceFile.id", viewonly=True)
    removed_files: Mapped[list["SourceFile"]] = relationship(
        primaryjoin="and_(Project.id == SourceFile.project_id, SourceFile.removed_at.is_not(None))",
        order_by="SourceFile.id", viewonly=True)
    proposals: Mapped[list["Proposal"]] = relationship(order_by="Proposal.id")


class SourceFile(Base):
    """原件：只读，永不覆盖。可以「移除」：只是从项目里拿掉（记录谁、何时），磁盘上的原件不删，可以恢复。"""
    __tablename__ = "source_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    filename: Mapped[str] = mapped_column(String(255))  # 上传时的原文件名
    file_type: Mapped[str] = mapped_column(String(20))  # 扩展名，如 pdf / xlsx / jpg
    grade: Mapped[str | None] = mapped_column(String(1))  # A / B / C，读取文件时（第 4 步）判定
    stored_path: Mapped[str] = mapped_column(String(500), unique=True)  # 相对资料目录
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int]
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(default=utcnow)
    # 第 4 步：服务器读取结果（读取方式见 app/extract/run.py）
    read_status: Mapped[str | None] = mapped_column(String(10))  # reading / read / attached / failed
    read_method: Mapped[str | None] = mapped_column(String(20))
    read_note: Mapped[str | None] = mapped_column(Text)
    read_text: Mapped[str | None] = mapped_column(Text)  # 读到的文字（前 2000 字），供核对
    read_at: Mapped[datetime | None]
    # CR-14：图片智能判读（视觉模型的结果：这是什么图、读到什么、用了哪个引擎；没用上时记原因）
    vision: Mapped[dict | None] = mapped_column(JSON)
    # 这张图的用途，人确认的（site 要施工的现场 / ref 参考效果，尺寸不用 / other 只是资料，不进方案）；空 = 还没确认
    intent: Mapped[str | None] = mapped_column(String(10))
    removed_at: Mapped[datetime | None]
    removed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    uploader: Mapped[User] = relationship(foreign_keys=[uploaded_by])
    remover: Mapped[User | None] = relationship(foreign_keys=[removed_by])
    extracted: Mapped[list["ExtractedField"]] = relationship(order_by="ExtractedField.id", back_populates="source_file")


class ExtractedField(Base):
    """从文件里认出的字段（候选值）。重新读取时整份替换；方案里采用的值另存在 Rev 上。"""
    __tablename__ = "extracted_fields"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey("source_files.id"), index=True)
    field: Mapped[str] = mapped_column(String(40))
    value: Mapped[object] = mapped_column(JSON)
    confidence: Mapped[str] = mapped_column(String(6))  # high / medium / low
    page: Mapped[int | None]
    location: Mapped[str] = mapped_column(String(120), default="")  # p.2、LED!B6、图层 · 坐标
    snippet: Mapped[str] = mapped_column(Text, default="")  # 原文
    crop_path: Mapped[str | None] = mapped_column(String(300))  # 原文截图（副本），相对资料目录

    source_file: Mapped[SourceFile] = relationship(back_populates="extracted")


class Proposal(Base):
    __tablename__ = "proposals"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(String(200))  # 如 LED-1 Lobby、PJ-1 展厅投影墙
    business_line: Mapped[str] = mapped_column(String(10))  # LED / PJ
    mode: Mapped[str] = mapped_column(String(1), default="A")  # 档位：V1 只有 A Light
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # CR-9 方案流程：走到过的最远一步（0 = 01 立项 … 4 = 07 审批），点「下一步」时往前推
    reached: Mapped[int] = mapped_column(default=1, server_default="1")
    updated_at: Mapped[datetime | None]  # 最近一次改动（自动保存）的时间和人，工作台「最近更新」
    # 用户 id；不加数据库外键：SQLite 加外键要重建整张表，升级时有 Rev 引用这张表会失败
    updated_by: Mapped[int | None] = mapped_column()

    editor: Mapped[User | None] = relationship(primaryjoin="Proposal.updated_by == User.id", foreign_keys=[updated_by])
    revisions: Mapped[list["Revision"]] = relationship(order_by="Revision.rev_no")


class Revision(Base):
    __tablename__ = "revisions"
    __table_args__ = (UniqueConstraint("proposal_id", "rev_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"))
    rev_no: Mapped[int]
    status: Mapped[str] = mapped_column(String(20), default="draft")
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None]
    # 批准时锁定的 6 样：确认后的输入、规则版本、产品库版本、BOQ 快照、模板版本、生成文件（V1 不含价格）
    locked: Mapped[dict | None] = mapped_column(JSON)
    inputs: Mapped[dict | None] = mapped_column(JSON)  # 已确认输入（第 3 步先手工录入）
    cabinet_id: Mapped[str | None] = mapped_column(String(40))  # 换型号：选了推荐以外的箱体
    # 客户版 BOQ 里人改过的内容：{group, rows: {行: {title, specs, qty, reason, by, at}}, added: [手动添加的行]}
    boq_edits: Mapped[dict | None] = mapped_column(JSON)
    # 拼接与线路图里手动调整的分组：{power: {箱体编号: 回路}, data: {箱体编号: 网线}}（CR-3）
    drawing_edits: Mapped[dict | None] = mapped_column(JSON)
    # 推荐结果的手动覆盖（CR-5）：{结果名: {value, reason, by, at}}；规则结果本身不改，下游规则按手动值算
    overrides: Mapped[dict | None] = mapped_column(JSON)
    # 每个输入的来源与确认：{字段: {source: manual|file, confidence, filename, location, snippet,
    #                              extracted_id, confirmed_by, confirmed_at}}
    input_meta: Mapped[dict | None] = mapped_column(JSON)
    # 第 5 步：PDF / JPG 标注，{"文件id:页码": {marks, scale, 标注副本路径…}}（见 app/annotate.py）
    annotations: Mapped[dict | None] = mapped_column(JSON)
    # 第 6 步：审核记录 [{action: submit|approve|send_back|created, by, at, note}]
    history: Mapped[list | None] = mapped_column(JSON)
    # 方案演示稿（第 6 步）：{cover: {title, project, project_no, client, location, date}, off: [勾掉的页]}
    deck: Mapped[dict | None] = mapped_column(JSON)
    # CR-9：正式版本。空 = 草稿（自动保存都写在最新的草稿 Rev 上）；保存为正式版本后内容不再改，再改就自动开下一个草稿
    saved_at: Mapped[datetime | None]
    saved_by: Mapped[int | None] = mapped_column()  # 用户 id（不加数据库外键，同 Proposal.updated_by）
    # 05 方案配置用的输入：{inputs, input_meta}，在 04 点「下一步」或「重新带入」时从确认后的输入带过来；空 = 直接用 inputs
    pulled: Mapped[dict | None] = mapped_column(JSON)
    # 建项时绑定的规则、产品库、模板版本（CR-9）；之后库更新不影响，手动升级才换。空 = 用最新版本
    rules_id: Mapped[int | None]
    library_id: Mapped[int | None]
    template_id: Mapped[int | None]

    author: Mapped[User] = relationship(foreign_keys=[author_id])
    reviewer: Mapped[User | None] = relationship(foreign_keys=[reviewer_id])
    saver: Mapped[User | None] = relationship(primaryjoin="Revision.saved_by == User.id", foreign_keys=[saved_by])


class RuleSetVersion(Base):
    """规则集版本：每次保存整套另存一个新版本，旧版本永不修改；Rev 锁定的就是这个版本。"""
    __tablename__ = "rule_set_versions"
    __table_args__ = (UniqueConstraint("business_line", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_line: Mapped[str] = mapped_column(String(10))
    version: Mapped[str] = mapped_column(String(20))  # v1.3、v1.4 …
    content: Mapped[dict] = mapped_column(JSON)  # 输入定义、参数、规则算式
    reason: Mapped[str] = mapped_column(Text, default="")  # 修改原因
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # 初始版本为空
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    author: Mapped[User | None] = relationship()


class ProductLibraryVersion(Base):
    """产品库版本：每次保存整库另存一个新版本，旧版本永不修改。"""
    __tablename__ = "product_library_versions"
    __table_args__ = (UniqueConstraint("business_line", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_line: Mapped[str] = mapped_column(String(10))
    version: Mapped[str] = mapped_column(String(20))  # v1.0、v1.1 …
    content: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    author: Mapped[User | None] = relationship()


class TemplateVersion(Base):
    """模板版本（现在是客户版 BOQ 的默认行）：每次保存整份另存新版本，旧版本永不修改。"""
    __tablename__ = "template_versions"
    __table_args__ = (UniqueConstraint("business_line", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_line: Mapped[str] = mapped_column(String(10))
    version: Mapped[str] = mapped_column(String(20))
    content: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    author: Mapped[User | None] = relationship()


class RecognitionVersion(Base):
    """识别写法（开发清单 R2 / R3，2026-12-04）：每个字段额外认得的栏名写法，例「LED 屏宽度」→ 屏宽。
    界面可改，每次保存整份另存新版本；从确认中学到的写法要人在资料库「学到的内容」里采用后才加进来。"""
    __tablename__ = "recognition_versions"
    __table_args__ = (UniqueConstraint("business_line", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_line: Mapped[str] = mapped_column(String(10))
    version: Mapped[str] = mapped_column(String(20))
    content: Mapped[dict] = mapped_column(JSON)  # {"labels": {"width_mm": ["LED 屏宽度", ...]}}
    reason: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    author: Mapped[User | None] = relationship()


class KbFile(Base):
    """资料库里的一份文件（CR-8）：原文件在资料库文件夹里，只读不改；这里只记读取结果，文字进全文索引 kb_fts。"""
    __tablename__ = "kb_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    rel_path: Mapped[str] = mapped_column(String(500), unique=True)  # 相对资料库文件夹，用 / 分隔
    doc_type: Mapped[str] = mapped_column(String(12))  # projects / specs / drawings / boq / templates
    project_key: Mapped[str | None] = mapped_column(String(200), index=True)  # 以往项目：所在子文件夹名
    size: Mapped[int]
    mtime_ns: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    read_status: Mapped[str] = mapped_column(String(10), default="queued")  # queued / read / attached / failed
    read_method: Mapped[str | None] = mapped_column(String(20))
    read_note: Mapped[str] = mapped_column(Text, default="")
    chunks: Mapped[int] = mapped_column(default=0)
    # 读取时抽出的结构化内容：{line, fields: 认出的字段, boq: Excel 里的 BOQ 行}；规格书参数每次按最新产品库从索引文字再找
    facts: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    missing: Mapped[bool] = mapped_column(default=False)  # 文件夹里已经没有了（索引已删，记录保留）
    read_at: Mapped[datetime | None]
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class KbProject(Base):
    """以往项目（CR-8）：资料库「以往项目」下的一个子文件夹。record 是人确认过的项目记录，相似项目和回归对比只用它。"""
    __tablename__ = "kb_projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True)  # 子文件夹名
    project_no: Mapped[str | None] = mapped_column(String(40))  # 文件夹名开头的编号，如 143
    record: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))  # {line, inputs, actual}；采用「项目记录」后才有
    record_version: Mapped[int] = mapped_column(default=0)
    record_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    record_at: Mapped[datetime | None]
    # 「做完、可当标准答案」：页面上勾选，或写在「以往项目」文件夹的标准答案清单里，两者任一即可
    standard_manual: Mapped[bool] = mapped_column(default=False)
    standard_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    standard_at: Mapped[datetime | None]
    standard_list: Mapped[bool] = mapped_column(default=False)
    missing: Mapped[bool] = mapped_column(default=False)

    record_author: Mapped[User | None] = relationship(foreign_keys=[record_by])
    standard_author: Mapped[User | None] = relationship(foreign_keys=[standard_by])


class KbItem(Base):
    """学到的内容 · 待确认（CR-8）：只是建议，采用后才在目标库生成新版本；不直接改任何数量。"""
    __tablename__ = "kb_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # product / template / project / rule
    business_line: Mapped[str | None] = mapped_column(String(10))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)  # 同样的内容复扫时不重复出现
    payload: Mapped[dict] = mapped_column(JSON)
    source_file_id: Mapped[int | None] = mapped_column(ForeignKey("kb_files.id"))
    location: Mapped[str] = mapped_column(String(200), default="")
    snippet: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[str] = mapped_column(String(6))  # high / medium / low
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending / adopted / rejected
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))  # 采用后：目标库新版本、改之前的值（撤销用）
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    source_file: Mapped[KbFile | None] = relationship()
    decider: Mapped[User | None] = relationship()


class KbSetting(Base):
    """资料库设置：勾选的资料类型、上次扫描结果。"""
    __tablename__ = "kb_settings"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class AppSetting(Base):
    """界面里改的平台设置（例：CR-14 视觉模型的地址、模型名、超时）。部署配置仍在 deploy.yaml。"""
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class CaseRecord(Base):
    """历史案例（CR-16）：一块屏一条。来源 sheet = 公司统计表导入（重新导入整份替换）；platform = 方案批准后自动加（CR-20）。"""
    __tablename__ = "case_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_line: Mapped[str] = mapped_column(String(10), index=True)
    source: Mapped[str] = mapped_column(String(10))
    sheet: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str | None] = mapped_column(String(20))  # ongoing / completed / approved
    ref_no: Mapped[str | None] = mapped_column(String(60))
    year: Mapped[int | None]
    name: Mapped[str | None] = mapped_column(String(300))
    client: Mapped[str | None] = mapped_column(String(300))
    address: Mapped[str | None] = mapped_column(Text)
    width_mm: Mapped[float | None]
    height_mm: Mapped[float | None]
    sqm: Mapped[float | None]
    pitch: Mapped[float | None]
    cabinet: Mapped[str | None] = mapped_column(String(100))
    modules: Mapped[int | None]
    kw: Mapped[float | None]
    power_cable: Mapped[str | None] = mapped_column(String(100))
    data_cable: Mapped[str | None] = mapped_column(String(100))
    product: Mapped[str | None] = mapped_column(String(300))
    remarks: Mapped[str | None] = mapped_column(Text)
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey("proposals.id"))
    imported_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    imported_from: Mapped[str | None] = mapped_column(String(255))
    imported_at: Mapped[datetime] = mapped_column(default=utcnow)

    importer: Mapped[User | None] = relationship()


class ReadSample(Base):
    """读图样本（CR-19）：一张图 + 正确答案。文件是平台另存的副本（资料目录 samples/），原件不动。"""
    __tablename__ = "read_samples"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_line: Mapped[str] = mapped_column(String(10), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(20))
    stored_path: Mapped[str] = mapped_column(String(500))
    answer: Mapped[dict] = mapped_column(JSON, default=dict)  # {width_mm, height_mm, pixel_pitch_mm}
    source_file_id: Mapped[int | None] = mapped_column(ForeignKey("source_files.id"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    creator: Mapped[User | None] = relationship()


class SampleRun(Base):
    """读图样本重跑一轮的结果（CR-19）。results = {样本 id: {读法: {values}}}；summary = 每种读法每个字段认对几张。"""
    __tablename__ = "sample_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_line: Mapped[str] = mapped_column(String(10), index=True)
    trigger: Mapped[str] = mapped_column(String(20))  # manual / release / vision / wordings
    version: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(100))
    results: Mapped[dict] = mapped_column(JSON)
    summary: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    creator: Mapped[User | None] = relationship()
