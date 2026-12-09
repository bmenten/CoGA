// What the small-variant filter sections offer: the options of each choice (consequences, ClinVar,
// in silico predictors, genotype groups) and the steps of the sliders.

import { joinFilterValues } from '../../lib/sampleFilterState';
import { HET_GT_GROUP, HOM_GT_GROUP, REF_GT_GROUP } from './smallVariantFilterState';
import { PATHOGENIC_TO_VUS_CLASSIFICATIONS } from './smallVariantTags';
import type { GtGroupId } from './useDraftFilterSearch';

export const TYPE_OPTIONS = ['', 'SNV', 'INDEL', 'MNV'];

export const REVIEW_QUICK_CLASSIFICATION_VALUES = PATHOGENIC_TO_VUS_CLASSIFICATIONS;

export const REVIEW_QUICK_CLASSIFICATION_FILTER = REVIEW_QUICK_CLASSIFICATION_VALUES.join(', ');

export const EXCLUDE_QUICK_CLINVAR_VALUES = ['Benign', 'Likely benign'] as const;

export const EXCLUDE_QUICK_CLINVAR_FILTER = EXCLUDE_QUICK_CLINVAR_VALUES.join(', ');

// Where the ClinVar status and its exclusion read ClinVar: the release CoGA loads itself, never
// the callset's annotation.
// ClinVar's qualifiers of a classification, offered to keep the alleles they qualify (never to
// leave them out: a pathogenic allele with low penetrance would go too). Risk allele is each of
// ClinVar's established, likely and uncertain risk alleles (the backend's
// _CLINVAR_FILTER_OPTION_TERMS).
export const CLINVAR_QUALIFIER_OPTIONS = ['Low penetrance', 'Risk allele'] as const;

export const CLINVAR_QUALIFIER_NOTE =
  'Low penetrance: ClinVar classifies the allele with low penetrance, so a carrier without the disorder ' +
  'is expected. Risk allele: ClinVar classifies it as an established, likely or uncertain risk allele.';

export const CLINVAR_STATUS_NOTE =
  "ClinVar status is read from the ClinVar release CoGA loads, never from the callset's annotation. " +
  'An allele that release does not hold has no ClinVar status.';

const SIFT_OPTIONS = ['', 'deleterious', 'deleterious_low_confidence', 'tolerated'];

const POLYPHEN_OPTIONS = ['', 'probably_damaging', 'possibly_damaging', 'benign'];

export const SIFT_VALUE_OPTIONS = SIFT_OPTIONS.filter((value) => value);

export const POLYPHEN_VALUE_OPTIONS = POLYPHEN_OPTIONS.filter((value) => value);
/** A term the Annotations section offers, with a short form of its definition. */
type AnnotationOption = { value: string; label: string; hint: string };

