import React, { useMemo, useState } from 'react';
import InfoTip from '../../components/InfoTip';
import QueryFailure from '../../components/QueryFailure';
import { NO_GENOTYPE_NOTE, causalVariantLines, describeTestsRestedOn } from '../../lib/causalVariants';
import {
  BLOCKS_OUTDATED_WARNING,
  RELATIVES_UNREAD_WARNING,
  combinedCallBasis,
  diseaseHaplotypeWithheldWarning,
  donorNotReadNote,
  embryoClassificationsAt,
  segregationStateLabel,
  unusedRelativesNote,
  type EmbryoClassification,
} from '../../lib/embryoSegregation';
import { contradictionWarning, describeDiseaseHaplotypes } from '../../lib/pgtRelativeReadings';
import { usePgtAnalysis } from '../../lib/usePgtAnalysis';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import type { PgtCombinedCallOut, PgtIndicationOut } from '../../lib/apiSchema.generated';
import EmbryoCall from './EmbryoCall';
import EmbryoConclusion from './EmbryoConclusion';
import EmbryoConclusionDialog from './EmbryoConclusionDialog';
import EmbryoCopyNumber, { CopyNumberLimits } from './EmbryoCopyNumber';
import EmbryoReadsLinks from './EmbryoReadsLinks';
import { NO_ABNORMALITY_SEEN_NOTE } from './pgtConclusionWording';
import { describePipelineReading } from './signedPgtWording';

/** An embryo's calls at every indication read together, the worst winning, and whose call it is. */
const CombinedCall: React.FC<{ combined: PgtCombinedCallOut; indications: PgtIndicationOut[] }> = ({
  combined,
  indications,
}) =>
  combined.call ? (
    <span className="embryo-combined-call">
      <InfoTip
        className={`segregation-badge segregation-badge--${combined.call}`}
        label="The embryo's calls at every indication read together, the worst winning: at risk at one, else uninformative or not called at one, else a carrier at one, else unaffected at all. It does not read the copy number. Derived from the analysis — not entered by an analyst."
      >
        {segregationStateLabel(combined.call)}
      </InfoTip>
      <span className="embryo-combined-basis">{combinedCallBasis(combined, indications)}</span>
    </span>
  ) : (
    <InfoTip className="segregation-not-called" staticChild label="Not called at any indication.">
      not called
    </InfoTip>
  );

/** The carrier tests an indication's calls rest on, a line for each person; one not recorded in full is
 * marked, as the sign-out waits for it (`signout_indications.py`). */
const TestsRestedOn: React.FC<{ indication: PgtIndicationOut }> = ({ indication }) =>
  describeTestsRestedOn(indication).map(({ sample, recorded, text }) => (
    <div key={sample}>
      {sample}:{' '}
      {recorded ? (
        text
      ) : (
        <InfoTip
          className="segregation-warning"
          label="The calls rest on this carrier test. Sign-out waits until its report number is recorded and, where the indication names its causal variants, which one was tested: an administrator enters them on the family page, in the indication’s Edit."
        >
          ⚠ {text}
        </InfoTip>
      )}
    </div>
  ));

/**
 * The embryos' results: a row per embryo, a column per indication with its call there, the
 * warnings that come with it and a link to its reads at each causal variant with a position, the calls
 * read together (Combined), the worst winning, its gains and losses of more than 10 Mb, which no call
 * reads, and what the analyst concluded of it. The answer a sign-out of the family freezes. Shown on the page
 * of a family with embryos, where an analyst concludes, and read only on its live report.
 */
