import React from 'react';
import {
  diseaseHaplotypeWithheldWarning,
  indicationNotCalledReason,
  qcNotCountedReason,
} from '../../lib/embryoSegregation';
import type { PgtAnalysisOut, PgtIndicationOut } from '../../lib/apiSchema.generated';
import RecordSectionBlock from './SignedRecordSectionBlock';
import { type SignedReport } from './signedReportRecord';
import {
  describeBlocksRead,
  describeCallWarning,
  describeClearDonor,
  describeCombinedCall,
  describeDiseaseHaplotypes,
  describeEmbryoCall,
  describeEmbryoQc,
  describeInherited,
  describeQcGateRules,
  describePgtInputs,
  describePgtMembers,
  describePipelineReading,
  describeRoiSpan,
  describeQcThresholds,
  describeSignedPhaseCorrections,
  describeSignedQcVerdict,
} from './signedPgtWording';

/** One indication's calls as the record froze them: its ROI, model and disease haplotype, each
 * embryo's call there with what it rests on, the members' statuses it read and the blocks read. */
const IndicationResults: React.FC<{ indication: PgtIndicationOut; analysis: PgtAnalysisOut; version: number }> = ({
  indication,
  analysis,
  version,
}) => {
  const roi = indication.region_of_interest;
  const notCalled = indicationNotCalledReason(indication);
  const disease = describeDiseaseHaplotypes(indication);
  const phaseCorrections = describeSignedPhaseCorrections(indication);
  const members = describePgtMembers(indication.members);
  return (
    <>
      <h4 className="report-subheading">
        Indication {indication.position}: {indication.label}
      </h4>
      {roi && !notCalled ? (
        <p className="report-paragraph">
          Each embryo’s call at the region of interest <strong>{roi.label}</strong> ({describeRoiSpan(roi)}), as the
          family page showed it when version {version}{' '}
          was signed. Inheritance model: {indication.inheritance_model}.{' '}
          {indication.clear_donor ? `${describeClearDonor(indication.clear_donor)} ` : ''}
          {analysis.inputs.blocks_outdated
            ? 'The haplotype blocks were built for another pedigree or other sexes than the family’s, so no embryo was called from them.'
            : disease
              ? `Disease haplotype at the ROI: ${disease}.`
              : (diseaseHaplotypeWithheldWarning(analysis, indication) ??
                'No disease haplotype could be resolved at the ROI, so no embryo could be called.')}
        </p>
      ) : (
        <p className="report-paragraph">
          The indication had {notCalled} when version {version} was signed, so no embryo was called at it.
        </p>
      )}
      {phaseCorrections ? (
        <p className="report-paragraph" role="note">
          {phaseCorrections}
        </p>
      ) : null}
      {indication.embryos.length ? (
        <ul className="report-signed-list">
          {indication.embryos.map((embryo, index) => {
            const inherited = describeInherited(embryo.inherited);
            const warning = describeCallWarning(embryo, indication, analysis);
            return (
              <li key={`${embryo.sample}-${index}`}>
                <strong>{embryo.sample}</strong>
                {embryo.sex ? ` (${embryo.sex})` : ''}: <strong>{describeEmbryoCall(embryo)}</strong>.
                {inherited ? ` Inherited at the ROI: ${inherited}.` : ''}
                {warning ? ` ${warning}` : ''}
                {embryo.recombinations.length
                  ? ` ⚠ Recombination inside the ROI or within ${analysis.rules.recombination_flank.toLocaleString()} bp of it, at ${embryo.recombinations
                      .map((at) => at.toLocaleString())
                      .join(', ')}.`
                  : ''}
                {embryo.qc
                  ? ` QC at the ROI: ${describeEmbryoQc(embryo.qc)}.`
                  : embryo.call && !analysis.inputs.blocks_outdated
                    ? ` QC at the ROI: not counted (${qcNotCountedReason(indication.markers_truncated)}).`
                    : ''}
                {embryo.qc_verdict ? ` ${describeSignedQcVerdict(embryo.qc_verdict)}` : ''}
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="report-paragraph">The record lists no embryo.</p>
      )}
      {members ? (
        <p className="report-paragraph">
          The members’ roles and statuses for this indication, as its calls read them: {members}.
        </p>
      ) : null}
      {roi ? <p className="report-paragraph">{describeBlocksRead(indication)}.</p> : null}
    </>
  );
};

/**
 * A PGT family's embryo results, as the record froze them: each embryo's call at each of the
 * family's indications, as the family page showed it, each with what it rests on, and its calls
 * read together, the worst winning. The record of any other family has no such section.
 */
export const PgtAnalysisSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => {
  const section = record.pgtAnalysis;
  if (section.state === 'absent') return null;
  return (
    <RecordSectionBlock
      title="PGT embryo results"
      what="the PGT embryo results"
      section={section}
      version={version}
    >
      {(analysis) => (
        <>
          {analysis.indications.length ? null : (
            <p className="report-paragraph">
              The family had no indication when version {version} was signed, so no embryo was called.
            </p>
          )}
          {record.indicationsConfirmed ? (
            <p className="report-paragraph">
              The signer of version {version} confirmed these indications, with their regions, models, stated donors and
              members’ statuses, as exactly those of the request.
            </p>
          ) : null}
          {analysis.indications.some((indication) => indication.embryos.some((embryo) => embryo.qc_verdict)) ? (
            <p className="report-paragraph">
              Each embryo’s phasing QC at the ROI was checked against these thresholds:{' '}
              {describeQcThresholds(analysis.rules.qc_thresholds)}. A call that did not meet them carries a warning and
              stands as called. {describeQcGateRules(analysis.rules)}
            </p>
          ) : null}
          {analysis.indications.map((indication) => (
            <IndicationResults key={indication.position} indication={indication} analysis={analysis} version={version} />
          ))}
          {analysis.pipeline_reading ? (
            <p className="report-paragraph">{describePipelineReading(analysis.pipeline_reading)}</p>
          ) : null}
          <h4 className="report-subheading">Combined</h4>
          <p className="report-paragraph">
            Each embryo’s calls at the indications read together, the worst winning: at risk at one, else uninformative or
            not called at one, else a carrier at one, else unaffected at all.
          </p>
          {analysis.combined.length ? (
            <ul className="report-signed-list">
              {analysis.combined.map((combined) => (
                <li key={combined.sample}>
                  <strong>{combined.sample}</strong>
                  {combined.sex ? ` (${combined.sex})` : ''}:{' '}
                  <strong>{describeCombinedCall(combined, analysis.indications)}</strong>.
                </li>
              ))}
            </ul>
          ) : (
            <p className="report-paragraph">The record lists no embryo.</p>
          )}
          <p className="report-paragraph">Read from {describePgtInputs(analysis)}.</p>
        </>
      )}
    </RecordSectionBlock>
  );
};
