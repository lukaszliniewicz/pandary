import uuid
from datetime import UTC, date, datetime
from typing import Self

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, func, or_, select

from pandary.api.conflicts import assert_expected_version
from pandary.api.node_access import assert_node_version as _assert_version
from pandary.api.node_access import load_node as _load_node
from pandary.api.node_events import record_node_change as _record_node_change
from pandary.api.patching import reject_explicit_nulls
from pandary.books.contributors import find_or_create_contributor
from pandary.books.google_books import GoogleBooksCatalogue
from pandary.books.isbn import InvalidIsbnError, parse_isbn
from pandary.books.models import (
    BookLookupRequest,
    BookLookupResult,
    BookSource,
    IdentifierScheme,
)
from pandary.books.open_library import OpenLibraryCatalogue
from pandary.books.ports import BookCatalogue
from pandary.books.review import (
    BookBindingKindConflict,
    apply_reviewed_book_kind,
    set_model_candidate_fact_state,
)
from pandary.books.service import BookLookupService
from pandary.db.models import (
    AuditEvent,
    BookContributor,
    BookEdition,
    BookEditionContributor,
    BookWork,
    ChangeEvent,
    Node,
    NodeBookBinding,
)
from pandary.db.models import BookIdentifier as StoredBookIdentifier
from pandary.dependencies import (
    CsrfPrincipal,
    DatabaseSession,
    Principal,
    PrincipalDependency,
    SettingsDependency,
)
from pandary.domain.operations import enqueue_outbox
from pandary.domain.projection import project_catalogue_node

router = APIRouter(prefix="/books", tags=["books"])
node_books_router = APIRouter(prefix="/nodes", tags=["books"])


class BookWorkCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    canonical_title: str | None = Field(default=None, max_length=1000)
    sort_title: str | None = Field(default=None, max_length=1000)
    description: str | None = None
    original_language: str | None = Field(default=None, max_length=32)
    first_publication_date: date | None = None
    external_identifiers: dict[str, object] = Field(default_factory=dict)
    subjects: list[str] = Field(default_factory=list)


class BookWorkPatch(BaseModel):
    expected_version: int = Field(ge=1)
    canonical_title: str | None = Field(default=None, max_length=1000)
    sort_title: str | None = Field(default=None, max_length=1000)
    description: str | None = None
    original_language: str | None = Field(default=None, max_length=32)
    first_publication_date: date | None = None
    external_identifiers: dict[str, object] | None = None
    subjects: list[str] | None = None

    @model_validator(mode="after")
    def _no_null_for_required_columns(self) -> BookWorkPatch:
        reject_explicit_nulls(self, "external_identifiers", "subjects")
        return self


class BookWorkView(BookWorkCreate):
    version: int
    created_at: datetime
    updated_at: datetime


class BookContributorInput(BaseModel):
    name: str = Field(min_length=1, max_length=500)
    role: str = Field(default="author", min_length=1, max_length=80)
    credited_as: str | None = Field(default=None, max_length=500)


class BookContributorView(BaseModel):
    id: uuid.UUID
    name: str
    role: str
    credited_as: str | None
    position: int


class BookIdentifierInput(BaseModel):
    scheme: IdentifierScheme
    value: str = Field(min_length=1, max_length=500)


class BookIdentifierView(BaseModel):
    id: uuid.UUID
    scheme: str
    value: str
    checksum_valid: bool | None
    source_kind: str
    review_state: str


class BookEditionCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    work_id: uuid.UUID | None = None
    work_title: str | None = Field(default=None, max_length=1000)
    title: str | None = Field(default=None, max_length=1000)
    subtitle: str | None = Field(default=None, max_length=1000)
    edition_statement: str | None = Field(default=None, max_length=320)
    languages: list[str] = Field(default_factory=list)
    publisher: str | None = Field(default=None, max_length=500)
    imprint: str | None = Field(default=None, max_length=500)
    publication_date_text: str | None = Field(default=None, max_length=160)
    publication_date: date | None = None
    page_count: int | None = Field(default=None, ge=1)
    physical_format: str | None = Field(default=None, max_length=160)
    dimensions: dict[str, object] = Field(default_factory=dict)
    series: str | None = Field(default=None, max_length=500)
    series_volume: str | None = Field(default=None, max_length=80)
    description: str | None = None
    subjects: list[str] = Field(default_factory=list)
    classifications: dict[str, object] = Field(default_factory=dict)
    cover_references: list[object] = Field(default_factory=list)
    contributors: list[BookContributorInput] = Field(default_factory=list)
    identifiers: list[BookIdentifierInput] = Field(default_factory=list)
    source_kind: BookSource = BookSource.MANUAL

    @model_validator(mode="after")
    def validate_minimal_record(self) -> Self:
        if self.work_id is not None and self.work_title:
            raise ValueError("Choose an existing work or provide a new work title, not both.")
        if not any((self.title and self.title.strip(), self.work_title, self.identifiers)):
            raise ValueError("A minimal edition needs a title or identifier.")
        return self


