"""The import of a package's per-region depth (``family_package_datasets_qc``): each sample's
``depth_regions`` is kept as the depth of each gene under the import's analysis, beside the
sample's other QC; a file that is no per-region depth refuses the dataset, named by its path in
the package; without a gene reference the other QC is imported and the summary says that the
depth per gene was not read. The gene reference and the store are faked at their edge; the
statements run against real Postgres in e2e/test_e2e_gene_coverage.py. Synthetic data only.
"""

from __future__ import annotations

import gzip
from pathlib import Path
from typing import Any

import pytest

from backend.app.services import family_package_datasets_qc
from backend.app.services.family_package_common import ImportRefused, ManifestDataset
from backend.app.services.gene_depth import GeneDepth, GeneExons, RegionDepths
from backend.tests._package_dataset_fakes import dataset_job, package_file, run_dataset

GENES = [GeneExons("GENEA", "1", ((1_001, 1_100),))]
STATS = "General summary:\nMean read length: 9000.0\n"


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What the import stored: the QC and the per-gene depths by sample, and the assembly the
    genes were read for."""
    kept: dict[str, Any] = {"qc": {}, "depths": {}, "genes": GENES, "assemblies": []}

    async def gene_exons(_session: Any, assembly_id: str | None) -> list[GeneExons]:
        kept["assemblies"].append(assembly_id)
        return kept["genes"]

    async def record_qc(_session: Any, *, sample_context: Any, analysis: str, metrics: dict[str, Any]) -> None:
        kept["qc"][sample_context.sample_id] = (analysis, metrics)

    async def replace_depths(
        _session: Any, *, sample_context: Any, analysis: str, filename: str, depths: RegionDepths
    ) -> None:
        kept["depths"][sample_context.sample_id] = (analysis, filename, depths)

    monkeypatch.setattr(family_package_datasets_qc, "fetch_gene_exons", gene_exons)
    monkeypatch.setattr(family_package_datasets_qc, "_record_sample_qc_metadata", record_qc)
    monkeypatch.setattr(family_package_datasets_qc, "replace_sample_gene_depths", replace_depths)
    return kept


def _regions(root: Path, sample: str, rows: str = "chr1\t1000\t1500\t31.5\n") -> str:
    return package_file(root, f"qc/depth/{sample}/{sample}.regions.bed.gz", gzip.compress(rows.encode()))


def _job(root: Path, per_sample: dict[str, dict[str, str]]) -> Any:
    return dataset_job(None, root, "FAM1", "qc", ManifestDataset(per_sample=per_sample), analysis_type="long_read_wgs")


@pytest.mark.asyncio
async def test_each_samples_regions_are_kept_as_its_depth_per_gene_under_the_analysis(
    tmp_path: Path, stored: dict[str, Any]
) -> None:
    # S1 with read statistics too, S2 with the regions alone, and a sample outside the family.
    job = _job(
        tmp_path,
        {
            "S1": {"depth_regions": _regions(tmp_path, "S1"), "read_stats": package_file(tmp_path, "qc/S1NanoStats.txt", STATS)},
            "S2": {"depth_regions": _regions(tmp_path, "S2", "chr1\t1000\t1050\t8\n")},
            "S9": {"depth_regions": _regions(tmp_path, "S9")},
        },
    )

    result = await run_dataset(job)

    assert result.status == "imported"
    assert stored["assemblies"] == ["assembly-uuid"]
    assert stored["depths"] == {
        "S1": ("long_read_wgs", "S1.regions.bed.gz", RegionDepths({"GENEA": GeneDepth(31.5, 31.5, 31.5, 100, 100)}, 500)),
        "S2": ("long_read_wgs", "S2.regions.bed.gz", RegionDepths({"GENEA": GeneDepth(8.0, 8.0, 8.0, 50, 100)}, 50)),
    }
    assert set(stored["qc"]) == {"S1"}
    assert result.summary["S2"] == {"gene_depths": {"genes": 1, "region_length": 50}}
    assert result.summary["S1"]["gene_depths"] == {"genes": 1, "region_length": 500}
    assert "reads" in result.summary["S1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        ("chr1\t1000\t1500\n", "line 1 is not a region with its mean depth"),
        ("chr2\t1000\t1500\t30\n", "no region lies over an exon of the gene reference"),
    ],
)
async def test_a_file_that_is_no_per_region_depth_is_refused_by_its_path_in_the_package(
    tmp_path: Path, stored: dict[str, Any], rows: str, reason: str
) -> None:
    job = _job(tmp_path, {"S1": {"depth_regions": _regions(tmp_path, "S1", rows)}})

    with pytest.raises(ImportRefused) as refused:
        await run_dataset(job)

    assert str(refused.value) == f"The per-region depth of S1 (qc/depth/S1/S1.regions.bed.gz): {reason}"
    assert stored["depths"] == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(("read_stats", "status"), [(True, "imported"), (False, "registered")])
async def test_without_a_gene_reference_the_other_qc_is_imported_and_the_summary_says_what_was_not_read(
    tmp_path: Path, stored: dict[str, Any], read_stats: bool, status: str
) -> None:
    stored["genes"] = []
    entry = {"depth_regions": _regions(tmp_path, "S1")}
    if read_stats:
        entry["read_stats"] = package_file(tmp_path, "qc/S1NanoStats.txt", STATS)

    result = await run_dataset(_job(tmp_path, {"S1": entry}))

    assert result.status == status
    assert set(stored["qc"]) == ({"S1"} if read_stats else set()) and stored["depths"] == {}
    assert "the depth per gene was not read: the assembly has no gene reference" in result.message


@pytest.mark.asyncio
async def test_a_package_without_regions_reads_no_gene_reference(tmp_path: Path, stored: dict[str, Any]) -> None:
    job = _job(tmp_path, {"S1": {"read_stats": package_file(tmp_path, "qc/S1NanoStats.txt", STATS)}})

    result = await run_dataset(job)

    assert result.status == "imported"
    assert stored["assemblies"] == [] and stored["depths"] == {}
    assert "depth per gene" not in result.message
