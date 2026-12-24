import React from 'react';

import type { SnapshotSecondHitCutOffs } from '../../lib/apiSchema.generated';
import { plural } from '../../lib/countOf';
import SecondHitPhaseChip from './SecondHitPhaseChip';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedReport } from './signedReportRecord';

const otherFamilies = (most: number) => `in at most ${plural(most, 'other family', 'other families')} in CoGA`;

const CutOffs: React.FC<{ cutOffs: SnapshotSecondHitCutOffs }> = ({
  cutOffs: { small_variants: small, structural_variants: sv },
}) => (
  <>
    <p className="report-paragraph">The cut-offs both variants of a pair passed:</p>
    <ul className="report-signed-list">
      <li>
        <strong>Small variant</strong> — {small.impacts.join(' or ')} impact
        {small.canonical_transcript_only ? ' on the canonical transcript' : ''}, or SpliceAI at least{' '}
        {small.min_spliceai}; gnomAD frequency at most {small.max_gnomad_af}, and {small.max_gnomad_popmax_af} in any
        population; {otherFamilies(small.max_other_families)}
        {small.clinvar_pathogenic_passes ? '; or (likely) pathogenic in ClinVar, whatever its impact and frequency' : ''}. In every
        affected member GQ at least {small.min_genotype_quality}, depth at least {small.min_depth}, allele fraction at
        least {small.min_allele_fraction} and at least {small.min_alt_reads} ALT reads.
      </li>
      <li>
        <strong>SV</strong> — population frequency below {sv.population_af_below} and{' '}
        {otherFamilies(sv.max_other_families)}, but for an SV that this analysis’s review puts in class 4 or 5 and a
        known CNV syndrome; passed by its caller’s own filter, not seen by depth alone, and at least{' '}
        {sv.min_supporting_reads} supporting reads where the caller counts them.
      </li>
    </ul>
  </>
);

/**
 * The reported variants that hit the two copies of one gene, or may, one of them an SV: each pair with its
 * phase and what that rests on, and the cut-offs both passed (REQ-DIAG-003).
 */
const SignedSecondHitsSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => (
  <RecordSectionBlock
    title="Second hits"
    what="the second hits of the reported variants"
    section={record.secondHits}
    version={version}
  >
    {({ cut_offs: cutOffs, pairs }) =>
      cutOffs === null ? (
        <p className="report-paragraph">
          Not looked for: the report holds no SV beside another variant, or the family has no affected member.
        </p>
      ) : (
        <>
          <p className="report-paragraph">
            Two reported variants of one gene, one of them an SV, that lie on different copies of it, or may
            {pairs.length ? ':' : ': none.'}
          </p>
          {pairs.length ? (
            <ul className="report-signed-list">
              {pairs.map(({ gene, variant, partner, ...phase }) => (
                <li key={`${gene}:${variant.variant_id}:${partner.variant_id}`}>
                  <strong>{gene}</strong> — {variant.name} and {partner.name} <SecondHitPhaseChip {...phase} />
                </li>
              ))}
            </ul>
          ) : null}
          <CutOffs cutOffs={cutOffs} />
        </>
      )
    }
  </RecordSectionBlock>
);

export default SignedSecondHitsSection;