class BookEditionPatch(BaseModel):
    expected_version: int = Field(ge=1)
    work_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=1000)
    subtitle: str | None = Field(default=None, max_length=1000)
    edition_statement: str | None = Field(default=None, max_length=320)
    languages: list[str] | None = None
    publisher: str | None = Field(default=None, max_length=500)
    imprint: str | None = Field(default=None, max_length=500)
    publication_date_text: str | None = Field(default=None, max_length=160)
    publication_date: date | None = None
    page_count: int | None = Field(default=None, ge=1)
    physical_format: str | None = Field(default=None, max_length=160)
    dimensions: dict[str, object] | None = None
    series: str | None = Field(default=None, max_length=500)
    series_volume: str | None = Field(default=None, max_length=80)
    description: str | None = None
    subjects: list[str] | None = None
    classifications: dict[str, object] | None = None
    cover_references: list[object] | None = None
    contributors: list[BookContributorInput] | None = None
    identifiers: list[BookIdentifierInput] | None = None

    @model_validator(mode="after")
    def _no_null_for_required_columns(self) -> BookEditionPatch:
        reject_explicit_nulls(
            self, "classifications", "cover_references", "dimensions", "languages", "subjects"
        )
        return self


class BookEditionView(BaseModel):
    id: uuid.UUID
    version: int
    work_id: uuid.UUID | None
    work_title: str | None
    title: str | None
    subtitle: str | None
    edition_statement: str | None
    languages: list[object]
    publisher: str | None
    imprint: str | None
    publication_date_text: str | None
    publication_date: date | None
    page_count: int | None
    physical_format: str | None
    dimensions: dict[str, object]
    series: str | None
    series_volume: str | None
    description: str | None
    subjects: list[object]
    classifications: dict[str, object]
    cover_references: list[object]
    metadata_state: str
    contributors: list[BookContributorView]
    identifiers: list[BookIdentifierView]
    copy_count: int
    created_at: datetime
    updated_at: datetime


class BookBindingCreate(BaseModel):
    edition_id: uuid.UUID
    expected_node_version: int = Field(ge=1)


class BookBindingView(BaseModel):
    id: uuid.UUID
    node_id: uuid.UUID
    edition_id: uuid.UUID
    review_state: str
    source_kind: str
    created_at: datetime


class BookCopyView(BaseModel):
    node_id: uuid.UUID
    title: str | None
    parent_id: uuid.UUID | None
    version: int


def _work_view(work: BookWork) -> BookWorkView:
    return BookWorkView(
        id=work.id,
        canonical_title=work.canonical_title,
        sort_title=work.sort_title,
        description=work.description,
        original_language=work.original_language,
        first_publication_date=work.first_publication_date,
        external_identifiers=work.external_identifiers,
        subjects=[value for value in work.subjects if isinstance(value, str)],
        version=work.version,
        created_at=work.created_at,
        updated_at=work.updated_at,
    )


def _assert_book_version(current_version: int, expected_version: int) -> None:
    assert_expected_version(
        current_version=current_version,
        expected_version=expected_version,
    )


async def _load_work(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    work_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> BookWork:
    query = select(BookWork).where(
        BookWork.id == work_id,
        BookWork.workspace_id == workspace_id,
    )
    if for_update:
        query = query.with_for_update()
    work = await session.scalar(query)
    if work is None or work.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book work not found")
    return work


async def _load_edition(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    edition_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> BookEdition:
    query = select(BookEdition).where(
        BookEdition.id == edition_id,
        BookEdition.workspace_id == workspace_id,
        BookEdition.archived_at.is_(None),
    )
    if for_update:
        query = query.with_for_update()
    edition = await session.scalar(query)
    if edition is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book edition not found")
    return edition


def _record_book_event(
    session: DatabaseSession,
    *,
    principal: Principal,
    entity_type: str,
    entity_id: uuid.UUID,
    operation: str,
    changed_fields: dict[str, object],
) -> uuid.UUID:
    operation_id = uuid.uuid7()
    session.add(
        ChangeEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            entity_type=entity_type,
            entity_id=entity_id,
            operation=operation,
            changed_fields=changed_fields,
            operation_id=operation_id,
        )
    )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=f"{entity_type}.{operation}",
            subject_type=entity_type,
            subject_id=entity_id,
            operation_id=operation_id,
            detail=changed_fields,
            occurred_at=datetime.now(UTC),
        )
    )
    return operation_id


