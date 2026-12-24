import { Link } from 'react-router';
import { countOf } from '../../lib/countOf';
import type {
  CompoundHetPair,
  CompoundHetSv,
  FamilyMember,
  SmallVariant,
  SmallVariantCarrierGene,
  SmallVariantCompoundHetGene,
  SmallVariantResultGroup,
} from './smallVariantTypes';
import {
  buildSmallVariantGeneInfoHref,
  buildSvSecondHitHref,
  formatCompoundHetPhaseStatus,
  formatFrequency,
  formatLocus,
  formatVariantChange,
  reviewClassChips,
  sortReviewTagKeys,
} from './smallVariantResultUtils';
import CardCollapseToggle from './CardCollapseToggle';
import ReviewTagChip from './ReviewTagChip';
import SmallVariantTable from './SmallVariantTable';
import {
  SmallVariantCard,
  useSmallVariantCardList,
  type SmallVariantCardList,
  type SmallVariantCardListProps,
} from './SmallVariantCards';
import { geneDiseaseStateOf } from './variantCardList';
import { GeneCurationLine, GeneDiseaseSummaryLine } from './VariantGeneDiseases';
import { niptRecessiveGeneView } from './NiptRecessiveGeneView';
import { structuralTypeLabel } from './reportNarrative';
import { listInWords, namedVariants, type GroupView, type MemberView } from './smallVariantGroupView';
import { svGeneExonText } from './svGeneLocation';

interface SmallVariantGroupCardsProps extends SmallVariantCardListProps {
  groups: SmallVariantResultGroup[];
  // How a group lists its variants: each as its full card, or as the rows of a table.
  memberView: MemberView;
}

// Read-backed phasing sees both alts on opposite haplotypes; segregation traces one hit
// to each parent; a small variant called homozygous inside a deletion has no other copy. Say
// which, and claim none when the payload does not.
const transPhaseLabel = (evidence: CompoundHetSv['pairs'][number]['phase_evidence']): string => {
  if (evidence === 'only_copy') return 'Only copy: the other copy is deleted';
  if (evidence === 'read') return 'In trans · read-backed';
  if (evidence === 'segregation') return 'In trans · by segregation';
  return 'In trans';
};

const roleOf = (sample: string, members: FamilyMember[]) =>
  members.find((member) => member.sample_id === sample)?.role;

// A person by their samples, with the role the family gives them.
const personName = (samples: string[], members: FamilyMember[]) =>
  samples
    .map((sample) => {
      const role = roleOf(sample, members);
      return role ? `${sample} (${role})` : sample;
    })
    .join(' + ') || 'Unnamed';

// What the reads or the family's genotypes say of a pair, with a small variant or with an SV. A
// cis pair never reaches the client: it is dropped as a candidate.
const PairPhase = ({ phase, phase_evidence: evidence }: Pick<CompoundHetSv['pairs'][number], 'phase' | 'phase_evidence'>) =>
  phase === 'trans' ? (
    <span className="variant-card-chip variant-card-chip--success">{transPhaseLabel(evidence)}</span>
  ) : (
    <span className="variant-card-chip variant-card-chip--neutral">Not resolved by reads or segregation</span>
  );

// The gene's SV at `index`, as its lines name it: "deletion of exons 3–5 of 27", "inversion in intron 4
// of 26", with its place where the gene has several ("(SV 2)").
const svName = (svs: CompoundHetSv[], index: number) => {
  const { sv_type: type, copy_change: copyChange, overlap } = svs[index];
  const where = overlap.whole_transcript ? 'the whole gene' : svGeneExonText(overlap);
  return `${structuralTypeLabel(type)} ${copyChange ? 'of' : 'in'} ${where}${svs.length > 1 ? ` (SV ${index + 1})` : ''}`;
};

// A pair of a gene, as its line names it: "Variants 1 + 3" over cards, the two changes in a table.
const pairName = (variants: SmallVariant[], pair: CompoundHetPair, memberView: MemberView) => {
  const places = pair.variant_ids.map((id) => variants.findIndex((variant) => variant.id === id));
  if (memberView === 'table') return places.map((place) => formatVariantChange(variants[place])).join(' + ');
  return `Variants ${places.map((place) => place + 1).join(' + ')}`;
};

// A pair of a variant and the gene's SV at `index`: "Variant 1 + deletion of exons 3–5 of 27".
const svPairName = (
  { variants, svs }: SmallVariantCompoundHetGene,
  index: number,
  variantId: string,
  memberView: MemberView,
) => {
  const place = variants.findIndex((variant) => variant.id === variantId);
  const variant = memberView === 'table' ? formatVariantChange(variants[place]) : `Variant ${place + 1}`;
  return `${variant} + ${svName(svs, index)}`;
};

