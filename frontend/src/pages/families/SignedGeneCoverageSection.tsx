import React from 'react';

import type { SnapshotGeneCoverage, SnapshotGeneCoverageSample } from '../../lib/apiSchema.generated';
import { joinWithAnd } from '../../lib/format';
import { describeCoverageLimits, geneDepthWords } from './geneCoverage';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedRecordSection } from './signedReportRecord';

// A list as long as a panel of a few hundred genes is open; a longer one opens on request.
const GENES_LISTED_OPEN = 300;

const GeneList: React.FC<{ title: string; genes: string[] }> = ({ title, genes }) =>
  genes.length ? (
    <details open={genes.length <= GENES_LISTED_OPEN}>
      <summary>
        {title} ({genes.length.toLocaleString()})
      </summary>
      <p>{genes.join(', ')}</p>
    </details>
  ) : null;

const SampleCoverage: React.FC<{ sample: SnapshotGeneCoverageSample; geneCount: number }> = ({ sample, geneCount }) => (
  <li>
    <strong>{sample.sample}</strong>: {sample.assessed.toLocaleString()} of {geneCount.toLocaleString()} genes assessed.
    Read from {sample.file}, in regions of about {sample.region_length.toLocaleString()} bases.
    <GeneList
      title="Partly assessed"
      genes={sample.partly.map((gene) => `${gene.gene} (${geneDepthWords(gene)})`)}
    />
    <GeneList title="Not assessed" genes={sample.not_assessed} />
  </li>
);

/**
 * How deep each member was read over the genes of the panels the analysis applied, as the record
 * froze it: against which depths, how many genes were assessed, and each that was partly or not.
 */
const GeneCoverageSection: React.FC<{ section: SignedRecordSection<SnapshotGeneCoverage>; version: number }> = ({
  section,
  version,
}) => (
  <RecordSectionBlock
    title="Gene coverage"
    what="the depth over the panels’ genes"
    section={section}
    version={version}
  >
    {(coverage) => (
      <>
        {!coverage.samples.length ? (
          <p className="report-paragraph">
            The analysis’s package delivered no depth per gene: this record does not say which genes were read deep
            enough.
          </p>
        ) : !coverage.gene_count ? (
          <p className="report-paragraph">The analysis applied no gene panel whose genes could be read for their depth.</p>
        ) : (
          <>
            <p className="report-paragraph">
              The genes of the panels the analysis applied. {describeCoverageLimits(coverage.limits)}
            </p>
            <ul className="report-signed-list">
              {coverage.samples.map((sample) => (
                <SampleCoverage key={sample.sample} sample={sample} geneCount={coverage.gene_count} />
              ))}
            </ul>
          </>
        )}
        {coverage.samples.length && coverage.without_depth.length ? (
          <p className="report-paragraph">No depth per gene was delivered for {joinWithAnd(coverage.without_depth)}.</p>
        ) : null}
        {coverage.missing_panels.length ? (
          <p className="report-paragraph">
            CoGA no longer held the genes of {joinWithAnd(coverage.missing_panels)}: they are not counted here.
          </p>
        ) : null}
      </>
    )}
  </RecordSectionBlock>
);

export default GeneCoverageSection;
