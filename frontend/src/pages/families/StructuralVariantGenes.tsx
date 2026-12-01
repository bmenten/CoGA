import { Link } from 'react-router';
import type { SvGeneOverlapOut } from '../../lib/apiSchema.generated';
import { geneInfoHref } from '../../lib/geneInfo';
import { formatScore } from './smallVariantResultUtils';
import type { StructuralVariant } from './structuralVariantSearch';
import { svGeneOverlapText, svGeneTranscriptText, type SvGeneLocation } from './svGeneLocation';
import { AcmgSecondaryFinding, DosageCuration, InheritanceModes } from './VariantGeneDiseases';
import VariantListModal, { VariantListTable } from './VariantListModal';

// gnomAD's pLI from which a gene reads as intolerant of loss of function.
const PLI_INTOLERANT = 0.9;
// How many of the genes ClinGen scores 3 the summary line names; the list has them all.
const NAMED_SENSITIVE_GENES = 5;

// The genes ClinGen scores 3 on the curation the ranking reads for each (`ranked_dosage`,
// sv_gene_ranking): haploinsufficiency, or triplosensitivity for a gene a gain spans whole.
const scoredThree = (genes: SvGeneOverlapOut[], curation: SvGeneOverlapOut['ranked_dosage']) =>
  genes.filter((gene) => gene.ranked_dosage === curation && gene.ranked_dosage_score === 3).map((gene) => gene.gene);

const NamedGenes = ({ label, genes }: { label: string; genes: string[] }) => {
  const named = genes.slice(0, NAMED_SENSITIVE_GENES);
  return (
    <span className="variant-card-gene-fact">
      <span className="variant-card-col-key">{label}</span>
      {named.length ? (
        <strong>
          {named.join(', ')}
          {genes.length > named.length ? ` +${genes.length - named.length}` : ''}
        </strong>
      ) : (
        'none'
      )}
    </span>
  );
};

/**
 * What an SV over several genes overlaps, in one line under its first gene's lines: how many
 * genes, which of them ClinGen scores 3 for what the SV does to them (for a gain, the genes it
 * spans whole by triplosensitivity and the genes a breakpoint lies in by haploinsufficiency), how
 * many have a disease and how many are intolerant of loss of function, and the way to them all,
 * ranked.
 */
export const SvGeneSummaryLine = ({
  variant,
  location,
  onShowAll,
}: {
  variant: StructuralVariant;
  location: SvGeneLocation;
  onShowAll: () => void;
}) => {
  const { genes } = location;
  if (genes.length < 2) return null;
  const gain = variant.copy_change === 'gain';
  return (
    <div className="variant-card-gene-summary">
      <span className="variant-card-gene-fact">
        <span className="variant-card-col-key">Genes</span>
        <strong>{genes.length}</strong>
      </span>
      {gain ? <NamedGenes label="ClinGen TS 3, whole genes" genes={scoredThree(genes, 'triplosensitivity')} /> : null}
      <NamedGenes
        label={gain ? 'ClinGen HI 3, at a breakpoint' : 'ClinGen HI 3'}
        genes={scoredThree(genes, 'haploinsufficiency')}
      />
      <span className="variant-card-gene-fact">
        <span className="variant-card-col-key">With a disease</span>
        {genes.filter((gene) => gene.disease !== 'none').length}
      </span>
      <span className="variant-card-gene-fact">
        <span className="variant-card-col-key">pLI ≥ {PLI_INTOLERANT}</span>
        {genes.filter((gene) => gene.pli !== null && gene.pli >= PLI_INTOLERANT).length}
      </span>
      <button type="button" className="button-link" onClick={onShowAll}>
        All {genes.length} genes, ranked
      </button>
    </div>
  );
};

/**
 * Every gene an SV overlaps, ranked as served: the first heads the card. Each with its exons or
 * intron, ClinGen's dosage curation, gnomAD's pLI, its curated modes of inheritance and its
 * diseases, its place on the ACMG SF list, and the gene the ranking's phenotype match read.
 */
export const SvGeneListDialog = ({
  variant,
  location,
  familyId,
  projectId,
  onClose,
}: {
  variant: StructuralVariant;
  location: SvGeneLocation;
  familyId?: string;
  projectId?: string;
  onClose: () => void;
}) => (
  <VariantListModal
    titleId="sv-gene-list-title"
    kicker="Genes"
    title={`${location.genes.length} gene${location.genes.length === 1 ? '' : 's'}`}
    subtitle={`${variant.type} · ${variant.chr}:${variant.start}-${variant.end}${variant.source ? ` · ${variant.source}` : ''}`}
    onClose={onClose}
  >
    <p className="variant-card-empty-note">
      The protein-coding genes the SV overlaps: those whose exons it overlaps before those it lies in an
      intron of, then by ClinGen&rsquo;s dosage score for what it does to them (3, then 2, then 1):
      triplosensitivity for a gene a gain spans whole, haploinsufficiency for any other. Then a disease
      with dominant inheritance, any disease, gnomAD&rsquo;s pLI, and genomic order. The first heads the card.
    </p>
    <VariantListTable
      head={
        <tr>
          <th>#</th>
          <th>Gene</th>
          <th>Overlap</th>
          <th>ClinGen dosage</th>
          <th>pLI</th>
          <th>Inheritance</th>
          <th title="Its causal Monarch links and its OMIM entries; an association that is not causal is not listed">
            Diseases (causal, OMIM)
          </th>
        </tr>
      }
    >
      {location.genes.map((gene, index) => {
        const href = geneInfoHref(gene.gene, familyId, projectId);
        return (
          <tr key={gene.gene}>
            <td>{index + 1}</td>
            <td>
              <div className="variant-card-chip-row">
                {href ? <Link to={href}>{gene.gene}</Link> : gene.gene}
                <AcmgSecondaryFinding entry={gene.acmg_secondary_finding} />
                {variant.priority?.phenotype_gene === gene.gene ? (
                  <span
                    className="variant-card-chip variant-card-chip--accent"
                    title="The gene whose phenotypes match the affected members' HPO terms best, as the ranking reads it"
                  >
                    Best phenotype match
                  </span>
                ) : null}
              </div>
            </td>
            <td>
              {svGeneOverlapText(gene)}
              {gene.whole_transcript ? ' · whole gene' : ''}
              <div className="table-subtle">{svGeneTranscriptText(gene)}</div>
            </td>
            <td>{gene.dosage ? <DosageCuration dosage={gene.dosage} /> : <span className="table-empty">—</span>}</td>
            <td>
              {gene.pli !== null && gene.pli >= PLI_INTOLERANT ? <strong>{formatScore(gene.pli)}</strong> : formatScore(gene.pli)}
            </td>
            <td>
              {gene.inheritance.length ? (
                <div className="variant-card-chip-row">
                  <InheritanceModes inheritance={gene.inheritance} />
                </div>
              ) : (
                <span className="table-empty">—</span>
              )}
            </td>
            <td>{gene.diseases.length ? gene.diseases.join('; ') : <span className="table-empty">—</span>}</td>
          </tr>
        );
      })}
    </VariantListTable>
  </VariantListModal>
);
