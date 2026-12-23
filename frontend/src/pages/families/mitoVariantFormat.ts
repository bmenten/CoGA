import type {
  ApiMitoDNASample,
  ApiMitoDNAVariant,
  ApiMitoDNAVariantSampleCall,
} from '../../lib/apiTypes';
import { type AcmgModalVariant } from './AcmgClassificationModal';
import type { AcmgMitoContext } from '../../lib/acmg';
import { raw, routePath } from '../../lib/routePath';
import { familyIgvHref } from './structuralVariantNavigation';
import { type FindingRail } from './FindingCard';

// gnomAD allele-frequency cut-offs offered in the "common variant" filter.
export const GNOMAD_AF_OPTIONS: Array<{ value: string; label: string }> = [
  { value: '', label: 'Any frequency' },
  { value: '0.05', label: '≤ 5% (exclude common)' },
  { value: '0.01', label: '≤ 1%' },
  { value: '0.005', label: '≤ 0.5%' },
  { value: '0.001', label: '≤ 0.1% (rare)' },
];

export const isSynonymousVariant = (variant: ApiMitoDNAVariant): boolean =>
  (variant.annotation.consequence_terms ?? []).some((term) => term.includes('synonymous'));

// The mtDNA population frequencies of homoplasmic and of heteroplasmic calls: the highest of
// the sources annotated (gnomAD-MT, HelixMTdb from a mutserve table), with its source. The
// mtDNA ACMG criteria read them (BA1 and BS1 the homoplasmic one, PM2 both), and the
// frequency filter the homoplasmic one beside the gnomAD frequency.
type MtFrequency = { af: number; source: string } | null;

const highestFrequency = (...candidates: [number | null | undefined, string][]): MtFrequency =>
  candidates.reduce<MtFrequency>((best, [af, source]) => {
    if (typeof af !== 'number' || !Number.isFinite(af)) return best;
    return best && best.af >= af ? best : { af, source };
  }, null);

export const mtPopulationFrequencies = (annotation: ApiMitoDNAVariant['annotation']) => ({
  homoplasmic: highestFrequency(
    [annotation.gnomad_mt_af_hom, 'gnomAD-MT'],
    [annotation.helix_af_hom, 'HelixMTdb'],
  ),
  heteroplasmic: highestFrequency(
    [annotation.gnomad_mt_af_het, 'gnomAD-MT'],
    [annotation.helix_af_het, 'HelixMTdb'],
  ),
});

// Adapt an MT variant to the SmallVariant fields the ACMG modal reads. MT
// variants live in the small-variant store, so the modal, its auto-evaluation
// and the shared review endpoint all operate on the same identity. The `mito`
// context carries the mtDNA-specific fields the mt evaluator (McCormick 2020)
// needs — locus category, MITOMAP status, maternal transmission, heteroplasmy.
export const toSmallVariantForAcmg = (
  variant: ApiMitoDNAVariant,
  samples: ApiMitoDNASample[],
): AcmgModalVariant => {
  const proband =
    samples.find((s) => (s.role ?? '').toLowerCase() === 'proband') ??
    samples.find((s) => s.affected);
  const sampleById = new Map(samples.map((s) => [s.sample_id, s]));
  const frequencies = mtPopulationFrequencies(variant.annotation);
  return {
    id: variant.variant_id,
    chr: 'MT',
    start: variant.position,
    end: variant.position,
    type: variant.type,
    ref: variant.ref,
    alt: variant.alt,
    rsid: variant.rsid ?? null,
    gene: variant.annotation.gene ?? null,
    gene_id: null,
    hgvsc: null,
    hgvsp: null,
    effect: variant.annotation.consequence ?? null,
    gnomad_af: variant.annotation.gnomad_af ?? null,
    review: variant.review ?? null,
    earlier_classifications: variant.earlier_classifications,
    priority: null,
    genotypes: Object.values(variant.calls).map((call) => ({
      sample: call.sample,
      gt: call.genotype,
      dp: call.depth ?? null,
      // An mtDNA call shows its heteroplasmy, not its reads per allele.
      ad: null,
    })),
    mito: {
      category: (variant.annotation.category ?? null) as AcmgMitoContext['category'],
      clinicalSignificance: variant.annotation.clinical_significance ?? null,
      homoplasmicAf: frequencies.homoplasmic?.af ?? null,
      homoplasmicSource: frequencies.homoplasmic?.source ?? null,
      heteroplasmicAf: frequencies.heteroplasmic?.af ?? null,
      heteroplasmicSource: frequencies.heteroplasmic?.source ?? null,
      disorders: variant.annotation.disorders ?? [],
      maternalTransmission: variant.maternal_transmission ?? null,
      probandHaplogroup: proband?.haplogroup ?? null,
      calls: Object.values(variant.calls).map((call) => {
        const sample = sampleById.get(call.sample);
        return {
          sampleId: call.sample,
          personId: call.person_id ?? sample?.person_id ?? call.sample,
          maternalLine: call.maternal_line ?? sample?.maternal_line,
          role: call.role ?? undefined,
          affected: call.affected ?? undefined,
          zygosity: call.zygosity,
          alleleFraction: call.allele_fraction ?? null,
        };
      }),
    },
  };
};