// Why a gene only one partner carries a variant in is a finding (REQ-CARR-002). A gene both
// partners carry one in needs no sentence: its chips say so.
const SINGLE_CARRIER_BASIS =
  "On chrX outside the pseudo-autosomal regions: one partner's variant is a finding on its own.";

// The parents a compound-het gene's variants trace to, father first, then mother: their order
// gives each its colour, on the lines and on the cards.
const tracedParents = ({ inherited_from: origins, svs }: SmallVariantCompoundHetGene, members: FamilyMember[]) => {
  const rank = (sample: string) => {
    const role = roleOf(sample, members);
    return role === 'father' ? 0 : role === 'mother' ? 1 : 2;
  };
  const parents = [...Object.values(origins), ...svs.flatMap((sv) => sv.inherited_from ?? [])];
  return [...new Set(parents)].sort(
    (left, right) => rank(left) - rank(right) || left.localeCompare(right),
  );
};

// A parent as the chip on their line names them: by the copy they gave, else by their sample.
const parentChipLabel = (sample: string, members: FamilyMember[]) => {
  const role = roleOf(sample, members);
  if (role === 'father') return 'Paternal';
  if (role === 'mother') return 'Maternal';
  return `From ${sample}`;
};

/** One pair of a compound-het gene: its variants, its phase and the pair review it holds. */
function PairLine({
  group,
  pair,
  list,
  memberView,
}: {
  group: SmallVariantCompoundHetGene;
  pair: CompoundHetPair;
  list: SmallVariantCardList;
  memberView: MemberView;
}) {
  const review = pair.review;
  // The pair review's class once, by the one rule: a class tag that is not the class shown
  // is no chip.
  const pairClass = reviewClassChips(
    review?.classification,
    review?.tags,
    sortReviewTagKeys(review?.tags || [], list.tagMap),
  );
  return (
    <div className="variant-group-pair">
      <span className="variant-group-pair-name">{pairName(group.variants, pair, memberView)}</span>
      <PairPhase {...pair} />
      {review ? (
        <>
          {/* The curator's own call, apart from what the reads or the parents say. */}
          <span className="variant-group-pair-recorded">
            Recorded phase: {formatCompoundHetPhaseStatus(review.phase_status)}
          </span>
          {/* The class the pair review shows: a class word as its label, not as typed. */}
          {pairClass.label ? (
            <span className={`variant-card-chip variant-card-chip--${pairClass.tone}`}>{pairClass.label}</span>
          ) : null}
          {pairClass.tagKeys.map((tagKey) => (
            <ReviewTagChip
              key={`${pair.pair_key}:${tagKey}`}
              className="variant-card-chip variant-card-chip--tag"
              tagKey={tagKey}
              tagMap={list.tagMap}
              tagMetadata={review.tag_metadata}
            />
          ))}
          {review.note ? <span className="variant-card-review-note">{review.note}</span> : null}
        </>
      ) : null}
    </div>
  );
}

/**
 * An SV of a compound-het gene: where it lies, a link to it in the family's SV list, and how often it
 * is seen. It is reviewed there, as any SV: the pair has no review of its own.
 */
function SvRow({
  sv,
  place,
  familyId,
  projectId,
}: {
  sv: CompoundHetSv;
  place: string;
  familyId?: string;
  projectId?: string;
}) {
  const href = buildSvSecondHitHref(sv, familyId, projectId);
  const name = `${sv.sv_type} ${formatLocus(sv)}`;
  const facts = [
    sv.population_af === null ? 'no population AF' : `population AF ${formatFrequency(sv.population_af)}`,
    sv.other_families === null
      ? 'other families not counted'
      : `${sv.other_families === 0 ? 'no other family' : countOf(sv.other_families, 'other family', 'other families')} in CoGA`,
    sv.source,
  ];
  return (
    <div className="variant-compound-het-summary-row">
      <span className="variant-card-chip variant-card-chip--neutral">{place}</span>
      <span>
        {href ? (
          // A new tab, as the SV badge's link, so the filtered variant list survives.
          <a className="table-link" href={href} target="_blank" rel="noreferrer">
            {name}
          </a>
        ) : (
          name
        )}{' '}
        · {facts.filter(Boolean).join(' · ')}
      </span>
    </div>
  );
}

/**
 * A compound-het gene's lines: its variants and SVs by the parent each traces to, its SVs, then each
 * pair the search keeps among them. Plain lines under the gene's, not a box: the cards are boxed
 * already.
 */
