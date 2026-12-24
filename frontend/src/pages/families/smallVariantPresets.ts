// The small-variant presets: the built-in ones and what each sets, and a saved search as it is
// stored, read back and placed on the family's people.

import { personOfSamples } from '../../lib/acmg';
import { SPLICEAI_PP3_SUPPORTING } from '../../lib/acmg/evaluate';
import { joinFilterValues, parseCommaSeparatedValues } from '../../lib/sampleFilterState';
import {
  buildDefaultSampleFilters,
  cloneSingleSampleFilter,
  createEmptySmallFilters,
  hasActiveSampleFilter,
  HET_GT_GROUP,
  HOM_GT_GROUP,
  MULTI_VALUE_FILTER_KEYS,
  REF_GT_GROUP,
  SAMPLE_THRESHOLD_FIELDS,
} from './smallVariantFilterState';
import { filterPeople, placePersonRequirements } from './smallVariantPeople';
import { PATHOGENIC_TO_VUS_CLASSIFICATIONS } from './smallVariantTags';
import type {
  FamilyMember,
  SmallFilterState,
  SmallPreset,
  SmallVariantFamily,
  SmallVariantFilterPreset,
  SmallVariantSampleFilter,
} from './smallVariantTypes';

// The panel of a carrier screen none was requested for (backend `requested_panels.CARRIER_PANEL`), by
// its name in CoGA (panel names are unique), and the panel of the monogenic NIPT's Recessive view.
export const CARRIER_SCREENING_PANEL_NAME = 'BeGECS v3';
// What the presets add to their own cut-offs (`leaveOutCallsetRecurrent`).
const CALLSET_RECURRENCE_NOTE =
  'A variant two other patient families carry in the same callset is left out; a ClinVar pathogenic or likely pathogenic variant passes that and the impact, frequency and score cut-offs.';