// A population's homoplasmic and heteroplasmic frequencies, and the highest heteroplasmy it
// observed: "hom 0.12% · het 0.010% · max HL 0.92".
export const formatMtFrequencies = (
  hom: number | null | undefined,
  het: number | null | undefined,
  maxHl?: number | null,
): string =>
  [
    `hom ${hom != null ? formatPercent(hom, 3) : '—'}`,
    `het ${het != null ? formatPercent(het, 3) : '—'}`,
    maxHl != null ? `max HL ${maxHl.toFixed(2)}` : null,
  ]
    .filter(Boolean)
    .join(' · ');

export const formatPercent = (value?: number | null, digits = 1): string =>
  value == null
    ? 'n/a'
    : `${(value * 100).toLocaleString(undefined, {
        maximumFractionDigits: digits,
        minimumFractionDigits: digits,
      })}%`;

export const formatNumber = (value?: number | null, digits = 0): string =>
  value == null
    ? 'n/a'
    : value.toLocaleString(undefined, {
        maximumFractionDigits: digits,
        minimumFractionDigits: digits,
      });

export const formatDepth = (value?: number | null): string =>
  value == null ? 'n/a' : `${formatNumber(value, 1)}x`;

/**
 * The mitochondrial contig as IGV names it. IGV's hg19, hg38 and hs1 genomes all call it
 * chrM and alias MT to it, so chrM opens the variant whether the reads were aligned to
 * "MT" (GRCh37/b37) or "chrM"; "chrMT", what prefixing the stored "MT" gives, is no name
 * IGV knows. The assembly is not in the link: the IGV page reads the family's project
 * (project_id) and opens that assembly's genome.
 */
export const MITO_IGV_CONTIG = 'chrM';

/** The variant's span on chrM, as the small-variant links give IGV a variant: start-end. */
export const getMitoIgvLocus = (variant: Pick<ApiMitoDNAVariant, 'position' | 'ref'>): string => {
  const start = Math.max(1, variant.position);
  const end = start + Math.max(1, variant.ref?.length || 1) - 1;
  return `${MITO_IGV_CONTIG}:${start}-${end}`;
};

export const buildMitoIgvHref = (
  familyId: string,
  variant: Pick<ApiMitoDNAVariant, 'position' | 'ref'>,
  projectId?: string | null,
): string =>
  familyIgvHref(familyId, getMitoIgvLocus(variant), {
    projectId,
    backPath: routePath`/families/${familyId}/mitochondrial-dna`,
  });

/**
 * The variant on VarSome. CoGA's chrM positions are rCRS (NC_012920.1), as MITOMAP reads
 * them. VarSome reads rCRS as `MT` on hg38, while `chrM` on hg19 is the older NC_001807, so
 * the link always names hg38 and MT, whatever the family's assembly.
 */
export const buildMitoVarsomeHref = (variant: Pick<ApiMitoDNAVariant, 'position' | 'ref' | 'alt'>): string =>
  `https://varsome.com/variant/hg38/${encodeURIComponent(`MT-${variant.position}-${variant.ref}-${variant.alt}`)}`;