export type AnnotationGroup = { id: string; label: string; options: readonly AnnotationOption[] };
// The VEP consequence terms, grouped as seqr groups them: a row of the high- and
// moderate-impact groups, a row of the coding and other groups, and the regulatory groups
// in the last row. A group's own box ticks or clears all its terms. The hints are short
// forms of the Sequence Ontology definitions.
export const CONSEQUENCE_GROUP_ROWS: readonly (readonly AnnotationGroup[])[] = [
  [
    {
      id: 'nonsense',
      label: 'Nonsense',
      options: [
        {
          value: 'stop_gained',
          label: 'Stop gained',
          hint: 'A base change that creates a premature stop codon, shortening the protein.',
        },
      ],
    },
    {
      id: 'essential_splice_site',
      label: 'Essential splice site',
      options: [
        {
          value: 'splice_donor_variant',
          label: 'Splice donor variant',
          hint: "Changes one of the two bases at the 5' end of an intron (the splice donor).",
        },
        {
          value: 'splice_acceptor_variant',
          label: 'Splice acceptor variant',
          hint: "Changes one of the two bases at the 3' end of an intron (the splice acceptor).",
        },
      ],
    },
    {
      id: 'frameshift',
      label: 'Frameshift',
      options: [
        {
          value: 'frameshift_variant',
          label: 'Frameshift',
          hint: 'Inserts or deletes a number of bases that is not a multiple of three, shifting the reading frame.',
        },
      ],
    },
    {
      id: 'missense',
      label: 'Missense',
      options: [
        {
          value: 'stop_lost',
          label: 'Stop lost',
          hint: 'Changes the stop codon, so the protein is elongated.',
        },
        {
          value: 'start_lost',
          label: 'Start lost',
          hint: 'Changes at least one base of the start codon.',
        },
        {
          value: 'protein_altering_variant',
          label: 'Protein altering',
          hint: 'Changes the encoded protein in a way no more specific term describes.',
        },
        {
          value: 'missense_variant',
          label: 'Missense',
          hint: 'Changes a codon so that it encodes another amino acid.',
        },
      ],
    },
    {
      id: 'in_frame',
      label: 'In frame',
      options: [
        {
          value: 'inframe_insertion',
          label: 'In-frame insertion',
          hint: 'Inserts a multiple of three bases into the coding sequence.',
        },
        {
          value: 'inframe_deletion',
          label: 'In-frame deletion',
          hint: 'Deletes a multiple of three bases from the coding sequence.',
        },
      ],
    },
  ],
  [
    {
      id: 'synonymous',
      label: 'Synonymous',
      options: [
        {
          value: 'synonymous_variant',
          label: 'Synonymous',
          hint: 'Changes a codon without changing the amino acid it encodes.',
        },
        {
          value: 'start_retained_variant',
          label: 'Start retained',
          hint: 'Changes the start codon, which still encodes a start.',
        },
        {
          value: 'stop_retained_variant',
          label: 'Stop retained',
          hint: 'Changes the stop codon, which still encodes a stop.',
        },
      ],
    },
    {
      id: 'extended_splice_site',
      label: 'Extended splice site',
      options: [
        {
          value: 'splice_donor_5th_base_variant',
          label: 'Splice donor 5th base',
          hint: 'Changes the fifth base of the intron after the splice donor.',
        },
        {
          value: 'splice_region_variant',
          label: 'Splice region',
          hint: 'Within 1-3 bases of the exon or 3-8 bases of the intron at a splice site.',
        },
        {
          value: 'splice_donor_region_variant',
          label: 'Splice donor region',
          hint: 'Between the third and the sixth base of the intron after the splice donor.',
        },
        {
          value: 'splice_polypyrimidine_tract_variant',
          label: 'Splice polypyrimidine tract',
          hint: 'In the polypyrimidine tract, 3 to 17 bases before the splice acceptor.',
        },
        {
          value: 'extended_intronic_splice_region_variant',
          label: 'Extended intronic splice region',
          hint: "Deeper in the intron near a splice site, as VEP's SpliceRegion plugin marks it in its extended mode.",
        },
      ],
    },
    {
      id: 'other',
      label: 'Other',
      options: [
        {
          value: 'transcript_ablation',
          label: 'Transcript ablation',
          hint: 'Deletes the whole transcript.',
        },
        {
          value: 'incomplete_terminal_codon_variant',
          label: 'Incomplete terminal codon variant',
          hint: 'Changes the last codon of a transcript whose end is incompletely annotated.',
        },
        {
          value: 'coding_sequence_variant',
          label: 'Coding sequence variant',
          hint: 'Changes the coding sequence in a way no more specific term describes.',
        },
        {
          value: 'mature_miRNA_variant',
          label: 'Mature miRNA variant',
          hint: 'Within the sequence of a mature microRNA.',
        },
        {
          value: '5_prime_UTR_variant',
          label: "5' UTR variant",
          hint: "In the 5' untranslated region.",
        },
        {
          value: '3_prime_UTR_variant',
          label: "3' UTR variant",
          hint: "In the 3' untranslated region.",
        },
        {
          value: 'intron_variant',
          label: 'Intron variant',
          hint: 'Within an intron.',
        },
        {
          value: 'upstream_gene_variant',
          label: 'Upstream gene variant',
          hint: "Upstream of a gene's transcript (within 5 kb, VEP's default).",
        },
        {
          value: 'downstream_gene_variant',
          label: 'Downstream gene variant',
          hint: "Downstream of a gene's transcript (within 5 kb, VEP's default).",
        },
        {
          value: 'NMD_transcript_variant',
          label: 'NMD transcript variant',
          hint: 'In a transcript that is a target of nonsense-mediated decay.',
        },
        {
          value: 'non_coding_transcript_exon_variant',
          label: 'Non-coding transcript exon variant',
          hint: 'In an exon of a non-coding transcript.',
        },
        {
          value: 'non_coding_transcript_variant',
          label: 'Non-coding transcript variant',
          hint: 'In a non-coding transcript.',
        },
        {
          value: 'coding_transcript_variant',
          label: 'Coding transcript variant',
          hint: 'In a transcript of a protein-coding gene.',
        },
        {
          value: 'intergenic_variant',
          label: 'Intergenic variant',
          hint: 'Between genes.',
        },
        {
          value: 'sequence_variant',
          label: 'Sequence variant',
          hint: 'A change VEP describes with no more specific term.',
        },
      ],
    },
  ],
];
export const REGULATORY_CONSEQUENCE_GROUPS: readonly AnnotationGroup[] = [
  {
    id: 'motif_feature',
    label: 'Motif feature',
    options: [
      {
        value: 'TFBS_ablation',
        label: 'TFBS ablation',
        hint: 'Deletes a transcription factor binding site.',
      },
      {
        value: 'TFBS_amplification',
        label: 'TFBS amplification',
        hint: 'Amplifies a region that contains a transcription factor binding site.',
      },
      {
        value: 'TF_binding_site_variant',
        label: 'TF binding site variant',
        hint: 'Within a transcription factor binding site that Ensembl annotates.',
      },
    ],
  },
  {
    id: 'regulatory_feature',
    label: 'Regulatory feature',
    options: [
      {
        value: 'regulatory_region_variant',
        label: 'Regulatory region variant',
        hint: 'Within a regulatory region that Ensembl annotates.',
      },
      {
        value: 'regulatory_region_ablation',
        label: 'Regulatory region ablation',
        hint: 'Deletes a regulatory region.',
      },
      {
        value: 'regulatory_region_amplification',
        label: 'Regulatory region amplification',
        hint: 'Amplifies a region that contains a regulatory region.',
      },
    ],
  },
];
/** Every consequence group the Annotations section offers, in its order; the variant summary
 *  groups its consequence counts by them. */