// The splice rescue's minimum (`keepSpliceVariants`): the score from which the ACMG suggestions
// read SpliceAI as evidence for a splice effect (the owner's decision of 2026-12-22).
const SPLICE_RESCUE_SCORE = String(SPLICEAI_PP3_SUPPORTING);
const SPLICE_RESCUE_NOTE = `A variant SpliceAI scores ${SPLICE_RESCUE_SCORE} or more passes the impact and score cut-offs.`;
export const BUILT_IN_SMALL_PRESETS: Array<{
  value: SmallPreset;
  label: string;
  description: string;
}> = [
  {
    value: 'phenotype_priority',
    label: 'Phenotype priority (Exomiser-style)',
    description:
      `Rank rare, impactful, segregating variants by how well each gene matches the affected individuals’ HPO phenotypes (Monarch), with the compound-het pairs among them grouped by gene. ${CALLSET_RECURRENCE_NOTE} ${SPLICE_RESCUE_NOTE}`,
  },
  {
    value: 'dominant_strict',
    label: 'Dominant strict',
    description: `Rare, high-confidence heterozygous calls in affected individuals. ${CALLSET_RECURRENCE_NOTE} ${SPLICE_RESCUE_NOTE}`,
  },
  {
    value: 'dominant_relaxed',
    label: 'Dominant relaxed',
    description: `Looser thresholds for exploratory de novo or dominant review. ${CALLSET_RECURRENCE_NOTE} ${SPLICE_RESCUE_NOTE}`,
  },
  {
    value: 'expanded_carrier_screening',
    label: 'Expanded carrier screening',
    description:
      `Couple-only screen on the gene panel requested for the carrier screen, or on ${CARRIER_SCREENING_PANEL_NAME} when none was, for genes where both partners carry a high- or moderate-impact variant below 5% in gnomAD, and for X-linked variants either partner carries (ClinVar benign is left out). ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'compound_het',
    label: 'Compound het',
    description: `Keep the variants that form a qualifying compound-heterozygous pair, with another variant or with a structural variant. ${CALLSET_RECURRENCE_NOTE} ${SPLICE_RESCUE_NOTE}`,
  },
  {
    value: 'recessive_hom',
    label: 'Recessive hom',
    description: `Homozygous recessive candidates with supportive parental genotypes. ${CALLSET_RECURRENCE_NOTE} ${SPLICE_RESCUE_NOTE}`,
  },
  {
    value: 'recessive_permissive',
    label: 'Recessive broad',
    description: `Broader recessive sweep for inherited candidate review. ${CALLSET_RECURRENCE_NOTE} ${SPLICE_RESCUE_NOTE}`,
  },
  {
    value: 'any_affected',
    label: 'Any affected',
    description: `Rare-coding search across all affected family members, with the compound-het pairs among the results grouped by gene. ${CALLSET_RECURRENCE_NOTE} ${SPLICE_RESCUE_NOTE}`,
  },
  {
    value: 'clinvar_review',
    label: 'ClinVar review',
    description: 'Focus on rare ClinVar-supported calls for triage and reporting.',
  },
];
// Built-in presets shown in the monogenic NIPT filter form (in place of the
// small-variant built-ins, which rely on per-sample genotype/phenotype).
export const NIPT_BUILT_IN_PRESETS: Array<{
  value: SmallPreset;
  label: string;
  description: string;
}> = [
  {
    value: 'nipt_de_novo',
    label: 'De novo',
    description:
      'De novo candidates in the fetal window, triaged and ranked: high/moderate impact and gnomAD <1% (ClinVar P/LP overrides both), ClinVar benign and likely benign excluded, no supported call in the father.',
  },
  {
    value: 'nipt_paternal',
    label: 'Paternal, inherited',
    description:
      "The father's rare, high/moderate alleles the fetus inherited (ClinVar P/LP overrides frequency and impact), for a dominant paternal condition.",
  },
  {
    value: 'nipt_recessive',
    label: 'Recessive (both parents carrier)',
    description:
      `Genes of the ${CARRIER_SCREENING_PANEL_NAME} panel where both parents carry a high- or moderate-impact variant below 5% in gnomAD (ClinVar benign is left out), the mother's from a plasma call of 25% or more, and the X-linked variants of either parent, read by the fetal sex: for each gene, whether the fetus inherited neither, one or both variants. ${CALLSET_RECURRENCE_NOTE}`,
  },
];

// The on/off filters a saved preset stores as booleans: true when ticked, read back as 'true'.
const BOOLEAN_PRESET_FILTER_KEYS = new Set<keyof SmallFilterState>([
  'has_notes',
  'expanded_carrier_screening',
  'prioritize',
  'require_sv_second_hit',
]);

const normalizeStoredSampleFilterMap = (
  value: unknown,
): Record<string, Partial<SmallVariantSampleFilter>> => {
  if (!value || typeof value !== 'object') return {};
  return Object.fromEntries(
    Object.entries(value as Record<string, unknown>)
      .filter(([, filter]) => filter && typeof filter === 'object')
      .map(([key, filter]) => {
        const rawFilter = filter as Partial<SmallVariantSampleFilter>;
        const normalizedFilter: Partial<SmallVariantSampleFilter> = {};

        if (Array.isArray(rawFilter.gt)) {
          normalizedFilter.gt = rawFilter.gt.map((value) => String(value));
        }
        SAMPLE_THRESHOLD_FIELDS.forEach((field) => {
          const value = rawFilter[field];
          if (value !== undefined && value !== null) normalizedFilter[field] = String(value);
        });
        if (typeof rawFilter.person === 'boolean') normalizedFilter.person = rawFilter.person;

        return [key, normalizedFilter];
      }),
  );
};
const normalizeStoredFilterValue = (
  key: keyof SmallFilterState,
  value: unknown,
): string => {
  if (value === null || value === undefined) return '';
  if (MULTI_VALUE_FILTER_KEYS.has(key)) {
    if (Array.isArray(value)) {
      return joinFilterValues(value.map((entry) => String(entry)));
    }
    if (typeof value === 'string') return joinFilterValues(parseCommaSeparatedValues(value));
    return '';
  }
  if (BOOLEAN_PRESET_FILTER_KEYS.has(key)) {
    return value === true || value === 'true' ? 'true' : '';
  }
  return String(value);
};

