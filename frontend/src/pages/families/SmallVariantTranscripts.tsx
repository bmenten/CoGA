import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import type { GeneProfileOut, GeneTranscriptOut } from '../../lib/apiSchema.generated';
import type { SmallVariant, SmallVariantTranscript } from './smallVariantSearch';
import { formatLocus, formatTokenLabel } from './smallVariantResultUtils';
import VariantListModal, { VariantListTable } from './VariantListModal';

/**
 * A small variant's transcripts: the list the card names, its primary transcript first (where
 * more than two carry a MANE flag, two of different sources keep it), and the dialog that lists
 * them with each one's HGVS, effect and region, and its CCDS and RefSeq cross-references from
 * the gene annotation.
 */

const transcriptSourceFor = (transcriptId?: string | null) => {
  const normalized = String(transcriptId || '').trim().toUpperCase();
  if (!normalized) return null;
  if (normalized.startsWith('ENST')) return 'Ensembl';
  if (
    normalized.startsWith('NM_') ||
    normalized.startsWith('NR_') ||
    normalized.startsWith('XM_') ||
    normalized.startsWith('XR_') ||
    normalized.startsWith('NG_')
  ) {
    return 'RefSeq';
  }
  return 'Other';
};

const limitTranscriptFlagBySource = (
  transcripts: SmallVariantTranscript[],
  flag: 'mane_select' | 'mane_plus_clinical',
): SmallVariantTranscript[] => {
  const flagged = transcripts
    .map((transcript, index) => ({ transcript, index }))
    .filter((entry) => Boolean(entry.transcript[flag]));
  if (flagged.length <= 2) return transcripts;

  const prioritized = [...flagged].sort((left, right) => {
    const leftPrimary = left.transcript.primary ? 1 : 0;
    const rightPrimary = right.transcript.primary ? 1 : 0;
    if (leftPrimary !== rightPrimary) return rightPrimary - leftPrimary;
    const leftImpact = String(left.transcript.impact || '').toUpperCase();
    const rightImpact = String(right.transcript.impact || '').toUpperCase();
    const impactRank = (value: string) => {
      if (value === 'HIGH') return 3;
      if (value === 'MODERATE' || value === 'MEDIUM') return 2;
      if (value === 'LOW') return 1;
      return 0;
    };
    const leftRank = impactRank(leftImpact);
    const rightRank = impactRank(rightImpact);
    if (leftRank !== rightRank) return rightRank - leftRank;
    return left.index - right.index;
  });

  const keep = new Set<number>();
  const seenSources = new Set<string>();
  for (const entry of prioritized) {
    const source = (
      entry.transcript.transcript_source ||
      transcriptSourceFor(entry.transcript.transcript_id) ||
      'Other'
    ).toUpperCase();
    if (seenSources.has(source)) continue;
    seenSources.add(source);
    keep.add(entry.index);
    if (keep.size >= 2) break;
  }
  if (!keep.size) keep.add(prioritized[0].index);

  return transcripts.map((transcript, index) =>
    keep.has(index) ? transcript : { ...transcript, [flag]: false },
  );
};

const normalizeTranscriptFlags = (transcripts: SmallVariantTranscript[]) => {
  let normalized = limitTranscriptFlagBySource(transcripts, 'mane_select');
  normalized = limitTranscriptFlagBySource(normalized, 'mane_plus_clinical');
  return normalized;
};

