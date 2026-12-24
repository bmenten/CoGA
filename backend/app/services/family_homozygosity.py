"""A family's long homozygous stretches, what they say of the relatedness of a member's parents, and
the regions where a child shows one parent's alleles alone (REQ-QC-012): what the Sample QC page
shows and the signed record freezes.

A pointer, never a conclusion. Each result is one of three things, told apart in words: something is
marked, nothing is marked (which excludes neither uniparental disomy nor related parents), or it was
not read, with the reason. A family the reading does not cover is *not assessed*: it reads direct
calls of a whole genome, never imputed genotypes, a maternal plasma, a carrier couple or enriched
targets.

It reads the genotypes of the callset the Sample QC chose (``SampleIntegrityReport.genotype_source``)
and takes that QC's word for who is whose child: a trio that fails its relatedness or its Mendelian
check is not read, because a wrong parent looks like uniparental disomy everywhere, nor is one whose
parents' samples the sex does not tell apart: exchanged, they pass both checks and name the wrong
parent.

The parents' relatedness is a sensitive finding. It is shown to those who read the Sample QC, and
nothing here logs any of it.
"""

from __future__ import annotations

from fastapi import HTTPException

from ..schemas.homozygosity import (
    FamilyHomozygosityOut,
    HomozygosityLimitsOut,
    HomozygousStretchOut,
    MemberHomozygosityOut,
    OneParentRegionOut,
    TrioOriginOut,
)
from .analysis_scope import analysis_holding
from .assembly_lengths import chromosome_lengths
from .clickhouse_family_homozygosity import Trio, deletions_over, read_family_genotypes
from .family_analysis_types import WHOLE_GENOME_ANALYSIS_TYPES, analysis_types_read
from .family_metadata_context import FamilyMetadataContext
from .homozygosity import (
    AUTOSOMES,
    FIRST_COUSINS,
    FIRST_DEGREE,
    MAX_DELETION_DEPTH,
    MAX_GAP,
    MAX_ONE_CHROMOSOME_SHARE,
    MIN_DEPTH,
    MIN_HOMOZYGOUS_SHARE,
    MIN_LENGTH,
    MIN_NAMED_SHARE,
    MIN_ONE_PARENT_SHARE,
    MIN_ONE_PARENT_SITES,
    MIN_WINDOW_SNVS,
    SECOND_DEGREE,
    WARNING_SHARE,
    WINDOW,
    MemberReading,
    OneParentRegion,
    Relatedness,
    TrioReading,
    parents_relatedness,
)
from .pedigree_relationships import pair_key
from .sample_integrity_qc import (
    MIN_GENOTYPE_QUALITY,
    ApplicationKind,
    SampleIntegrityReport,
    sampled_parents,
)
from .sample_integrity_service import GENOTYPES_UNREAD_NOTE, pedigree_spec
from .small_variant_callsets import is_direct_callset

_SHORTEST = f"{MIN_LENGTH // 1_000_000} Mb"

# Why a family is not assessed, by its application; every other application is read.
_APPLICATIONS_NOT_READ: dict[ApplicationKind, str] = {
    "pgt": "Not assessed in PGT: an embryo's genotypes are imputed.",
    "nipt": "Not assessed in NIPT: a maternal plasma mixes two genomes.",
    "cnipt": "Not assessed in NIPT: a maternal plasma mixes two genomes.",
    "couple": "Not assessed for a carrier couple.",
}
_NO_DIRECT_CALLS = "Not assessed: the family has no directly called small variants to read."
_NOT_A_WHOLE_GENOME = "Not assessed: only the small variants of a whole-genome analysis are read."

_NO_CALLS = "Not read: the callset holds no call of this sample."
_TOO_FEW_CALLS = "Not read: the callset holds too few calls of this sample."
_TRIO_DOES_NOT_FIT = (
    "Not read: the samples do not fit the pedigree. A wrong or swapped sample does that, and so can "
    "uniparental disomy of a large chromosome: see whether the child is homozygous over a whole chromosome."
)
_PARENTS_EXCHANGED = (
    "Not read: the sex of a parent's sample does not fit the pedigree, so its alleles cannot be called the father's "
    "or the mother's."
)
_TRIO_NOT_CHECKED = "Not read: whether the samples are a child's, its father's and its mother's could not be checked."
_TRIO_TOO_FEW_SITES = "Not read: too few sites tell the parents' alleles apart."

