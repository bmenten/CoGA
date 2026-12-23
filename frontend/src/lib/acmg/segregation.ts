// Trio / de novo (PS2 / PM6) and cosegregation (PP1 / BS4) ACMG rules.

import { classifyGenotype } from '../genotypes';
import { STRENGTH_LABELS } from './criteria';
import type { AcmgVariantInput } from './evaluate';
import { PP4_MODERATE_SCORE, PP4_SUPPORTING_SCORE } from './inSilico';
import { parentsOf } from './pedigree';
import type { AddSuggestionFn } from './population';
import type {
  AcmgCriterionCode,
  AcmgDeNovoPhenotypeTier,
  AcmgFamilyContext,
  AcmgFamilyMemberCall,
  AcmgParentageCheck,
  AcmgParentLink,
  AcmgPhenotypeContext,
  AcmgStrength,
} from './types';

// PM6 (de novo): a parent's reference call is trusted from this read depth, as in the
// backend's de novo mode (variant_query_common._DE_NOVO_MIN_PARENT_DP). Below it the
// parent may be a missed heterozygote and an inherited variant look de novo, so PM6 is offered
// for review, not applied. A call without a reported depth is not held against it, as in the
// backend.
const DE_NOVO_MIN_PARENT_DP = 8;

// A parent called reference who still has reads of the child's ALT: CoGA warns from 2 such reads
// that are also at least 2% of the parent's reads. Both limits are provisional until they are
// checked on the laboratory's own trios (CLIN-88).
const PARENT_ALT_MIN_READS = 2;
const PARENT_ALT_MIN_SHARE = 0.02;

// The alleles a VCF genotype calls, or null if missing/unparseable.
function calledAlleles(gt?: string): number[] | null {
  if (!gt) return null;
  const normalized = gt.replace(/\|/g, '/').trim();
  if (!normalized || normalized.includes('.')) return null;
  const alleles = normalized.split('/').map((a) => Number.parseInt(a, 10));
  return alleles.some((a) => Number.isNaN(a)) ? null : alleles;
}

// Number of alternate alleles in a VCF genotype, or null if missing/unparseable.
export function altAlleleCount(gt?: string): number | null {
  return calledAlleles(gt)?.filter((a) => a > 0).length ?? null;
}

// 'X' or 'Y' where a male carries one copy (the backend knows the PARs), else null.
export function hemizygousChromosome(variant: AcmgVariantInput): 'X' | 'Y' | null {
  if (!variant.hemizygous_in_males) return null;
  const chrom = (variant.chr ?? '').replace(/^chr/i, '').toUpperCase();
  if (chrom === 'X' || chrom === '23') return 'X';
  if (chrom === 'Y' || chrom === '24') return 'Y';
  return null;
}

const isMale = (sex?: string) => ['m', 'male', '1'].includes((sex ?? '').trim().toLowerCase());

// A reference call with too few reads to rule out an allele the parent carries.
const isShallow = (call?: AcmgFamilyMemberCall): boolean => call?.dp != null && call.dp < DE_NOVO_MIN_PARENT_DP;

// "the father's reference call has read depth 5, below the 8 …", for the shallow parents.
function shallowCallsNote(parents: { name: string; call?: AcmgFamilyMemberCall }[]): string {
  const whose = parents.map((parent) => `the ${parent.name}'s`).join(' and ');
  const depths = parents.map((parent) => parent.call?.dp).join(' and ');
  const calls = parents.length > 1 ? 'reference calls have' : 'reference call has';
  return `${whose} ${calls} read depth ${depths}, below the ${DE_NOVO_MIN_PARENT_DP} the de novo filter requires, so an inherited allele may have been missed`;
}

// The person a sample is a sample of: the sample itself without a same-individual link.
const personIn =
  (family: AcmgFamilyContext) =>
  (sampleId: string): string =>
    family.personOf?.[sampleId] ?? sampleId;

// The calls of every sample of the person `sampleId` is a sample of.
function personCalls(family: AcmgFamilyContext, sampleId: string): AcmgFamilyMemberCall[] {
  const personOf = personIn(family);
  return family.members.filter((member) => personOf(member.sampleId) === personOf(sampleId));
}

const carriesAlt = (call: AcmgFamilyMemberCall): boolean => (altAlleleCount(call.gt) ?? 0) > 0;

