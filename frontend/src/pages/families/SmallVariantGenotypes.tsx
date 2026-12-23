import type { ReactNode } from 'react';
import { altReadsAdvice, formatAltReads, hemizygousChromosome, parentAltReads, type ParentAltReads } from '../../lib/acmg';
import type { ApiFamilyRelationship } from '../../lib/apiTypes';
import { normalizeChrom } from '../../lib/chromosomes';
import { genotypeZygosity } from '../../lib/genotypes';
import FamilyGenotypeGrid, {
  type GenotypeColumn,
  type GenotypeGridEntry,
  type GenotypeRow,
  type GenotypeTone,
} from './FamilyGenotypeGrid';
import { niptGenotypeEntries, type NiptTrio } from './niptGenotypes';
import type { FamilyMember, SmallVariant } from './smallVariantTypes';
import { useHoverPopover } from './useHoverPopover';
import { variantFamilyCalls } from './variantFamilyCalls';

const GENOTYPE_COLUMNS: GenotypeColumn[] = [
  {
    key: 'qual',
    label: 'QUAL',
    hint: "The call's QUAL: the confidence of the VCF record this member's call is read from (Phred-scaled), rounded down to a whole number. A callset of several samples writes one QUAL per site, the same for each of them",
    numeric: true,
  },
  {
    key: 'gq',
    label: 'GQ',
    hint: "Genotype quality: the caller's confidence in this member's genotype (Phred-scaled)",
    numeric: true,
  },
  {
    key: 'af',
    label: 'AF',
    hint: 'Allele fraction: the share of the reads carrying the alternate allele. Hover a value for the reads behind it: the depth (DP) and the allelic depth (AD)',
    numeric: true,
  },
];

const ZYGOSITY_TONE: Record<ReturnType<typeof genotypeZygosity>, GenotypeTone> = {
  hom: 'alert',
  het: 'warn',
  ref: 'ref',
  na: 'na',
};

/** A member's own call on the variant's record: GT, QUAL, GQ, DP, AD and AF as its callset wrote them. */
const ownGenotypeRow = (variant: SmallVariant, member: FamilyMember): GenotypeRow => {
  const genotype = variant.genotypes.find((entry) => entry.sample === member.sample_id);
  const gt = genotype?.gt || '—';
  const depth = genotype?.dp;
  const alleleDepths = genotype?.ad;
  const alleleFrequencies = genotype?.af;
  const refDepth = alleleDepths && alleleDepths.length > 0 ? alleleDepths[0] : undefined;
  const altDepths = alleleDepths && alleleDepths.length > 1 ? alleleDepths.slice(1) : undefined;
  const computedAfs =
    alleleFrequencies && alleleFrequencies.length
      ? alleleFrequencies
      : typeof depth === 'number' && depth > 0 && altDepths?.length
        ? altDepths
            .map((value) => (typeof value === 'number' ? value / depth : undefined))
            .filter((value): value is number => typeof value === 'number')
        : undefined;
  const adText =
    typeof refDepth === 'number' || altDepths?.length
      ? `${typeof refDepth === 'number' ? refDepth : '-'},${altDepths ? altDepths.join(',') : '-'}`
      : '—';
  const afText = computedAfs?.length
    ? computedAfs.map((value) => (Number.isFinite(value) ? value.toFixed(2) : '-')).join(',')
    : '—';
  return {
    member,
    // Haploid and multi-allelic calls are classified too: '1' reads as hom, '0' as ref,
    // '1/2' as het.
    tone: ZYGOSITY_TONE[genotypeZygosity(gt === '—' ? '' : gt)],
    call: gt,
    values: {
      // Rounded down, so a QUAL shown as 50 is at least 50 and never reads as passing a cut-off
      // the call missed; its decimals carry nothing for a review.
      qual: genotype?.qual != null ? Math.floor(genotype.qual) : '—',
      gq: genotype?.gq ?? '—',
      dp: typeof depth === 'number' ? depth : '—',
      ad: adText,
      af: afText,
    },
  };
};