/**
 * The variant on MitImpact, or null when MitImpact has no entry for it. MitImpact holds only
 * the single-base changes in the 13 protein-coding genes that change the protein, on rCRS: no
 * indel, no tRNA, rRNA or control-region variant, and no synonymous change.
 */
export const buildMitoMitimpactHref = (
  variant: Pick<ApiMitoDNAVariant, 'position' | 'ref' | 'alt' | 'type'> & {
    annotation: Pick<ApiMitoDNAVariant['annotation'], 'category' | 'consequence_terms'>;
  },
): string | null => {
  if (variant.type !== 'SNV' || variant.annotation.category !== 'protein coding') return null;
  if ((variant.annotation.consequence_terms ?? []).includes('synonymous_variant')) return null;
  // MitImpact's search, by position and change as MITOMAP writes it (8901A>G).
  return `https://mitimpact.mcb2lab.org/search?q=${encodeURIComponent(
    `${variant.position}${variant.ref}>${variant.alt}`,
  )}`;
};

export const buildMitoChromosomeHref = (
  familyId: string,
  start: number,
  end: number,
  projectId?: string | null,
): string => {
  const params = new URLSearchParams({
    start: String(Math.max(0, start - 100)),
    end: String(end + 100),
  });
  if (projectId) params.set('project_id', projectId);
  return routePath`/families/${familyId}/chromosome/MT${raw(`?${params.toString()}`)}`;
};

// The card's rail and its significance chip, keyed to the significance as the small-variant
// cards key them to ClinVar.
export const significanceRail = (status: ApiMitoDNAVariant['annotation']['clinical_significance']): FindingRail => {
  if (status === 'pathogenic' || status === 'likely_pathogenic') return 'pathogenic';
  if (status === 'benign' || status === 'likely_benign' || status === 'polymorphism') return 'benign';
  if (status === 'reported' || status === 'uncertain') return 'warning';
  return 'neutral';
};

export const significanceChipTone = (status: ApiMitoDNAVariant['annotation']['clinical_significance']): string => {
  if (status === 'pathogenic' || status === 'likely_pathogenic') return 'critical';
  if (status === 'benign' || status === 'likely_benign' || status === 'polymorphism') return 'success';
  if (status === 'reported' || status === 'uncertain') return 'warning';
  return 'neutral';
};

// The gene a variant names, for its gene page and OMIM: none for the control region or an
// intergenic stretch, which are no genes.
export const mitoGeneSymbol = (variant: ApiMitoDNAVariant): string | null =>
  variant.annotation.gene && !['control', 'intergenic'].includes(variant.annotation.category || '')
    ? variant.annotation.gene
    : null;

export const significanceLabel = (status: ApiMitoDNAVariant['annotation']['clinical_significance']) => {
  switch (status) {
    case 'likely_pathogenic':
      return 'Likely pathogenic';
    case 'likely_benign':
      return 'Likely benign';
    case 'polymorphism':
      return 'Polymorphism';
    case 'reported':
      return 'Reported';
    case 'uncertain':
      return 'Uncertain';
    case 'pathogenic':
      return 'Pathogenic';
    case 'benign':
      return 'Benign';
    default:
      return 'Unknown';
  }
};

export const zygosityLabel = (zygosity: ApiMitoDNAVariantSampleCall['zygosity']) => {
  switch (zygosity) {
    case 'homoplasmic':
      return 'Homoplasmic';
    case 'heteroplasmic':
      return 'Heteroplasmic';
    case 'low_level':
      return 'Low-level';
    case 'reference':
      return 'Reference';
    case 'no_call':
      return 'No call';
    default:
      return 'Unknown';
  }
};

export const transmissionLabel = (status: ApiMitoDNAVariant['maternal_transmission']) => {
  switch (status) {
    case 'maternal_shared':
      return 'Maternal transmission';
    case 'maternal_not_observed':
      return 'Not seen in mother';
    // No mother linked to the proband, or none with mtDNA data or a call here: her
    // absence says nothing, so these stay out of the maternal review.
    case 'mother_not_assessed':
      return 'Mother not assessed';
    case 'no_proband':
      return 'No proband';
    case 'maternal_only':
      return 'Mother only';
    case 'father_only':
      return 'Father only';
    case 'family_private':
      return 'Family private';
    case 'no_alt_calls':
      return 'No alternate calls';
    default:
      return 'Unknown';
  }
};