const EmbryoResultsCard: React.FC<{ family: ApiFamilyRecord; readOnly: boolean }> = ({ family, readOnly }) => {
  const { analysis, isLoading, isError, refetch, replace } = usePgtAnalysis(family);
  const [concluding, setConcluding] = useState<string | null>(null);
  // Each indication's calls, by its position and the embryo's sample id.
  const calls = useMemo(() => {
    const byIndication = new Map<number, Map<string, EmbryoClassification>>();
    analysis?.indications.forEach((indication) =>
      byIndication.set(indication.position, embryoClassificationsAt(analysis, indication)),
    );
    return byIndication;
  }, [analysis]);
  const indications = analysis?.indications ?? [];

  return (
    <section className="surface-card family-embryo-results space-y-3" aria-labelledby="embryo-results-title">
      <div className="family-workspace-card-head">
        <div className="space-y-1">
          <h2 className="section-title" id="embryo-results-title">
            Embryo results
          </h2>
          <p className="dashboard-link-note">
            Each embryo&apos;s call at each indication, its calls read together (the worst wins), its large gains and
            losses, and what the analyst concluded of it.
          </p>
        </div>
      </div>
      {/* No calls is not "no warnings": the embryos' recombination and uninformative flags come
          with the calls (TF-12 U2). */}
      {isError ? (
        <QueryFailure
          what="the embryo calls"
          onRetry={() => void refetch()}
          consequence="The embryos' calls, and any recombination or uninformative warning, are not shown."
        />
      ) : null}
      {isLoading ? <p className="dashboard-link-note">Reading the embryo calls…</p> : null}
      {/* The blocks no longer match the pedigree: every call is uninformative. */}
      {analysis?.inputs.blocks_outdated ? (
        <p className="status-note status-note--warning" role="note">
          ⚠ {BLOCKS_OUTDATED_WARNING}
        </p>
      ) : null}
      {analysis?.relatives_unread ? (
        <p className="status-note status-note--warning" role="note">
          ⚠ {RELATIVES_UNREAD_WARNING}
        </p>
      ) : null}
      {/* The markers of a member an indication's disease haplotype is read from do not bear out its
          block at the ROI: no embryo is called there, or the calls rest on the other members. And
          who among the members contradicts whom: no embryo is called there. */}
      {indications.flatMap((indication) =>
        [
          analysis &&
            (diseaseHaplotypeWithheldWarning(analysis, indication) ?? unusedRelativesNote(analysis, indication)),
          contradictionWarning(indication),
        ].map((warning) =>
          warning ? (
            <p className="status-note status-note--warning" role="note" key={`${indication.position} ${warning}`}>
              ⚠ {indication.label}: {warning}
            </p>
          ) : null,
        ),
      )}
      {indications.map((indication) => {
        const stated = family.indications.find(({ position }) => position === indication.position)?.clear_donor;
        const note = donorNotReadNote(stated, indication);
        return note ? (
          <p className="status-note" role="note" key={indication.position}>
            {indication.label}: {note}
          </p>
        ) : null;
      })}
      {analysis && !indications.length ? (
        <p className="dashboard-link-note">The family has no indication, so no embryo is called.</p>
      ) : null}
      {analysis?.combined.length ? (
        <div className="data-table-shell data-table-shell--fit overflow-x-auto">
          <table className="analysis-table embryo-results-table" aria-labelledby="embryo-results-title">
            <thead>
              <tr>
                <th scope="col">Embryo</th>
                {indications.map((indication) => (
                  <th scope="col" key={indication.position}>
                    {indication.label}{' '}
                    <span className="embryo-results-model">{indication.inheritance_model}</span>
                  </th>
                ))}
                <th scope="col">
                  Combined <span className="embryo-results-model">(indications only)</span>
                </th>
                <th scope="col">Copy number</th>
                <th scope="col">
                  Conclusion <span className="embryo-results-model">(analyst)</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {analysis.combined.map((combined) => (
                <tr key={combined.sample}>
                  <th scope="row">{combined.sample}</th>
                  {indications.map((indication) => (
                    <td key={indication.position}>
                      <div className="family-member-status-chips">
                        <EmbryoCall
                          embryoClass={calls.get(indication.position)?.get(combined.sample)}
                          indication={indication}
                        />
                        <EmbryoReadsLinks familyId={family.family_id} sample={combined.sample} indication={indication} />
                      </div>
                    </td>
                  ))}
                  <td>
                    <CombinedCall combined={combined} indications={indications} />
                  </td>
                  <td>
                    <EmbryoCopyNumber family={family} sample={combined.sample} copyNumber={analysis.copy_number} />
                  </td>
                  <td>
                    <EmbryoConclusion
                      sample={combined.sample}
                      conclusion={combined.conclusion}
                      onConclude={readOnly ? null : () => setConcluding(combined.sample)}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
            {/* The haplotype each column's calls were made against, and whom it was read from; the carrier
                tests they rest on; and the causal variants, which no call reads. */}
            {indications.length ? (
              <tfoot>
                <tr>
                  <th scope="row">Disease haplotype</th>
                  {indications.map((indication) => {
                    const haplotypes = describeDiseaseHaplotypes(indication);
                    return (
                      <td key={indication.position}>
                        {haplotypes.length ? haplotypes.map((side) => <div key={side}>{side}</div>) : 'none resolved'}
                      </td>
                    );
                  })}
                  <td colSpan={3} />
                </tr>
                {indications.some((indication) => indication.carrier_tests_of.length) ? (
                  <tr>
                    <th scope="row">Carrier tests</th>
                    {indications.map((indication) => (
                      <td key={indication.position}>
                        {indication.carrier_tests_of.length ? <TestsRestedOn indication={indication} /> : 'the calls rest on none'}
                      </td>
                    ))}
                    <td colSpan={3} />
                  </tr>
                ) : null}
                <tr>
                  <th scope="row">Causal variants</th>
                  {indications.map((indication) => (
                    <td key={indication.position}>
                      {causalVariantLines(indication.causal_variants).map((line) => (
                        <div key={line}>{line}</div>
                      ))}
                    </td>
                  ))}
                  <td colSpan={3}>{NO_GENOTYPE_NOTE}</td>
                </tr>
              </tfoot>
            ) : null}
          </table>
        </div>
      ) : null}
      {analysis?.combined.length ? (
        <CopyNumberLimits copyNumber={analysis.copy_number} onRetry={() => void refetch()} />
      ) : null}
      {analysis?.combined.some(({ conclusion }) => conclusion?.chromosomes === 'no_abnormality_seen') ? (
        <p className="dashboard-link-note">{NO_ABNORMALITY_SEEN_NOTE}</p>
      ) : null}
      {analysis?.pipeline_reading ? (
        <p className="dashboard-link-note">{describePipelineReading(analysis.pipeline_reading)}</p>
      ) : null}
      {analysis && concluding ? (
        <EmbryoConclusionDialog
          family={family}
          sample={concluding}
          analysis={analysis}
          onSaved={replace}
          onConflict={() => void refetch()}
          onClose={() => setConcluding(null)}
        />
      ) : null}
    </section>
  );
};

export default EmbryoResultsCard;