SENSITIVE_FINDING = (
    "Sensitive finding: follow the laboratory's written policy before you discuss or report it."
)
EXPECTED_SHARES = (
    f"Expected share of the autosomes: {FIRST_COUSINS.expected_share:.2%} for a child of {FIRST_COUSINS.name}, "
    f"{SECOND_DEGREE.expected_share:.1%} of {SECOND_DEGREE.name}, and {FIRST_DEGREE.expected_share:.0%} of "
    f"{FIRST_DEGREE.name}. A relationship is named when the measured share lies between half and twice its own."
)
NOT_SHOWN = (
    f"Not shown: mosaic uniparental disomy, stretches and regions shorter than {_SHORTEST}, chromosome X, and, "
    "without both parents, uniparental disomy that leaves no homozygous stretch. An empty result excludes neither "
    "uniparental disomy nor related parents."
)

LIMITS = HomozygosityLimitsOut(
    window=WINDOW,
    min_length=MIN_LENGTH,
    max_gap=MAX_GAP,
    min_genotype_quality=MIN_GENOTYPE_QUALITY,
    min_depth=MIN_DEPTH,
    min_window_snvs=MIN_WINDOW_SNVS,
    min_homozygous_share=MIN_HOMOZYGOUS_SHARE,
    min_one_parent_share=MIN_ONE_PARENT_SHARE,
    min_one_parent_sites=MIN_ONE_PARENT_SITES,
    max_deletion_depth=MAX_DELETION_DEPTH,
    min_named_share=MIN_NAMED_SHARE,
    max_one_chromosome_share=MAX_ONE_CHROMOSOME_SHARE,
    warning_share=WARNING_SHARE,
)


async def family_homozygosity(context: FamilyMetadataContext, qc: SampleIntegrityReport) -> FamilyHomozygosityOut:
    """The reading of the family, on the callset ``qc``, its Sample QC, read its genotypes from."""
    if qc.application in _APPLICATIONS_NOT_READ:
        return _not_assessed(_APPLICATIONS_NOT_READ[qc.application])
    if GENOTYPES_UNREAD_NOTE in qc.notes:
        raise HTTPException(status_code=503, detail="The genotypes could not be read. Try again.")
    assembly_name, source = context.assembly_name, qc.genotype_source
    if assembly_name is None or source is None or not is_direct_callset(source):
        return _not_assessed(_NO_DIRECT_CALLS)
    if not _of_a_whole_genome(context, source):
        return _not_assessed(_NOT_A_WHOLE_GENOME)

    spec = pedigree_spec(context)
    samples = [
        sample
        for row in context.sample_rows
        if (sample := row["sample_id"]) not in context.scope.left_out_members and sample not in spec.mixtures
    ]
    trios: list[Trio] = [
        (child, parents["father"], parents["mother"])
        for child, parents in sampled_parents(spec, samples).items()
        if parents.keys() >= {"father", "mother"}
    ]
    refused = {trio: why_not for trio in trios if (why_not := _why_trio_not_read(qc, trio)) is not None}
    reading = await read_family_genotypes(
        context,
        assembly_name=assembly_name,
        source=source,
        members=samples,
        trios=[trio for trio in trios if trio not in refused],
    )
    lengths = chromosome_lengths(assembly_name) or {}
    return FamilyHomozygosityOut(
        status="assessed",
        message=None,
        callset=source,
        members=[_member(sample, reading.members.get(sample)) for sample in samples],
        trios=[
            _unread_trio(trio, refused[trio]) if trio in refused else await _trio(context, trio, reading.trios[trio])
            for trio in trios
        ],
        expected=EXPECTED_SHARES,
        not_shown=NOT_SHOWN,
        chromosome_lengths={name: lengths[name] for name in AUTOSOMES if name in lengths},
        limits=LIMITS,
    )


