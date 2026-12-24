import React from 'react';
import InfoTip from '../../components/InfoTip';
import type { PgtIndicationOut } from '../../lib/apiSchema.generated';
import {
  DONOR_SON_WARNING,
  indicationNotCalledReason,
  markersOffBlockWarning,
  mixedHomologsWarning,
  noMarkersWarning,
  qcGateWarnings,
  qcVerdictWarning,
  segregationStateLabel,
  sexUnknownWarning,
  type EmbryoClassification,
} from '../../lib/embryoSegregation';
import { describePhaseCorrection } from '../../lib/haplotypePhaseCorrections';
import { ONE_SIDE_LABELS, oneSideNote } from '../../lib/pgtRelativeReadings';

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

/** An embryo's call at an indication with its warnings, or that it was not called and why. */
const EmbryoCall: React.FC<{ embryoClass: EmbryoClassification | undefined; indication: PgtIndicationOut }> = ({
  embryoClass,
  indication,
}) =>
  embryoClass ? <EmbryoCallChips embryoClass={embryoClass} indication={indication} /> : <NotCalled indication={indication} />;

export default EmbryoCall;