export const getVariantTranscripts = (variant: SmallVariant): SmallVariantTranscript[] => {
  const listed = (variant.transcripts || []).filter(
    (transcript) =>
      transcript.transcript_id ||
      transcript.hgvsc ||
      transcript.hgvsp ||
      transcript.effect ||
      transcript.impact,
  );
  const hasPrimaryFields = Boolean(
    variant.transcript_id ||
      variant.hgvsc ||
      variant.hgvsp ||
      variant.effect ||
      variant.impact,
  );
  if (!hasPrimaryFields) {
    return listed.length ? normalizeTranscriptFlags(listed) : [];
  }
  // The primary transcript is delivered as the flat variant fields and omitted
  // from `transcripts` (so it isn't serialized twice); reconstruct it and lead the
  // list with it.
  const primary: SmallVariantTranscript = {
    alt_allele: variant.alt_allele,
    gene: variant.gene,
    gene_id: variant.gene_id,
    transcript_id: variant.transcript_id,
    transcript_source: transcriptSourceFor(variant.transcript_id),
    feature_type: variant.feature_type,
    transcript_biotype: variant.transcript_biotype,
    impact: variant.impact,
    effect: variant.effect,
    hgvsc: variant.hgvsc,
    hgvsp: variant.hgvsp,
    exon: variant.exon,
    intron: variant.intron,
    canonical: variant.canonical,
    mane_select: variant.mane_select,
    mane_plus_clinical: variant.mane_plus_clinical,
    mane_refseq_id: variant.mane_refseq_id,
    primary: true,
  };
  return normalizeTranscriptFlags([primary, ...listed]);
};

const transcriptRegionLabel = (transcript: SmallVariantTranscript) =>
  transcript.exon ? `Exon ${transcript.exon}` : transcript.intron ? `Intron ${transcript.intron}` : '—';

// The listed transcript the search's annotation filters held on: the entry with
// the filter transcript's identity, as the backend lists each transcript once by it.
const isFilterTranscript = (transcript: SmallVariantTranscript, variant: SmallVariant) => {
  const matched = variant.filter_transcript;
  return Boolean(
    matched &&
      !transcript.primary &&
      (transcript.transcript_id ?? null) === matched.transcript_id &&
      (transcript.alt_allele ?? null) === (matched.alt_allele ?? null) &&
      (transcript.hgvsc ?? null) === matched.hgvsc &&
      (transcript.hgvsp ?? null) === matched.hgvsp &&
      (transcript.effect ?? null) === matched.effect &&
      (transcript.impact ?? null) === matched.impact,
  );
};

const transcriptBadges = (
  transcript: SmallVariantTranscript,
  detail?: { ccds_id?: string | null },
  filtersMet = false,
) =>
  [
    // A multi-allelic record's transcript: the ALT its annotation is of.
    transcript.alt_allele ? { label: `ALT ${transcript.alt_allele}`, tone: 'neutral' } : null,
    transcript.mane_select ? { label: 'MANE Select', tone: 'success' } : null,
    transcript.mane_plus_clinical ? { label: 'MANE Plus Clinical', tone: 'accent' } : null,
    transcript.canonical ? { label: 'Canonical', tone: 'warning' } : null,
    // CCDS is not in the VCF annotation; it comes from the imported gene annotation.
    detail?.ccds_id ? { label: 'CCDS', tone: 'neutral' } : null,
    transcript.primary ? { label: 'Shown on card', tone: 'neutral' } : null,
    filtersMet ? { label: 'Filters met', tone: 'warning' } : null,
  ].filter(
    (value): value is { label: string; tone: 'success' | 'accent' | 'warning' | 'neutral' } =>
      Boolean(value),
  );

/**
 * CCDS membership and RefSeq accessions for a variant's transcripts.
 *
 * The VCF annotation carries only canonical/MANE flags, so these come from the imported
 * gene annotation instead — the same GENCODE rows the Gene Explorer reads. Fetched when
 * the modal opens rather than joined into every variant page: the variant list is the
 * hot path behind the filter, and this is wanted for one gene at a time.
 */
type GeneTranscriptDetail = GeneTranscriptOut;

type GeneProfileSlice = Pick<GeneProfileOut, 'transcripts'>;

/**
 * The gene profile for a variant's gene, for the transcript modal.
 *
 * Only fired when the modal opens, never as part of the variant list, which is the hot path
 * behind the filter. The cards' gene–disease links come from one lookup for the whole page
 * (useGeneDiseaseLinks).
 */