def _not_assessed(message: str) -> FamilyHomozygosityOut:
    return FamilyHomozygosityOut(
        status="not_assessed",
        message=message,
        callset=None,
        members=[],
        trios=[],
        expected=EXPECTED_SHARES,
        not_shown=NOT_SHOWN,
        chromosome_lengths={},
        limits=LIMITS,
    )


def _of_a_whole_genome(context: FamilyMetadataContext, source: str) -> bool:
    """Whether the callset is of a whole-genome analysis: the one whose package lists it, else the
    one read, else every analysis the family holds must be one."""
    metadata = context.family_metadata
    analysis = analysis_holding(metadata, "small_variants", source) or context.scope.analysis
    types = analysis_types_read(analysis, metadata)
    return bool(types) and types.issubset(WHOLE_GENOME_ANALYSIS_TYPES)


def _megabases(length: int) -> str:
    return f"{length / 1_000_000:,.1f} Mb"


def _chromosomes(names: tuple[str, ...]) -> str:
    return f"chromosome{'s' if len(names) > 1 else ''} {', '.join(names)}"


# --- A member's stretches -----------------------------------------------------------------------


def _member(sample: str, reading: MemberReading | None) -> MemberHomozygosityOut:
    """``reading`` of ``sample``; None: the callset holds no call of it."""
    if reading is None or (relatedness := parents_relatedness(reading)) is None:
        return MemberHomozygosityOut(
            sample_id=sample,
            message=_NO_CALLS if reading is None else _TOO_FEW_CALLS,
            stretches=[],
            total_length=0,
            read_length=0,
            share=None,
            not_read=list(AUTOSOMES),
            relationships=[],
            relatedness=None,
            warning=None,
        )
    total = reading.total_length
    share = total / reading.read_length
    message = f"No homozygous stretch of {_SHORTEST} or more."
    if count := len(reading.stretches):
        message = (
            f"{count} homozygous stretch{'es' if count > 1 else ''} of {_SHORTEST} or more: {_megabases(total)}, "
            f"{share:.1%} of the {_megabases(reading.read_length)} read."
        )
    if reading.not_read:
        message += f" Not read: {_chromosomes(reading.not_read)}."
    return MemberHomozygosityOut(
        sample_id=sample,
        message=message,
        stretches=[
            HomozygousStretchOut(
                chromosome=stretch.chromosome,
                start=stretch.start,
                end=stretch.end,
                het_share=stretch.het_share,
                depth_ratio=stretch.depth_ratio,
            )
            for stretch in reading.stretches
        ],
        total_length=total,
        read_length=reading.read_length,
        share=round(share, 4),
        not_read=list(reading.not_read),
        relationships=[relationship.name for relationship in relatedness.relationships],
        relatedness=_relatedness_words(relatedness, sum(stretch.fits_deletion for stretch in reading.stretches)),
        warning=SENSITIVE_FINDING if relatedness.sensitive else None,
    )


_NO_RELATIONSHIP_WORDS = {
    "not_whole_genome": "No relationship of the parents is named, because not every autosome was read.",
    "too_little": "Too little to name a relationship of the parents, which does not show that they are unrelated.",
    "one_chromosome": (
        "No relationship of the parents is named, because half of the length or more lies on one chromosome: related "
        "parents usually leave stretches on several, uniparental disomy on one."
    ),
}
_ON_ONE_CHROMOSOME = " All of it lies on one chromosome: chance, distant relatives or uniparental disomy can leave that."


def _relatedness_words(relatedness: Relatedness, deletions: int) -> str:
    """What the share says of the parents: never one relationship alone. ``deletions`` of the
    member's stretches fit a deletion of one copy, and do not count."""
    words = _named_relationships(relatedness)
    if relatedness.on_one_chromosome == 1 and relatedness.why_not != "one_chromosome":
        words += _ON_ONE_CHROMOSOME
    if deletions:
        left_out = f"{deletions} stretches" if deletions > 1 else "the stretch"
        words += f" Worked out without {left_out} whose depth fits a deletion of one copy."
    return words