type ParentRole = AcmgParentLink['role'];

/**
 * The parents' calls that make a child's variant look de novo: the reference calls of the child's
 * father and mother, one per sample. None where the child does not carry the variant or a parent
 * does.
 */
export function referenceParentCalls(
  childId: string,
  family: AcmgFamilyContext,
): Array<{ parent: ParentRole; call: AcmgFamilyMemberCall }> {
  const parentIds = parentsOf(childId, family.parentLinks, family.personOf);
  const parentCalls = (['father', 'mother'] as const).flatMap((parent) => {
    const parentId = parentIds[parent];
    return parentId ? personCalls(family, parentId).map((call) => ({ parent, call })) : [];
  });
  if (!personCalls(family, childId).some(carriesAlt) || parentCalls.some(({ call }) => carriesAlt(call))) return [];
  return parentCalls.filter(({ call }) => altAlleleCount(call.gt) === 0);
}

/** A parent's reference call with reads of the ALT the child carries. */
export interface ParentAltReads {
  parent: ParentRole;
  sampleId: string;
  alt: number;
  // All the parent's reads at the site.
  total: number;
  // Whether this parent can have passed the allele on: not a father his son's X, nor a mother
  // her son's Y.
  canTransmit: boolean;
}

/**
 * The parents of a de novo candidate who are called reference with enough reads of the child's ALT
 * to warn of, by sample. A caveat, never a genotype: it takes no variant out of a filter or a
 * ranking. A parent without a warning is not shown to be clean: the caller may not have counted
 * the reads (`ad` null, or 0 for the ALT).
 */
export function parentAltReads(
  childId: string,
  family: AcmgFamilyContext,
  hemizygousOn: 'X' | 'Y' | null,
): ParentAltReads[] {
  const childCalls = personCalls(family, childId);
  const childAlts = new Set(childCalls.flatMap((call) => calledAlleles(call.gt) ?? []).filter((allele) => allele > 0));
  const sonsChromosome = childCalls.some((call) => isMale(call.sex)) ? hemizygousOn : null;
  const cannotTransmit = sonsChromosome === 'X' ? 'father' : sonsChromosome === 'Y' ? 'mother' : null;
  return referenceParentCalls(childId, family)
    .map(({ parent, call: { sampleId, dp, ad } }) => ({
      parent,
      sampleId,
      alt: Math.max(0, ...[...childAlts].map((allele) => ad?.[allele] ?? 0)),
      total: Math.max(dp ?? 0, (ad ?? []).reduce((sum, reads) => sum + reads, 0)),
      canTransmit: parent !== cannotTransmit,
    }))
    .filter(({ alt, total }) => alt >= PARENT_ALT_MIN_READS && alt / total >= PARENT_ALT_MIN_SHARE);
}

/** "3 alternate reads of 40 (7.5%)". */
export const formatAltReads = ({ alt, total }: ParentAltReads): string =>
  `${alt} alternate reads of ${total} (${Number(((alt / total) * 100).toFixed(1))}%)`;

/**
 * What alternate reads in a parent called reference can be, and what to do. A parent who cannot have
 * passed the allele on explains the child's variant neither by a missed call nor by mosaicism.
 */
export const altReadsAdvice = (reads: readonly ParentAltReads[]): string =>
  `Such reads can be ${reads.some((parent) => parent.canTransmit) ? 'a missed call, mosaicism, ' : ''}contamination or a read error: look at them in IGV and at the contamination estimate in the Sample QC, and confirm with a deeper test of the parent.`;

// Why a homozygous proband with reference parents is not a plain de novo: the event changes
// one copy, and the other copy needs its own explanation.
const HOMOZYGOUS_PROBAND_NOTE =
  'the proband is homozygous, which a de novo event alone does not explain (a deletion of the other allele, uniparental disomy or a genotyping error)';

// ---- De novo strength (ClinGen SVI recommendation for PS2 and PM6) ----
// A de novo observation scores points by whether the parents are confirmed (PS2) or assumed
// (PM6) and by how specific the proband's phenotype is for the gene; the total sets the
// strength: 0.5 Supporting, 1 Moderate, 2 Strong, 4 Very strong. One proband reaches Strong at
// most: further de novo cases in unrelated patients add their points, which the analyst weighs.
const DE_NOVO_POINTS: Record<AcmgDeNovoPhenotypeTier, { confirmed: number; assumed: number }> = {
  highly_specific: { confirmed: 2, assumed: 1 },
  consistent: { confirmed: 1, assumed: 0.5 },
  heterogeneous: { confirmed: 0.5, assumed: 0.25 },
  not_consistent: { confirmed: 0, assumed: 0 },
};

