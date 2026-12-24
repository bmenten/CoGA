import React from 'react';
import { Link } from 'react-router';

import type { CoupleFindingOut, CoupleGeneOut, CoupleScreenOut } from '../../lib/apiSchema.generated';
import { geneInfoHref } from '../../lib/geneInfo';
import { coupleFindingPath, coupleGeneSymbols } from './carrierCouple';

const WEIGHTS: Record<CoupleFindingOut['weight'], { label: string; chip: string }> = {
  known: { label: 'Disease-causing', chip: 'table-chip table-chip--critical' },
  uncertain: { label: 'Uncertain', chip: 'table-chip table-chip--warning' },
  not_counted: { label: 'Not counted', chip: 'table-chip table-chip--neutral' },
};

/** Where the findings are linked to: the live page. The signed record holds none. */
export type CoupleScreenLinks = { familyId: string; projectId?: string | null; analysis: string | null };

const Finding: React.FC<{ finding: CoupleFindingOut; links?: CoupleScreenLinks }> = ({ finding, links }) => {
  const weight = WEIGHTS[finding.weight];
  const others = finding.other_families;
  return (
    <li>
      <span className={weight.chip}>{weight.label}</span>{' '}
      {links ? <Link to={coupleFindingPath(finding, links)}>{finding.name}</Link> : finding.name}
      {finding.genotype ? ` ${finding.genotype}` : ''}{' '}
      <span className="table-subtle">
        {finding.basis}
        {others === null ? '' : `; in ${others} other ${others === 1 ? 'family' : 'families'} in CoGA`}
      </span>
    </li>
  );
};

const GeneName: React.FC<{ gene: string; links?: CoupleScreenLinks }> = ({ gene, links }) => {
  if (!links) return gene;
  return coupleGeneSymbols(gene).map((symbol, index) => {
    const href = geneInfoHref(symbol, links.familyId, links.projectId);
    return (
      <React.Fragment key={symbol}>
        {index ? '/' : ''}
        {href ? <Link to={href}>{symbol}</Link> : symbol}
      </React.Fragment>
    );
  });
};

const GeneTable: React.FC<{
  title: string;
  genes: CoupleGeneOut[];
  partners: string[];
  links?: CoupleScreenLinks;
}> = ({ title, genes, partners, links }) => (
  <div className="data-table-shell">
    <table className="analysis-table couple-screen-table" aria-label={title}>
      <thead>
        <tr>
          <th>Gene</th>
          {partners.map((partner) => (
            <th key={partner}>{partner}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {genes.map((gene) => (
          <tr key={gene.gene}>
            <td>
              <strong>
                <GeneName gene={gene.gene} links={links} />
              </strong>
              {gene.on_panel ? null : (
                <>
                  {' '}
                  <span className="table-chip table-chip--neutral">Not on the panel</span>
                </>
              )}
              <p className="table-subtle">{gene.reason}</p>
            </td>
            {gene.partners.map((partner, index) => (
              <td key={partners[index]}>
                {partner.findings.length ? (
                  <ul className="report-signed-list">
                    {partner.findings.map((finding) => (
                      <Finding key={`${finding.kind}:${finding.key}`} finding={finding} links={links} />
                    ))}
                  </ul>
                ) : (
                  <p>{partner.not_read.length ? 'No finding in what was read' : 'No finding'}</p>
                )}
                {partner.not_read.length ? (
                  <p>
                    <span className="table-chip table-chip--warning">Not fully read</span>{' '}
                    <span className="table-subtle">{partner.not_read.join('; ')}</span>
                  </p>
                ) : null}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

/**
 * What the two partners of a carrier screen carry together (REQ-CARR-005), on the *Carrier couple* page
 * and in the signed record alike: first what was not read, then the genes at risk, those to assess and
 * those off the panel, and the fixed criteria they were read by.
 */
const CoupleScreen: React.FC<{ screen: CoupleScreenOut; links?: CoupleScreenLinks }> = ({ screen, links }) => {
  const partners = screen.partners.map(({ samples, sex }) => samples.join(' / ') + (sex ? ` (${sex})` : ''));
  const groups = [
    { title: 'At risk', genes: screen.at_risk, none: 'No gene is at risk by the criteria below.' },
    { title: 'To assess', genes: screen.to_assess, none: 'No gene is left to assess.' },
    { title: 'Not on the panel', genes: screen.unmatched, none: null },
  ];
  return (
    <>
      <p className="section-copy">
        {screen.panel.name} version {screen.panel.version}, {screen.panel.gene_count.toLocaleString()} genes.
      </p>
      {screen.not_read.length ? (
        <div className="status-note status-note--warning" role="note" aria-label="Not read">
          <strong>Not everything was read.</strong> A gene that was not read is not a gene without a finding.
          <ul className="report-signed-list">
            {screen.not_read.map((sentence) => (
              <li key={sentence}>{sentence}</li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="section-copy">Every gene of the screen was read in both partners, in every data type.</p>
      )}
      {groups.map(({ title, genes, none }) =>
        genes.length || none ? (
          <section key={title} aria-label={title}>
            <h3 className="section-title">
              {title} ({genes.length})
            </h3>
            {genes.length ? (
              <GeneTable title={title} genes={genes} partners={partners} links={links} />
            ) : (
              <p className="section-copy">{none}</p>
            )}
          </section>
        ) : null,
      )}
      {screen.set_aside.length ? (
        <p className="section-copy">
          Not listed, as a review classes a finding (likely) benign or excludes it: {screen.set_aside.join(', ')}.
        </p>
      ) : null}
      <section aria-label="Criteria">
        <h3 className="section-title">Criteria</h3>
        <ul className="report-signed-list">
          {screen.criteria.map((sentence) => (
            <li key={sentence}>{sentence}</li>
          ))}
        </ul>
      </section>
    </>
  );
};

export default CoupleScreen;
