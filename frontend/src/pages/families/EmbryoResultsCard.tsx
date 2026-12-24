import React, { useMemo } from 'react';
import InfoTip from '../../components/InfoTip';
import QueryFailure from '../../components/QueryFailure';
import { NO_GENOTYPE_NOTE, causalVariantLines, describeTestsRestedOn } from '../../lib/causalVariants';
import { describePhaseCorrection } from '../../lib/haplotypePhaseCorrections';
import {
  BLOCKS_OUTDATED_WARNING,
  DONOR_SON_WARNING,
  RELATIVES_UNREAD_WARNING,
  combinedCallBasis,
  diseaseHaplotypeWithheldWarning,
  donorNotReadNote,
  embryoClassificationsAt,
  indicationNotCalledReason,
  markersOffBlockWarning,
  mixedHomologsWarning,
  noMarkersWarning,
  qcGateWarnings,
  qcVerdictWarning,
  segregationStateLabel,
  sexUnknownWarning,
  unusedRelativesNote,
  type EmbryoClassification,
} from '../../lib/embryoSegregation';
import {
  ONE_SIDE_LABELS,
  contradictionWarning,
  describeDiseaseHaplotypes,
  oneSideNote,
} from '../../lib/pgtRelativeReadings';
import { usePgtAnalysis } from '../../lib/usePgtAnalysis';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import type { PgtCombinedCallOut, PgtIndicationOut } from '../../lib/apiSchema.generated';
import EmbryoCopyNumber, { CopyNumberLimits } from './EmbryoCopyNumber';
import EmbryoReadsLinks from './EmbryoReadsLinks';
import { describePipelineReading } from './signedPgtWording';

/** An embryo's derived call at an indication's ROI and the warnings that come with it, as read. */
const EmbryoCallChips: React.FC<{ embryoClass: EmbryoClassification; indication: PgtIndicationOut }> = ({
  embryoClass,
  indication,
}) => {
  const qcWarning = qcVerdictWarning(embryoClass);
  const notCounted = embryoClass.qcVerdict?.status === 'not_counted';
  // A chip of its own already says why the embryo is not called: a QC gate holds it back, or the
  // disease haplotype is withheld.
  const explained = qcGateWarnings(embryoClass).length > 0 || embryoClass.diseaseHaplotypeWithheld !== null;
  return (
    <>
      <InfoTip
        className={`segregation-badge segregation-badge--${embryoClass.state}`}
        label="Derived from the haplotype analysis at the ROI — not entered by an analyst."
      >
        {segregationStateLabel(embryoClass.state)}
      </InfoTip>
      {/* Recessive, one parent's side told: what it tells of the embryo, which is not called. */}
      {embryoClass.oneSide && (
        <InfoTip className="embryo-one-side" staticChild label={oneSideNote(embryoClass.oneSide, indication)}>
          {ONE_SIDE_LABELS[embryoClass.oneSide]}
        </InfoTip>
      )}
      {/* The markers at the ROI mix both homologs of a parent the call reads: the embryo may
          carry both (a trisomy), so it is not called. */}
      {embryoClass.mixedHomologs.length > 0 && (
        <InfoTip
          className="segregation-warning"
          label={mixedHomologsWarning(embryoClass.mixedHomologs, embryoClass.maxMarkerDiscordance)}
        >
          ⚠ both homologs
        </InfoTip>
      )}
      {/* The markers near the ROI name another homolog of a parent the call reads than the
          embryo's block there: the block may be read wrong, so it is not called. */}
      {embryoClass.markersOffBlock.length > 0 && (
        <InfoTip
          className="segregation-warning"
          label={markersOffBlockWarning(embryoClass.markersOffBlock, embryoClass.maxMarkerDiscordance)}
        >
          ⚠ markers off block
        </InfoTip>
      )}
      {/* A side the call reads has no marker at all: nothing bears out the embryo's block there,
          so it is not called. */}
      {embryoClass.sidesWithoutMarkers.length > 0 && (
        <InfoTip className="segregation-warning" label={noMarkersWarning(embryoClass.sidesWithoutMarkers)}>
          ⚠ no markers
        </InfoTip>
      )}
      {/* The markers of a member the disease haplotype is read from do not bear out its block at the
          ROI: none is resolved, so no embryo is called at this indication. */}
      {embryoClass.diseaseHaplotypeWithheld && (
        <InfoTip className="segregation-warning" label={embryoClass.diseaseHaplotypeWithheld}>
          ⚠ reference markers
        </InfoTip>
      )}
      {/* The phasing QC at the ROI does not meet its thresholds, a warning beside the call, or was
          not counted, and then no call is made (pgt_embryo_qc.py). */}
      {qcWarning && (
        <InfoTip className="segregation-warning" label={qcWarning}>
          {notCounted ? '⚠ QC not counted' : '⚠ phasing QC'}
        </InfoTip>
      )}
      {embryoClass.recombinationNearRoi && (
        <InfoTip
          className="segregation-warning"
          label="A recombination falls inside or close to the ROI — the call across the locus is uncertain. Review the ROI markers."
        >
          ⚠ recombination
        </InfoTip>
      )}
      {embryoClass.phaseCorrectionsNearRoi.length > 0 && (
        <InfoTip
          className="segregation-warning"
          label={`${embryoClass.phaseCorrectionsNearRoi
            .map(describePhaseCorrection)
            .join(' ')} This is inside or close to the ROI: where the phase switched is known only to within the children's switches, so the call across the locus is less certain, and an embryo's own crossover there may not show. Review the ROI markers.`}
        >
          ⚠ phase corrected
        </InfoTip>
      )}
      {/* X-linked recessive: the call depends on a sex that is not recorded, so it assumes
          neither and the warning gives both calls. */}
      {embryoClass.sexDependent && (
        <InfoTip className="segregation-warning" label={sexUnknownWarning(embryoClass.sexDependent)}>
          ⚠ sex unknown
        </InfoTip>
      )}
      {/* A son of an egg donor stated not to be a carrier: no haplotype of his is read. */}
      {embryoClass.restsOnDonor && (
        <InfoTip className="segregation-warning" label={DONOR_SON_WARNING}>
          ⚠ donor’s statement
        </InfoTip>
      )}
      {embryoClass.noCallReason && !explained && (
        <InfoTip className="segregation-warning" label={embryoClass.noCallReason}>
          ⚠ uninformative
        </InfoTip>
      )}
    </>
  );
};