function CompoundHetLines({
  group,
  list,
  members,
  memberView,
  familyId,
  projectId,
}: {
  group: SmallVariantCompoundHetGene;
  list: SmallVariantCardList;
  members: FamilyMember[];
  memberView: MemberView;
  familyId?: string;
  projectId?: string;
}) {
  const parents = tracedParents(group, members);
  // The variants and SVs that trace to `parent` (null: to none), as the lines name them.
  const traced = (parent: string | null) => {
    const variants = namedVariants(
      group.variants,
      group.variants.map(({ id }) => id).filter((id) => (group.inherited_from[id] ?? null) === parent),
      memberView,
    );
    const svs = group.svs.flatMap((sv, index) =>
      sv.inherited_from === parent ? [`the ${svName(group.svs, index)}`] : [],
    );
    return variants === null ? svs : [variants, ...svs];
  };
  const untraced = traced(null);
  return (
    <div className="variant-group-lines">
      <div className="variant-group-summary">
        {parents.map((parent, index) => (
          <div key={parent} className="variant-compound-het-summary-row">
            <span className={`variant-card-chip variant-group-person variant-group-person--${index + 1}`}>
              {parentChipLabel(parent, members)}
            </span>
            <span>
              {personName([parent], members)} gave {listInWords(traced(parent))}
            </span>
          </div>
        ))}
        {untraced.length ? (
          <div className="variant-compound-het-summary-row">
            <span className="variant-card-chip variant-card-chip--neutral">Parent not traced</span>
            <span>{listInWords(untraced)}</span>
          </div>
        ) : null}
        {group.svs.map((sv, index) => (
          <SvRow
            key={`${sv.source}:${sv.sv_id}`}
            sv={sv}
            place={group.svs.length > 1 ? `SV ${index + 1} of ${group.svs.length}` : 'SV'}
            familyId={familyId}
            projectId={projectId}
          />
        ))}
      </div>
      <div className="variant-group-pairs">
        {group.pairs.map((pair) => (
          <PairLine key={pair.pair_key} group={group} pair={pair} list={list} memberView={memberView} />
        ))}
        {group.svs.flatMap((sv, index) =>
          sv.pairs.map((pair) => (
            <div key={`${sv.source}:${sv.sv_id}:${pair.variant_id}`} className="variant-group-pair">
              <span className="variant-group-pair-name">{svPairName(group, index, pair.variant_id, memberView)}</span>
              <PairPhase {...pair} />
            </div>
          )),
        )}
      </div>
    </div>
  );
}

/**
 * The couple in a carrier screen's gene: why it is a finding, and what each partner carries.
 * Plain lines under the gene's, not a box of their own: the cards below are boxed already.
 */
