"""The Variant Explorer's annotation display reads the annotation tables by position, and shows
what a read by key alone showed, on real ClickHouse.

The annotation tables are sorted by version, chromosome and position, so a read bounded by the
variants' loci goes to the granules of their rows. Variants go in once through the import's write
path, with annotations that disagree between transcripts; the test reads their display by locus
(``_fetch_annotation_display``), in chunks of two, and again with the locus predicate taken out of
the two queries, which is the read by key alone, and asserts the two are equal. A key asked for at
the wrong locus has no row.

Synthetic data only; the variants sit on chromosome 14, where only this test writes. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import pytest

from backend.tests.integration._datastores import run_closing_stores, small_variant, vep_annotations

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_CSQ_FORMAT = "Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|CANONICAL|MANE_SELECT|HGVSc|HGVSp"


def _csq(consequence: str, impact: str, transcript: str, hgvsc: str, hgvsp: str, *, mane: str = "") -> str:
    return "|".join(
        ["T", consequence, impact, "SYN55", "ENSG_SYN55", "Transcript", transcript,
         "YES" if mane else "", mane, hgvsc, hgvsp]
    )


_VARIANTS = {
    "14-55000100-C-T": [
        _csq("missense_variant", "MODERATE", "ENST_A", "ENST_A:c.1C>T", "ENSP_A:p.Pro1Ser", mane="NM_A.1"),
        _csq("stop_gained", "HIGH", "ENST_B", "ENST_B:c.7C>T", "ENSP_B:p.Gln3*"),
    ],
    "14-55000200-G-A": [_csq("synonymous_variant", "LOW", "ENST_C", "ENST_C:c.3G>A", "ENSP_C:p.Leu1=", mane="NM_C.1")],
    "14-55000300-A-G": [
        _csq("intron_variant", "MODIFIER", "ENST_D", "ENST_D:c.9+5A>G", "", mane="NM_D.1"),
        _csq("missense_variant", "MODERATE", "ENST_E", "ENST_E:c.4A>G", "ENSP_E:p.Thr2Ala"),
    ],
    "14-55000400-T-C": [_csq("stop_lost", "HIGH", "ENST_F", "ENST_F:c.11T>C", "ENSP_F:p.Ter4Arg", mane="NM_F.1")],
    "14-55000500-C-G": [_csq("missense_variant", "MODERATE", "ENST_G", "ENST_G:c.5C>G", "ENSP_G:p.Ala2Gly")],
}


def test_annotation_display_by_locus_equals_the_read_by_key(monkeypatch) -> None:
    import backend.app.services.variant_explorer_carriers as carriers
    from backend.app.services.clickhouse_variant_ids import _small_table_name
    from backend.app.services.clickhouse_variant_storage import insert_small_variant_records

    async def _scenario() -> None:
        records = [
            small_variant(variant_id, vep_annotations(_CSQ_FORMAT, entries))
            for variant_id, entries in _VARIANTS.items()
        ]
        await insert_small_variant_records(_ASSEMBLY, "55555555-5555-4555-8555-555555555555", [], records)
        index = _small_table_name(_ASSEMBLY, "variants/annotation_index")
        stored = await carriers.execute_clickhouse(
            f"SELECT DISTINCT key, chrom, pos FROM {index} WHERE variantId IN %(ids)s",
            {"ids": tuple(_VARIANTS)},
        )
        loci = {int(key): (str(chrom), int(pos)) for key, chrom, pos in stored}
        assert len(loci) == len(_VARIANTS)

        monkeypatch.setattr(carriers, "_COLUMN_KEYS_AT_ONCE", 2)
        by_locus = await carriers._fetch_annotation_display(_ASSEMBLY, loci)

        real = carriers.execute_clickhouse
        read_by_key: list[str] = []

        # The read by key alone: the locus predicate taken out of both queries.
        async def key_only(query, params=None):
            assert "(chrom, pos) IN %(loci)s AND " in query
            read_by_key.append(query)
            return await real(query.replace("(chrom, pos) IN %(loci)s AND ", ""), params)

        monkeypatch.setattr(carriers, "execute_clickhouse", key_only)
        by_key = await carriers._fetch_annotation_display(_ASSEMBLY, loci)

        # The five variants are read in three chunks of two, each with two queries.
        assert len(read_by_key) == 6
        assert by_locus == by_key
        assert set(by_locus) == set(loci) and all("shown" in display for display in by_locus.values())
        # The stop gained of the first variant is shown, not its MANE missense.
        first = next(key for key, (_chrom, pos) in loci.items() if pos == 55_000_100)
        assert by_locus[first]["shown"] == ["stop_gained", "ENST_B:c.7C>T", "ENSP_B:p.Gln3*"]

        monkeypatch.setattr(carriers, "execute_clickhouse", real)
        wrong = await carriers._fetch_annotation_display(_ASSEMBLY, {first: ("14", 55_000_999)})
        assert wrong == {}

    run_closing_stores(_scenario)