/**
 * The parents called reference with reads of a variant the proband or an affected child carries
 * (parentAltReads), whose AF the card marks. The proband counts whatever their recorded status, as in
 * the ACMG dialog. None on mtDNA, whose low fractions are heteroplasmy.
 */
const markedParents = (
  variant: SmallVariant,
  members: FamilyMember[],
  relationships?: ApiFamilyRelationship[],
): ParentAltReads[] => {
  if (normalizeChrom(variant.chr) === 'MT') return [];
  const family = variantFamilyCalls(variant, members, relationships);
  return family.members
    .filter((member) => member.affected || member.role === 'proband')
    .flatMap((child) => parentAltReads(child.sampleId, family, hemizygousChromosome(variant)));
};

/**
 * A member's AF, with the reads behind it (DP and AD) in a popover on hover or focus. Marked, with
 * what the reads can be, for a parent called reference who has reads of the child's ALT.
 */
function AlleleFraction({
  af,
  dp,
  ad,
  parentReads,
}: {
  af: ReactNode;
  dp: ReactNode;
  ad: ReactNode;
  parentReads?: ParentAltReads;
}) {
  const { anchorProps, popover } = useHoverPopover(
    <div className="variant-card-section">
      <p className="variant-card-section-title">Reads</p>
      <dl className="variant-card-detail-list">
        <div className="variant-card-detail-row">
          <dt>Depth (DP)</dt>
          <dd>{dp}</dd>
        </div>
        <div className="variant-card-detail-row">
          <dt>Allelic depth (AD: ref, alt)</dt>
          <dd>{ad}</dd>
        </div>
      </dl>
      {parentReads ? (
        <p className="table-subtle">
          {formatAltReads(parentReads)} in a parent called reference. {altReadsAdvice([parentReads])}
        </p>
      ) : null}
    </div>,
  );
  return (
    <>
      <span className={`variant-card-af${parentReads ? ' variant-card-af--warn' : ''}`} {...anchorProps}>
        {af}
      </span>
      {popover}
    </>
  );
}

// The grid shows a row's QUAL, GQ and AF; its DP and AD are read on hover of its AF.
const withReadsOnFraction = (entry: GenotypeGridEntry, marked: ParentAltReads[]): GenotypeGridEntry =>
  'group' in entry || !entry.values
    ? entry
    : {
        ...entry,
        values: {
          ...entry.values,
          af: (
            <AlleleFraction
              af={entry.values.af}
              dp={entry.values.dp}
              ad={entry.values.ad}
              parentReads={marked.find((parent) => parent.sampleId === entry.member.sample_id)}
            />
          ),
        },
      };

/**
 * A small variant's call per family member, as in seqr a column of the card: GT, QUAL, GQ and AF,
 * the reads behind the AF on hover. The AF of a parent called reference is marked where they have
 * reads of a variant the proband or an affected child carries. A NIPT variant (the NIPT list) shows the
 * plasma's and the father's reads as the analysis read them, without that mark, and no row for the
 * fetus, which has no sample.
 */
export default function SmallVariantGenotypes({
  variant,
  members,
  relationships,
  niptTrio,
}: {
  variant: SmallVariant;
  members: FamilyMember[];
  relationships?: ApiFamilyRelationship[];
  niptTrio: NiptTrio | null;
}) {
  const nipt = niptTrio ? variant.nipt : null;
  const entries =
    niptTrio && nipt
      ? niptGenotypeEntries(nipt, members, niptTrio, (member) => ownGenotypeRow(variant, member))
      : members.map((member) => ownGenotypeRow(variant, member));
  const marked = nipt ? [] : markedParents(variant, members, relationships);
  return (
    <FamilyGenotypeGrid
      callLabel={nipt ? 'Call' : 'GT'}
      columns={GENOTYPE_COLUMNS}
      entries={entries.map((entry) => withReadsOnFraction(entry, marked))}
    />
  );
}
