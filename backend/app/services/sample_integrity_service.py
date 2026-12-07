"""Loader, application detection and pedigree resolution for sample-integrity QC.

CoGA runs several applications with different input modalities, so a single
generic QC is wrong. This layer resolves the application (long-read WGS family /
shallow-WGS PGT / monogenic NIPT / carrier couple (BEGECS) / single targeted),
picks the matching genotype callset (direct calls by their caller, GLIMPSE2 imputed, …), runs only
the checks that make sense for it, and — for NIPT — derives paternity from the
cfDNA classification instead of genotype relatedness. A sample without chrX genotypes
is sexed from the call the pipeline's ngs-bits made from its reads, stored with its
sequencing QC. The QC maths is in the pure ``sample_integrity_qc`` module.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import math
import re
from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from .clickhouse_family_variants import (
    GenotypeSampleScope,
    fetch_family_variant_sources,
    fetch_genotype_site_sample,
)
from .data_scope import normalize_chromosome
from .family_analysis_types import analysis_type_of, family_analyses
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .genotypes import NO_CALL, classify_genotype
from .haplotype_lineage_service import build_pedigree
from .metadata_service import get_family_record
from .access_control import CurrentUser
from .nipt import MONOGENIC_NIPT_ANALYSIS_TYPE, is_maternal_plasma, nipt_analysis_in_scope, resolve_nipt_trio
from .pgt_embryo_calls import normalize_sex
from .family_package_records import UNSPECIFIED_ANALYSIS
from .same_individual import persons, same_individual_pairs
from .small_variant_callsets import callset_preference
from .sample_integrity_qc import (
    FetalSexCheck,
    Genotype,
    NiptCategoryQc,
    PaternityCheck,
    PedigreeSpec,
    ReadSexCall,
    SampleIntegrityReport,
    SexCheck,
    _evaluate_sex,
    evaluate_fetal_sex,
    evaluate_nipt_category_qc,
    evaluate_paternity,
    evaluate_sample_integrity,
    identity_pairs,
    profile_for,
    reads_relatedness,
    resolve_application,
)

if TYPE_CHECKING:
    # Imported lazily where it runs: nipt_service pulls in the heavy analysis stack.
    from .nipt_service import SharedNiptAnalysis

logger = logging.getLogger(__name__)

# The genotypes the checks read: a fixed sample of up to QC_AUTOSOMAL_SITES sites spread
# over every autosome, for relatedness and Mendelian errors, and of up to QC_X_SITES on
# chrX outside the pseudo-autosomal regions, for sex (fetch_genotype_site_sample). The
# sample must span the genome. Siblings share 0, 1 or 2 haplotypes in blocks tens of Mb
# long, so the first 30,000 sites of chr1-3 would measure three such blocks, and sibling
# embryos would look like duplicates. A call with a GQ below MIN_GENOTYPE_QUALITY comes back
# as a no-call, which no check counts.
QC_AUTOSOMAL_SITES = 90_000
QC_X_SITES = 20_000
# A callset whose sampled sites lie on fewer autosomes than this covers part of the genome
# (one chromosome, a region): the checks still run on it, and the report warns that they
# read only that part (the owner's decision of 2026-10-27).
QC_MIN_AUTOSOMES = 20



# A family's genotype strings are a handful of distinct values ("0|1", "1/1", "./."), read
# over a million times for ten samples: each is parsed once, and its (immutable) genotype
# shared.
@functools.lru_cache(maxsize=1024)
def _parse_genotype(gt: str | None) -> Genotype | None:
    """Parse a phased (``0|1``), unphased (``0/1``) or haploid (``1``) GT; None unless
    every allele is called.

    The shared genotype classes decide what is a call. A haploid call -- a male's
    non-PAR chrX from callers that emit ploidy 1 -- is hemizygous and reads as the
    homozygote (``1`` -> (1, 1), ``0`` -> (0, 0)), so a haploid-called father is sexed
    rather than left indeterminate. A no-call, a half call (``./1``), a non-genotype
    and a call of more than two alleles stay None: missing data is never read as a
    genotype.
    """
    if classify_genotype(gt) == NO_CALL:
        return None
    alleles = re.split(r"[/|]", (gt or "").strip())
    if len(alleles) == 1:
        return (int(alleles[0]), int(alleles[0]))
    if len(alleles) != 2 or not all(allele.isdigit() for allele in alleles):
        return None
    return (int(alleles[0]), int(alleles[1]))


# The sites a probe reads of each of several callsets of one kind to tell which covers most of
# the QC's samples (``_choose_covering_source``).
QC_COVERAGE_PROBE_SITES = 2000


async def _choose_covering_source(
    context: FamilyMetadataContext, available: list[str], samples: list[str]
) -> str | None:
    """The callset the QC reads genotypes from: of the best kind the family holds (direct calls
    before a monogenic NIPT's per-sample calls before imputed genotypes, ``callset_preference``),
    the one with calls for the most of ``samples``, read at a fixed sample of its sites; among
    those, the known callers first. So a family sequenced short-read as a trio and long-read for
    the proband alone is checked on the trio's callset, never on one where the parents have no
    genotypes."""
    if not available:
        return None
    ranked = sorted(available, key=callset_preference)
    best_kind = callset_preference(ranked[0])[0]
    candidates = [name for name in ranked if callset_preference(name)[0] == best_kind]
    if len(candidates) == 1:
        return candidates[0]
    wanted = set(samples)
    coverage: dict[str, int] = {}
    for name in candidates:
        rows = await fetch_genotype_site_sample(
            context, scope="autosomes", limit=QC_COVERAGE_PROBE_SITES, source=name
        )
        coverage[name] = len({sample for *_site, sample_ids, _gts in rows for sample in sample_ids} & wanted)
    return min(candidates, key=lambda name: (-coverage[name], callset_preference(name)))


async def _load_genotype_sample(
    context: FamilyMetadataContext,
    scope: GenotypeSampleScope,
    limit: int,
    samples: list[str],
    source: str,
    *,
    read_as_reference: dict[str, int] | None = None,
    chromosomes: set[str] | None = None,
) -> dict[str, list[Genotype | None]]:
    """Each sample's genotypes at the sampled sites. ``read_as_reference``, when given,
    is told for each sample how many sites it was read as reference at without a call of
    its own (see ``_genotype_arrays``); ``chromosomes``, when given, the chromosomes the
    sampled sites lie on.

    The query runs on the event loop; the parse, a genotype per sample and site (over a
    million for ten samples), runs in a worker thread, so the loop serves other requests
    meanwhile."""
    rows = await fetch_genotype_site_sample(context, scope=scope, limit=limit, source=source)
    if chromosomes is not None:
        chromosomes.update(normalize_chromosome(str(row[0])) for row in rows)
    return await asyncio.to_thread(_genotype_arrays, rows, samples, read_as_reference)


def _genotype_arrays(
    rows: list[tuple[str, int, str, str, list[str], list[str]]],
    samples: list[str],
    read_as_reference: dict[str, int] | None,
) -> dict[str, list[Genotype | None]]:
    """Each sample's genotypes at the sites of ``rows`` (``fetch_genotype_site_sample``'s),
    in their order."""
    # A sample without a call at a site of a callset stored one file per sample (a
    # monogenic NIPT's, or the long-read pipeline's per-sample callsets read as one) had no
    # alt read there that its caller reported: reference, as a joint VCF would have called
    # it. A joint VCF calls each of its samples at every site, so there it never happens.
    # A sample with no call at any site read has no file in the callset (it was not
    # sequenced): its genotypes stay missing, never reference.
    called = {sample for _chrom, _pos, _ref, _alt, sample_ids, _gts in rows for sample in sample_ids}
    arrays: dict[str, list[Genotype | None]] = {sample: [] for sample in samples}
    for _chrom, _pos, _ref, _alt, sample_ids, gts in rows:
        gt_by_sample = dict(zip(sample_ids, gts))
        for sample in samples:
            gt = gt_by_sample.get(sample)
            if gt is None and sample in called:
                gt = "0/0"
                if read_as_reference is not None:
                    read_as_reference[sample] = read_as_reference.get(sample, 0) + 1
            arrays[sample].append(_parse_genotype(gt))
    return arrays


def _per_sample_callset_note(read_as_reference: dict[str, int], sites: int) -> str | None:
    """The note a relatedness reading needs when its call set was made one sample at a
    time: a missing record is read as reference, and a site without reads is one too."""
    shares = {sample: count / sites for sample, count in read_as_reference.items() if count and sites}
    if not shares:
        return None
    described = ", ".join(f"{sample} at {share:.0%}" for sample, share in sorted(shares.items()))
    return (
        "The call set was made one sample at a time (no joint VCF). Where a sample's own file "
        f"has no record ({described} of the sites read), the checks read it as reference, as a "
        "joint VCF calls a covered site. A site without reads is read that way too, which "
        "lowers the kinship: on low-coverage data, unrelated does not exclude a relationship."
    )


def _partial_genome_note(autosomes: int) -> str:
    """The warning a sample spanning fewer than ``QC_MIN_AUTOSOMES`` autosomes needs: a
    fixed sentence, frozen into the signed report with the rest of it."""
    return (
        f"The callset covers part of the genome: its sites lie on {autosomes} of the 22 "
        "autosomes, so the checks read only that part."
    )


def _build_pedigree_spec(context: FamilyMetadataContext) -> PedigreeSpec:
    recorded_sex = {
        str(row["sample_id"]): str(row.get("sex") or "")
        for row in context.sample_rows
        if row.get("sample_id")
    }
    pedigree = build_pedigree(context.sample_rows, context.relationship_rows)
    return PedigreeSpec(
        recorded_sex=recorded_sex,
        parents_of=pedigree.parents_of,
        roles=pedigree.roles,
        same_individual=same_individual_pairs(context.relationship_rows),
        mixtures=frozenset(
            str(row["sample_id"])
            for row in context.sample_rows
            if row.get("sample_id") and is_maternal_plasma(row.get("sample_metadata"))
        ),
    )


# What the PGT pipeline's qc dataset stores of ngs-bits SampleGender
# (family_package_qc.parse_ngsbits_sample_gender_text), under
# samples.metadata.sequencing_qc.sex_check.
_NGSBITS_SEX_METHOD = "ngs-bits SampleGender"
_READ_SEXES = {"male", "female", "indeterminate"}


def _stored_count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _stored_ratio(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _read_sex_call(sample_metadata: object, analyses: Sequence[str]) -> ReadSexCall | None:
    """The sex the pipeline's ngs-bits read off a sample's chrY/chrX read ratio, from what
    the ``qc`` dataset of one of ``analyses`` stored on the sample
    (``samples.metadata.sequencing_qc``, per analysis): the first of ``analyses``, in their
    order (the analyses the QC is run for, sorted by key, then a package's that named none),
    whose QC holds an ngs-bits call. None without one (the message the check gives names
    ngs-bits)."""
    by_analysis = sample_metadata.get("sequencing_qc") if isinstance(sample_metadata, dict) else None
    if not isinstance(by_analysis, dict):
        return None
    recorded = [by_analysis.get(analysis) for analysis in analyses]
    stored = next(
        (
            qc["sex_check"]
            for qc in recorded
            if isinstance(qc, dict)
            and isinstance(qc.get("sex_check"), dict)
            and qc["sex_check"].get("method") == _NGSBITS_SEX_METHOD
        ),
        None,
    )
    if stored is None:
        return None
    inferred = stored.get("inferred_sex")
    if not isinstance(inferred, str) or inferred.strip().lower() not in _READ_SEXES:
        return None
    return ReadSexCall(
        inferred_sex=inferred.strip().lower(),
        reads_chry=_stored_count(stored.get("reads_chry")),
        reads_chrx=_stored_count(stored.get("reads_chrx")),
        ratio_chry_chrx=_stored_ratio(stored.get("ratio_chry_chrx")),
    )


def sex_call_analyses(analyses: Iterable[str]) -> list[str]:
    """The analyses whose sequencing QC the sex check reads an ngs-bits call from, in the order
    they are read (``_read_sex_call``: the first holding one answers): ``analyses``, those the QC
    is run for, sorted by key, then a package's that named none (``UNSPECIFIED_ANALYSIS``). Sorted,
    so a family whose analyses each stored a call is sexed from the same analysis's call in every
    process: a family's analyses are a set, whose order varies from one process to the next."""
    return list(dict.fromkeys([*sorted(analyses), UNSPECIFIED_ANALYSIS]))


def _read_sex_calls(context: FamilyMetadataContext, analyses: Sequence[str]) -> dict[str, ReadSexCall]:
    """Each member's ngs-bits sex, for the sex check of a sample without chrX genotypes, as
    the QC of ``analyses`` recorded it."""
    calls: dict[str, ReadSexCall] = {}
    for row in context.sample_rows:
        call = _read_sex_call(row.get("sample_metadata"), analyses)
        if row.get("sample_id") and call is not None:
            calls[str(row["sample_id"])] = call
    return calls


async def _nipt_parent_sex_checks(
    context: FamilyMetadataContext,
    *,
    parents: list[str],
    notes: list[str],
    genotype_source_held: Callable[[str], bool] | None = None,
) -> list[SexCheck]:
    """Sex the NIPT parents from X-SNV zygosity (father hemizygous → male; the
    cfDNA maternal-plasma sample is ~all maternal so reads female-het).

    Without an assembly or a genotype callset there is nothing to read, and no check: the
    cfDNA checks lack data then too, and gate sign-out themselves. When the genotypes
    cannot be read, the error is logged by its kind, each parent's sex reads
    "indeterminate", as for a parent without chrX calls, and ``notes`` is given the fixed
    note. No relatedness check anchors a NIPT parent, so the sign-out gate asks for a
    reason (report_signout_service._unverifiable_swap_checks).
    """
    present = [p for p in parents if p and p in context.sample_name_to_uuid]
    if not present or not context.assembly_name:
        return []
    recorded = {
        str(row["sample_id"]): str(row.get("sex") or "")
        for row in context.sample_rows
        if row.get("sample_id")
    }
    try:
        available = await fetch_family_variant_sources(context)
        if genotype_source_held is not None:
            available = [source for source in available if genotype_source_held(source)]
        source = await _choose_covering_source(context, available, present)
        if not source:
            return []
        x_genotypes = await _load_genotype_sample(context, "chrX", QC_X_SITES, present, source)
    except Exception as exc:  # noqa: BLE001 — degrade to a warning, never 500 the page
        # Named, not quoted: a failed query's text holds its parameters. The note and the
        # checks are frozen into the signed report, so they are fixed sentences.
        logger.warning(
            "NIPT parents' sex could not be checked for family %s: %s",
            context.family_uuid,
            describe_error(exc),
        )
        notes.append("The NIPT parents' sex could not be checked.")
        return [
            SexCheck(
                sample_id=pid,
                recorded_sex=normalize_sex(recorded.get(pid)),
                inferred_sex="indeterminate",
                x_het_rate=None,
                x_sites=0,
                status="skip",
                # One clause, so the gate can name the sample before it without a second
                # colon.
                message="The genotypes could not be loaded, so the sex could not be checked.",
            )
            for pid in present
        ]
    return [
        _evaluate_sex(pid, normalize_sex(recorded.get(pid)), x_genotypes.get(pid)) for pid in present
    ]


async def _nipt_checks(
    session: AsyncSession,
    *,
    family,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    context: FamilyMetadataContext,
    notes: list[str],
    nipt_analysis: str | None,
    shared_nipt: SharedNiptAnalysis | None = None,
    genotype_source_held: Callable[[str], bool] | None = None,
) -> tuple[PaternityCheck | None, FetalSexCheck | None, NiptCategoryQc | None, list[SexCheck]]:
    """NIPT cfDNA integrity of the monogenic NIPT ``nipt_analysis`` (one pregnancy's, by its
    key): paternity (cat 7/8), fetal sex (paternal X), category distribution QC, and germline
    parent sex (X zygosity). ``notes`` is given the note of a parent sex check that could not
    run."""
    trio = resolve_nipt_trio(family, nipt_analysis)
    if trio is None:
        return None, None, None, []
    # Imported lazily: nipt_service pulls in the heavy analysis stack.
    from .nipt_service import run_family_nipt_analysis

    result = await run_family_nipt_analysis(
        session,
        family_id=family_id,
        user=user,
        project_id=project_id,
        shared_nipt=shared_nipt,
        analysis=nipt_analysis,
    )
    # Only sites with a confident father call, where the mother does not carry the
    # allele and a transmitted allele could not have been missed, count.
    evidence = result.paternal_transmission
    paternity = evaluate_paternity(
        trio.father_sample_id,
        hom_alt_transmitted=evidence.hom_alt_transmitted,
        hom_alt_not_transmitted=evidence.hom_alt_not_transmitted,
        het_transmitted=evidence.het_transmitted,
        het_not_transmitted=evidence.het_not_transmitted,
        without_plasma_depth=evidence.without_plasma_depth,
    )
    fs = result.fetal_sex
    fetal_sex = evaluate_fetal_sex(
        fs.inferred, fs.x_transmitted, fs.x_not_transmitted, fs.informative_sites
    )
    category_qc = evaluate_nipt_category_qc(result.category_counts)
    # The cfDNA sample is the maternal-plasma (mostly maternal) — sex it as the
    # mother; there is no separate maternal germline sample in the NIPT model.
    parent_sex = await _nipt_parent_sex_checks(
        context,
        parents=[trio.father_sample_id, trio.cfdna_sample_id],
        notes=notes,
        genotype_source_held=genotype_source_held,
    )
    return paternity, fetal_sex, category_qc, parent_sex


async def get_family_sample_integrity_qc(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    shared_nipt: SharedNiptAnalysis | None = None,
    genotype_source_held: Callable[[str], bool] | None = None,
    analysis: str | None = None,
) -> SampleIntegrityReport:
    """The family's sample-integrity QC. A monogenic NIPT family's NIPT checks read
    ``shared_nipt``'s analysis when given one: a sign-out's, which its record's NIPT section
    reads too.

    The QC of one of the family's analyses (``analysis``, its key: a sign-out of it, or the page
    of one pregnancy) is that analysis's: its application is read from the analysis alone, the
    genotypes from a callset of its own (``genotype_source_held``, ``signout_scope``), and its
    members are checked: a member only another analysis's package lists is not
    (``AnalysisScope.left_out_members``: another pregnancy's plasma and fetus). The NIPT checks
    are those of one pregnancy's monogenic NIPT: ``analysis``, or the family's only one
    (``nipt.nipt_analysis_in_scope``); a family that holds one per pregnancy of several is
    checked one pregnancy at a time (``AnalysisNotNamed`` without one)."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id, analysis=analysis
    )
    family = await get_family_record(session, family_id, user)
    metadata = family.metadata
    # The analyses the QC is run for, by key: the one named, else the family's.
    analyses = sorted(family_analyses(metadata)) if analysis is None else [analysis]
    types = {analysis_type_of(key) for key in analyses}
    qc_analyses = sex_call_analyses(analyses)

    spec = _build_pedigree_spec(context)
    pedigree = build_pedigree(context.sample_rows, context.relationship_rows)
    samples = sorted(name for name in context.sample_name_to_uuid if name not in context.scope.left_out_members)

    application = resolve_application(
        analysis_types=types,
        roles=pedigree.roles,
        parents_of=pedigree.parents_of,
        person_count=len(persons(samples, spec.same_individual)),
    )
    profile = profile_for(application)

    # The notes are frozen into the signed report snapshot with the rest of the report. A
    # check that could not run says so in a fixed sentence, never with the error's text: a
    # failed query's text quotes its SQL and parameters. The warning logged beside it names
    # the error.
    service_notes: list[str] = []
    paternity_check: PaternityCheck | None = None
    fetal_sex_check: FetalSexCheck | None = None
    category_qc_check: NiptCategoryQc | None = None
    nipt_parent_sex_checks: list[SexCheck] = []
    if profile.run_paternity:
        # The pregnancy whose monogenic NIPT is checked: named, or the family's only one.
        nipt_analysis = nipt_analysis_in_scope(metadata, MONOGENIC_NIPT_ANALYSIS_TYPE, analysis)
        try:
            # In a savepoint: the NIPT analysis reads the family and the assay's artifact list
            # from Postgres, and a database error there aborts the transaction, which a
            # sign-out reads on in. Rolled back to the savepoint, it reads like the step's
            # other failures (the note below) and the sign-out goes on.
            async with session.begin_nested():
                nipt_checks = await _nipt_checks(
                    session,
                    family=family,
                    family_id=family_id,
                    user=user,
                    project_id=project_id,
                    context=context,
                    notes=service_notes,
                    nipt_analysis=nipt_analysis,
                    shared_nipt=shared_nipt,
                    genotype_source_held=genotype_source_held,
                )
            paternity_check, fetal_sex_check, category_qc_check, nipt_parent_sex_checks = nipt_checks
        except Exception as exc:  # noqa: BLE001 — degrade to a warning, never 500 the page
            # Named, not quoted: a failed query's text holds its parameters.
            logger.warning(
                "NIPT cfDNA QC could not run for family %s: %s", context.family_uuid, describe_error(exc)
            )
            service_notes.append("NIPT cfDNA analysis could not run.")

    autosomal: dict[str, list[Genotype | None]] = {sample: [] for sample in samples}
    x_genotypes: dict[str, list[Genotype | None]] = {sample: [] for sample in samples}
    genotype_source: str | None = None
    # Relatedness is read from the genotypes when the profile reads it, or when two samples of one
    # person are compared, as for every application (``identity_pairs``).
    relatedness_read = reads_relatedness(profile, spec, samples)
    needs_genotypes = profile.run_sex or relatedness_read
    if needs_genotypes and context.assembly_name and samples:
        try:
            available = await fetch_family_variant_sources(context)
            if genotype_source_held is not None:
                available = [source for source in available if genotype_source_held(source)]
            genotype_source = await _choose_covering_source(context, available, samples)
            if genotype_source:
                read_as_reference: dict[str, int] = {}
                autosomes: set[str] = set()
                autosomal = await _load_genotype_sample(
                    context,
                    "autosomes",
                    QC_AUTOSOMAL_SITES,
                    samples,
                    genotype_source,
                    read_as_reference=read_as_reference,
                    chromosomes=autosomes,
                )
                if autosomes and len(autosomes) < QC_MIN_AUTOSOMES and relatedness_read:
                    service_notes.append(_partial_genome_note(len(autosomes)))
                x_genotypes = await _load_genotype_sample(
                    context, "chrX", QC_X_SITES, samples, genotype_source
                )
                sites = max((len(values) for values in autosomal.values()), default=0)
                note = _per_sample_callset_note(read_as_reference, sites)
                if note is not None and (profile.run_relatedness or identity_pairs(spec, samples)):
                    service_notes.append(note)
        except Exception as exc:  # noqa: BLE001 — degrade to a warning, never 500 the page
            logger.warning(
                "Genotypes could not be loaded for family %s: %s", context.family_uuid, describe_error(exc)
            )
            service_notes.append("Genotypes could not be loaded.")
            autosomal = {sample: [] for sample in samples}
            x_genotypes = {sample: [] for sample in samples}

    # Relatedness over every pair of samples and the Mendelian checks are pure CPU work over
    # the genotypes: they run in a worker thread, so the event loop serves other requests
    # meanwhile.
    return await asyncio.to_thread(
        evaluate_sample_integrity,
        autosomal,
        x_genotypes,
        spec,
        profile=profile,
        genotype_source=genotype_source,
        paternity_check=paternity_check,
        fetal_sex_check=fetal_sex_check,
        category_qc_check=category_qc_check,
        extra_sex_checks=nipt_parent_sex_checks,
        extra_notes=service_notes,
        # A sample without chrX genotypes (an imputed PGT callset holds the autosomes alone)
        # is sexed from the sex the pipeline's ngs-bits read off its reads.
        read_sex=_read_sex_calls(context, qc_analyses),
    )
