from typing import Any

import httpx

from pandary.books.models import (
    BookCandidate,
    BookIdentifier,
    BookLookupRequest,
    BookSource,
    IdentifierScheme,
    SourceEvidence,
)
from pandary.books.normalization import (
    contributors,
    http_url,
    isbn_identifiers,
    optional_text,
    partial_date,
    text_list,
    title_match_score,
)
from pandary.http_safety import bounded_json

# MARC 21 language codes (including retired codes) mapped to ISO 639-1. Codes
# without an ISO 639-1 equivalent are deliberately absent and stay unchanged.
_MARC_LANGUAGE_CODES: dict[str, str] = {
    pair[:3]: pair[4:]
    for line in (
        """
        aar:aa abk:ab afr:af aka:ak alb:sq amh:am ara:ar arg:an arm:hy asm:as
        ava:av ave:ae aym:ay aze:az bak:ba bam:bm baq:eu bel:be ben:bn bis:bi
        bos:bs bre:br bul:bg bur:my cam:km cat:ca cha:ch che:ce chi:zh chu:cu
        chv:cv cor:kw cos:co cre:cr cze:cs dan:da div:dv dut:nl dzo:dz eng:en
        epo:eo esp:eo est:et ewe:ee fao:fo far:fo fij:fj fin:fi fre:fr fri:fy
        fry:fy ful:ff gae:gd gag:gl gal:om geo:ka ger:de gla:gd gle:ga glg:gl
        glv:gv gre:el grn:gn gua:gn guj:gu hat:ht hau:ha heb:he her:hz hin:hi
        hmo:ho hrv:hr hun:hu ibo:ig ice:is ido:io iii:ii iku:iu ile:ie ina:ia
        ind:id int:ia ipk:ik iri:ga ita:it jav:jv jpn:ja kal:kl kan:kn kas:ks
        kau:kr kaz:kk khm:km kik:ki kin:rw kir:ky kom:kv kon:kg kor:ko kua:kj
        kur:ku lan:oc lao:lo lat:la lav:lv lim:li lin:ln lit:lt ltz:lb lub:lu
        lug:lg mac:mk mah:mh mal:ml mao:mi mar:mr max:gv may:ms mla:mg mlg:mg
        mlt:mt mol:ro mon:mn nau:na nav:nv nbl:nr nde:nd ndo:ng nep:ne nno:nn
        nob:nb nor:no nya:ny oci:oc oji:oj ori:or orm:om oss:os pan:pa per:fa
        pli:pi pol:pl por:pt pus:ps que:qu roh:rm rum:ro run:rn rus:ru sag:sg
        san:sa sao:sm scc:sr scr:hr sho:sn sin:si slo:sk slv:sl sme:se smo:sm
        sna:sn snd:sd snh:si som:so sot:st spa:es srd:sc srp:sr sso:st ssw:ss
        sun:su swa:sw swe:sv swz:ss tag:tl tah:ty taj:tg tam:ta tar:tt tat:tt
        tel:te tgk:tg tgl:tl tha:th tib:bo tir:ti ton:to tsn:tn tso:ts tsw:tn
        tuk:tk tur:tr twi:tw uig:ug ukr:uk urd:ur uzb:uz ven:ve vie:vi vol:vo
        wel:cy wln:wa wol:wo xho:xh yid:yi yor:yo zha:za zul:zu
        """
    ).splitlines()
    for pair in line.split()
}


def _iso_languages(values: Any) -> list[str]:
    languages: list[str] = []
    for code in text_list(values):
        mapped = _MARC_LANGUAGE_CODES.get(code.casefold().removeprefix("-"))
        languages.append(mapped if mapped is not None else code)
    return languages


class OpenLibraryCatalogue:
    source = BookSource.OPEN_LIBRARY
    endpoint = "https://openlibrary.org/search.json"
    requested_fields = ",".join(
        (
            "key",
            "title",
            "subtitle",
            "author_name",
            "first_publish_year",
            "publish_date",
            "publisher",
            "isbn",
            "language",
            "edition_key",
            "cover_i",
            "number_of_pages_median",
        )
    )

    def __init__(
        self,
        client: httpx.AsyncClient,
        contact: str,
        endpoint: str | None = None,
    ) -> None:
        if not contact.strip():
            raise ValueError("Open Library requires a contact email or URL.")
        self._client = client
        self._endpoint = endpoint or self.endpoint
        self._headers = {"User-Agent": f"Pandary/0.1 (+{contact.strip()})"}

    async def lookup(self, request: BookLookupRequest) -> list[BookCandidate]:
        params: dict[str, str | int] = {
            "fields": self.requested_fields,
            "limit": request.limit,
        }
        if request.isbn:
            params["isbn"] = request.isbn
        else:
            params["title"] = request.title or ""
            if request.author:
                params["author"] = request.author

        response = await self._client.get(self._endpoint, params=params, headers=self._headers)
        response.raise_for_status()
        payload = bounded_json(response, maximum_bytes=4_000_000)
        documents = payload.get("docs", []) if isinstance(payload, dict) else []
        if not isinstance(documents, list):
            return []
        candidates = [
            candidate for document in documents if (candidate := self._candidate(document, request))
        ]
        return candidates[: request.limit]

    def _candidate(
        self,
        document: Any,
        request: BookLookupRequest,
    ) -> BookCandidate | None:
        if not isinstance(document, dict):
            return None
        title = optional_text(document.get("title"))
        work_key = optional_text(document.get("key"))
        if title is None or work_key is None:
            return None

        identifiers = [
            BookIdentifier(scheme=IdentifierScheme.OPEN_LIBRARY_WORK, value=work_key),
            *isbn_identifiers(document.get("isbn")),
        ]
        for edition_key in text_list(document.get("edition_key"))[:10]:
            identifiers.append(
                BookIdentifier(scheme=IdentifierScheme.OPEN_LIBRARY_EDITION, value=edition_key)
            )

        cover_id = document.get("cover_i")
        cover_url = (
            f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"
            if isinstance(cover_id, int) and cover_id > 0
            else None
        )
        publication_dates = text_list(document.get("publish_date"))
        publishers = text_list(document.get("publisher"))
        score = (
            0.99
            if request.isbn and _has_isbn(identifiers, request.isbn)
            else title_match_score(request.title, title)
        )
        return BookCandidate(
            title=title,
            subtitle=optional_text(document.get("subtitle")),
            contributors=contributors(document.get("author_name")),
            publisher=publishers[0] if publishers else None,
            publication_date=partial_date(
                publication_dates[0] if publication_dates else None,
                document.get("first_publish_year"),
            ),
            identifiers=identifiers,
            languages=_iso_languages(document.get("language")),
            page_count=_positive_int(document.get("number_of_pages_median")),
            cover_url=http_url(cover_url),
            evidence=SourceEvidence(
                source=self.source,
                source_record_id=work_key,
                source_url=http_url(f"https://openlibrary.org{work_key}"),
                raw_title=title,
            ),
            match_score=score,
        )


def _positive_int(value: Any) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def _has_isbn(identifiers: list[BookIdentifier], isbn13: str) -> bool:
    return any(
        identifier.scheme is IdentifierScheme.ISBN_13 and identifier.value == isbn13
        for identifier in identifiers
    )
