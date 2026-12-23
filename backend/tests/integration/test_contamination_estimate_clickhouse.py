"""The contamination estimate's sites against real ClickHouse (REQ-QC-011).

``fetch_common_site_depths`` reads the family's common autosomal SNVs with the gnomAD frequency
of the annotation each row was imported with. This writes a synthetic family with common and rare
sites, sites the estimate leaves out, another family with the same variants under another
annotation, and a variant stored under two projects, and checks what is read and what the QC
report then shows. Synthetic data only.
"""

from __future__ import annotations

import types
from typing import Any
from uuid import uuid4

import pytest

from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.contamination_estimate import SampleSiteDepths
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests.integration._datastores import run_closing_stores, write_small_variants

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_SAMPLES = ["PROBAND", "MOTHER"]


def _record(
    chrom: str,
    pos: int,
    calls: list[tuple[str, list[int], float | None]],
    *,
    af: float | None,
    alt: str = "G",
    source: str = "clair3",
    max_af: float | None = None,
) -> SmallVariantRecord:
    frequencies = {name: value for name, value in (("gnomad_af", af), ("max_af", max_af)) if value is not None}
    # The transcript the frequency stands on comes after one without any.
    annotations: list[dict[str, Any]] = [
        {"gene_symbol": "SYNTH", "transcript_id": "ENST_OTHER"},
        {"gene_symbol": "SYNTH", "transcript_id": "ENST_SYNTH", "population_frequencies": frequencies},
    ]
    return SmallVariantRecord(
        variant_key=None,
        variant_id=f"{chrom}-{pos}-A-{alt}",
        chr=chrom,
        start=pos,
        end=pos,
        ref="A",
        alt=alt,
        source=source,
        rsid=None,
        filters=["PASS"],
        gene_symbols=["SYNTH"],
        annotations=annotations,
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=gq, dp=sum(ad), af=[], ad=ad, ps=None)
            for sample, (gt, ad, gq) in zip(_SAMPLES, calls)
        ],
        qual=100.0,
    )


def _context(family: str, projects: list[str]) -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid=family,
        family_id=f"FAM-{family[:8]}",
        project_ids=projects,
        sample_rows=[
            {"sample_id": "PROBAND", "role": "proband", "sex": "female"},
            {"sample_id": "MOTHER", "role": "mother", "sex": "female"},
        ],
        sample_uuid_to_name={s: s for s in _SAMPLES},
        sample_name_to_uuid={s: s for s in _SAMPLES},
        affected_sample_names=["PROBAND"],
        assembly_id=str(uuid4()),
        assembly_name=_ASSEMBLY,
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": "MOTHER", "sample_id_b": "PROBAND", "role_a": "mother"}
        ],
    )


def test_the_estimate_reads_the_familys_common_sites(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import sample_integrity_service
    from backend.app.services.clickhouse_family_genotypes import fetch_common_site_depths
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables

    hom, het = ("1/1", [1, 29], 99.0), ("0/1", [15, 15], 60.0)
    read = _record("chr1", 1_000, [hom, het], af=0.5)
    left_out = [
        _record("chr2", 1_000, [hom, hom], af=0.01),  # rare
        _record("chr2", 2_000, [hom, hom], af=None),  # no frequency
        _record("chr2", 3_000, [hom, hom], af=0.97),  # nearly everyone's
        _record("chrX", 90_000_000, [hom, hom], af=0.5),
        _record("chr2", 4_000, [hom, hom], af=0.5, alt="GT"),  # an insertion
        _record("chr2", 5_000, [hom, hom], af=0.5, source="deepvariant"),  # another callset
        # A call below GQ 20, and one without the depths of both alleles.
        _record("chr2", 6_000, [("1/1", [1, 29], 19.0), ("1/1", [], 99.0)], af=0.5),
    ]

    async def _run() -> None:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        family, project, second = (str(uuid4()) for _ in range(3))
        # Linked to two projects, the family's variants are stored twice and count once.
        await write_small_variants(_ASSEMBLY, family, [project, second], [read, *left_out])
        # The same variant of another family's import, annotated with another frequency.
        await write_small_variants(_ASSEMBLY, str(uuid4()), [project], [_record("chr1", 1_000, [hom, hom], af=0.9)])
        context = _context(family, [project, second])

        sites = await fetch_common_site_depths(context, limit=1_000, source="clair3")
        frequency = pytest.approx(0.5)
        assert sorted((s.sample_id, s.genotype, s.ref_reads, s.alt_reads) for s in sites) == [
            ("MOTHER", "0/1", 15, 15),
            ("PROBAND", "1/1", 1, 29),
        ]
        assert [s.alt_frequency for s in sites] == [frequency, frequency]
        assert all(isinstance(site, SampleSiteDepths) for site in sites)

        # The limit counts the sites that can be used: common ones by another database's
        # frequency alone, with none of gnomAD, take no place in the sample.
        partly = str(uuid4())
        await write_small_variants(
            _ASSEMBLY,
            partly,
            [project],
            [
                _record("chr3", 1_000 + i, [hom, het], af=0.5 if i < 5 else None, max_af=0.5)
                for i in range(200)
            ],
        )
        sites = await fetch_common_site_depths(_context(partly, [project]), limit=5, source="clair3")
        assert len(sites) == 5 * len(_SAMPLES)

        # The QC report of a family with 600 such sites: the proband's estimate, 2 % foreign DNA
        # (one read of the reference allele in 100, half the population holding it); the mother,
        # heterozygous at each, not estimated; and the verdict of the checks alone.
        common = str(uuid4())
        await write_small_variants(
            _ASSEMBLY,
            common,
            [project],
            [
                _record(f"chr{i % 22 + 1}", 1_000_000 + 1_000 * i, [("1/1", [1, 99], 99.0), het], af=0.5)
                for i in range(600)
            ],
        )

        async def _fake_context(*_args: Any, **_kwargs: Any) -> FamilyMetadataContext:
            return _context(common, [project])

        async def _fake_family(*_args: Any) -> Any:
            return types.SimpleNamespace(metadata={})

        monkeypatch.setattr(sample_integrity_service, "build_family_metadata_context", _fake_context)
        monkeypatch.setattr(sample_integrity_service, "get_family_record", _fake_family)
        report = await sample_integrity_service.get_family_sample_integrity_qc(
            session=None, family_id="FAM", user=None  # type: ignore[arg-type]
        )
        assert [(row.sample_id, row.estimate, row.sites) for row in report.contamination] == [
            ("MOTHER", None, 0),
            ("PROBAND", pytest.approx(0.02), 600),
        ]
        assert not any("Contamination" in note for note in report.notes)

    run_closing_stores(_run)