def _normalize_identifier(identifier: BookIdentifierInput) -> tuple[str, str, bool | None]:
    observed = identifier.value.strip()
    if identifier.scheme in {IdentifierScheme.ISBN_10, IdentifierScheme.ISBN_13}:
        try:
            parsed = parse_isbn(observed)
        except InvalidIsbnError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
            ) from error
        normalized = (
            parsed.isbn10 if identifier.scheme is IdentifierScheme.ISBN_10 else parsed.isbn13
        )
        if normalized is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="This ISBN-13 has no ISBN-10 representation",
            )
        return observed, normalized, True
    return observed, observed, None


async def _replace_contributors(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    edition_id: uuid.UUID,
    contributors: list[BookContributorInput],
) -> None:
    await session.execute(
        delete(BookEditionContributor).where(
            BookEditionContributor.workspace_id == workspace_id,
            BookEditionContributor.edition_id == edition_id,
        )
    )
    for position, contributor_input in enumerate(contributors):
        contributor = await find_or_create_contributor(
            session,
            workspace_id=workspace_id,
            name=contributor_input.name,
        )
        session.add(
            BookEditionContributor(
                workspace_id=workspace_id,
                edition_id=edition_id,
                contributor_id=contributor.id,
                role=contributor_input.role.strip().casefold(),
                position=position,
                credited_as=contributor_input.credited_as,
            )
        )


async def _replace_identifiers(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    edition_id: uuid.UUID,
    identifiers: list[BookIdentifierInput],
    source_kind: str,
) -> None:
    await session.execute(
        delete(StoredBookIdentifier).where(
            StoredBookIdentifier.workspace_id == workspace_id,
            StoredBookIdentifier.edition_id == edition_id,
        )
    )
    seen: set[tuple[str, str]] = set()
    for identifier in identifiers:
        observed, normalized, checksum_valid = _normalize_identifier(identifier)
        identity = (identifier.scheme.value, normalized)
        if identity in seen:
            continue
        seen.add(identity)
        session.add(
            StoredBookIdentifier(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                edition_id=edition_id,
                identifier_type=identifier.scheme.value,
                normalized_value=normalized,
                observed_value=observed,
                checksum_valid=checksum_valid,
                source_kind=source_kind,
                review_state="accepted",
            )
        )


