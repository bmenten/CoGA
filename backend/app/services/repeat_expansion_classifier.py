"""Pure TRGT field parsing, repeat-motif inspection, repeat-count classification, and male chrX normalization."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, cast

from fastapi import UploadFile
from sqlalchemy import RowMapping

from ..schemas.tracks import RepeatInheritanceReading, RepeatReviewReason, RepeatStatus
from .repeat_count_units import count_unit_warning, corrected_repeat_count
from .repeat_expansion_seeding import _text_list
from .sex_chromosomes import hemizygous_chromosome
from .stored_values import int_or_none as _as_int
from .upload_safety import decode_upload_text

async def decode_repeat_upload_text(file: UploadFile) -> str:
    return await decode_upload_text(file, kind="TRGT")


def parse_int_list(value: str | None) -> list[int | None]:
    if value in (None, "", "."):
        return []
    return [None if item in ("", ".") else int(item) for item in value.split(",")]


def parse_float_list(value: str | None) -> list[float | None]:
    if value in (None, "", "."):
        return []
    items: list[float | None] = []
    for item in value.split(","):
        if item in ("", "."):
            items.append(None)
            continue
        number = float(item)
        # ``nan`` and ``inf`` read as floats, which the stored JSON cannot hold: Postgres
        # would refuse the insert.
        if not math.isfinite(number):
            raise ValueError(f"{item!r} is no finite number")
        items.append(number)
    return items


def parse_mc_field(value: str | None) -> list[list[int | None]]:
    if value in (None, "", "."):
        return []
    parsed: list[list[int | None]] = []
    for allele in value.split(","):
        if allele in ("", "."):
            parsed.append([])
            continue
        parsed.append([None if item in ("", ".") else int(item) for item in allele.split("_")])
    return parsed


def parse_ms_field(value: str | None, motifs: list[str]) -> list[list[dict[str, int | str]]]:
    """Per allele, the stretches of a TRGT ``MS`` value (``0(0-120)_1(120-126)``), each with its
    motif in place of the motif's index in ``motifs``. ValueError for any other value, an index
    ``motifs`` does not hold among them."""
    if value in (None, "", "."):
        return []
    alleles: list[list[dict[str, int | str]]] = []
    for allele in value.split(","):
        spans: list[dict[str, int | str]] = []
        for item in allele.split("_") if allele not in ("", ".") else []:
            span = re.fullmatch(r"(\d+)\((\d+)-(\d+)\)", item)
            if span is None or int(span[1]) >= len(motifs):
                raise ValueError(f"{item!r} is no motif span")
            spans.append({"motif": motifs[int(span[1])], "start": int(span[2]), "end": int(span[3])})
        alleles.append(spans)
    return alleles


def _known_interruption_motifs(locus_document: dict[str, Any]) -> set[str]:
    metadata = locus_document.get("metadata")
    if not isinstance(metadata, dict):
        return set()
    motifs = metadata.get("interruption_motifs")
    return {motif.upper() for motif in _text_list(motifs)}


def catalogue_motif_indices(catalog_motif: str | None, motifs: list[str]) -> list[int]:
    """The indices, in a TRGT call's MOTIFS, of the catalogue's motif: the counts CoGA adds up
    and classifies.

    The motif itself and the same motif read from another base: a rotation is the same tandem
    repeat. STRchive writes FRDA_FXN's motif AAG and its TRGT catalogue lists A, GAA and AAG,
    so TRGT can count one GAA tract partly as GAA and partly as AAG; the repeat's count is the
    sum of both. Empty when the call names neither."""
    if not catalog_motif or not motifs:
        return []
    wanted = catalog_motif.upper()
    return [
        index
        for index, motif in enumerate(motifs)
        if len(motif) == len(wanted) and motif.upper() in wanted + wanted
    ]


def _motif_count_summary(motifs: list[str], counts: list[int | None]) -> list[dict[str, int | str]]:
    summary: list[dict[str, int | str]] = []
    for index, count in enumerate(counts):
        if count is None:
            continue
        motif = motifs[index] if index < len(motifs) else f"motif_{index + 1}"
        summary.append({"motif": motif, "count": int(count)})
    return summary


def _motif_count_label(motif_counts: list[dict[str, int | str]]) -> str | None:
    nonzero = [
        f"{item['motif']} {item['count']}"
        for item in motif_counts
        if int(item.get("count") or 0) > 0
    ]
    return " + ".join(nonzero) if len(nonzero) > 1 else None


def _has_triplet_interruption(
    *,
    motif_counts: list[dict[str, int | str]],
    canonical_motif: str | None,
    interruption_motifs: set[str],
) -> bool:
    if not canonical_motif or len(canonical_motif) != 3 or not interruption_motifs:
        return False
    return any(
        str(item.get("motif", "")).upper() in interruption_motifs
        and int(item.get("count") or 0) > 0
        for item in motif_counts
    )


def classify_repeat_count(
    repeat_count: int | None,
    warning_min: int | None,
    pathogenic_min: int | None,
    *,
    benign_min: int | None = None,
    benign_max: int | None = None,
    pathogenic_max: int | None = None,
    premutation_min: int | None = None,
) -> str:
    """Status for one allele's repeat count.

    Almost every locus is pathogenic by *expansion*: bigger is worse, and "at or above
    the threshold" is the whole rule. One catalogued locus is not: MIR7-2 (normal 4,
    pathogenic 3) is pathogenic by *contraction*, so its normal count sits above
    ``pathogenic_min`` and a bare ``>=`` test calls every healthy call pathogenic. A locus
    pathogenic on both sides of its normal count (normal exactly 2, pathogenic 1 or 3)
    reads the same way.

    The two shapes are told apart by the catalog itself — a benign count at or above
    ``pathogenic_min`` means repeat count and risk do not rise together — rather than by
    naming genes. ``pathogenic_max`` cannot be that test: 78 of 82 loci record one, as
    the largest count observed rather than a ceiling on harm, so treating it as a bound
    would downgrade a 300-repeat HTT allele.

    On a non-monotonic locus a count outside every stated range is ``review``, not
    ``normal``: "further from the threshold is safer" is exactly the assumption that
    fails there, and the catalog says nothing about those counts. ``review`` ranks above
    ``normal`` so such an allele can never hide behind a normal one; ``unknown``
    is kept for a no-call.

    On a monotonic locus the thresholds alone decide: the benign
    range is not consulted. Where the catalog's benign range shares its upper endpoint
    with the grey zone (RFC1 11, SCA8/ATXN8OS 50), that count therefore reads as
    ``intermediate`` — the conservative reading of an ambiguous boundary.

    A locus with a premutation range (``premutation_min``, FMR1 55) splits the
    intermediate range: below it the grey zone (``intermediate``), from it up to the
    pathogenic threshold a ``premutation``, an allele that can expand to a full mutation
    in a child, which a carrier screen reports.

    A locus without thresholds -- no intermediate, premutation or pathogenic threshold:
    no catalogue row matches the call's TRID, or the row states none (STRchive's MUC1, CEL,
    POLG and VWA1) -- gives a called allele ``not_assessed``. Read as ``normal``, an
    expansion there could not be seen. Where such a row states a benign range, a count inside
    it is ``normal``: the catalogue calls that count benign (STRchive's POLG, exactly 10, and
    VWA1, exactly 2; the owner's decision of 2026-10-14). Any other count there, above the range or
    below it, stays ``not_assessed``: a benign range is not a threshold, and nothing says
    where harm starts. A range is stated by both of its ends.

    A row with a pathogenic threshold and a benign range below it, but no grey zone of its
    own (no intermediate threshold), leaves the counts between the two unclassified: such a
    count is neither benign nor pathogenic, and reads ``intermediate``, the cautious reading
    of a gap (the owner's decision of 2026-10-27). Below the
    benign range, and at a row without one, a count under the threshold stays ``normal``.
    """
    if repeat_count is None:
        return "unknown"
    if warning_min is None and pathogenic_min is None and premutation_min is None:
        if benign_min is not None and benign_max is not None and benign_min <= repeat_count <= benign_max:
            return "normal"
        return "not_assessed"

    # Non-monotonic: a benign count at or above the pathogenic threshold.
    if (
        benign_min is not None
        and benign_max is not None
        and pathogenic_min is not None
        and benign_max >= pathogenic_min
    ):
        if benign_min <= repeat_count <= benign_max:
            return "normal"
        upper = pathogenic_max if pathogenic_max is not None else repeat_count
        if pathogenic_min <= repeat_count <= upper:
            return "pathogenic"
        return "review"

    if pathogenic_min is not None and repeat_count >= pathogenic_min:
        return "pathogenic"
    if premutation_min is not None and repeat_count >= premutation_min:
        return "premutation"
    if warning_min is not None and repeat_count >= warning_min:
        return "intermediate"
    # A pathogenic threshold and a benign range below it, without a grey zone of its own.
    if (
        warning_min is None
        and pathogenic_min is not None
        and benign_min is not None
        and benign_max is not None
        and repeat_count > benign_max
    ):
        return "intermediate"
    return "normal"


# How much attention a status calls for; the row / locus shows its most severe allele.
# "review" (a count the catalog cannot classify) outranks "normal" so it surfaces in the
# aberrant-only view; "unknown" (no call) ranks lowest. "not_assessed" (a count at a
# locus without thresholds, outside any benign range stated there) outranks
# "normal" for the same reason, and "review" so that a male's two chrX alleles at such a locus
# keep saying why it was not assessed (the note still asks for review). A premutation ranks
# between the grey zone and a full mutation.
REPEAT_STATUS_RANK = {
    "unknown": 0,
    "normal": 1,
    "review": 2,
    "not_assessed": 3,
    "intermediate": 4,
    "premutation": 5,
    "pathogenic": 6,
}


def summarize_repeat_status(statuses: Iterable[str]) -> str:
    best = "unknown"
    for status in statuses:
        if REPEAT_STATUS_RANK.get(status, 0) > REPEAT_STATUS_RANK[best]:
            best = status
    return best


def _reclassify_repeat_alleles(
    alleles: Any,
    *,
    warning_min: int | None,
    pathogenic_min: int | None,
    benign_min: int | None = None,
    benign_max: int | None = None,
    pathogenic_max: int | None = None,
    premutation_min: int | None = None,
    count_offset: int | None = 0,
) -> list[dict[str, Any]]:
    """Each called allele's status against the thresholds given, whatever it was stored with.

    The stored alleles hold TRGT's own count (``repeat_count``). Each allele read here holds it
    as ``trgt_repeat_count``, and as ``repeat_count`` the count classified: TRGT's count plus
    QA's correction for the catalogue row (``count_offset``, repeat_count_units), never below 0.
    Every reader of a call (the family table, the genome track, the signed record) reads it
    through here, so the correction QA records reaches each at once, whatever the call was
    stored with.

    Without any threshold an allele reads ``not_assessed``, and a count inside the benign
    range the catalogue row states there reads ``normal``. A no-call keeps its stored status.
    """
    if not isinstance(alleles, list):
        return []
    reclassified: list[dict[str, Any]] = []
    for allele in alleles:
        if not isinstance(allele, dict):
            continue
        next_allele = dict(allele)
        stored_count = next_allele.get("repeat_count")
        trgt_count = None if stored_count is None else int(stored_count)
        repeat_count = corrected_repeat_count(trgt_count, count_offset)
        next_allele["trgt_repeat_count"] = trgt_count
        next_allele["repeat_count"] = repeat_count
        if repeat_count is not None:
            next_allele["status"] = classify_repeat_count(
                repeat_count,
                warning_min,
                pathogenic_min,
                benign_min=benign_min,
                benign_max=benign_max,
                pathogenic_max=pathogenic_max,
                premutation_min=premutation_min,
            )
        reclassified.append(next_allele)
    return reclassified


def _with_count_unit_warnings(
    alleles: list[dict[str, Any]],
    *,
    warning_min: int | None,
    pathogenic_min: int | None,
    benign_min: int | None = None,
    benign_max: int | None = None,
    pathogenic_max: int | None = None,
    premutation_min: int | None = None,
) -> list[dict[str, Any]]:
    """Each allele with its ``count_unit_warning`` (repeat_count_units): the boundaries within
    the margin of its count, at every locus, since TRGT's count need not be the clinical repeat
    number the locus's cut-offs count.

    The boundaries are found by the classifier itself, with the thresholds the status was
    read against, so the warning and the status never disagree on where a boundary is. A
    no-call carries none. The statuses are left as they are. A locus
    without any threshold or range has nothing a count could cross, so the classifier is not
    asked there: a genome-wide TRGT catalogue holds mostly such loci.
    """
    ranges = (warning_min, pathogenic_min, benign_min, benign_max, pathogenic_max, premutation_min)
    if all(value is None for value in ranges):
        return [{**allele, "count_unit_warning": None} for allele in alleles]

    def status_at(count: int) -> str:
        return classify_repeat_count(
            count,
            warning_min,
            pathogenic_min,
            benign_min=benign_min,
            benign_max=benign_max,
            pathogenic_max=pathogenic_max,
            premutation_min=premutation_min,
        )

    marked: list[dict[str, Any]] = []
    for allele in alleles:
        next_allele = dict(allele)
        repeat_count = next_allele.get("repeat_count")
        next_allele["count_unit_warning"] = (
            None if repeat_count is None else count_unit_warning(int(repeat_count), status_at)
        )
        marked.append(next_allele)
    return marked


MALE_X_DISTINCT_ALLELES_NOTE = (
    "Two different chrX alleles in a male: size mosaicism, TRGT run without "
    "--karyotype XY, a recorded sex that does not match the sample, or 47,XXY. "
    "Both alleles are shown; review."
)


def _is_male_hemizygous_locus(
    *, sex: str | None, assembly_name: str | None, chrom: str, position: int
) -> bool:
    """A male's chrX outside the PARs, where he carries a single allele. Unknown PARs
    (an assembly the PAR table does not list) count as diploid, so nothing is cut."""
    return str(sex or "").lower() == "male" and (
        hemizygous_chromosome(assembly_name, chrom, position) == "X"
    )


def _distinct_allele_sizes(alleles: list[dict[str, Any]]) -> set[tuple[Any, Any]]:
    """The alleles' sizes as TRGT gave them: its own count (``trgt_repeat_count`` on an allele
    read with QA's correction, ``repeat_count`` on one stored or being imported) and length. A
    correction shifts every count alike, but the floor at 0 could make two counts one."""

    def trgt_count(allele: dict[str, Any]) -> Any:
        return allele["trgt_repeat_count"] if "trgt_repeat_count" in allele else allele.get("repeat_count")

    return {
        (trgt_count(allele), allele.get("bp_length"))
        for allele in alleles
        if trgt_count(allele) is not None or allele.get("bp_length") is not None
    }


def _normalize_x_male_alleles(
    alleles: list[dict[str, Any]],
    *,
    sex: str,
    chrom: str,
    position: int,
    assembly_name: str | None,
) -> list[dict[str, Any]]:
    """Collapse a male's chrX call to his single allele, but only when the two are one.

    TRGT genotyped without ``--karyotype XY`` writes a male's allele twice, and that pair
    is one allele. Two *different* sizes are never cut: TRGT orders alleles shortest
    first, so keeping the first dropped the expansion -- a mosaic FMR1 full mutation,
    or a premutation of a woman recorded as male -- and the locus read normal.
    """
    if len(alleles) < 2 or not _is_male_hemizygous_locus(
        sex=sex, assembly_name=assembly_name, chrom=chrom, position=position
    ):
        return alleles
    if len(_distinct_allele_sizes(alleles)) <= 1:
        return alleles[:1]
    return alleles


def _male_x_allele_note(
    alleles: list[dict[str, Any]],
    *,
    sex: str | None,
    chrom: str,
    position: int,
    assembly_name: str | None,
) -> str | None:
    if len(_distinct_allele_sizes(alleles)) < 2:
        return None
    if not _is_male_hemizygous_locus(
        sex=sex, assembly_name=assembly_name, chrom=chrom, position=position
    ):
        return None
    return MALE_X_DISTINCT_ALLELES_NOTE


def _call_status(alleles: list[dict[str, Any]], *, note: str | None) -> str:
    """The worst allele's status; a call carrying a note is at least ``review``."""
    status = summarize_repeat_status(allele.get("status", "unknown") for allele in alleles)
    if note and REPEAT_STATUS_RANK.get(status, 0) < REPEAT_STATUS_RANK["review"]:
        return "review"
    return status


def _review_reason(alleles: list[dict[str, Any]], status: str) -> RepeatReviewReason | None:
    """Why a call reads ``review``: a count the catalogue cannot classify (an allele's own
    status), else the male chrX note that raised it. None for any other status."""
    if status != "review":
        return None
    if any(allele.get("status") == "review" for allele in alleles):
        return "outside_ranges"
    return "male_x_alleles"


def pathogenic_length(pathogenic_min: int | None, motif: str | None) -> int | None:
    """The pathogenic cut-off of a locus in bases: an allele of that length is as long as a
    pathogenic one, whatever motif it is made of."""
    return pathogenic_min * len(motif) if pathogenic_min is not None and motif else None


def repeat_inheritance_reading(
    alleles: list[dict[str, Any]],
    *,
    inheritance: str | None,
    sex: str | None,
    single_x: bool,
    expanded_bp: int | None,
) -> RepeatInheritanceReading | None:
    """What a call's pathogenic alleles say at the locus's inheritance (STRchive's), beside its
    status: a pathogenic allele beside a normal one does not explain a recessive disease.

    None without a pathogenic allele, and with one where that says nothing more: at a dominant
    locus one is enough, and an inheritance that is dominant as well as recessive, or not
    stated, does not decide.

    The other allele counts as normal only when it also is shorter than ``expanded_bp``, the
    pathogenic cut-off in bases: CoGA counts the catalogue's motif alone, so an allele expanded
    with another one (RFC1's ACAGG beside AAGGG) reads 0 repeats, and normal. An allele without
    a length cannot be told. ``single_x``: a man's chrX outside the pseudo-autosomal regions,
    where he carries one allele, which TRGT may write twice.
    """
    expanded = [allele for allele in alleles if allele.get("status") == "pathogenic"]
    if not expanded:
        return None
    modes = {mode.strip().upper() for mode in (inheritance or "").split(",")}
    x_linked = all(mode.startswith("X") for mode in modes)
    if x_linked and str(sex or "").lower() != "female":
        return "hemizygous" if single_x and len(_distinct_allele_sizes(alleles)) == 1 else "unresolved"
    if len(expanded) > 1:
        return "biallelic"
    if not x_linked and modes != {"AR"}:
        return None
    others = [allele for allele in alleles if allele is not expanded[0]]
    normal = bool(others) and all(
        allele.get("status") == "normal"
        and expanded_bp is not None
        and allele.get("bp_length") is not None
        and allele["bp_length"] < expanded_bp
        for allele in others
    )
    if not normal:
        return "unresolved"
    return "heterozygous" if x_linked else "one_of_two"


@dataclass(frozen=True, slots=True)
class ClassifiedCall:
    """A stored call as the family table and the genome track read it (``_classified_call``)."""

    alleles: list[dict[str, Any]]
    status: RepeatStatus
    review_reason: RepeatReviewReason | None
    inheritance_reading: RepeatInheritanceReading | None
    note: str | None


def _classified_call(
    row: Mapping[str, Any] | RowMapping, *, sex: str | None, assembly_name: str | None
) -> ClassifiedCall:
    """A stored call read against the catalogue row that classifies it
    (``_CALL_CATALOGUE_COLUMNS``): each count corrected by QA's correction for that row
    (``count_offset``, CLIN-57) before it is classified, each with its count-unit warning made
    from the corrected count, and the call's status with the male chrX note. A call whose alleles
    say nothing keeps its stored status."""
    warning_min = row.get("warning_min")
    pathogenic_min = row.get("pathogenic_min")
    ranges = {
        "benign_min": row.get("benign_min"),
        "benign_max": row.get("benign_max"),
        "pathogenic_max": row.get("pathogenic_max"),
        "premutation_min": row.get("premutation_min"),
    }
    alleles = _reclassify_repeat_alleles(
        row.get("alleles", []),
        warning_min=warning_min,
        pathogenic_min=pathogenic_min,
        count_offset=_as_int(row.get("count_offset")) or 0,
        **ranges,
    )
    alleles = _with_count_unit_warnings(
        alleles,
        warning_min=warning_min,
        pathogenic_min=pathogenic_min,
        **ranges,
    )
    chrom = str(row.get("chr") or "")
    position = int(row.get("start", 0))
    note = _male_x_allele_note(
        alleles, sex=sex, chrom=chrom, position=position, assembly_name=assembly_name
    )
    status = _call_status(alleles, note=note)
    if status == "unknown":
        status = row.get("status", "unknown")
    return ClassifiedCall(
        alleles=alleles,
        # A status classify_repeat_count gives, or the one stored with the call; the response
        # models refuse any other.
        status=cast(RepeatStatus, status),
        review_reason=_review_reason(alleles, status),
        inheritance_reading=repeat_inheritance_reading(
            alleles,
            inheritance=row.get("inheritance"),
            sex=sex,
            single_x=_is_male_hemizygous_locus(
                sex=sex, assembly_name=assembly_name, chrom=chrom, position=position
            ),
            expanded_bp=pathogenic_length(pathogenic_min, row.get("motif")),
        ),
        note=note,
    )