export const CONSEQUENCE_GROUPS: readonly AnnotationGroup[] = [
  ...CONSEQUENCE_GROUP_ROWS.flat(),
  ...REGULATORY_CONSEQUENCE_GROUPS,
];
export const OFFERED_CONSEQUENCES = new Set(
  CONSEQUENCE_GROUPS.flatMap((group) => group.options.map((option) => option.value.toLowerCase())),
);
// VEP's own impact rating of a transcript's consequence. The built-in presets filter on it.
export const VEP_IMPACT_OPTIONS: readonly AnnotationOption[] = [
  {
    value: 'HIGH',
    label: 'HIGH',
    hint: 'Assumed to disrupt the protein: stop gained, frameshift, essential splice site, start or stop lost.',
  },
  {
    value: 'MODERATE',
    label: 'MODERATE',
    hint: 'May change the protein without disrupting it: missense, in-frame insertion or deletion.',
  },
  {
    value: 'LOW',
    label: 'LOW',
    hint: 'Assumed mostly harmless: synonymous, splice region.',
  },
  {
    value: 'MODIFIER',
    label: 'MODIFIER',
    hint: 'Non-coding, or no evidence of an impact: intronic, UTR, up- or downstream, intergenic.',
  },
];
/** Whether a list filter holds the value, as the search reads it: case aside. */
export const holdsValue = (selected: readonly string[], value: string) =>
  selected.some((entry) => entry.toLowerCase() === value.toLowerCase());