function CoupleLines({
  group,
  gene,
  members,
  memberView,
}: {
  group: SmallVariantCarrierGene;
  gene: string;
  members: FamilyMember[];
  memberView: MemberView;
}) {
  return (
    <div className="variant-group-lines">
      {group.both_partners_carry ? null : <p className="variant-card-review-note">{SINGLE_CARRIER_BASIS}</p>}
      <div className="variant-group-summary">
        {group.partners.map((partner, index) => {
          const carried = namedVariants(group.variants, partner.variant_ids, memberView);
          return (
            <div key={partner.samples.join('+') || index} className="variant-compound-het-summary-row">
              <span className={`variant-card-chip variant-group-person variant-group-person--${index + 1}`}>
                {personName(partner.samples, members)}
              </span>
              <span>{carried ? `carries ${carried}` : `carries no variant in ${gene}`}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

interface GroupContext {
  gene: string;
  list: SmallVariantCardList;
  members: FamilyMember[];
  memberView: MemberView;
  familyId?: string;
  projectId?: string;
}

const compoundHetView = (
  group: SmallVariantCompoundHetGene,
  { list, members, memberView, familyId, projectId }: GroupContext,
): GroupView => ({
  label: 'Compound het',
  subject: 'compound het gene',
  aria: 'Compound het gene',
  chips: (
    <>
      {group.svs.length ? (
        <span className="variant-card-chip variant-card-chip--neutral">{countOf(group.svs.length, 'SV')}</span>
      ) : null}
      <span className="variant-card-chip variant-card-chip--neutral">
        {countOf(group.svs.reduce((pairs, sv) => pairs + sv.pairs.length, group.pairs.length), 'pair')}
      </span>
    </>
  ),
  lines: (
    <CompoundHetLines
      group={group}
      list={list}
      members={members}
      memberView={memberView}
      familyId={familyId}
      projectId={projectId}
    />
  ),
});

const carrierGeneView = (
  group: SmallVariantCarrierGene,
  { gene, members, memberView }: GroupContext,
): GroupView => ({
  label: 'Carrier gene',
  subject: 'carrier gene',
  aria: 'Carrier gene',
  chips: (
    <>
      {group.both_partners_carry ? (
        <span className="variant-card-chip variant-card-chip--critical">Both partners</span>
      ) : null}
      {group.x_linked ? <span className="variant-card-chip variant-card-chip--warning">X-linked</span> : null}
    </>
  ),
  lines: <CoupleLines group={group} gene={gene} members={members} memberView={memberView} />,
});

/** What a group shows of its own kind: a compound-het gene, a carrier screen's or the NIPT's. */
const groupView = (group: SmallVariantResultGroup, context: GroupContext): GroupView => {
  switch (group.group_type) {
    case 'compound_het':
      return compoundHetView(group, context);
    case 'carrier_gene':
      return carrierGeneView(group, context);
    case 'nipt_recessive_gene':
      return niptRecessiveGeneView(group, context);
  }
};

/**
 * A search's grouped results: each gene with compound-het pairs, with every variant of its pairs,
 * the SVs a variant pairs with and the pairs among them, and each gene of an expanded carrier
 * screen with every variant the couple carries there, however many, and each recessive gene of the
 * monogenic NIPT with every carrier variant and the fetal status. A group is headed by its gene,
 * once with the gene's diseases and curated inheritance, and holds its variants as the
 * single-variant list shows them: each as its full card, or as the rows of a table.
 */
export default function SmallVariantGroupCards({ groups, memberView, ...props }: SmallVariantGroupCardsProps) {
  const { members, familyId, projectId } = props;
  const list = useSmallVariantCardList(
    groups.flatMap((group) => [group.gene, ...group.variants.map((variant) => variant.gene)]),
    props.tags,
  );

  return (
    <div className="variant-card-list">
      {groups.map((group) => {
        const anchorVariant = group.variants[0];
        const groupGene = group.gene || group.gene_id || anchorVariant?.gene || anchorVariant?.gene_id;
        const geneName = groupGene || 'an unnamed gene';
        const geneInfoHref = anchorVariant
          ? buildSmallVariantGeneInfoHref(
              {
                ...anchorVariant,
                gene: group.gene || anchorVariant.gene,
                gene_id: group.gene_id || anchorVariant.gene_id,
              },
              familyId,
              projectId,
            )
          : null;
        // A group is never excluded: it folds only when the analyst folds it.
        const { folded, toggle: toggleFold } = list.foldOf(group.group_key, false);
        const geneDiseaseState = geneDiseaseStateOf(list, group.gene || anchorVariant?.gene);
        const firstCardKey = anchorVariant ? `${group.group_key}:${anchorVariant.id}` : group.group_key;
        const count = group.variants.length;
        const view = groupView(group, { gene: geneName, list, members, memberView, familyId, projectId });

        return (
          <article
            key={group.group_key}
            className={`variant-card variant-group-card${folded ? ' variant-card--collapsed' : ''}`}
            aria-label={`${view.aria} ${geneName}`}
          >
            <div className="variant-card-topbar">
              <div className="variant-card-topline">
                <CardCollapseToggle
                  collapsed={folded}
                  onToggle={toggleFold}
                  subject={`the ${view.subject} ${geneName}`}
                />
                {/* The gene as a single variant's card names it, and the way to it in the
                    gene explorer. */}
                {geneInfoHref && groupGene ? (
                  <Link to={geneInfoHref} className="variant-card-gene">
                    {groupGene}
                  </Link>
                ) : (
                  <span className="variant-card-gene">{groupGene || 'Unnamed gene'}</span>
                )}
                <span className="variant-card-toplabel">{view.label}</span>
                <span className="variant-card-chip variant-card-chip--neutral">
                  {count} variant{count === 1 ? '' : 's'}
                </span>
                {view.chips}
              </div>
            </div>

            {folded ? (
              // The group folds to its heading and the changes that tell its variants apart.
              <p className="variant-card-collapsed-summary">{group.variants.map(formatVariantChange).join('  +  ')}</p>
            ) : (
              <div className="variant-card-body">
                {/* The gene's diseases and curated inheritance, once for the group. */}
                <GeneDiseaseSummaryLine
                  {...geneDiseaseState}
                  onShowAll={() => list.setCardDetailsOpen(firstCardKey, true)}
                />
                <GeneCurationLine
                  links={geneDiseaseState.links}
                  penetrance={group.variants[0]?.gene_incomplete_penetrance}
                />

                {view.lines}

                {memberView === 'cards' ? (
                  <div className="variant-group-members">
                    {group.variants.map((variant, index) => (
                      <SmallVariantCard
                        key={variant.id}
                        variant={variant}
                        list={list}
                        cardKey={`${group.group_key}:${variant.id}`}
                        grouped={{
                          label: `Variant ${index + 1} of ${count}`,
                          subject: `variant ${index + 1} of ${count} in ${geneName}`,
                        }}
                        {...props}
                      />
                    ))}
                  </div>
                ) : (
                  <SmallVariantTable variants={group.variants} {...props} />
                )}
              </div>
            )}
          </article>
        );
      })}
      {list.transcriptPopup}
    </div>
  );
}