async def _edition_view(
    session: DatabaseSession, workspace_id: uuid.UUID, edition: BookEdition
) -> BookEditionView:
    work = (
        await session.scalar(
            select(BookWork).where(
                BookWork.id == edition.work_id,
                BookWork.workspace_id == workspace_id,
            )
        )
        if edition.work_id is not None
        else None
    )
    contributor_rows = (
        await session.execute(
            select(BookEditionContributor, BookContributor)
            .join(
                BookContributor,
                BookContributor.id == BookEditionContributor.contributor_id,
            )
            .where(
                BookEditionContributor.workspace_id == workspace_id,
                BookContributor.workspace_id == workspace_id,
                BookEditionContributor.edition_id == edition.id,
            )
            .order_by(BookEditionContributor.position)
        )
    ).all()
    identifier_subjects = [StoredBookIdentifier.edition_id == edition.id]
    if edition.work_id is not None:
        identifier_subjects.append(StoredBookIdentifier.work_id == edition.work_id)
    identifiers = list(
        (
            await session.scalars(
                select(StoredBookIdentifier)
                .where(
                    StoredBookIdentifier.workspace_id == workspace_id,
                    or_(*identifier_subjects),
                    StoredBookIdentifier.review_state.not_in(["rejected", "superseded"]),
                )
                .order_by(
                    StoredBookIdentifier.identifier_type,
                    StoredBookIdentifier.normalized_value,
                )
            )
        ).all()
    )
    copy_count = await session.scalar(
        select(func.count(NodeBookBinding.id)).where(
            NodeBookBinding.workspace_id == workspace_id,
            NodeBookBinding.edition_id == edition.id,
            NodeBookBinding.is_current,
            NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
        )
    )
    return BookEditionView(
        id=edition.id,
        version=edition.version,
        work_id=edition.work_id,
        work_title=work.canonical_title if work is not None else None,
        title=edition.title,
        subtitle=edition.subtitle,
        edition_statement=edition.edition_statement,
        languages=edition.languages,
        publisher=edition.publisher,
        imprint=edition.imprint,
        publication_date_text=edition.publication_date_text,
        publication_date=edition.publication_date,
        page_count=edition.page_count,
        physical_format=edition.physical_format,
        dimensions=edition.dimensions,
        series=edition.series,
        series_volume=edition.series_volume,
        description=edition.description,
        subjects=edition.subjects,
        classifications=edition.classifications,
        cover_references=edition.cover_references,
        metadata_state=edition.metadata_state,
        contributors=[
            BookContributorView(
                id=contributor.id,
                name=contributor.display_name,
                role=association.role,
                credited_as=association.credited_as,
                position=association.position,
            )
            for association, contributor in contributor_rows
        ],
        identifiers=[
            BookIdentifierView(
                id=identifier.id,
                scheme=identifier.identifier_type,
                value=identifier.normalized_value,
                checksum_valid=identifier.checksum_valid,
                source_kind=identifier.source_kind,
                review_state=identifier.review_state,
            )
            for identifier in identifiers
        ],
        copy_count=copy_count or 0,
        created_at=edition.created_at,
        updated_at=edition.updated_at,
    )


async def _refresh_edition_copies(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    edition_id: uuid.UUID,
    operation_id: uuid.UUID,
) -> None:
    copies = list(
        (
            await session.execute(
                select(Node.id, Node.version)
                .join(NodeBookBinding, NodeBookBinding.node_id == Node.id)
                .where(
                    Node.workspace_id == workspace_id,
                    NodeBookBinding.workspace_id == workspace_id,
                    NodeBookBinding.edition_id == edition_id,
                    NodeBookBinding.is_current,
                    NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
                )
            )
        ).all()
    )
    for index, (node_id, version) in enumerate(copies):
        enqueue_outbox(
            session,
            workspace_id=workspace_id,
            event_key=f"book:{edition_id}:{operation_id}:project:{node_id}",
            topic="catalogue.project",
            aggregate_type="node",
            aggregate_id=node_id,
            payload={"node_id": str(node_id), "source_version": version},
            priority=22,
        )
        if index < 20:
            await project_catalogue_node(
                session,
                workspace_id=workspace_id,
                node_id=node_id,
                source_version=version,
            )


@router.get("/lookup", response_model=BookLookupResult)
async def lookup_books(
    request: Request,
    principal: PrincipalDependency,
    settings: SettingsDependency,
    isbn: str | None = Query(default=None, max_length=64),
    title: str | None = Query(default=None, max_length=2048),
    author: str | None = Query(default=None, max_length=512),
    limit: int = Query(default=8, ge=1, le=20),
) -> BookLookupResult:
    del principal
    try:
        lookup_request = BookLookupRequest(isbn=isbn, title=title, author=author, limit=limit)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    client = request.app.state.external_http
    catalogues: list[BookCatalogue] = [
        GoogleBooksCatalogue(
            client,
            api_key=(
                settings.google_books_api_key.get_secret_value()
                if settings.google_books_api_key is not None
                else None
            ),
        )
    ]
    if settings.open_library_contact:
        catalogues.append(OpenLibraryCatalogue(client, contact=settings.open_library_contact))
    return await BookLookupService(catalogues).lookup(lookup_request)