/** An embryo the indication did not call, and why. */
const NotCalled: React.FC<{ indication: PgtIndicationOut }> = ({ indication }) => {
  const reason = indicationNotCalledReason(indication);
  return (
    <InfoTip
      className="segregation-not-called"
      staticChild
      label={
        reason
          ? `Not called: the indication has ${reason}.`
          : 'Not called: no haplotype blocks were read at the region of interest.'
      }
    >
      not called
    </InfoTip>
  );
};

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
 * read together (Combined), the worst winning, and its gains and losses of more than 10 Mb, which no call
 * reads. Made by the backend, the answer a sign-out of the family freezes. Shown, read only, on the page
 * of a family with embryos and on its live report.
 */
const EmbryoResultsCard: React.FC<{ family: ApiFamilyRecord }> = ({ family }) => {
  const { analysis, isLoading, isError, refetch } = usePgtAnalysis(family);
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
            Each embryo&apos;s call at each indication, its calls read together (the worst wins) and, apart from them,
            its large gains and losses.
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
              </tr>
            </thead>
            <tbody>
              {analysis.combined.map((combined) => (
                <tr key={combined.sample}>
                  <th scope="row">{combined.sample}</th>
                  {indications.map((indication) => {
                    const embryoClass = calls.get(indication.position)?.get(combined.sample);
                    return (
                      <td key={indication.position}>
                        <div className="family-member-status-chips">
                          {embryoClass ? (
                            <EmbryoCallChips embryoClass={embryoClass} indication={indication} />
                          ) : (
                            <NotCalled indication={indication} />
                          )}
                          <EmbryoReadsLinks
                            familyId={family.family_id}
                            sample={combined.sample}
                            indication={indication}
                          />
                        </div>
                      </td>
                    );
                  })}
                  <td>
                    <CombinedCall combined={combined} indications={indications} />
                  </td>
                  <td>
                    <EmbryoCopyNumber family={family} sample={combined.sample} copyNumber={analysis.copy_number} />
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
                  <td colSpan={2} />
                </tr>
                {indications.some((indication) => indication.carrier_tests_of.length) ? (
                  <tr>
                    <th scope="row">Carrier tests</th>
                    {indications.map((indication) => (
                      <td key={indication.position}>
                        {indication.carrier_tests_of.length ? <TestsRestedOn indication={indication} /> : 'the calls rest on none'}
                      </td>
                    ))}
                    <td colSpan={2} />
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
                  <td colSpan={2}>{NO_GENOTYPE_NOTE}</td>
                </tr>
              </tfoot>
            ) : null}
          </table>
        </div>
      ) : null}
      {analysis?.combined.length ? (
        <CopyNumberLimits copyNumber={analysis.copy_number} onRetry={() => void refetch()} />
      ) : null}
      {analysis?.pipeline_reading ? (
        <p className="dashboard-link-note">{describePipelineReading(analysis.pipeline_reading)}</p>
      ) : null}
    </section>
  );
};

export default EmbryoResultsCard;