const DE_NOVO_TIER_LABELS: Record<AcmgDeNovoPhenotypeTier, string> = {
  highly_specific: 'highly specific for the gene',
  consistent: 'consistent with the gene but not highly specific',
  heterogeneous: 'consistent with the gene only in general terms, as a genetically heterogeneous phenotype is',
  not_consistent: 'not shown consistent with the gene',
};

/** The strength ClinGen's de novo points reach, or null below the 0.5 of Supporting. */
export function deNovoStrength(points: number): AcmgStrength | null {
  if (points >= 4) return 'very_strong';
  if (points >= 2) return 'strong';
  if (points >= 1) return 'moderate';
  if (points >= 0.5) return 'supporting';
  return null;
}

/**
 * How specific the proband's phenotype is for the gene, for the de novo points, read from the
 * gene–phenotype match score (normalised Resnik best-match average, 0 to 1) on PP4's cut-offs:
 * 0.6 or more highly specific (PP4 Moderate), 0.3 or more consistent but not highly specific
 * (PP4 Supporting), above 0 a match on general terms only, as a genetically heterogeneous
 * phenotype (intellectual disability, seizures) gives, and 0 not shown consistent. The score
 * weighs each matched term by how few diseases share it, so generic terms score low. Null
 * without a score: not assessed.
 */
export function deNovoPhenotypeTier(
  phenotype?: AcmgPhenotypeContext,
): { tier: AcmgDeNovoPhenotypeTier; score: number } | null {
  const score = phenotype?.phenotypeScore;
  if (typeof score !== 'number' || !Number.isFinite(score)) return null;
  const tier: AcmgDeNovoPhenotypeTier =
    score >= PP4_MODERATE_SCORE
      ? 'highly_specific'
      : score >= PP4_SUPPORTING_SCORE
        ? 'consistent'
        : score > 0
          ? 'heterogeneous'
          : 'not_consistent';
  return { tier, score };
}

const capitalize = (text: string) => `${text.charAt(0).toUpperCase()}${text.slice(1)}`;

const formatPoints = (points: number) => `${points} point${points === 1 ? '' : 's'}`;

// What the parents' calls show of a de novo variant, from evaluateFamily.
type DeNovoObservation = {
  // "Called reference in both sequenced parents", "Called reference in the mother, who passes a son
  // his X".
  finding: string;
  // The parents whose parentage makes it confirmed: both, or for a son's X or Y the parent who
  // passes it on.
  parents: Array<{ id: string; name: 'father' | 'mother' }>;
  // Why the observation needs review (a shallow parent call, a homozygous proband).
  caveats: string[];
};

type DeNovoContext = {
  family: AcmgFamilyContext;
  proband: AcmgFamilyMemberCall;
  parentIds: { father?: string; mother?: string };
  hemizygousOn: 'X' | 'Y' | null;
  phenotype: AcmgPhenotypeContext | undefined;
};

// "maternity and paternity", "maternity", "paternity".
const parentageNoun = (parents: DeNovoObservation['parents']) =>
  parents.map((parent) => (parent.name === 'mother' ? 'maternity' : 'paternity')).sort().join(' and ');

// Why the Sample QC does not confirm the parents.
function parentageNotConfirmed(
  checks: Array<{ name: string; check?: AcmgParentageCheck }>,
  family: AcmgFamilyContext,
): string {
  if (family.parentageUnavailable) return 'the Sample QC could not be loaded';
  if (!family.parentage) return 'the Sample QC is not loaded';
  const open = checks.find((parent) => parent.check?.status !== 'confirmed');
  if (!open) return 'the Sample QC does not confirm it';
  return open.check
    ? `the Sample QC's check of the proband and the ${open.name} is not a pass (${open.check.message})`
    : `the Sample QC has no parent-child check of the proband and the ${open.name}`;
}

