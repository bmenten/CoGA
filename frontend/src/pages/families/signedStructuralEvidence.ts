// A reported SV's frozen evidence in a signed record (REQ-TRACE-014), written for the signed
// view: the event, the caller whose row it was classified on, how many protein-coding genes it
// hits an exon of by the assembly's transcripts with the row of section 3 that is, the genes that
// caller's annotation names and the inheritance. What ClinGen's dosage curation said of it is worded
// as the dialog words it (`cnvDosageStatements`). `signedDriftWording.ts` names what moved in them.

import type { SnapshotStructuralEvidenceSnapshot } from '../../lib/apiSchema.generated';
import { plural } from '../../lib/countOf';

// The genes of the caller's own list the sentence names; the rest read on the SV page.
const NAMED_GENES = 10;

/** What a CNV classification rested on when it was saved, in one sentence. */
export const describeStructuralFrozenEvidence = (snapshot: SnapshotStructuralEvidenceSnapshot): string => {
  const ev = snapshot.evidence;
  const parts = [
    `${ev.sv_type} ${ev.chrom}:${ev.start.toLocaleString()}-${ev.end.toLocaleString()}`,
    ev.sv_len !== null ? `${ev.sv_len.toLocaleString()} bp` : null,
    ev.source ? `caller ${ev.source}` : null,
    // Absent where CoGA could not read the genes, which is not the same as no gene hit.
    ev.gene_count !== null
      ? `${plural(ev.gene_count, 'protein-coding gene')} with an exon hit (${ev.gene_count_tier})`
      : 'protein-coding genes with an exon hit not known',
    ev.gene_symbols.length
      ? `caller’s genes ${ev.gene_symbols.slice(0, NAMED_GENES).join(', ')}${ev.gene_symbols.length > NAMED_GENES ? ', …' : ''}`
      : null,
    ev.inheritance ? `inheritance ${ev.inheritance}` : null,
  ].filter((part): part is string => part !== null);
  return parts.join('; ');
};

/** The annotation and reference versions the evidence was read from, or null when it holds none. */
export const describeStructuralEvidenceVersions = (versions: Record<string, string>): string | null => {
  const entries = Object.entries(versions);
  return entries.length ? entries.map(([key, value]) => `${key} ${value}`).join(', ') : null;
};