/** A list filter with the values added, or with them removed when `checked` is false. */
export const withValues = (selected: readonly string[], values: readonly string[], checked: boolean) => {
  const folded = new Set(values.map((value) => value.toLowerCase()));
  const kept = selected.filter((entry) => !folded.has(entry.toLowerCase()));
  return joinFilterValues(checked ? [...kept, ...values] : kept);
};
export const countTextAreaEntries = (value: string) =>
  value
    .split(/\n|,|;/)
    .map((entry) => entry.trim())
    .filter(Boolean).length;
export const CODING_CONSEQUENCE_SET = new Set<string>([
  'missense_variant',
  'frameshift_variant',
  'stop_gained',
  'stop_lost',
  'start_lost',
  'splice_acceptor_variant',
  'splice_donor_variant',
  'splice_region_variant',
  'inframe_insertion',
  'inframe_deletion',
  'protein_altering_variant',
  'synonymous_variant',
  'coding_sequence_variant',
]);
// The genotype groups the per-sample toggles and the inheritance quick filters set: the
// same lists the search state toggles (handleGtToggle), so the three always agree.
export const GT_GROUP_OPTIONS = [
  { id: 'hom-group', values: HOM_GT_GROUP },
  { id: 'het-group', values: HET_GT_GROUP },
  { id: 'ref-group', values: REF_GT_GROUP },
] as const satisfies ReadonlyArray<{ id: GtGroupId; values: readonly string[] }>;

/** One position of a step slider; '' is the step that sets no limit. */
export type SliderStep = { value: string; label: string };
export const AF_SLIDER_STEPS: readonly SliderStep[] = [
  ...['0', '0.0001', '0.0005', '0.001', '0.005', '0.01', '0.02', '0.03', '0.04', '0.05', '0.1'].map(
    (value) => ({ value, label: value }),
  ),
  { value: '', label: '1' },
];
// A minimum of 0 sets no limit, so the first step of a quality slider clears the field.
const countSteps = (max: number, every = 1): SliderStep[] =>
  Array.from({ length: Math.floor(max / every) + 1 }, (_, index) => {
    const count = index * every;
    return { value: count === 0 ? '' : String(count), label: String(count) };
  });
export const GQ_SLIDER_STEPS = countSteps(100, 5);

export const DP_SLIDER_STEPS = countSteps(50);

export const AD_SLIDER_STEPS = countSteps(20);

// The allele fraction is kept as a fraction (0.2) and shown as a percent (20%).
export const AB_SLIDER_STEPS: readonly SliderStep[] = Array.from({ length: 101 }, (_, percent) => ({
  value: percent === 0 ? '' : String(percent / 100),
  label: `${percent}%`,
}));
/** The step a value sits on: its own step, else the nearest one. */
export const sliderStepIndex = (steps: readonly SliderStep[], value: string) => {
  const trimmed = value.trim();
  if (!trimmed) return Math.max(0, steps.findIndex((step) => step.value === ''));
  const target = Number(trimmed);
  let nearest = 0;
  let nearestDistance = Number.POSITIVE_INFINITY;
  steps.forEach((step, index) => {
    if (step.value === '') return;
    const distance = Math.abs(Number(step.value) - target);
    if (distance < nearestDistance) {
      nearest = index;
      nearestDistance = distance;
    }
  });
  return nearest;
};

export const EVERY_GT_GROUP: ReadonlySet<GtGroupId> = new Set(['hom-group', 'het-group', 'ref-group']);