export const hasHeteroplasmicCall = (variant: ApiMitoDNAVariant): boolean =>
  Object.values(variant.calls).some((call) => call.zygosity === 'heteroplasmic' || call.zygosity === 'low_level');

export const hasHomoplasmicCall = (variant: ApiMitoDNAVariant): boolean =>
  Object.values(variant.calls).some((call) => call.zygosity === 'homoplasmic');

export const isClinicalVariant = (variant: ApiMitoDNAVariant): boolean =>
  ['pathogenic', 'likely_pathogenic', 'reported', 'uncertain'].includes(
    variant.annotation.clinical_significance,
  ) || variant.annotation.disorders.length > 0;

/** The page's lists of variants, by the button that shows each. */
export const MITO_SCOPES = {
  all: { label: 'All', keeps: () => true },
  clinical: { label: 'Clinical', keeps: isClinicalVariant },
  heteroplasmic: { label: 'Heteroplasmic', keeps: hasHeteroplasmicCall },
  homoplasmic: { label: 'Homoplasmic', keeps: hasHomoplasmicCall },
  maternal_review: {
    label: 'Maternal review',
    keeps: ({ maternal_transmission }) =>
      ['maternal_not_observed', 'father_only', 'family_private'].includes(maternal_transmission),
  },
  rises: { label: 'Rises from mother to child', keeps: ({ rises_from_mother }) => rises_from_mother },
  tissue_difference: {
    label: 'Differs between tissues',
    keeps: ({ differs_between_tissues }) => differs_between_tissues,
  },
} satisfies Record<string, { label: string; keeps: (variant: ApiMitoDNAVariant) => boolean }>;

export type MitoScope = keyof typeof MITO_SCOPES;

/**
 * What a mutserve table says of the change beside its frequencies, for the analyst to weigh: no
 * criterion reads it. Only what the table gives, and a nuclear copy or a homopolymer only where
 * there is one.
 */
export const mitoAnnotationNotes = (
  annotation: Pick<
    ApiMitoDNAVariant['annotation'],
    'mutpred_score' | 'selection_score' | 'numt_count' | 'low_complexity'
  >,
): Array<{ label: string; text: string; hint: string }> => [
  ...(annotation.mutpred_score != null
    ? [
        {
          label: 'MutPred',
          text: [
            annotation.mutpred_score.toFixed(2),
            annotation.selection_score != null ? `selection score ${annotation.selection_score.toFixed(2)}` : null,
          ]
            .filter(Boolean)
            .join(' · '),
          hint: 'How likely the amino-acid change is to harm the protein, from 0 to 1, and the mtDNA selection score made from it, from 0 to 3 (Pereira et al. 2011). Information: PP3 and BP4 do not read them.',
        },
      ]
    : []),
  ...(annotation.numt_count
    ? [
        {
          label: 'NUMT',
          text: `seen in ${annotation.numt_count} nuclear ${annotation.numt_count === 1 ? 'copy' : 'copies'}`,
          hint: 'Nuclear copies of mtDNA that carry this change (Dayama et al. 2014). Reads from such a copy can look like a low heteroplasmy.',
        },
      ]
    : []),
  ...(annotation.low_complexity
    ? [
        {
          label: 'Low complexity',
          text: 'homopolymer',
          hint: 'The change lies in a stretch of four or more of the same base, where sequencing errors are more frequent.',
        },
      ]
    : []),
];

export const variantMatchesSearch = (variant: ApiMitoDNAVariant, query: string): boolean => {
  if (!query) return true;
  const haystack = [
    variant.label,
    variant.variant_id,
    variant.rsid,
    variant.annotation.gene,
    variant.annotation.region,
    variant.annotation.consequence,
    significanceLabel(variant.annotation.clinical_significance),
    ...variant.annotation.disorders,
    ...variant.annotation.polymorphism_notes,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
  return haystack.includes(query);
};
