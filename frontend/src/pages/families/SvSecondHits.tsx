import { useState } from 'react';

import type { SvSmallVariantPartnerOut, SvStructuralPartnerOut } from '../../lib/apiSchema.generated';
import { hgvsWithoutAccession } from '../../lib/hgvs';
import SecondHitPhaseChip from './SecondHitPhaseChip';
import { buildVariantsAtHref, formatLocus } from './smallVariantResultUtils';
import type { StructuralVariant } from './structuralVariantSearch';
import { svInGeneText } from './svGeneLocation';

// How many second hits the line names; the rest are counted, and the count opens them.
const NAMED_PARTNERS = 3;

const smallPartner = (gene: string, partner: SvSmallVariantPartnerOut) => ({
  gene,
  partner,
  list: 'small-variants' as const,
  key: partner.variant_id,
  name:
    [partner.hgvsc, partner.hgvsp].map(hgvsWithoutAccession).filter(Boolean).join(' · ') || partner.variant_id,
  title: partner.variant_id,
});

const structuralPartner = (gene: string, partner: SvStructuralPartnerOut) => ({
  gene,
  partner,
  list: 'structural-variants' as const,
  // Two callers can give one SV the same ID.
  key: `${partner.variant_id}|${partner.source ?? ''}`,
  name: svInGeneText(partner),
  title: [`${partner.sv_type} ${formatLocus(partner)}`, partner.source].filter(Boolean).join(' · '),
});

/**
 * The second hits of an SV (`second_hit_genes`), a line per gene: the small variants and the other SVs that
 * hit the gene's other copy, or may, each with its phase and a link that opens it in its own list. Those in
 * trans come first, a few by name and the rest behind their number. Nothing for an SV without one.
 */
export default function SvSecondHits({
  genes,
  familyId,
  projectId,
  analysis,
}: {
  genes: StructuralVariant['second_hit_genes'];
  familyId?: string;
  projectId?: string;
  // The analysis the SV and its second hits are of.
  analysis: string | null;
}) {
  const [open, setOpen] = useState(false);
  if (!genes?.length) return null;
  const inTrans = ({ partner }: { partner: { phase: string } }) => (partner.phase === 'trans' ? 0 : 1);
  const all = genes
    .flatMap(({ gene, small_variants: small, structural_variants: structural }) => [
      ...small.map((partner) => smallPartner(gene, partner)),
      ...structural.map((partner) => structuralPartner(gene, partner)),
    ])
    .sort((left, right) => inTrans(left) - inTrans(right));
  const named = open ? all : all.slice(0, NAMED_PARTNERS);
  const namedGenes = [...new Set(named.map(({ gene }) => gene))];

  return (
    <>
      {namedGenes.map((gene, index) => (
        <div key={gene} className="variant-card-diseases">
          <span className="variant-card-col-key">Second hit in {gene}</span>
          {named
            .filter((hit) => hit.gene === gene)
            .map(({ key, list, name, partner, title }) => {
              const href = buildVariantsAtHref(list, partner, familyId, projectId, analysis);
              return (
                <span key={key} title={title}>
                  {href ? (
                    // A new tab, as the SV badge's link, so the filtered variant list survives.
                    <a className="table-link" href={href} target="_blank" rel="noreferrer">
                      {name}
                    </a>
                  ) : (
                    name
                  )}{' '}
                  <SecondHitPhaseChip {...partner} />
                </span>
              );
            })}
          {all.length > NAMED_PARTNERS && index === namedGenes.length - 1 ? (
            <button type="button" className="button-link" aria-expanded={open} onClick={() => setOpen(!open)}>
              {open ? 'Fewer second hits' : `+${all.length - named.length} more second hits`}
            </button>
          ) : null}
        </div>
      ))}
    </>
  );
}