const sampleFiltersEqual = (
  left?: Partial<SmallVariantSampleFilter> | null,
  right?: Partial<SmallVariantSampleFilter> | null,
) => {
  const normalizedLeft = cloneSingleSampleFilter(left);
  const normalizedRight = cloneSingleSampleFilter(right);
  const sortedLeftGt = [...normalizedLeft.gt].sort();
  const sortedRightGt = [...normalizedRight.gt].sort();

  return (
    normalizedLeft.qual === normalizedRight.qual &&
    normalizedLeft.dp === normalizedRight.dp &&
    normalizedLeft.af === normalizedRight.af &&
    normalizedLeft.ad_alt === normalizedRight.ad_alt &&
    normalizedLeft.person === normalizedRight.person &&
    sortedLeftGt.length === sortedRightGt.length &&
    sortedLeftGt.every((value, index) => value === sortedRightGt[index])
  );
};
/**
 * The couple of a carrier screen, a sample of each partner, as the backend finds it
 * (`_carrier_partner_names`): the two a couple link names; else the mother and the father; else the
 * family's two people. Two samples linked as the same individual are one person, never a couple.
 */
export const resolveCarrierScreeningCoupleMembers = (
  members: FamilyMember[],
  relationships: SmallVariantFamily['relationships'] = [],
) => {
  const memberMap = new Map(members.map((member) => [member.sample_id, member]));
  const personOf = personOfSamples(relationships);
  const person = (sampleId: string): string => personOf[sampleId] ?? sampleId;
  const couple = relationships?.find((relationship) => (
    relationship.relationship_type === 'couple' &&
    memberMap.has(relationship.sample_id_a) &&
    memberMap.has(relationship.sample_id_b) &&
    person(relationship.sample_id_a) !== person(relationship.sample_id_b)
  ));
  if (couple) {
    return {
      left: memberMap.get(couple.sample_id_a)!,
      right: memberMap.get(couple.sample_id_b)!,
    };
  }

  const mother = members.find((member) => member.role === 'mother') || null;
  const father = members.find((member) => member.role === 'father') || null;
  if (mother && father && person(mother.sample_id) !== person(father.sample_id)) {
    return { left: mother, right: father };
  }

  const people = new Map<string, FamilyMember>();
  members.forEach((member) => {
    if (!people.has(person(member.sample_id))) people.set(person(member.sample_id), member);
  });
  if (people.size === 2) {
    const [left, right] = [...people.values()];
    return { left, right };
  }

  return null;
};
export const buildPresetState = (
  preset: SmallPreset,
  members: FamilyMember[],
  relationships: SmallVariantFamily['relationships'],
  carrierScreeningPanelId = '',
): {
  filters: SmallFilterState;
  sampleFilters: Record<string, SmallVariantSampleFilter>;
} => {
  const filters = createEmptySmallFilters();
  const sampleFilters = buildDefaultSampleFilters(members);
  const people = filterPeople(members, relationships);

  // Sets each person's genotypes and minimums `requirement` reads off the person's stand-in: an
  // affected person's once, as a filter of the person; every other person's on each sample.
  const setPeopleGenotypes = (
    requirement: (standIn: FamilyMember) => Partial<SmallVariantSampleFilter> | null,
  ) => {
    placePersonRequirements(people, requirement).forEach(({ sample, value, person }) => {
      if (value) sampleFilters[sample] = { ...sampleFilters[sample], ...value, person };
    });
  };

  const setAffectedGenotypes = (gt: string[], thresholds?: Partial<SmallVariantSampleFilter>) =>
    setPeopleGenotypes((standIn) => (standIn.affected ? { ...thresholds, gt: [...gt] } : null));

  const setUnaffectedGenotypes = (gt: string[]) =>
    setPeopleGenotypes((standIn) => (standIn.affected ? null : { gt: [...gt] }));

  // A frequency ceiling has to bound popmax as well as the global AF. An annotation run
  // can carry VEP's MAX_AF while carrying no gnomAD AF at all, and the query reads a
  // missing AF as 0, so an AF-only ceiling would let a variant at popmax 1.0 through.
  // The popmax column is gnomAD's own popmax, else MAX_AF (clickhouse_variant_rows).
  // popmax is >= the global AF by construction, so bounding both is the stricter reading:
  // a variant that is rare globally but common in one population does not pass.
  const setFrequencyCeiling = (value: string) => {
    filters.max_gnomad_af = value;
    filters.max_gnomad_popmax_af = value;
  };

  // The carrier screen's variants, of a couple or of a pregnancy's parents: those of the screen's
  // panel with a high or moderate impact below 5% (which keeps the carrier frequencies of the
  // common recessive disorders). A ClinVar pathogenic or likely pathogenic call overrides the
  // impact and frequency cut-offs, so a founder allele above 5% in some population stays in,
  // and so does a pathogenic synonymous or splice-region variant. A ClinVar benign or likely
  // benign variant is no finding: it is left out, and cannot make a gene one both carry a
  // variant in. Without a panel the screen reads every gene.
  const setCarrierScreenVariants = () => {
    filters.panel_id = carrierScreeningPanelId;
    filters.impact = 'HIGH, MODERATE';
    setFrequencyCeiling('0.05');
    filters.clinvar_pathogenic_override = 'true';
    filters.exclude_clinvar = 'Benign, Likely benign';
  };

  // Every family-list preset but ClinVar review (its list is ClinVar's), and the NIPT recessive
  // view: a variant three families of the callset carry (this one and two others) is a recurrent
  // artefact of the caller and its chemistry, unless ClinVar holds it (likely) pathogenic. The
  // ClinVar P/LP override lifts it as it lifts the preset's impact, frequency and in-silico
  // cut-offs (the owner's decisions of 2026-11-28). In the NIPT recessive view this is also the
  // page's reading of the report's cohort rule: an allele 3 pregnancies of the `nipt` callset
  // carry is an unannotated common one (a paralogue, a repeat-length allele, an MNV gnomAD lists
  // as its SNVs), with or without a population frequency. The NIPT de novo and paternal views
  // read a plasma call's recurrence in the assay themselves (`max_unexplained_recurrence`).
  const leaveOutCallsetRecurrent = () => {
    filters.max_callset_families = '1';
    filters.clinvar_pathogenic_override = 'true';
  };

  // Every rare-disease preset: a splice-altering intronic, synonymous or splice-region variant is
  // no HIGH or MODERATE one, so SpliceAI keeps it past those cut-offs. The carrier screens and
  // the NIPT views read coding variants alone, and ClinVar review sets no impact.
  const keepSpliceVariants = () => {
    filters.keep_spliceai = SPLICE_RESCUE_SCORE;
  };

  if (preset === 'dominant_strict') {
    setFrequencyCeiling('0.001');
    filters.impact = 'HIGH';
    filters.canonical_only = 'true';
    filters.min_cadd = '20';
    filters.min_revel = '0.5';
    leaveOutCallsetRecurrent();
    keepSpliceVariants();
    setAffectedGenotypes(HET_GT_GROUP, { qual: '20', dp: '10', af: '0.2', ad_alt: '4' });
    setUnaffectedGenotypes(REF_GT_GROUP);
  } else if (preset === 'dominant_relaxed') {
    setFrequencyCeiling('0.01');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    filters.min_cadd = '15';
    leaveOutCallsetRecurrent();
    keepSpliceVariants();
    setAffectedGenotypes(HET_GT_GROUP, { qual: '15', dp: '8', af: '0.18', ad_alt: '3' });
    setUnaffectedGenotypes(REF_GT_GROUP);
  } else if (preset === 'nipt_de_novo') {
    // Monogenic NIPT: the de novo view (candidates in the fetal window without a
    // supported paternal call, triaged), high/moderate impact, rare in gnomAD, ClinVar
    // P/LP overriding the impact and frequency cut-offs, ClinVar benign and likely benign excluded (as the
    // small-variant page's default). The page opens on it on the Mendeliome. No genotype filters (the fetal call is
    // inferred from the cfDNA VAF) and no category tick: a candidate whose father's call
    // is too weak to tell de novo from paternal is category 7 and still a candidate.
    filters.inheritance = 'de_novo';
    filters.impact = 'HIGH, MODERATE';
    setFrequencyCeiling('0.01');
    filters.clinvar_pathogenic_override = 'true';
    filters.exclude_clinvar = 'Benign, Likely benign';
  } else if (preset === 'nipt_paternal') {
    // Monogenic NIPT: the father's alleles the fetus inherited, rare and damaging.
    filters.inheritance = 'paternal_dominant';
    filters.impact = 'HIGH, MODERATE';
    setFrequencyCeiling('0.01');
    filters.clinvar_pathogenic_override = 'true';
  } else if (preset === 'nipt_recessive') {
    // Monogenic NIPT, as the expanded carrier screen reads a couple: the genes in which both
    // parents carry a variant, and the X-linked variants of either parent. The backend's
    // recessive_at_risk view lists each gene with every carrier variant and the fetal status
    // (none, one or both inherited).
    filters.inheritance = 'recessive_at_risk';
    setCarrierScreenVariants();
    leaveOutCallsetRecurrent();
  } else if (preset === 'expanded_carrier_screening') {
    const couple = resolveCarrierScreeningCoupleMembers(members, relationships);
    if (!couple) {
      return { filters, sampleFilters };
    }
    // The genes both partners carry a variant in, and each partner's X-linked variants.
    // Without an impact filter a long-read genome holds hundreds of thousands of variants
    // below 5%: the search would stop at its candidate cap long before chrX.
    filters.expanded_carrier_screening = 'true';
    setCarrierScreenVariants();
    leaveOutCallsetRecurrent();
  } else if (preset === 'phenotype_priority') {
    // Exomiser-style: rare candidate set ranked by gene-phenotype match. gnomAD
    // <1% + H/H <=10, but ClinVar P/LP overrules the impact and frequency cut-offs (the
    // override comes with `leaveOutCallsetRecurrent`, as in the other presets); ClinVar
    // benign / likely benign excluded; affected individuals must carry the
    // variant (Hom or Het, not WT). The compound-het pairs among the results are listed by
    // gene, each at its better-ranked variant: the grouped view leaves no variant out.
    filters.prioritize = 'true';
    filters.inheritance = 'all_compound_het_grouped';
    filters.impact = 'HIGH, MODERATE';
    filters.max_gnomad_exomes_af = '0.01';
    filters.max_gnomad_genomes_af = '0.01';
    filters.max_gnomad_popmax_af = '0.01';
    filters.max_gnomad_hom_count = '10';
    filters.max_gnomad_hemi_count = '10';
    filters.exclude_clinvar = 'Benign, Likely benign';
    leaveOutCallsetRecurrent();
    keepSpliceVariants();
    // Standard proband QC: GQ/QUAL >= 20, DP >= 10, AF >= 0.2, AD alt >= 4.
    setAffectedGenotypes([...HOM_GT_GROUP, ...HET_GT_GROUP], {
      qual: '20',
      dp: '10',
      af: '0.2',
      ad_alt: '4',
    });
  } else if (preset === 'compound_het') {
    filters.inheritance = 'compound_het';
    setFrequencyCeiling('0.02');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    leaveOutCallsetRecurrent();
    keepSpliceVariants();
    // Homozygous too: so is a variant called on the only copy a deletion leaves.
    setAffectedGenotypes([...HET_GT_GROUP, ...HOM_GT_GROUP], { qual: '15', dp: '6', af: '0.18', ad_alt: '3' });
    setUnaffectedGenotypes([...REF_GT_GROUP, ...HET_GT_GROUP]);
  } else if (preset === 'recessive_hom') {
    setFrequencyCeiling('0.01');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    leaveOutCallsetRecurrent();
    keepSpliceVariants();
    setAffectedGenotypes(HOM_GT_GROUP, { qual: '20', dp: '8', af: '0.75', ad_alt: '5' });
    setPeopleGenotypes((standIn) =>
      standIn.role === 'mother' || standIn.role === 'father'
        ? { gt: [...HET_GT_GROUP], qual: '15', dp: '8' }
        : null,
    );
  } else if (preset === 'recessive_permissive') {
    filters.inheritance = 'recessive';
    setFrequencyCeiling('0.02');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    leaveOutCallsetRecurrent();
    keepSpliceVariants();
    setAffectedGenotypes([...HET_GT_GROUP, ...HOM_GT_GROUP], {
      qual: '15',
      dp: '6',
      af: '0.18',
      ad_alt: '3',
    });
    setUnaffectedGenotypes([...REF_GT_GROUP, ...HET_GT_GROUP]);
  } else if (preset === 'any_affected') {
    // Every rare coding variant the affected members carry, with the compound-het pairs among
    // them listed by gene: the grouped view leaves no variant out.
    filters.inheritance = 'all_compound_het_grouped';
    setFrequencyCeiling('0.01');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    filters.min_cadd = '15';
    leaveOutCallsetRecurrent();
    keepSpliceVariants();
    setAffectedGenotypes([...HET_GT_GROUP, ...HOM_GT_GROUP], {
      qual: '15',
      dp: '6',
      af: '0.18',
      ad_alt: '3',
    });
  } else if (preset === 'clinvar_review') {
    setFrequencyCeiling('0.01');
    filters.clinvar = 'Pathogenic';
    filters.classification = joinFilterValues(PATHOGENIC_TO_VUS_CLASSIFICATIONS);
    filters.has_notes = 'true';
    setAffectedGenotypes([...HET_GT_GROUP, ...HOM_GT_GROUP]);
  }

  return { filters, sampleFilters };
};

