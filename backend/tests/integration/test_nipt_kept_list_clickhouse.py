"""The kept monogenic NIPT list (``nipt_kept_list``) on real ClickHouse, its versions read as the
write path moves them:

- a kept list is served again while nothing is written, and equals the list computed fresh;
- while another family of the assay imports, the kept list is served, its recurrence count as it
  was before the import (the owner's option A); once that import ends, the list is computed again
  and counts the new plasma;
- while the family's own rows are written, no list is kept: each request computes its own.

The family's analysis and recurrence scope are made here (no Postgres). On an assembly of its
own, whose tables the test drops. Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see
conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import drop_assembly_tables, run_closing_stores, write_small_variants

pytestmark = pytest.mark.integration

_PLASMA = "CFDNA1"
_FATHER = "FATHER1"
_OTHER_PLASMA = "CFDNA2"
_PROJECT = "project-1"
_ALLELE = "1-10000-A-G"


def _record(variant_id: str, calls: list[tuple[str, str, list[int]]]) -> Any:
    from backend.app.services.variant_query_common import NIPT_SMALL_VARIANT_SOURCE
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    chrom, pos, ref, alt = variant_id.split("-")
    return SmallVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=int(pos), end=int(pos), ref=ref, alt=alt,
        source=NIPT_SMALL_VARIANT_SOURCE, rsid=None, filters=["PASS"], gene_symbols=[],
        annotations=[{"gene": "GENEA", "impact": "MODERATE", "consequence": "missense_variant"}],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=None, dp=None, af=[], ad=ad, ps=None, metrics={"TLOD": 40.0})
            for sample, gt, ad in calls
        ],
    )


def _family_records() -> list[Any]:
    """Category-7 sites for a fetal fraction of 10%, and the mother's het allele ``_ALLELE``."""
    sites = [
        _record(f"22-{1_000 + 100 * index}-A-G", [(_PLASMA, "0/1", [190, 10]), (_FATHER, "1/1", [0, 40])])
        for index in range(40)
    ]
    return [*sites, _record(_ALLELE, [(_PLASMA, "0/1", [100, 100])])]


def _context(family: str, assembly: str) -> Any:
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    samples = {_PLASMA: "00000000-0000-4000-8000-000000000001", _FATHER: "00000000-0000-4000-8000-000000000002"}
    return FamilyMetadataContext(
        family_uuid=family,
        family_id="F1",
        project_ids=[_PROJECT],
        sample_rows=[{"sample_id": name, "id": uuid, "clinical_status": "unknown"} for name, uuid in samples.items()],
        relationship_rows=[],
        sample_uuid_to_name={uuid: name for name, uuid in samples.items()},
        sample_name_to_uuid=dict(samples),
        affected_sample_names=[],
        assembly_id="assembly-1",
        assembly_name=assembly,
    )