const useGeneProfileSlice = (symbol?: string | null) =>
  useQuery<GeneProfileSlice>({
    queryKey: ['gene-profile-slice', symbol],
    enabled: Boolean(symbol),
    staleTime: 5 * 60 * 1000,
    queryFn: async () =>
      (await api.get('/genes/profile', { params: { symbol } })).data as GeneProfileSlice,
  });

// VEP may write ENST00000357654 while the annotation stores ENST00000357654.9, so the
// lookup is on the accession stem; the version then decides whether the cross-reference
// may be shown.
const transcriptKey = (id?: string | null) => (id || '').trim().toUpperCase().split('.')[0];
const normalizedTranscriptId = (id?: string | null) => (id || '').trim().toUpperCase();
const hasVersion = (id?: string | null) => normalizedTranscriptId(id).includes('.');

interface TranscriptDetailEntry {
  detail: GeneTranscriptDetail;
  // The identifier the entry was found under: the transcript itself or a RefSeq accession.
  matchedId: string;
}

/**
 * How the variant's transcript relates to the annotation's cross-references.
 *
 * - `exact`: the same versioned transcript, so CCDS and RefSeq apply as they stand.
 * - `unversioned`: the variant names the transcript without a version, so the version
 *   cannot be checked; the cross-references are shown with the annotation's version.
 * - `different_version`: the variant names another version than the annotation holds.
 *   CCDS and RefSeq are then not shown, since they may describe a different CDS.
 */
type TranscriptMatch =
  | { kind: 'exact' | 'unversioned'; detail: GeneTranscriptDetail; annotationId: string }
  | { kind: 'different_version'; annotationId: string };

const matchTranscriptDetail = (
  byKey: Map<string, TranscriptDetailEntry[]>,
  transcriptId?: string | null,
): TranscriptMatch | null => {
  const entries = byKey.get(transcriptKey(transcriptId)) ?? [];
  if (!entries.length) return null;
  const wanted = normalizedTranscriptId(transcriptId);
  const exact = entries.find((entry) => normalizedTranscriptId(entry.matchedId) === wanted);
  if (exact) return { kind: 'exact', detail: exact.detail, annotationId: exact.matchedId };
  const [first] = entries;
  if (!hasVersion(transcriptId)) {
    return { kind: 'unversioned', detail: first.detail, annotationId: first.matchedId };
  }
  return { kind: 'different_version', annotationId: first.matchedId };
};

const useGeneTranscriptDetails = (symbol?: string | null) => {
  const { data, isError } = useGeneProfileSlice(symbol);

  const byKey = useMemo(() => {
    const byKey = new Map<string, TranscriptDetailEntry[]>();
    const add = (id: string | null | undefined, detail: GeneTranscriptDetail) => {
      const key = transcriptKey(id);
      if (!key || !id) return;
      const list = byKey.get(key) ?? [];
      list.push({ detail, matchedId: id });
      byKey.set(key, list);
    };
    for (const transcript of data?.transcripts ?? []) {
      add(transcript.transcript_id, transcript);
      // A RefSeq-named transcript in the VCF resolves through the accessions the
      // annotation maps onto its Ensembl transcript.
      for (const accession of transcript.refseq_accessions ?? []) add(accession, transcript);
    }
    return byKey;
  }, [data]);
  // A failed profile leaves the transcripts' CCDS and RefSeq unknown, not absent.
  return { byKey, failed: isError };
};

