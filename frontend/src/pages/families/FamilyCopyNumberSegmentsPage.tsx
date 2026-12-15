import React, { useMemo, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router';

import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import InfoIcon from '../../components/InfoIcon';
import PageState from '../../components/PageState';
import QueryFailure from '../../components/QueryFailure';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import { raw, routePath } from '../../lib/routePath';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import FamilyCaseHeader, { FamilyFact } from './FamilyCaseHeader';
import GenomeWorkspaceLink from './GenomeWorkspaceLink';
import { NO_SEGMENT_FILTER, filterSegments, useCopyNumberSegments, type SegmentFilter } from './copyNumberSegments';

const formatMb = (length: number): string => `${(length / 1_000_000).toFixed(1)} Mb`;

/** A log2 ratio to two decimals, a ratio that rounds to nought without its minus sign. */
const formatRatio = (ratio: number): string => (Number(ratio.toFixed(2)) + 0).toFixed(2);

const ABOUT_SEGMENTS =
  'QDNAseq writes each bin at the log2 ratio of the segment it lies in; CoGA joins a sample’s bins at one ' +
  'ratio into one segment, across the bins QDNAseq filtered out. Copies is 2 × 2^ratio: one copy reads 1 ' +
  '(a male’s X), three copies 3, a trisomy in 40 % of the cells 2.4.';

/**
 * A PGT's structural-variant page (`FamilyStructuralVariantsRoute`): every QDNAseq segment of each
 * sample, filtered on the page by sample, length and |log2 ratio|. CoGA makes no gain or loss call
 * from a segment (REQ-PGT-008): the analyst judges each one, here and on the tracks.
 */
const FamilyCopyNumberSegmentsPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const projectIdParam = useMemo(
    () => new URLSearchParams(location.search).get('project_id') || undefined,
    [location.search],
  );
  const {
    data: family,
    isLoading: familyLoading,
    isError: familyFailed,
    error: familyError,
    refetch: refetchFamily,
  } = useFamilyRecord(familyId);
  const {
    assemblyName,
    assemblyValidated,
    projectId,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(family?.projects, projectIdParam);
  const { data, isLoading, isError, error, refetch } = useCopyNumberSegments({
    familyId,
    projectId,
    enabled: Boolean(family && (!family.projects?.length || !referenceLoading)),
  });
  const [filter, setFilter] = useState<SegmentFilter>(NO_SEGMENT_FILTER);
  const segments = useMemo(() => data?.segments ?? [], [data]);
  const shown = useMemo(() => filterSegments(segments, filter), [segments, filter]);
  const samples = useMemo(() => [...new Set(segments.map((segment) => segment.sample_id))], [segments]);
  const setField = (field: keyof SegmentFilter) => (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setFilter((current) => ({ ...current, [field]: event.target.value }));

  // The segments load inside the page, under its header: the header's presence check reads the
  // same query, and a header that came and went with it would read it again each time it came.
  if (familyLoading || (family?.projects?.length && referenceLoading)) {
    return <PageState loading kicker="Structural variants" title="Loading the family" message="Reading the family and its reference." />;
  }
  if (familyFailed || !family) {
    return (
      <FamilyLoadFailure
        kicker="Structural variants"
        what="Family"
        error={familyError}
        notFoundMessage="The family could not be resolved."
        onRetry={() => void refetchFamily()}
      />
    );
  }
  const projectQuery = projectId ? `project_id=${encodeURIComponent(projectId)}` : '';
  return (
    <div className="page-shell space-y-6">
      <FamilyCaseHeader
        assemblyScope={{
          name: assemblyName,
          validated: assemblyValidated,
          unavailable: referenceFailed,
          onRetry: retryReference,
        }}
        kicker="Structural variants"
        familyId={family.family_id}
        family={family}
        projectId={projectId}
        assemblyLabel={formatResolvedReferenceLabel({ assemblyName, isError: referenceFailed }, 'Not linked')}
        current="structural-variants"
        facts={
          <>
            <FamilyFact label="Showing" value={isError ? '—' : shown.length} />
            <FamilyFact label="Segments" value={isError ? '—' : segments.length} />
          </>
        }
        views={
          <GenomeWorkspaceLink
            to={routePath`/families/${family.family_id}/genome${raw(projectQuery ? `?${projectQuery}` : '')}`}
            className="family-module-link family-module-link--view hover:no-underline"
            label="Open the genome overview"
          >
            Genome
          </GenomeWorkspaceLink>
        }
      />
      <section className="surface-card space-y-3" aria-label="Copy-number segments">
        <div className="paraphase-section-head">
          <h2 className="section-title">Copy-number segments (QDNAseq)</h2>
          <InfoIcon name="About the segments" text={ABOUT_SEGMENTS} />
        </div>
        <p className="table-subtle">
          Every segment of each sample’s copy-number analysis, whatever its ratio. CoGA makes no gain or loss call:
          judge each segment, here and on the sample’s segment, copy-number and APCAD tracks.
        </p>
        <div className="analysis-toolbar">
          <label className="analysis-filter-field" htmlFor="copy-number-segment-sample">
            <span>Sample</span>
            <select id="copy-number-segment-sample" value={filter.sample} onChange={setField('sample')}>
              <option value="">Every sample</option>
              {samples.map((sample) => (
                <option key={sample} value={sample}>
                  {sample}
                </option>
              ))}
            </select>
          </label>
          <label className="analysis-filter-field" htmlFor="copy-number-segment-length">
            <span>Min length (Mb)</span>
            <input
              id="copy-number-segment-length"
              type="number"
              min="0"
              step="any"
              inputMode="decimal"
              value={filter.minLengthMb}
              onChange={setField('minLengthMb')}
            />
          </label>
          <label className="analysis-filter-field" htmlFor="copy-number-segment-ratio">
            <span>Min |log2 ratio|</span>
            <input
              id="copy-number-segment-ratio"
              type="number"
              min="0"
              step="any"
              inputMode="decimal"
              value={filter.minAbsLog2Ratio}
              onChange={setField('minAbsLog2Ratio')}
            />
          </label>
          <div className="analysis-filter-count">
            {isError ? '—' : `${shown.length} of ${segments.length} segments`}
          </div>
        </div>
        {isLoading ? (
          <p className="table-subtle">Reading each sample’s QDNAseq segments…</p>
        ) : isError ? (
          <QueryFailure what="the copy-number segments" error={error} onRetry={() => void refetch()} />
        ) : !segments.length ? (
          <p className="table-subtle">No QDNAseq segment is stored for this family’s samples.</p>
        ) : !shown.length ? (
          <p className="table-subtle">No segment reaches these filters.</p>
        ) : (
          <div className="data-table-shell">
            <table>
              <thead>
                <tr>
                  <th scope="col">Sample</th>
                  <th scope="col">Region</th>
                  <th scope="col">Length</th>
                  <th scope="col">log2 ratio</th>
                  <th scope="col">Copies</th>
                  <th scope="col">Bins</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((segment) => (
                  <tr key={`${segment.sample_id}:${segment.chrom}:${segment.start}`}>
                    <td>{segment.sample_id}</td>
                    <td>
                      <Link
                        to={routePath`/families/${family.family_id}/chromosome/${segment.chrom}?start=${segment.start}&end=${segment.end}${raw(projectQuery ? `&${projectQuery}` : '')}`}
                      >
                        {`chr${segment.chrom}:${segment.start.toLocaleString('en-US')}–${segment.end.toLocaleString('en-US')}`}
                      </Link>
                    </td>
                    <td>{formatMb(segment.length)}</td>
                    <td>{formatRatio(segment.log2_ratio)}</td>
                    <td>{segment.copies.toFixed(2)}</td>
                    <td>{segment.bins}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};

export default FamilyCopyNumberSegmentsPage;