export const serializePresetFilters = (filters: SmallFilterState): Record<string, unknown> =>
  Object.fromEntries(
    (Object.entries(filters) as [keyof SmallFilterState, string][])
      .filter(([, value]) => value.trim())
      .map(([key, value]) => {
        if (MULTI_VALUE_FILTER_KEYS.has(key)) {
          return [key, parseCommaSeparatedValues(value)];
        }
        if (BOOLEAN_PRESET_FILTER_KEYS.has(key)) {
          return [key, value === 'true'];
        }
        return [key, value];
      }),
  );
export const deserializePresetFilters = (
  filters: Record<string, unknown> | undefined,
): SmallFilterState => {
  const nextFilters = createEmptySmallFilters();
  if (!filters) return nextFilters;
  (Object.keys(nextFilters) as (keyof SmallFilterState)[]).forEach((key) => {
    nextFilters[key] = normalizeStoredFilterValue(key, filters[key]);
  });
  return nextFilters;
};
export const buildSampleTemplatesForPreset = (
  members: FamilyMember[],
  sampleFilters: Record<string, SmallVariantSampleFilter>,
) => {
  const templates: Record<string, SmallVariantSampleFilter> = {};
  const activeMembers = members.filter((member) =>
    hasActiveSampleFilter(sampleFilters[member.sample_id]),
  );

  if (!activeMembers.length) {
    return templates;
  }

  let sharedTemplate: SmallVariantSampleFilter | null = null;
  if (activeMembers.length === members.length) {
    const firstFilter = sampleFilters[members[0].sample_id];
    if (firstFilter && members.every((member) => sampleFiltersEqual(sampleFilters[member.sample_id], firstFilter))) {
      sharedTemplate = cloneSingleSampleFilter(firstFilter);
      templates.all = sharedTemplate;
    }
  }

  activeMembers.forEach((member) => {
    const filter = sampleFilters[member.sample_id];
    if (!filter) return;
    if (sharedTemplate && sampleFiltersEqual(filter, sharedTemplate)) {
      return;
    }

    const normalizedFilter = cloneSingleSampleFilter(filter);
    const templateKeys = [`role:${member.role}`, member.affected ? 'status:affected' : 'status:unaffected'];
    if (member.role === 'proband') {
      templateKeys.push('proband');
    }

    templateKeys.forEach((templateKey) => {
      if (!templates[templateKey]) {
        templates[templateKey] = normalizedFilter;
      }
    });
  });

  return templates;
};
/**
 * A saved preset's filter of each member: the templates of the member's person, read off its
 * stand-in and placed as the presets place genotypes (smallVariantPeople.ts), then the member's
 * own saved filter.
 */