@router.post("/works", response_model=BookWorkView, status_code=status.HTTP_201_CREATED)
async def create_book_work(
    request: BookWorkCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> BookWorkView:
    work = BookWork(
        id=request.id,
        workspace_id=principal.workspace_id,
        canonical_title=request.canonical_title,
        sort_title=request.sort_title,
        description=request.description,
        original_language=request.original_language,
        first_publication_date=request.first_publication_date,
        external_identifiers=request.external_identifiers,
        subjects=request.subjects,
    )
    session.add(work)
    _record_book_event(
        session,
        principal=principal,
        entity_type="book_work",
        entity_id=work.id,
        operation="created",
        changed_fields={"canonical_title": work.canonical_title},
    )
    await session.commit()
    return _work_view(work)


@router.patch("/works/{work_id}", response_model=BookWorkView)
async def update_book_work(
    work_id: uuid.UUID,
    request: BookWorkPatch,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> BookWorkView:
    work = await _load_work(
        session,
        principal.workspace_id,
        work_id,
        for_update=True,
    )
    _assert_book_version(work.version, request.expected_version)
    changed: dict[str, object] = {}
    for field_name in request.model_fields_set - {"expected_version"}:
        value = getattr(request, field_name)
        setattr(work, field_name, value)
        changed[field_name] = value.isoformat() if isinstance(value, date) else value
    if changed:
        work.version += 1
        operation_id = _record_book_event(
            session,
            principal=principal,
            entity_type="book_work",
            entity_id=work.id,
            operation="updated",
            changed_fields=changed,
        )
        edition_ids = list(
            (
                await session.scalars(
                    select(BookEdition.id).where(
                        BookEdition.workspace_id == principal.workspace_id,
                        BookEdition.work_id == work.id,
                    )
                )
            ).all()
        )
        for edition_id in edition_ids:
            await _refresh_edition_copies(
                session,
                workspace_id=principal.workspace_id,
                edition_id=edition_id,
                operation_id=operation_id,
            )
        await session.commit()
    return _work_view(work)


@router.post("/editions", response_model=BookEditionView, status_code=status.HTTP_201_CREATED)
async def create_book_edition(
    request: BookEditionCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> BookEditionView:
    work_id = request.work_id
    if work_id is not None:
        await _load_work(session, principal.workspace_id, work_id)
    elif request.work_title or request.title:
        work = BookWork(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            canonical_title=request.work_title or request.title,
        )
        session.add(work)
        await session.flush()
        work_id = work.id
    edition = BookEdition(
        id=request.id,
        workspace_id=principal.workspace_id,
        work_id=work_id,
        title=request.title,
        subtitle=request.subtitle,
        edition_statement=request.edition_statement,
        languages=request.languages,
        publisher=request.publisher,
        imprint=request.imprint,
        publication_date_text=request.publication_date_text,
        publication_date=request.publication_date,
        page_count=request.page_count,
        physical_format=request.physical_format,
        dimensions=request.dimensions,
        series=request.series,
        series_volume=request.series_volume,
        description=request.description,
        subjects=request.subjects,
        classifications=request.classifications,
        cover_references=request.cover_references,
        metadata_state="minimal" if request.source_kind is BookSource.MANUAL else "enriched",
    )
    session.add(edition)
    await session.flush()
    await _replace_contributors(
        session,
        workspace_id=principal.workspace_id,
        edition_id=edition.id,
        contributors=request.contributors,
    )
    await _replace_identifiers(
        session,
        workspace_id=principal.workspace_id,
        edition_id=edition.id,
        identifiers=request.identifiers,
        source_kind=request.source_kind.value,
    )
    _record_book_event(
        session,
        principal=principal,
        entity_type="book_edition",
        entity_id=edition.id,
        operation="created",
        changed_fields={"title": edition.title, "work_id": str(work_id) if work_id else None},
    )
    await session.commit()
    return await _edition_view(session, principal.workspace_id, edition)


@router.get("/editions/{edition_id}", response_model=BookEditionView)
async def get_book_edition(
    edition_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> BookEditionView:
    edition = await _load_edition(session, principal.workspace_id, edition_id)
    return await _edition_view(session, principal.workspace_id, edition)


@router.patch("/editions/{edition_id}", response_model=BookEditionView)
async def update_book_edition(
    edition_id: uuid.UUID,
    request: BookEditionPatch,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> BookEditionView:
    edition = await _load_edition(
        session,
        principal.workspace_id,
        edition_id,
        for_update=True,
    )
    _assert_book_version(edition.version, request.expected_version)
    if "work_id" in request.model_fields_set and request.work_id is not None:
        await _load_work(session, principal.workspace_id, request.work_id)
    changed: dict[str, object] = {}
    relation_fields = {"contributors", "identifiers", "expected_version"}
    for field_name in request.model_fields_set - relation_fields:
        value = getattr(request, field_name)
        setattr(edition, field_name, value)
        changed[field_name] = value.isoformat() if isinstance(value, date) else value
    if request.contributors is not None:
        await _replace_contributors(
            session,
            workspace_id=principal.workspace_id,
            edition_id=edition.id,
            contributors=request.contributors,
        )
        changed["contributors"] = [value.name for value in request.contributors]
    if request.identifiers is not None:
        await _replace_identifiers(
            session,
            workspace_id=principal.workspace_id,
            edition_id=edition.id,
            identifiers=request.identifiers,
            source_kind=BookSource.MANUAL.value,
        )
        changed["identifiers"] = [value.value for value in request.identifiers]
    if changed:
        edition.version += 1
        operation_id = _record_book_event(
            session,
            principal=principal,
            entity_type="book_edition",
            entity_id=edition.id,
            operation="updated",
            changed_fields=changed,
        )
        await session.flush()
        await _refresh_edition_copies(
            session,
            workspace_id=principal.workspace_id,
            edition_id=edition.id,
            operation_id=operation_id,
        )
        await session.commit()
    return await _edition_view(session, principal.workspace_id, edition)


@router.get("/editions/{edition_id}/copies", response_model=list[BookCopyView])
async def list_book_copies(
    edition_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[BookCopyView]:
    await _load_edition(session, principal.workspace_id, edition_id)
    rows = (
        await session.scalars(
            select(Node)
            .join(NodeBookBinding, NodeBookBinding.node_id == Node.id)
            .where(
                Node.workspace_id == principal.workspace_id,
                NodeBookBinding.workspace_id == principal.workspace_id,
                NodeBookBinding.edition_id == edition_id,
                NodeBookBinding.is_current,
                NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
                Node.deleted_at.is_(None),
            )
            .order_by(Node.provisional_name.nulls_last(), Node.created_at)
        )
    ).all()
    return [
        BookCopyView(
            node_id=node.id,
            title=node.provisional_name,
            parent_id=node.parent_id,
            version=node.version,
        )
        for node in rows
    ]


@node_books_router.post("/{node_id}/book-binding", response_model=BookBindingView)
async def bind_node_to_book(
    node_id: uuid.UUID,
    request: BookBindingCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> BookBindingView:
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_node_version)
    await _load_edition(session, principal.workspace_id, request.edition_id)
    current = await session.scalar(
        select(NodeBookBinding)
        .where(
            NodeBookBinding.workspace_id == principal.workspace_id,
            NodeBookBinding.node_id == node.id,
            NodeBookBinding.is_current,
        )
        .with_for_update()
    )
    if current is not None and current.edition_id == request.edition_id:
        if current.review_state in {"accepted", "edited"}:
            try:
                kind_changed = await apply_reviewed_book_kind(
                    session, workspace_id=principal.workspace_id, node=node
                )
            except BookBindingKindConflict as error:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT, detail=str(error)
                ) from error
            if kind_changed:
                node.version += 1
                _record_node_change(
                    session,
                    node=node,
                    principal=principal,
                    operation="book_bound",
                    operation_id=uuid.uuid7(),
                    changed_fields={"edition_id": str(request.edition_id)},
                )
                await session.flush()
                await project_catalogue_node(
                    session,
                    workspace_id=principal.workspace_id,
                    node_id=node.id,
                    source_version=node.version,
                )
                await session.commit()
        return BookBindingView(
            id=current.id,
            node_id=current.node_id,
            edition_id=current.edition_id,
            review_state=current.review_state,
            source_kind=current.source_kind,
            created_at=current.created_at,
        )
    try:
        await apply_reviewed_book_kind(session, workspace_id=principal.workspace_id, node=node)
    except BookBindingKindConflict as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    if current is not None:
        current.is_current = False
        current.review_state = "superseded"
        await set_model_candidate_fact_state(
            session, workspace_id=principal.workspace_id, binding=current, state="superseded"
        )
        await session.flush()
    binding = NodeBookBinding(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        node_id=node.id,
        edition_id=request.edition_id,
        source_kind="user",
        review_state="accepted",
        supersedes_id=current.id if current is not None else None,
        is_current=True,
    )
    session.add(binding)
    node.version += 1
    _record_node_change(
        session,
        node=node,
        principal=principal,
        operation="book_bound",
        operation_id=uuid.uuid7(),
        changed_fields={"edition_id": str(request.edition_id)},
    )
    await session.flush()
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    await session.commit()
    return BookBindingView(
        id=binding.id,
        node_id=binding.node_id,
        edition_id=binding.edition_id,
        review_state=binding.review_state,
        source_kind=binding.source_kind,
        created_at=binding.created_at,
    )