// What the phenotype part of the de novo points cannot be read from.
function phenotypeNotAssessed(phenotype: AcmgPhenotypeContext | undefined): string {
  if (phenotype?.probandHpoUnavailable) return "the family's HPO terms could not be loaded";
  if (!phenotype?.probandHpoIds?.length) return 'the proband has no HPO terms';
  return 'there is no gene–phenotype match score for the gene';
}

/**
 * PS2 or PM6 for a de novo observation, at the strength ClinGen's de novo points give it.
 *
 * PS2 where the Sample QC confirms the parents whose calls make it de novo, PM6 otherwise; the
 * other one is marked not applicable. A parent the Sample QC finds is not the proband's parent
 * argues against both. Applied where the phenotype is scored and reaches Supporting and nothing
 * casts doubt on the observation; offered for review otherwise: a shallow parent call, a parent
 * with reads of the proband's ALT (parentAltReads), a homozygous proband, a proband not recorded as
 * affected, a parent recorded as affected (the criteria assume no family history), a phenotype not
 * scored, or too few points.
 */
function suggestDeNovo(
  observation: DeNovoObservation,
  { family, proband, parentIds, hemizygousOn, phenotype }: DeNovoContext,
  add: AddSuggestionFn,
  notApplicable: (code: AcmgCriterionCode, evidence: string) => void,
): void {
  const { finding, parents } = observation;
  const personOf = personIn(family);
  const checks = parents.map((parent) => ({
    ...parent,
    check: family.parentage?.[parent.id] ?? family.parentage?.[personOf(parent.id)],
  }));
  const refuted = checks.find((parent) => parent.check?.status === 'refuted');
  if (refuted) {
    const evidence = `${finding}, but the Sample QC finds the proband and the ${refuted.name} are not parent and child (${refuted.check?.message}) — resolve the Sample QC before assessing de novo.`;
    add('PS2', 'strong', evidence, 'contraindicated');
    add('PM6', 'moderate', evidence, 'contraindicated');
    return;
  }
  const confirmed = checks.every((parent) => parent.check?.status === 'confirmed');
  const code: AcmgCriterionCode = confirmed ? 'PS2' : 'PM6';
  const why = confirmed ? '' : parentageNotConfirmed(checks, family);
  notApplicable(
    confirmed ? 'PM6' : 'PS2',
    confirmed
      ? `${capitalize(parentageNoun(parents))} confirmed by the Sample QC: PS2, not PM6.`
      : `Parentage not confirmed (${why}): PM6, not PS2.`,
  );

  const isAffected = (sampleId: string) => personCalls(family, sampleId).some((call) => call.affected);
  const affectedParents = (['father', 'mother'] as const).filter((name) => {
    const parentId = parentIds[name];
    return parentId !== undefined && isAffected(parentId);
  });
  const altReads = parentAltReads(proband.sampleId, family, hemizygousOn);
  const caveats = [
    ...observation.caveats,
    ...altReads.map((reads) => `the ${reads.parent} has ${formatAltReads(reads)}`),
    isAffected(proband.sampleId) ? null : 'the proband is not recorded as affected',
    ...affectedParents.map(
      (name) => `the ${name} is recorded as affected, and the de novo criteria assume no family history`,
    ),
  ].filter((caveat): caveat is string => Boolean(caveat));

  const opening = `${finding} (de novo), ${
    confirmed ? `${parentageNoun(parents)} confirmed by the Sample QC` : `parentage not confirmed: ${why}`
  }${caveats.length ? `, but ${caveats.join(', and ')}` : ''}.${altReads.length ? ` ${altReadsAdvice(altReads)}` : ''}`;
  const review = ' — review before applying.';

  const scored = deNovoPhenotypeTier(phenotype);
  if (!scored) {
    add(
      code,
      confirmed ? 'moderate' : 'supporting',
      `${opening} The phenotype's specificity for the gene is not assessed (${phenotypeNotAssessed(phenotype)}): set the strength by ClinGen's de novo points${review}`,
      'consider',
    );
    return;
  }
  const points = DE_NOVO_POINTS[scored.tier][confirmed ? 'confirmed' : 'assumed'];
  const strength = deNovoStrength(points);
  const scoring = `Phenotype ${DE_NOVO_TIER_LABELS[scored.tier]} (gene–phenotype match ${scored.score.toFixed(2)}): ${formatPoints(points)} by ClinGen's de novo points`;
  if (!strength) {
    const condition = points > 0 ? 'with further de novo cases in unrelated patients' : 'where the phenotype fits the gene';
    add(code, 'supporting', `${opening} ${scoring}, below the 0.5 of Supporting: apply only ${condition}${review}`, 'consider');
  } else if (caveats.length) {
    add(code, strength, `${opening} ${scoring}, ${STRENGTH_LABELS[strength]}${review}`, 'consider');
  } else {
    add(code, strength, `${opening} ${scoring}, ${STRENGTH_LABELS[strength]}.`, 'applies');
  }
}