const TranscriptPopup = ({
  variant,
  onClose,
}: {
  variant: SmallVariant;
  onClose: () => void;
}) => {
  const transcripts = getVariantTranscripts(variant);
  const geneName = variant.gene || variant.gene_id || transcripts[0]?.gene || 'Intergenic variant';
  const transcriptDetails = useGeneTranscriptDetails(variant.gene || transcripts[0]?.gene);
  const variantLabel = `${formatLocus(variant)} · ${variant.ref || '—'} → ${variant.alt || '—'}`;

  return (
    <VariantListModal
      titleId="small-variant-transcript-title"
      kicker="Transcripts"
      title={geneName}
      subtitle={variantLabel}
      onClose={onClose}
    >
      <div className="variant-list-modal-summary">
        <div>
          <span>Gene</span>
          <strong>{geneName}</strong>
        </div>
        <div>
          <span>Variant</span>
          <strong>{variant.hgvsp || variant.hgvsc || variantLabel}</strong>
        </div>
        <div>
          <span>Transcript effects</span>
          <strong>{transcripts.length}</strong>
        </div>
      </div>

      {transcriptDetails.failed ? (
        <p className="variant-card-empty-note" role="alert">
          The gene&rsquo;s transcript annotation could not be loaded, so CCDS membership and RefSeq
          accessions are not shown.
        </p>
      ) : null}
      <VariantListTable
        head={
          <tr>
            <th>Transcript</th>
            <th>HGVS</th>
            <th>Effect</th>
            <th>Impact</th>
            <th>Exon / intron</th>
            <th>Flags</th>
          </tr>
        }
      >
        {transcripts.map((transcript, index) => {
          const match = matchTranscriptDetail(transcriptDetails.byKey, transcript.transcript_id);
          const detail = match && match.kind !== 'different_version' ? match.detail : undefined;
          const badges = transcriptBadges(transcript, detail, isFilterTranscript(transcript, variant));
          // The RefSeq transcript MANE pairs with this one, as the variant's own annotation
          // names it, leads; then the RefSeq accessions the gene annotation (GENCODE)
          // matches to it, which need not be identical to it.
          const maneRefseq = transcript.mane_refseq_id || null;
          const refseq = (detail?.refseq_accessions ?? []).filter(
            (accession) =>
              transcriptKey(accession) !== transcriptKey(transcript.transcript_id) &&
              transcriptKey(accession) !== transcriptKey(maneRefseq),
          );
          const xrefNote =
            match?.kind === 'unversioned' && (detail?.ccds_id || refseq.length)
              ? `CCDS/RefSeq from ${match.annotationId} in the gene annotation; the variant names no version`
              : match?.kind === 'different_version'
                ? `CCDS/RefSeq not shown: the gene annotation has ${match.annotationId}`
                : null;
          return (
            <tr key={`${transcript.transcript_id || 'transcript'}-${index}`}>
              <td>
                <div className="variant-transcript-id">
                  <strong>{transcript.transcript_id || '—'}</strong>
                  <span>
                    {transcript.transcript_source ||
                      transcriptSourceFor(transcript.transcript_id) ||
                      'Transcript'}
                    {transcript.transcript_biotype ? ` · ${transcript.transcript_biotype}` : ''}
                  </span>
                  {maneRefseq ? (
                    <span
                      className="variant-transcript-refseq"
                      title="The RefSeq transcript MANE pairs with this one: identical to it"
                    >
                      <strong>{maneRefseq}</strong> · MANE
                    </span>
                  ) : null}
                  {refseq.length ? (
                    <span
                      className="variant-transcript-refseq"
                      title="RefSeq transcripts the gene annotation matches to this one"
                    >
                      {refseq.join(', ')}
                    </span>
                  ) : null}
                  {xrefNote ? <span className="variant-transcript-xref-note">{xrefNote}</span> : null}
                </div>
              </td>
              <td>
                <div className="variant-transcript-hgvs">
                  <span>{transcript.hgvsc || '—'}</span>
                  <span>{transcript.hgvsp || '—'}</span>
                </div>
              </td>
              <td>{formatTokenLabel(transcript.effect || undefined)}</td>
              <td>{transcript.impact || '—'}</td>
              <td>{transcriptRegionLabel(transcript)}</td>
              <td>
                {badges.length ? (
                  <div className="variant-transcript-badges">
                    {badges.map((badge) => (
                      <span
                        key={badge.label}
                        className={`variant-card-chip variant-card-chip--${badge.tone}`}
                      >
                        {badge.label}
                      </span>
                    ))}
                  </div>
                ) : (
                  <span className="table-empty">—</span>
                )}
              </td>
            </tr>
          );
        })}
      </VariantListTable>
    </VariantListModal>
  );
};

export default TranscriptPopup;
