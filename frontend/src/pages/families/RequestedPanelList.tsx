import React from 'react';

import type { SnapshotPanelSearches, SnapshotRequestedPanel, SnapshotRequestedPanels } from '../../lib/apiSchema.generated';
import { formatUtcMinute, joinWithAnd } from '../../lib/format';
import GeneList from './GeneList';
import { describeGenePanel } from './signedReferenceWording';

/** Which marked searches of one kind of variants read the panel, and the genes none of them does. */
const PanelSearches: React.FC<{ kind: 'Small' | 'Structural'; read: SnapshotPanelSearches }> = ({ kind, read }) =>
  read.searches.length ? (
    <>
      <p>
        {kind} variants: searched by {joinWithAnd(read.searches)}.
      </p>
      <GeneList title={`Genes no marked ${kind.toLowerCase()}-variant search reads`} genes={read.genes_not_read} />
    </>
  ) : (
    <p>No marked {kind.toLowerCase()}-variant search covers this panel.</p>
  );

const RequestedPanel: React.FC<{ panel: SnapshotRequestedPanel }> = ({ panel }) => (
  <li>
    <strong>{describeGenePanel(panel)}</strong>{' '}
    <span className="report-drift-meta">
      Requested by {panel.set_by}, {formatUtcMinute(panel.set_at)}
    </span>
    <PanelSearches kind="Small" read={panel.small_variants} />
    <PanelSearches kind="Structural" read={panel.structural_variants} />
    {panel.coverage.map(({ sample, partly, not_assessed }) =>
      partly.length || not_assessed.length ? (
        <React.Fragment key={sample}>
          <GeneList title={`Partly assessed in ${sample}`} genes={partly} />
          <GeneList title={`Not assessed in ${sample}`} genes={not_assessed} />
        </React.Fragment>
      ) : (
        <p key={sample}>Every gene was assessed in {sample}.</p>
      ),
    )}
    <GeneList
      title="Without coordinates in this assembly, so a panel search can miss their variants"
      genes={panel.genes_without_coordinates}
    />
  </li>
);

/**
 * The gene panels requested for the analysis and what was read of each, the same on the live report
 * and in a signed version (REQ-DIAG-018). It states facts and asks nothing: a panel no marked search
 * covers is one of them.
 */
const RequestedPanelList: React.FC<{ found: SnapshotRequestedPanels }> = ({ found }) =>
  found.panels.length ? (
    <>
      <p className="report-paragraph">
        A gene that was searched was read with the filters of that search: this does not say that it holds no
        pathogenic variant.
      </p>
      <ul className="report-signed-list">
        {found.panels.map((panel) => (
          <RequestedPanel key={panel.panel_id} panel={panel} />
        ))}
      </ul>
      {found.searches_not_told.length ? (
        <p className="report-paragraph">
          What {joinWithAnd(found.searches_not_told)} read is not known: CoGA no longer holds the genes of the panel
          version searched.
        </p>
      ) : null}
      {found.without_depth.length ? (
        <p className="report-paragraph">No depth per gene was delivered for {joinWithAnd(found.without_depth)}.</p>
      ) : null}
    </>
  ) : (
    <p className="report-paragraph">No gene panel was requested for this analysis in CoGA.</p>
  );

export default RequestedPanelList;