export function evaluateFamily(
  family: AcmgFamilyContext,
  add: AddSuggestionFn,
  notApplicable: (code: AcmgCriterionCode, evidence: string) => void,
  hemizygousOn: 'X' | 'Y' | null,
  phenotype: AcmgPhenotypeContext | undefined,
): void {
  const { members } = family;
  const personOf = personIn(family);
  const byRole = (role: string) =>
    members.find((m) => (m.role ?? '').toLowerCase() === role);
  const proband = byRole('proband') ?? members.find((m) => m.affected);
  const aggregateCall = (
    sampleId?: string,
  ): { call: AcmgFamilyMemberCall | undefined; altCount: number | null; allHomAlt: boolean } => {
    const group = sampleId ? personCalls(family, sampleId) : [];
    const carriers = group.filter(carriesAlt);
    if (carriers.length > 0) {
      const het = carriers.find((member) => classifyGenotype(member.gt) !== 'hom_alt');
      const representative = het ?? carriers[0];
      return {
        call: representative,
        altCount: altAlleleCount(representative.gt),
        allHomAlt: carriers.every((member) => classifyGenotype(member.gt) === 'hom_alt'),
      };
    }
    const refs = group.filter((member) => altAlleleCount(member.gt) === 0);
    if (refs.length > 0) {
      // Pick the deepest reference call (or one without shallow depth) for the depth check.
      const bestRef = [...refs].sort((a, b) => (b.dp ?? Number.POSITIVE_INFINITY) - (a.dp ?? Number.POSITIVE_INFINITY))[0];
      return { call: bestRef, altCount: 0, allHomAlt: false };
    }
    return { call: group[0], altCount: null, allHomAlt: false };
  };

  const probandAgg = aggregateCall(proband?.sampleId);
  const probandCarries = (probandAgg.altCount ?? 0) > 0;
  const probandIsMale = proband
    ? personCalls(family, proband.sampleId).some((member) => isMale(member.sex))
    : false;

  // The proband's parents are the members the pedigree links to them as father and mother,
  // resolved at person level via `personOf` so links on any sample of the proband or parent
  // apply to the person.
  const parentIds = proband ? parentsOf(proband.sampleId, family.parentLinks, family.personOf) : {};
  const fatherAgg = aggregateCall(parentIds.father);
  const motherAgg = aggregateCall(parentIds.mother);
  const father = fatherAgg.call;
  const mother = motherAgg.call;
  const fa = fatherAgg.altCount;
  const ma = motherAgg.altCount;

  // ---- De novo (PS2 / PM6) ----
  if (!proband) {
    const missing = 'No proband genotype available — de novo cannot be assessed.';
    notApplicable('PS2', missing);
    notApplicable('PM6', missing);
  } else if (!probandCarries) {
    const absent =
      probandAgg.altCount === null
        ? "The proband's genotype is missing — de novo cannot be assessed."
        : 'Proband does not carry the variant — not de novo.';
    notApplicable('PS2', absent);
    notApplicable('PM6', absent);
  } else if (hemizygousOn && probandIsMale) {
    // A son is hemizygous here: his X comes from his mother and his Y from his father,
    // so that parent decides. The other parent need not be genotyped, but must not carry the
    // ALT in any sample: an ALT there points to an artifact. Mirrors the backend's de novo
    // segregation mode (_record_matches_de_novo).
    const fromMother = hemizygousOn === 'X';
    const transmittingId = fromMother ? parentIds.mother : parentIds.father;
    const transmittingAgg = fromMother ? motherAgg : fatherAgg;
    const transmitting = transmittingAgg.call;
    const transmittingName = fromMother ? 'mother' : 'father';
    const otherName = fromMother ? 'father' : 'mother';
    const otherCarries = ((fromMother ? fa : ma) ?? 0) > 0;
    const passes = `who passes a son his ${hemizygousOn}`;
    const ta = transmittingAgg.altCount;
    if (!transmittingId) {
      const unlinked = `The pedigree does not name the proband's ${transmittingName}, ${passes} — de novo cannot be assessed.`;
      notApplicable('PS2', unlinked);
      notApplicable('PM6', unlinked);
    } else if (ta == null) {
      const missing = `The ${transmittingName}'s genotype, ${passes}, is missing — de novo cannot be assessed.`;
      notApplicable('PS2', missing);
      notApplicable('PM6', missing);
    } else if (ta > 0) {
      const inherited = `Inherited from the ${transmittingName}, ${passes} — not de novo.`;
      notApplicable('PS2', inherited);
      notApplicable('PM6', inherited);
    } else if (otherCarries) {
      const artifact = `Also called in the ${otherName}, who does not pass a son his ${hemizygousOn}: likely an artifact, not called de novo.`;
      notApplicable('PS2', artifact);
      notApplicable('PM6', artifact);
    } else {
      suggestDeNovo(
        {
          finding: `Called reference in the ${transmittingName}, ${passes}`,
          parents: [{ id: transmittingId, name: transmittingName }],
          caveats: isShallow(transmitting) ? [shallowCallsNote([{ name: transmittingName, call: transmitting }])] : [],
        },
        { family, proband, parentIds, hemizygousOn, phenotype },
        add,
        notApplicable,
      );
    }
  } else if (probandCarries && !(parentIds.father && parentIds.mother)) {
    const unlinked = 'The pedigree does not name both parents of the proband — de novo cannot be assessed.';
    notApplicable('PS2', unlinked);
    notApplicable('PM6', unlinked);
  } else if (probandCarries && fa != null && ma != null && parentIds.father && parentIds.mother) {
    if (fa === 0 && ma === 0) {
      const shallow = [
        { name: 'father', call: father },
        { name: 'mother', call: mother },
      ].filter((parent) => isShallow(parent.call));
      const caveats = [
        probandAgg.allHomAlt ? HOMOZYGOUS_PROBAND_NOTE : null,
        shallow.length ? shallowCallsNote(shallow) : null,
      ].filter((caveat): caveat is string => Boolean(caveat));
      suggestDeNovo(
        {
          finding: 'Called reference in both sequenced parents',
          parents: [
            { id: parentIds.father, name: 'father' },
            { id: parentIds.mother, name: 'mother' },
          ],
          caveats,
        },
        { family, proband, parentIds, hemizygousOn, phenotype },
        add,
        notApplicable,
      );
    } else {
      notApplicable('PS2', 'Inherited from a parent — not de novo.');
      notApplicable('PM6', 'Inherited from a parent — not de novo.');
    }
  } else {
    notApplicable('PS2', 'No complete parental genotypes — de novo cannot be assessed.');
    notApplicable('PM6', 'No complete parental genotypes — de novo cannot be assessed.');
  }

  // ---- Segregation (PP1 / BS4) ----
  // Counted by person: two samples of one person (a same-individual link) are one member.
  const affectedPeople = new Set(members.filter((m) => m.affected).map((m) => personOf(m.sampleId)));
  const affectedCarriers = new Set(
    members
      .filter((m) => affectedPeople.has(personOf(m.sampleId)) && (altAlleleCount(m.gt) ?? 0) > 0)
      .map((m) => personOf(m.sampleId)),
  );
  const affectedNonCarriers = new Set(
    members
      .filter((m) => affectedPeople.has(personOf(m.sampleId)) && altAlleleCount(m.gt) === 0)
      .map((m) => personOf(m.sampleId))
      .filter((person) => !affectedCarriers.has(person)),
  );
  if (affectedCarriers.size >= 2) {
    add(
      'PP1',
      'supporting',
      `Variant carried by ${affectedCarriers.size} affected family members (cosegregation).`,
      'consider',
    );
  } else {
    notApplicable('PP1', 'No additional affected carriers — cosegregation cannot be shown.');
  }
  if (affectedNonCarriers.size >= 1) {
    add(
      'BS4',
      'strong',
      `${affectedNonCarriers.size} affected family member(s) do not carry the variant (lack of segregation).`,
      'consider',
    );
  } else {
    notApplicable('BS4', 'No affected relative lacking the variant — lack of segregation cannot be shown.');
  }
}