export const resolveSampleFiltersFromPreset = (
  preset: SmallVariantFilterPreset,
  members: FamilyMember[],
  relationships: SmallVariantFamily['relationships'],
) => {
  const exactFilters = normalizeStoredSampleFilterMap(preset.sample_filters);
  const templateFilters = normalizeStoredSampleFilterMap(preset.sample_templates);
  const templateKeysOf = (standIn: FamilyMember) =>
    [
      'all',
      standIn.affected ? 'status:affected' : 'status:unaffected',
      `role:${standIn.role}`,
      standIn.role,
      standIn.role === 'proband' ? 'proband' : null,
    ].filter((value): value is string => Boolean(value));

  return Object.fromEntries(
    placePersonRequirements(filterPeople(members, relationships), templateKeysOf).map(
      ({ sample, value: templateKeys, person }) => {
        const fromTemplates = (templateKeys ?? []).reduce(
          (filter, templateKey) => mergePresetSampleFilter(filter, templateFilters[templateKey]),
          cloneSingleSampleFilter(),
        );
        // Whether a filter is the person's is this family's to say: a template's scope is not read.
        return [sample, mergePresetSampleFilter({ ...fromTemplates, person }, exactFilters[sample])];
      },
    ),
  );
};

export const buildPresetPayload = ({
  filters,
  members,
  sampleFilters,
}: {
  filters: SmallFilterState;
  members: FamilyMember[];
  sampleFilters: Record<string, SmallVariantSampleFilter>;
}) => {
  const activeSampleFilters = Object.fromEntries(
    Object.entries(sampleFilters)
      .filter(([, filter]) => hasActiveSampleFilter(filter))
      .map(([sample, filter]) => [sample, cloneSingleSampleFilter(filter)]),
  );

  return {
    filters: serializePresetFilters(filters),
    sample_filters: activeSampleFilters,
    sample_templates: buildSampleTemplatesForPreset(members, sampleFilters),
  };
};
export const countPresetRules = (preset: Pick<SmallVariantFilterPreset, 'filters' | 'sample_filters' | 'sample_templates'>) => {
  const filterCount = Object.keys(preset.filters || {}).length;
  const sampleCount = Object.keys(preset.sample_filters || {}).length;
  // A template is a rule when it holds a filter, as a small-variant preset's do. An SV preset
  // keeps each member's role there (`buildStructuralPresetPayload`), which filters nothing: it
  // counted one rule per member.
  const templateCount = Object.values(preset.sample_templates || {}).filter(
    (template) => template !== null && typeof template === 'object',
  ).length;
  return filterCount + sampleCount + templateCount;
};

export const mergePresetSampleFilter = (
  base: SmallVariantSampleFilter,
  override: Partial<SmallVariantSampleFilter> | null | undefined,
) => {
  const merged = cloneSingleSampleFilter(base);
  if (!override) return merged;
  if (override.gt?.length) merged.gt = [...override.gt];
  SAMPLE_THRESHOLD_FIELDS.forEach((field) => {
    const nextValue = override[field];
    if (typeof nextValue === 'string') merged[field] = nextValue;
  });
  if (typeof override.person === 'boolean') merged.person = override.person;
  return merged;
};