def test_another_familys_import_serves_the_kept_list_until_it_ends_and_the_familys_own_never(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.services import nipt_service
    from backend.app.services.analysis_scope import AnalysisScope
    from backend.app.services.clickhouse_family_small_items import ReviewSelection
    from backend.app.services.clickhouse_variant_records import PanelFilterConstraints
    from backend.app.services.clickhouse_variant_storage import (
        begin_family_small_variant_write,
        insert_small_variant_records,
        refresh_family_small_variant_summaries,
    )
    from backend.app.services.clinvar_coga import NO_CLINVAR_COGA
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters
    from backend.app.services import nipt_loading
    from backend.app.services.nipt import NiptTrio
    from backend.app.services.nipt_analysis import NiptQualityThresholds
    from backend.app.services.nipt_analysis_cache import NiptAnalysisInputs
    from backend.app.services.nipt_artifact_pg import recurrence_rules
    from backend.app.services.nipt_qc_gate import resolve_nipt_gate_bound
    from backend.tests._nipt_service_fakes import patch_nipt_attr

    assembly = f"nipt-kept-{uuid4().hex[:8]}"
    family, other = str(uuid4()), str(uuid4())
    qc = NiptQualityThresholds()
    trio = NiptTrio(father_sample_id=_FATHER, cfdna_sample_id=_PLASMA)
    computations: list[int] = []
    compute = nipt_service._classified_list

    async def counted(*args: Any, **kwargs: Any) -> Any:
        computations.append(1)
        return await compute(*args, **kwargs)

    patch_nipt_attr(monkeypatch, "_classified_list", counted)

    async def _run() -> dict[str, Any]:
        try:
            context = _context(family, assembly)
            await write_small_variants(assembly, family, [_PROJECT], _family_records())
            # The other family's plasma, written once without the allele.
            await write_small_variants(assembly, other, [_PROJECT], [_record("2-500-C-T", [(_OTHER_PLASMA, "0/1", [100, 100])])])
            inputs = NiptAnalysisInputs(
                data_version=await nipt_service._family_small_variant_data_version(context),
                scope=AnalysisScope(),
                samples=dict(context.sample_name_to_uuid),
                listed={},
                gate_bound=resolve_nipt_gate_bound({}),
                plasma_targets=[],
                father_targets=[],
                clinvar_coga=NO_CLINVAR_COGA,
            )
            analysis = await nipt_loading._analyse_family(context, trio, qc, inputs)
            search = nipt_service._ListSearch(
                filters=SmallVariantQueryFilters(page=1, page_size=100),
                include_regions=[],
                exclude_regions=[],
                exclude_gene_regions=[],
                review=ReviewSelection(include=None, exclude=set()),
                panel=PanelFilterConstraints(),
                wanted=set(),
                min_confidence=None,
                inheritance=None,
                include_not_inherited=False,
                de_novo_priority="low",
                # Counted for every listed variant, hiding none: the count is in the kept list.
                max_unexplained_recurrence=1_000,
            )
            scope = nipt_service._RecurrenceScope(
                assembly_name=assembly,
                carrier_samples=[_OTHER_PLASMA],
                father_samples=[],
                families=[other],
                family_uuid=family,
                rules=recurrence_rules(qc),
                qc=qc,
            )

            async def listed() -> Any:
                return await nipt_service._kept_list(context, trio, "assay-1", qc, analysis, search, scope)

            def carriers(kept: Any) -> int:
                [item] = [item for item in kept.variants if item.record.variant_id == _ALLELE]
                return item.recurrence.counts.carriers

            first = await listed()
            again = await listed()
            fresh = await compute(context, trio, qc, analysis, search, scope)
            result: dict[str, Any] = {
                "kept_again": again is first,
                "kept_equals_fresh": [
                    (item.record.variant_id, item.classification, item.recurrence) for item in first.variants
                ]
                == [(item.record.variant_id, item.classification, item.recurrence) for item in fresh.variants],
                "before": (carriers(first), len(computations)),
            }
            # The other family's import begins and writes a plasma that carries the allele.
            await begin_family_small_variant_write(assembly, other)
            await insert_small_variant_records(
                assembly, other, [_PROJECT], [_record(_ALLELE, [(_OTHER_PLASMA, "0/1", [100, 100])])]
            )
            during = await listed()
            result["during"] = (carriers(during), len(computations), during is first)
            # It ends: the assembly's settled version moves.
            await refresh_family_small_variant_summaries(assembly, other)
            after = await listed()
            result["after"] = (carriers(after), len(computations))
            # The family's own write begins: every request computes its own list.
            await begin_family_small_variant_write(assembly, family)
            await listed()
            await listed()
            result["own_import"] = len(computations) - result["after"][1]
            return result
        finally:
            nipt_service._KEPT_LISTS.clear()
            await drop_assembly_tables(assembly)

    result = run_closing_stores(_run)
    assert result["kept_again"] and result["kept_equals_fresh"]
    assert result["before"] == (0, 1)
    assert result["during"] == (0, 1, True)
    assert result["after"] == (1, 2)
    assert result["own_import"] == 2