def _named_relationships(relatedness: Relatedness) -> str:
    if relatedness.why_not is not None:
        return _NO_RELATIONSHIP_WORDS[relatedness.why_not]
    if relatedness.above_all:
        return "This is more than the child of any two relatives is expected to hold: check the sample."
    names = [relationship.name for relationship in relatedness.relationships]
    if len(names) == 1:
        names.append("relatives in more than one way")
    return f"This share fits a child whose parents are {', or '.join(names)}."


# --- A child's alleles from its parents ---------------------------------------------------------


def _why_trio_not_read(qc: SampleIntegrityReport, trio: Trio) -> str | None:
    """Why the trio is not read; None when the Sample QC found each parent the child's, no excess of
    Mendelian errors, and by the sex of their samples which one is the father."""
    child, father, mother = trio
    pairs = {pair_key(child, parent) for parent in (father, mother)}
    checks = [check.status for check in qc.relatedness_checks if (check.sample_a, check.sample_b) in pairs]
    mendelian = [check.status for check in qc.mendelian_checks if check.child == child]
    if "fail" in (*checks, *mendelian):
        return _TRIO_DOES_NOT_FIT
    inferred = {check.sample_id: check.inferred_sex for check in qc.sex_checks}
    if inferred.get(father) == "female" or inferred.get(mother) == "male":
        return _PARENTS_EXCHANGED
    # One of the two confirmed tells which is which: both are the child's parents.
    told_apart = inferred.get(father) == "male" or inferred.get(mother) == "female"
    if checks != ["pass", "pass"] or not mendelian or not told_apart:
        return _TRIO_NOT_CHECKED
    return None


def _unread_trio(trio: Trio, message: str) -> TrioOriginOut:
    child, father, mother = trio
    return TrioOriginOut(child=child, father=father, mother=mother, read=False, message=message, regions=[], not_read=[])


async def _trio(context: FamilyMetadataContext, trio: Trio, reading: TrioReading) -> TrioOriginOut:
    if len(reading.not_read) == len(AUTOSOMES):
        return _unread_trio(trio, _TRIO_TOO_FEW_SITES)
    child, father, mother = trio
    marked = {region.chromosome for region in reading.regions}
    on = "all 22 autosomes"
    if marked or reading.not_read:
        on = f"the {'other ' if marked else ''}{len(AUTOSOMES) - len(marked | {*reading.not_read})} autosomes read"
    message = f"Both parents' alleles are seen on {on}."
    if reading.not_read:
        message += f" Not read: {_chromosomes(reading.not_read)}."
    return TrioOriginOut(
        child=child,
        father=father,
        mother=mother,
        read=True,
        message=message,
        regions=[_region(trio, region, await deletions_over(context, child, region)) for region in reading.regions],
        not_read=list(reading.not_read),
    )


def _region(trio: Trio, region: OneParentRegion, deletions: list[str]) -> OneParentRegionOut:
    child, father, mother = trio
    seen, other = (father, "mother") if region.parent == "father" else (mother, "father")
    sentences = [
        f"Chromosome {region.chromosome}, {region.start / 1_000_000:.1f} to {region.end / 1_000_000:.1f} Mb: at "
        f"{region.supporting:,} of the {region.sites:,} sites that can tell, {child} shows only {seen}'s allele."
    ]
    depth = f"Depth there: {region.depth_ratio:.2f} of the genome's" if region.depth_ratio is not None else None
    if region.fits_deletion:
        sentences.append(f"{depth}, which fits a deletion of the {other}'s copy and not uniparental disomy.")
    else:
        sentences += [
            f"This fits uniparental disomy, both copies from the {region.parent}, or a deletion of the {other}'s copy.",
            f"{depth}, which does not fit a deletion." if depth else "The callset gives no depth to tell the two apart.",
        ]
    if deletions:
        sentences.append(f"CoGA holds a deletion over it: {'; '.join(deletions)}.")
    sentences.append("Confirm it by another method.")
    return OneParentRegionOut(
        chromosome=region.chromosome,
        start=region.start,
        end=region.end,
        parent=region.parent,
        sites=region.sites,
        supporting=region.supporting,
        depth_ratio=region.depth_ratio,
        reading="deletion" if region.fits_deletion else "possible_upd",
        deletions=deletions,
        message=" ".join(sentences),
    )
