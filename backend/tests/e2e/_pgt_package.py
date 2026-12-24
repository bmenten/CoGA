"""The synthetic PGT package the PGT end-to-end modules import.

A PGT family of an affected father, the mother, their affected child as the index and two embryos: a phased
GLIMPSE2 family VCF of forty sites on chr1, the embryos called at the middle twenty, the inheritance model AD and an
ROI on chr1, with the pipeline's own reading of the father's haplotypes. ``test_e2e_signed_pgt_analysis.py`` reads the
embryo calls of this family and signs them out; ``test_e2e_outdated_haplotype_blocks.py`` corrects a member's record
after its haplotype blocks were built. ``SIGN_OUT_BODY`` acknowledges the drift and Sample-QC gates the package
raises and the embryos without a conclusion, and confirms the family's indication as the request's (``_signout_dialogs.CONFIRM``).
"""

from __future__ import annotations

from pathlib import Path

_FORMAT = "GT:DP:AD:AF:GP:PS"
# Between sites, so the ROI holds six of them whatever the bounds: 1,005,000 to 1,010,000.
ROI = "1:1004500-1010500"
SIGN_OUT_BODY = {
    "acknowledge_drift": True,
    "drift_acknowledgement_reason": "e2e: nothing reported",
    "acknowledge_qc": True,
    "qc_acknowledgement_reason": "e2e: synthetic genotypes at forty sites",
    "acknowledge_unreviewed_findings": True,
    "unreviewed_findings_acknowledgement_reason": "e2e: not every embryo is concluded",
    "confirm_indications": True,
}


def as_signed(served: dict) -> dict:
    """The analysis ``GET /families/{id}/pgt-analysis`` served as a sign-out freezes it: without the state
    of the haplotype blocks it was read from and what may be concluded, which the pages alone read."""
    pages_alone = ("blocks_version", "relatives_unread", "conclusion_choices")
    return {key: value for key, value in served.items() if key not in pages_alone}


def _cell(gt: str) -> str:
    # A phased genotype with GLIMPSE2's posteriors and one phase set.
    return f"{gt}:30:15,15:0.5:0.9,0.05,0.05:1"


def write_pgt_package(root: Path, family_id: str) -> dict[str, str]:
    """A PGT package: the father (affected), the mother, their affected child (the index)
    and two embryos. At even sites the father is heterozygous and the mother not, at odd
    sites the other way round, so each child's inherited homolog is read on both sides. The
    index and E_RISK inherit the father's homolog 1, E_CLEAR his homolog 0. On each flank of the
    ROI the index has the six markers of each parent its block needs to be used, the embryos fewer."""
    names = {role: f"{role}_{family_id}" for role in ("FATHER", "MOTHER", "INDEX", "E_RISK", "E_CLEAR")}
    father, mother = names["FATHER"], names["MOTHER"]
    root.mkdir(parents=True, exist_ok=True)
    (root / "family.ped").write_text(
        "\n".join(
            [
                f"{family_id}\t{father}\t0\t0\t1\t2",
                f"{family_id}\t{mother}\t0\t0\t2\t1",
                f"{family_id}\t{names['INDEX']}\t{father}\t{mother}\t2\t2",
                f"{family_id}\t{names['E_RISK']}\t{father}\t{mother}\t2\t0",
                f"{family_id}\t{names['E_CLEAR']}\t{father}\t{mother}\t1\t0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        f"family_id: {family_id}\n"
        "ped: family.ped\n"
        "indications:\n"
        f"  - roi: \"{ROI}\"\n"
        "    inheritance_model: AD\n"
        "family:\n"
        "  members:\n"
        f"    {names['E_RISK']}: {{role: embryo}}\n"
        f"    {names['E_CLEAR']}: {{role: embryo}}\n"
        "datasets:\n"
        "  haplotypes:\n"
        "    family_vcf: haplotypes/family.glimpse2.vcf\n"
        f"    haplotype_origin: haplotypes/{father}_affected_normal_haplotype.csv\n"
        f"    haplotype_conclusion: haplotypes/{father}_haplotype_conclusion.txt\n"
        "    source_format: glimpse2\n",
        encoding="utf-8",
    )
    columns = [names[role] for role in ("FATHER", "MOTHER", "INDEX", "E_RISK", "E_CLEAR")]
    header = [
        "##fileformat=VCFv4.2",
        '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">',
        '##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Depth">',
        '##FORMAT=<ID=AD,Number=R,Type=Integer,Description="Allele depths">',
        '##FORMAT=<ID=AF,Number=A,Type=Float,Description="Allele frequency">',
        '##FORMAT=<ID=GP,Number=G,Type=Float,Description="Genotype posteriors">',
        '##FORMAT=<ID=PS,Number=1,Type=Integer,Description="Phase set">',
        "#" + "\t".join(["CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO", "FORMAT", *columns]),
    ]
    rows = []
    for index in range(-10, 30):
        position = 1_000_000 + index * 1_000
        if index % 2 == 0:
            # The father's homolog 1 carries the ALT allele: the index and E_RISK have it.
            genotypes = ["0|1", "0|0", "1|0", "1|0", "0|0"]
        else:
            # The mother's homolog 1 carries it: E_RISK inherited it, the others her homolog 0.
            genotypes = ["0|0", "0|1", "0|0", "0|1", "0|0"]
        if index not in range(20):
            genotypes[3:] = [".|.", ".|."]
        rows.append(
            "\t".join(["1", str(position), ".", "A", "G", "60", "PASS", ".", _FORMAT, *map(_cell, genotypes)])
        )
    vcf = root / "haplotypes" / "family.glimpse2.vcf"
    vcf.parent.mkdir(parents=True, exist_ok=True)
    vcf.write_text("\n".join(header + rows) + "\n", encoding="utf-8")
    (vcf.parent / f"{father}_affected_normal_haplotype.csv").write_text(
        '"haplotype","affected","normal"\n"H1",0,10\n"H2",10,0\n', encoding="utf-8"
    )
    (vcf.parent / f"{father}_haplotype_conclusion.txt").write_text(
        f"{father}: H1 is normal haplotype and H2 is affected haplotype.\n", encoding="utf-8"
    )
    return names


def add_aunt(root: Path, family_id: str, names: dict[str, str]) -> str:
    """Adds the mother's affected sister to the package as a relative of unknown degree, without
    genotypes: she waits to be read until the lineage precompute has run, and stays grey after it."""
    aunt = f"AUNT_{family_id}"
    with (root / "family.ped").open("a", encoding="utf-8") as ped:
        ped.write(f"{family_id}\t{aunt}\t0\t0\t2\t2\trelated_to={names['MOTHER']}\n")
    manifest = root / "manifest.yaml"
    link = f"  relationships:\n    relatives:\n      - {{member: {aunt}, related_to: {names['MOTHER']}}}\n"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace("datasets:\n", f"{link}datasets:\n"), encoding="utf-8")
    return aunt
