import React from 'react';
import { sexUnknownWarning } from '../../lib/embryoSegregation';
import RecordSectionBlock from './SignedRecordSectionBlock';
import { type SignedReport } from './signedReportRecord';
import {
  describeDiseaseHaplotypes,
  describeEmbryoCall,
  describeEmbryoQc,
  describeInherited,
  describeMixedHomologsRule,
  describeNoCall,
  describePgtInheritance,
  describePgtInputs,
  describePgtMembers,
  describeQcThresholds,
  describeSignedPhaseCorrections,
  describeSignedQcVerdict,
} from './signedPgtWording';

/**
 * A PGT family's embryo calls at the ROI, as the record froze them: the calls the family page
 * showed, each with what it rests on. The record of any other family has no such section.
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
      {(analysis) => {
        const roi = analysis.region_of_interest;
        const disease = describeDiseaseHaplotypes(analysis);
        const phaseCorrections = describeSignedPhaseCorrections(analysis);
        const members = describePgtMembers(analysis.members);
        return (
          <>
            {roi ? (
              <p className="report-paragraph">
                Each embryo’s call at the region of interest <strong>{roi.label}</strong> ({roi.chrom}:
                {roi.start.toLocaleString()}–{roi.end.toLocaleString()}), as the family page showed it when version{' '}
                {version} was signed. Inheritance model: {describePgtInheritance(analysis)}.{' '}
                {analysis.inputs.blocks_outdated
                  ? 'The haplotype blocks were built for another pedigree or other sexes than the family’s, so no embryo was called from them.'
                  : disease
                    ? `Disease haplotype at the ROI: ${disease}.`
                    : 'No disease haplotype could be resolved at the ROI, so no embryo could be called.'}
              </p>
            ) : (
              <p className="report-paragraph">
                The family had no region of interest when version {version} was signed, so no embryo was called.
              </p>
            )}
            {phaseCorrections ? (
              <p className="report-paragraph" role="note">
                {phaseCorrections}
              </p>
            ) : null}
            {analysis.embryos.some((embryo) => embryo.qc_verdict) ? (
              <p className="report-paragraph">
                Each embryo’s phasing QC at the ROI was checked against these thresholds:{' '}
                {describeQcThresholds(analysis.rules.qc_thresholds)}. A call that did not meet them carries a warning
                and stands as called. {describeMixedHomologsRule(analysis.rules.qc_thresholds)}
              </p>
            ) : null}
            {analysis.embryos.length ? (
              <ul className="report-signed-list">
                {analysis.embryos.map((embryo, index) => {
                  const inherited = describeInherited(embryo.inherited);
                  const warning = embryo.sex_dependent
                    ? sexUnknownWarning({ ifMale: embryo.sex_dependent.if_male, ifFemale: embryo.sex_dependent.if_female })
                    : describeNoCall(embryo, analysis);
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
                          ? ` QC at the ROI: not counted (${
                              analysis.inputs.markers_truncated
                                ? 'the ROI and its flanks hold more sites than the marker review reads'
                                : 'the embryo is not recorded as a child of the couple'
                            }).`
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
              <p className="report-paragraph">The members’ roles and statuses as the analysis read them: {members}.</p>
            ) : null}
            <p className="report-paragraph">Read from {describePgtInputs(analysis)}.</p>
          </>
        );
      }}
    </RecordSectionBlock>
  );
};
