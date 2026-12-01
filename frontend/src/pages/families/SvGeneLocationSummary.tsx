import InfoTip from '../../components/InfoTip';
import {
  svGeneLocationLabel,
  svGeneLocationTone,
  svGeneOverlapText,
  svGenesExonicFirst,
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
 * The genes the SV overlaps, those over exons first: each with its exons, or the intron it
 * lies in, and its transcript (in the line's tooltip, or written out with `showTranscript`).
 * `listed` genes are named, the rest counted, and named in the count's tooltip.
 */
export function SvGeneOverlapList({
  location,
  listed,
  showTranscript = false,
}: {
  location: SvGeneLocation;
  listed: number;
  showTranscript?: boolean;
}) {
  const genes = svGenesExonicFirst(location);
  const shown = genes.slice(0, listed);
  const rest = genes.slice(listed);
  return (
    <span className="sv-gene-overlaps">
      {shown.map((gene) => (
        <span key={gene.gene} title={showTranscript ? undefined : svGeneTranscriptText(gene)}>
          <strong>{gene.gene}</strong> {svGeneOverlapText(gene)}
          {showTranscript ? <span className="table-subtle"> · {svGeneTranscriptText(gene)}</span> : null}
        </span>
      ))}
      {rest.length ? (
        <InfoTip
          staticChild
          label={rest.map((gene) => `${gene.gene} ${svGeneOverlapText(gene)}`).join('; ')}
          className="table-subtle"
        >
          +{rest.length} more gene{rest.length === 1 ? '' : 's'}
        </InfoTip>
      ) : null}
    </span>
  );
}
