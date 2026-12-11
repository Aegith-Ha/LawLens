"""PostgreSQL 테이블 정의 (원문 · 버전 · 관계의 기준 저장소).

Milvus 색인은 이 테이블과 raw 저장소에서 언제든 다시 만들 수 있어야 한다.

유효기간: 법령 버전마다 [valid_from, valid_to) 구간을 저장한다.
    valid_from = 시행일자
    valid_to   = 같은 법령의 다음 버전 시행일자 (없으면 9999-12-31, 폐지 버전은 valid_from 과 같음)
    현행 검색:  valid_from <= 오늘 < valid_to
시행예정 버전이 들어오면 직전 버전의 valid_to 가 정해지므로, 시행일이 지나면 별도 작업 없이
검색 결과가 바뀐다.
"""

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from lawlens.common.timeutil import MAX_DATE


class Base(DeclarativeBase):
    pass


class LawRow(Base):
    __tablename__ = "law"

    law_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(300), index=True)
    law_type: Mapped[str] = mapped_column(String(50))
    ministry: Mapped[str | None] = mapped_column(String(100))


class LawVersionRow(Base):
    __tablename__ = "law_version"

    version_key: Mapped[str] = mapped_column(String(48), primary_key=True)  # {MST}_{시행일자}
    mst: Mapped[str] = mapped_column(String(32), index=True)
    law_id: Mapped[str] = mapped_column(ForeignKey("law.law_id"), index=True)
    effective_date: Mapped[date]
    promulgation_date: Mapped[date | None]
    promulgation_no: Mapped[str | None] = mapped_column(String(32))
    revision_type: Mapped[str | None] = mapped_column(String(50))

    valid_from: Mapped[date] = mapped_column(index=True)
    valid_to: Mapped[date] = mapped_column(default=MAX_DATE, index=True)

    content_hash: Mapped[str] = mapped_column(String(64))  # raw 응답 해시
    fetched_at: Mapped[datetime]

    # 이전 방식의 색인 상태 (색인이 하나뿐일 때). 지금은 index_state 테이블을 쓴다.
    # 검색 색인(search)을 처음 돌릴 때 이 값을 index_state 로 옮기고(IndexStateRepository.
    # migrate_legacy), 그 뒤로는 읽지도 쓰지도 않는다. 컬럼 삭제는 마이그레이션 도구를 들일 때 한다.
    indexed_hash: Mapped[str | None] = mapped_column(String(64))
    indexed_valid_from: Mapped[date | None]
    indexed_valid_to: Mapped[date | None]


class ArticleRow(Base):
    __tablename__ = "article"
    __table_args__ = (UniqueConstraint("version_key", "article_no"),)

    article_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    version_key: Mapped[str] = mapped_column(
        ForeignKey("law_version.version_key", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int]  # 본문 내 순서
    article_no: Mapped[str] = mapped_column(String(24))
    title: Mapped[str | None] = mapped_column(String(300))
    path: Mapped[str | None] = mapped_column(Text)  # "제5편 채권 > 제5장 불법행위"
    text: Mapped[str] = mapped_column(Text)
    is_deleted: Mapped[bool] = mapped_column(default=False)


class IndexStateRow(Base):
    """Milvus 색인마다 어떤 버전을 어떤 내용 · 유효기간으로 반영했는지.

    색인 이름(core/indexes/<색인>.py 의 SPEC.name)별로 따로 기록해서, 한 색인을 다시 만들어도
    다른 색인의 상태는 그대로다. law_version 과 외래 키로 묶지 않는다: 버전이 지워져도 여기 남은
    행으로 "색인에서 지울 버전"을 찾는다.
    """

    __tablename__ = "index_state"

    index_name: Mapped[str] = mapped_column(String(50), primary_key=True)
    version_key: Mapped[str] = mapped_column(String(48), primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    valid_from: Mapped[date | None]
    valid_to: Mapped[date | None]
    indexed_at: Mapped[datetime]


class SyncStateRow(Base):
    """배치 진행 상태. 일배치는 last_success_date 다음 날(겹침 포함)부터 이어서 처리한다."""

    __tablename__ = "sync_state"

    job: Mapped[str] = mapped_column(String(50), primary_key=True)
    last_success_date: Mapped[date]
    updated_at: Mapped[datetime]


class PrecedentRow(Base):
    __tablename__ = "precedent"

    prec_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    case_no: Mapped[str] = mapped_column(String(100), index=True)
    case_name: Mapped[str] = mapped_column(Text)
    court: Mapped[str] = mapped_column(String(100))
    decision_date: Mapped[date | None] = mapped_column(index=True)
    case_type: Mapped[str | None] = mapped_column(String(50))
    holdings: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    full_text: Mapped[str | None] = mapped_column(Text)


class ReferenceRow(Base):
    """조문↔조문, 판례→참조조문 등 인용 관계."""

    __tablename__ = "reference"
    __table_args__ = (
        Index("ix_reference_from", "from_type", "from_id"),
        Index("ix_reference_to", "to_type", "to_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    from_type: Mapped[str] = mapped_column(String(20))
    from_id: Mapped[str] = mapped_column(String(96))
    to_type: Mapped[str] = mapped_column(String(20))
    to_id: Mapped[str | None] = mapped_column(String(96))  # 해석 못 한 인용은 NULL
    raw_text: Mapped[str] = mapped_column(Text)


class TermRow(Base):
    """법령용어 사전."""

    __tablename__ = "term"

    term: Mapped[str] = mapped_column(String(200), primary_key=True)
    definition: Mapped[str | None] = mapped_column(Text)
    synonyms: Mapped[str | None] = mapped_column(Text)  # 쉼표 구분
