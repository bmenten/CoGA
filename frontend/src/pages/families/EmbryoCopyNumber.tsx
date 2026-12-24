import React from 'react';
import InfoTip from '../../components/InfoTip';
import type { PgtAnalysisOut } from '../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import { analysisQuery, structuralVariantAnalysisOf, withAnalysisParam } from '../../lib/familyAnalyses';
import { raw, routePath } from '../../lib/routePath';
import GenomeWorkspaceLink from './GenomeWorkspaceLink';
import IscnCode from './IscnCode';
import {
  COPY_NUMBER_LIMITS_NOTE,
  NO_COPY_NUMBER_DATA,
  NO_COPY_NUMBER_DATA_REASON,
  callLocus,
  changeCallers,
  copyNumberLimits,
  describeChange,
  listedLength,
  noneCalled,
  shorterCalls,
  unreadChromosomes,
} from './pgtCopyNumberWording';
import {
  STRUCTURAL_HET_GT_GROUP,
  STRUCTURAL_HOM_GT_GROUP,
  buildStructuralVariantQueryParams,
  createEmptyStructuralFilters,
} from './structuralVariantSearch';

/** The embryo's own calls on the structural-variant page, without any other filter. */
const embryoCallsSearch = (sample: string): URLSearchParams =>
  buildStructuralVariantQueryParams(
    createEmptyStructuralFilters(),
    {
      [sample]: {
        gt: [...STRUCTURAL_HET_GT_GROUP, ...STRUCTURAL_HOM_GT_GROUP],
        qual: '',
        read_support: '',
        filter: '',
      },
    },
    1,
    false,
  );

/**
 * An embryo's gains and losses of more than 10 Mb, each by its ISCN code with its callers, with the
 * number of the shorter calls and the links to look at them. It gives no verdict: an embryo without
 * one reads "none called", its callers' limits in the tip.
 */
const EmbryoCopyNumber: React.FC<{
  family: ApiFamilyRecord;
  sample: string;
  copyNumber: PgtAnalysisOut['copy_number'];
}> = ({ family, sample, copyNumber }) => {
  if ('unavailable' in copyNumber) return <span className="segregation-warning">Could not be read</span>;
  const embryo = copyNumber.embryos.find((read) => read.sample === sample);
  if (!embryo?.callers.length) {
    return (
      <InfoTip className="segregation-not-called" staticChild label={NO_COPY_NUMBER_DATA_REASON}>
        {NO_COPY_NUMBER_DATA}
      </InfoTip>
    );
  }
  // Of a family with several analyses with structural variants, the PGT's.
  const analysis = structuralVariantAnalysisOf(family.metadata, analysisQuery('pgt'));
  const href = (page: string, search: URLSearchParams) =>
    routePath`/families/${family.family_id}/${page}${raw(`?${withAnalysisParam(search, analysis)}`)}`;
  return (
    <div className="embryo-copy-number">
      {embryo.changes.map((change) => {
        const [call] = change.calls;
        const locus = callLocus(change, call);
        return (
          <InfoTip
            key={`${change.change} ${locus}`}
            className="segregation-warning"
            staticChild
            label={describeChange(change)}
          >
            {change.change} {call.iscn ? <IscnCode iscn={call.iscn} /> : locus}{' '}
            <span className="embryo-results-model">{changeCallers(change)}</span>
          </InfoTip>
        );
      })}
      {embryo.changes.length ? null : (
        <InfoTip className="segregation-not-called" staticChild label={copyNumberLimits([embryo])}>
          {noneCalled(copyNumber)}
        </InfoTip>
      )}
      {unreadChromosomes(embryo).map((unread) => (
        <span key={unread} className="segregation-warning">
          {unread}
        </span>
      ))}
      {embryo.shorter_calls ? (
        <GenomeWorkspaceLink
          to={href('structural-variants', embryoCallsSearch(sample))}
          className="table-link"
          label={`${shorterCalls(embryo.shorter_calls)}: open the structural variants of ${sample}`}
        >
          {shorterCalls(embryo.shorter_calls)}
        </GenomeWorkspaceLink>
      ) : null}
      <GenomeWorkspaceLink
        to={href('genome', new URLSearchParams({ sample }))}
        className="table-link no-print"
        label={`Open the genome view of ${sample}`}
      >
        genome view
      </GenomeWorkspaceLink>
    </div>
  );
};

/**
 * What the copy-number column says of every embryo: that a row without a gain or loss is no statement of
 * normal chromosomes, and what the calls were made with; or that they could not be read, with the means to
 * read them again.
 */
export const CopyNumberLimits: React.FC<{
  copyNumber: PgtAnalysisOut['copy_number'];
  onRetry: () => void;
}> = ({ copyNumber, onRetry }) =>
  'unavailable' in copyNumber ? (
    <p className="status-note status-note--warning" role="note">
      ⚠ {copyNumber.unavailable}{' '}
      <button type="button" className="button-link no-print" onClick={onRetry}>
        Retry
      </button>
    </p>
  ) : (
    <p className="dashboard-link-note">
      Copy number: gains and losses of {listedLength(copyNumber)}. {COPY_NUMBER_LIMITS_NOTE}{' '}
      {copyNumberLimits(copyNumber.embryos)} Judge each embryo’s tracks in its genome view.
    </p>
  );

export default EmbryoCopyNumber;
