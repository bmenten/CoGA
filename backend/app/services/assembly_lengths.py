"""The lengths of the primary chromosomes of the assemblies CoGA reads, and whether the lengths a
VCF's header declares are those of the assembly it is stored under.

A VCF names its genome in free text (``##reference``) and a package in a word (``assembly``);
neither says what its positions were called on. The lengths of its ``##contig`` lines do: no
primary chromosome has the same length in two of these assemblies. Stored under another build,
every variant would lie at another place of the genome, so a VCF whose lengths are not its
assembly's is refused (``assembly_contradiction``), in a delivery's check and in a single-file
upload alike.

The lengths are UCSC's, which are the Genome Reference Consortium's and the T2T consortium's:
``https://hgdownload.soe.ucsc.edu/goldenPath/<db>/bigZips/<db>.chrom.sizes`` for hg38, hg19 and
hs1, read on 2026-12-22. The mitochondrial genome is left out: hg19's chrM is another sequence
than GRCh37's.
"""

from __future__ import annotations

from collections.abc import Mapping

from fastapi import HTTPException

from .sex_chromosomes import T2T_CHM13, grc_build, is_t2t_chm13

# The primary chromosomes, in the order the lengths below are given.
NUCLEAR_CHROMOSOMES: tuple[str, ...] = (*(str(number) for number in range(1, 23)), "X", "Y")

# fmt: off
_LENGTHS: dict[str, tuple[int, ...]] = {
    "GRCh38": (
        248_956_422, 242_193_529, 198_295_559, 190_214_555, 181_538_259, 170_805_979, 159_345_973, 145_138_636,
        138_394_717, 133_797_422, 135_086_622, 133_275_309, 114_364_328, 107_043_718, 101_991_189, 90_338_345,
        83_257_441, 80_373_285, 58_617_616, 64_444_167, 46_709_983, 50_818_468, 156_040_895, 57_227_415,
    ),
    "GRCh37": (
        249_250_621, 243_199_373, 198_022_430, 191_154_276, 180_915_260, 171_115_067, 159_138_663, 146_364_022,
        141_213_431, 135_534_747, 135_006_516, 133_851_895, 115_169_878, 107_349_540, 102_531_392, 90_354_753,
        81_195_210, 78_077_248, 59_128_983, 63_025_520, 48_129_895, 51_304_566, 155_270_560, 59_373_566,
    ),
    T2T_CHM13: (
        248_387_328, 242_696_752, 201_105_948, 193_574_945, 182_045_439, 172_126_628, 160_567_428, 146_259_331,
        150_617_247, 134_758_134, 135_127_769, 133_324_548, 113_566_686, 101_161_492, 99_753_195, 96_330_374,
        84_276_897, 80_542_538, 61_707_364, 66_210_255, 45_090_682, 51_324_926, 154_259_566, 62_460_029,
    ),
}
# fmt: on

_LENGTH_OF: dict[str, dict[str, int]] = {
    assembly: dict(zip(NUCLEAR_CHROMOSOMES, lengths, strict=True)) for assembly, lengths in _LENGTHS.items()
}


def chromosome_lengths(assembly_name: str | None) -> Mapping[str, int] | None:
    """The primary chromosomes' lengths of an assembly under any of its names (``grc_build``,
    ``is_t2t_chm13``); None for one whose lengths are not listed here."""
    build = T2T_CHM13 if is_t2t_chm13(assembly_name) else grc_build(assembly_name)
    return _LENGTH_OF[build] if build is not None else None


def assembly_contradiction(declared: Mapping[str, int], assembly_name: str | None) -> str | None:
    """What contradicts ``assembly_name`` in the primary chromosomes' lengths a VCF's header
    declares (``declared``, by chromosome): a clause naming the assembly they are of or, when they
    are of none listed here, the first that differs. None when every length is the assembly's, the
    header declares none, or the assembly's lengths are not listed here."""
    expected = chromosome_lengths(assembly_name)
    if expected is None:
        return None
    differing = next((name for name, length in declared.items() if expected[name] != length), None)
    if differing is None:
        return None
    for assembly, lengths in _LENGTH_OF.items():
        if all(lengths[name] == length for name, length in declared.items()):
            return f"was called on {assembly}, not on {assembly_name}: its header gives {assembly}'s chromosome lengths"
    return (
        f"was not called on {assembly_name}: its header gives chromosome {differing} a length of "
        f"{declared[differing]:,} bases, and {assembly_name}'s has {expected[differing]:,}"
    )


def refuse_another_assembly(declared: Mapping[str, int], assembly_name: str | None, *, label: str) -> None:
    """Refuse (400) to store a VCF whose header's chromosome lengths are not the assembly's."""
    contradiction = assembly_contradiction(declared, assembly_name)
    if contradiction is not None:
        raise HTTPException(status_code=400, detail=f"{label} {contradiction}. Nothing was stored.")
