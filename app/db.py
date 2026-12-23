"""数据表和数据库连接。

默认用 SQLite，数据都在 data/eval.db 一个文件里。换 PostgreSQL 的办法见 README 最后一段。
"""

import json
from datetime import UTC, date, datetime

from sqlalchemy import JSON, Date, ForeignKey, String, Text, UniqueConstraint, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from .config import settings


def now() -> datetime:
    """数据库里统一存 UTC 时间，显示时再换成本地时间。"""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("source", "username"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20))  # local 本地 / ad 域账号 / feishu 飞书
    username: Mapped[str] = mapped_column(String(128))  # 飞书用户这里存 open_id
    name: Mapped[str] = mapped_column(String(128))
    email: Mapped[str] = mapped_column(String(255), default="")
    department: Mapped[str] = mapped_column(String(255), default="")
    password_hash: Mapped[str] = mapped_column(String(255), default="")  # 只有本地账号有
    is_admin: Mapped[bool] = mapped_column(default=False)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    last_login_at: Mapped[datetime | None]


class Dataset(Base):
    """评测集。样本（items）可以随时改，存成版本（versions）后就固定不变。"""

    __tablename__ = "datasets"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    product: Mapped[str] = mapped_column(String(200), index=True)
    kind: Mapped[str] = mapped_column(String(50))
    description: Mapped[str] = mapped_column(Text, default="")
    columns: Mapped[list] = mapped_column(JSON, default=list)
    item_count: Mapped[int] = mapped_column(default=0)
    version: Mapped[int] = mapped_column(default=0)  # 最新版本号，0 表示还没存过版本
    dirty: Mapped[bool] = mapped_column(default=False)  # 存版本之后又改过数据
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)

    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id], lazy="joined")
    updated_by: Mapped[User] = relationship(foreign_keys=[updated_by_id], lazy="joined")
    versions: Mapped[list["DatasetVersion"]] = relationship(
        order_by="DatasetVersion.number.desc()", cascade="all, delete-orphan", passive_deletes=True
    )


class DatasetItem(Base):
    __tablename__ = "dataset_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    position: Mapped[int]
    data: Mapped[dict] = mapped_column(JSON)
    search: Mapped[str] = mapped_column(Text, default="")  # 各列内容拼在一起，搜索用


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (UniqueConstraint("dataset_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    number: Mapped[int]
    note: Mapped[str] = mapped_column(String(500), default="")
    columns: Mapped[list] = mapped_column(JSON)
    items: Mapped[list] = mapped_column(JSON, deferred=True)  # 整份数据，用到时才读
    item_count: Mapped[int]
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=now)

    created_by: Mapped[User] = relationship(lazy="joined")


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    product: Mapped[str] = mapped_column(String(200), index=True)
    product_version: Mapped[str] = mapped_column(String(100), default="")
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id", ondelete="SET NULL"), index=True)
    dataset_label: Mapped[str] = mapped_column(String(250), default="")  # 评测集删掉后仍能看到当时用的是哪个
    conclusion: Mapped[str] = mapped_column(String(20), default="none")
    eval_date: Mapped[date | None] = mapped_column(Date)
    summary: Mapped[str] = mapped_column(Text, default="")
    via: Mapped[str] = mapped_column(String(150), default="页面")  # 页面上传，还是通过哪个接口令牌上传
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=now)

    created_by: Mapped[User] = relationship(lazy="joined")
    files: Mapped[list["ReportFile"]] = relationship(
        order_by="ReportFile.id", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )


class ReportFile(Base):
    __tablename__ = "report_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(String(255))  # 相对 data/files 的路径
    size: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=now)


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(20))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=now)
    last_used_at: Mapped[datetime | None]

    created_by: Mapped[User] = relationship(lazy="joined")


engine = create_engine(
    settings.database_url or f"sqlite:///{settings.data_dir / 'eval.db'}",
    json_serializer=lambda value: json.dumps(value, ensure_ascii=False),
    pool_pre_ping=True,
)

if engine.dialect.name == "sqlite":

    @event.listens_for(engine, "connect")
    def _sqlite_pragma(conn, _record):
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")


def init_db() -> None:
    """建表。以后给上面的类加了新字段，启动时会自动补到已有的表里，不用手写迁移。"""
    settings.files_dir.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine)
    quote = engine.dialect.identifier_preparer.quote
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {column["name"] for column in inspect(conn).get_columns(table.name)}
            for column in table.columns:
                if column.name not in existing:
                    kind = column.type.compile(engine.dialect)
                    conn.execute(text(f"ALTER TABLE {quote(table.name)} ADD COLUMN {quote(column.name)} {kind}"))


def get_db():
    with Session(engine, expire_on_commit=False) as db:
        yield db
