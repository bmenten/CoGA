import {
  SV_NAMED_GENES,
  svGeneLocationLabel,
  svGeneLocationTone,
  svGeneOverlapText,
  svGeneTranscriptText,
  type SvGeneLocation,
} from './svGeneLocation';

/** The location as a chip of the table's or the card's kind, toned by how much it hits. */
export function SvGeneLocationChip({
  location,
  chip,
}: {
  location: SvGeneLocation;
  chip: 'table-chip' | 'variant-card-chip';
}) {
  return (
    <span className={`${chip} ${chip}--${svGeneLocationTone(location)}`}>{svGeneLocationLabel(location)}</span>
  );
}

/**
 * The genes the SV overlaps, in the order the SV list ranks them, each with its exons, the intron
 * it lies in or "whole gene", and its transcript (in the line's tooltip, or written out with
 * `showTranscript`); nothing for an SV over more than `SV_NAMED_GENES`, whose genes are counted.
 */
export function SvGeneOverlapList({
  location,
  showTranscript = false,
}: {
  location: SvGeneLocation;
  showTranscript?: boolean;
}) {
  if (location.genes.length > SV_NAMED_GENES) return null;
  return (
    <span className="sv-gene-overlaps">
      {location.genes.map((gene) => (
        <span key={gene.gene} title={showTranscript ? undefined : svGeneTranscriptText(gene)}>
          <strong>{gene.gene}</strong> {svGeneOverlapText(gene)}
          {showTranscript ? <span className="table-subtle"> · {svGeneTranscriptText(gene)}</span> : null}
        </span>
      ))}
    </span>
  );
}
