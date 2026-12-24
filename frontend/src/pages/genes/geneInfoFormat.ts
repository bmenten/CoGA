import { assemblyDisplayName } from '../../lib/reference';
import type { GeneAssemblyLocationOut, GeneTranscriptOut } from '../../lib/apiSchema.generated';
import { DetailRow, GeneConstraintMetrics, GeneProfile, NamedLink, ParsedDbnsfpAssociation, ParsedOmimDisease, TranscriptAnnotationContext, TranscriptBadge } from './geneInfoTypes';

const formatLocus = (profile: Pick<GeneProfile, 'chr' | 'start' | 'end'>) => {
  const chrom = profile.chr.startsWith('chr') ? profile.chr : `chr${profile.chr}`;
  return `${chrom}:${profile.start.toLocaleString()}-${profile.end.toLocaleString()}`;
};

export const formatNumber = (value?: number | null, digits = 2) =>
  typeof value === 'number' ? value.toFixed(digits) : '—';

export const formatInteger = (value?: number | null) =>
  typeof value === 'number' ? value.toLocaleString() : '—';

export const formatMetricNumber = (value: number, digits?: number) => {
  if (typeof digits === 'number') return value.toFixed(digits);
  if (Math.abs(value) < 0.01 && value !== 0) return value.toFixed(4);
  if (Math.abs(value) < 1) return value.toFixed(3);
  return value.toFixed(2);
};

export const formatReadableKey = (value: string) =>
  value
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/\b\w/g, (letter) => letter.toUpperCase());

export const uniqueStrings = (...groups: Array<string[] | undefined>) =>
  Array.from(
    new Set(
      groups
        .flatMap((group) => group || [])
        .map((entry) => entry.trim())
        .filter(Boolean),
    ),
  );

export const compactStrings = (items?: Array<string | null | undefined>, limit?: number) => {
  const values = Array.from(
    new Set((items || []).map((item) => item?.trim()).filter((item): item is string => Boolean(item))),
  );
  return typeof limit === 'number' ? values.slice(0, limit) : values;
};

const normalizeTranscriptId = (value?: string | null) => value?.split('.')[0] || '';

const isSameTranscript = (left?: string | null, right?: string | null) => {
  const normalizedLeft = normalizeTranscriptId(left);
  const normalizedRight = normalizeTranscriptId(right);
  return Boolean(normalizedLeft) && normalizedLeft === normalizedRight;
};

export const classifyTranscript = (transcriptId: string) => {
  if (/^ENS/i.test(transcriptId)) return 'Ensembl';
  if (/^(NM_|NR_|XM_|XR_)/i.test(transcriptId)) return 'RefSeq';
  return 'Imported';
};

const matchesAnyTranscript = (transcriptId: string, references?: string[] | null) =>
  Boolean(references?.some((reference) => isSameTranscript(transcriptId, reference)));

/**
 * Badge a transcript from the annotation's own flags (MANE Select, MANE Plus Clinical,
 * Ensembl Canonical, CCDS), which the annotation states per transcript for every gene,
 * and RefSeq Select by matching its id against HGNC's curated RefSeq accessions.
 */
export const transcriptBadgesFor = (
  transcript: Pick<
    GeneTranscriptOut,
    'transcript_id' | 'mane_select' | 'mane_plus_clinical' | 'ensembl_canonical' | 'ccds_id'
  >,
  context: TranscriptAnnotationContext,
): TranscriptBadge[] => {
  const transcriptId = transcript.transcript_id;
  return [
    transcript.mane_select ? { label: 'MANE Select', tone: 'success' as const } : null,
    transcript.mane_plus_clinical
      ? { label: 'MANE Plus Clinical', tone: 'accent' as const }
      : null,
    matchesAnyTranscript(transcriptId, context.refseqSelect)
      ? { label: 'RefSeq Select', tone: 'strong' as const }
      : null,
    transcript.ensembl_canonical
      ? { label: 'Ensembl Canonical', tone: 'warning' as const }
      : null,
    transcript.ccds_id ? { label: 'CCDS', tone: 'neutral' as const } : null,
  ].filter((badge): badge is TranscriptBadge => Boolean(badge));
};

// dbNSFP's P(HI) is a probability, high for a haploinsufficient gene. It is not DECIPHER's %HI, a
// rank that is low for one.
export const P_HI_LABEL = 'P(HI), probability of haploinsufficiency';

const ADVANCED_CONSTRAINT_METRICS: Array<{
  key: keyof GeneConstraintMetrics;
  label: string;
  digits?: number;
}> = [
  { key: 'gnomad_lof_oe', label: 'gnomAD LoF OE', digits: 3 },
  { key: 'gnomad_loeuf', label: 'gnomAD LOEUF', digits: 3 },
  { key: 'gnomad_mis_oe', label: 'gnomAD missense OE', digits: 3 },
  { key: 'gnomad_moeuf', label: 'gnomAD MOEUF', digits: 3 },
  { key: 'gnomad_pli', label: 'gnomAD pLI', digits: 3 },
  { key: 'gnomad_prec', label: 'gnomAD pRec', digits: 3 },
  { key: 'gnomad_pnull', label: 'gnomAD pNull', digits: 3 },
  { key: 'p_hi', label: P_HI_LABEL, digits: 3 },
  { key: 'p_rec', label: 'P(rec), probability of a recessive disease gene', digits: 3 },
  { key: 'phaplo', label: 'pHaplo', digits: 3 },
  { key: 'ptriplo', label: 'pTriplo', digits: 3 },
  { key: 'shet', label: 'sHet', digits: 3 },
  { key: 'missense_z', label: 'Missense z-score', digits: 2 },
  { key: 'gdi', label: 'GDI', digits: 2 },
  { key: 'gdi_phred', label: 'GDI Phred', digits: 2 },
  { key: 'loftool_score', label: 'LoFtool score', digits: 3 },
  { key: 'hipred_score', label: 'HIPred score', digits: 3 },
  { key: 'ghis', label: 'GHIS', digits: 3 },
  { key: 'rvis_exac', label: 'RVIS ExAC', digits: 3 },
  { key: 'rvis_percentile_exac', label: 'RVIS percentile ExAC', digits: 2 },
  { key: 'rvis_evs', label: 'RVIS EVS', digits: 3 },
  { key: 'rvis_percentile_evs', label: 'RVIS percentile EVS', digits: 2 },
  { key: 'lof_fdr_exac', label: 'LoF FDR ExAC', digits: 3 },
  { key: 'exac_pli', label: 'ExAC pLI', digits: 3 },
  { key: 'exac_prec', label: 'ExAC pRec', digits: 3 },
  { key: 'exac_pnull', label: 'ExAC pNull', digits: 3 },
  { key: 'exac_del_score', label: 'ExAC deletion score', digits: 3 },
  { key: 'exac_dup_score', label: 'ExAC duplication score', digits: 3 },
  { key: 'exac_cnv_score', label: 'ExAC CNV score', digits: 3 },
  { key: 'gene_indispensability_score', label: 'Gene indispensability score', digits: 3 },
];

export const buildAdvancedConstraintRows = (metrics?: GeneConstraintMetrics | null): DetailRow[] =>
  ADVANCED_CONSTRAINT_METRICS.flatMap(({ key, label, digits }) => {
    const value = metrics?.[key];
    return typeof value === 'number'
      ? [{ label, value: formatMetricNumber(value, digits) }]
      : [];
  });

export const pickAssemblyLocation = (
  locations: GeneAssemblyLocationOut[],
  matcher: (location: GeneAssemblyLocationOut) => boolean,
) => locations.find((location) => matcher(location)) || null;

export const formatAssemblyCoordinate = (location: GeneAssemblyLocationOut | null) =>
  location ? `${formatLocus(location)} (${assemblyDisplayName(location.assembly_name)})` : 'Not imported';

const MONARCH_PREDICATE_LABELS: Record<string, string> = {
  causes: 'Causes',
  gene_associated_with_condition: 'Associated',
  contributes_to: 'Contributes to',
  associated_with_increased_likelihood_of: 'Increased likelihood',
};

export const formatMonarchPredicate = (predicate: string): string =>
  MONARCH_PREDICATE_LABELS[predicate] ||
  predicate.replace(/_/g, ' ').replace(/^\w/, (char) => char.toUpperCase());

export const extractOmimDiseases = (profile: GeneProfile): ParsedOmimDisease[] => {
  const rawEntries = Array.isArray(profile.extra.omim_diseases) ? profile.extra.omim_diseases : [];

  return rawEntries
    .map((entry) => {
      if (typeof entry === 'string') {
        return { label: entry.trim() };
      }

      const label =
        entry.label?.trim() ||
        entry.disease?.trim() ||
        entry.name?.trim() ||
        (entry.omim_id ? `OMIM ${entry.omim_id}` : '');
      if (!label) return null;

      return {
        label,
        href:
          entry.href?.trim() ||
          (entry.omim_id ? `https://www.omim.org/entry/${entry.omim_id}` : undefined),
      };
    })
    .filter((entry): entry is ParsedOmimDisease => Boolean(entry?.label));
};

export const extractDbnsfpAssociations = (profile: GeneProfile): ParsedDbnsfpAssociation[] => {
  const rawEntries = Array.isArray(profile.extra.dbnsfp_disease_associations)
    ? profile.extra.dbnsfp_disease_associations
    : [];

  return rawEntries
    .map((entry) => {
      if (typeof entry === 'string') {
        return entry.trim() ? { label: entry.trim() } : null;
      }

      const label = entry.label?.trim() || entry.disease?.trim() || entry.title?.trim() || '';
      if (!label) return null;

      const meta = [entry.source, entry.significance, entry.details]
        .map((value) => value?.trim())
        .filter(Boolean)
        .join(' · ');

      return {
        label,
        meta: meta || null,
      };
    })
    .filter((entry): entry is ParsedDbnsfpAssociation => Boolean(entry?.label));
};

export const buildGeneLinks = (profile: GeneProfile): NamedLink[] => {
  const byLabel = new Map(
    profile.external_links.map((link) => [link.label.toLowerCase(), link.href]),
  );
  const links: NamedLink[] = [];
  const seen = new Set<string>();
  const symbolQuery = encodeURIComponent(profile.symbol);
  const omimGeneHref =
    byLabel.get('omim') ||
    (profile.omim_gene_id ? `https://www.omim.org/entry/${profile.omim_gene_id}` : null);
  const ncbiGeneHref =
    byLabel.get('ncbi gene') ||
    (profile.ncbi_gene_id
      ? `https://www.ncbi.nlm.nih.gov/gene/${encodeURIComponent(profile.ncbi_gene_id)}`
      : null);
  const proteinAtlasHref = profile.ensembl_gene_id
    ? `https://www.proteinatlas.org/${encodeURIComponent(profile.ensembl_gene_id)}-${encodeURIComponent(
        profile.symbol,
      )}`
    : `https://www.proteinatlas.org/search/${symbolQuery}`;
  const gnomadHref =
    byLabel.get('gnomad') ||
    (profile.ensembl_gene_id
      ? `https://gnomad.broadinstitute.org/gene/${encodeURIComponent(profile.ensembl_gene_id)}`
      : null);
  const keggHref = profile.ncbi_gene_id
    ? `https://www.genome.jp/dbget-bin/www_bget?hsa:${encodeURIComponent(profile.ncbi_gene_id)}`
    : `https://www.genome.jp/kegg-bin/search?keyword=${symbolQuery}`;

  const pushLink = (label: string, href?: string | null) => {
    if (!href || seen.has(label)) return;
    links.push({ label, href });
    seen.add(label);
  };

  pushLink('OMIM', omimGeneHref);
  pushLink('PubMed', byLabel.get('pubmed'));
  pushLink('GeneCards', byLabel.get('genecards'));
  pushLink('Protein Atlas', proteinAtlasHref);
  pushLink('NCBI Gene', ncbiGeneHref);
  pushLink('GTEx Portal', byLabel.get('gtex') || byLabel.get('gtex portal'));
  // Monarch addresses nodes by CURIE, and a gene node is its HGNC id — the same shape
  // the disease associations already link with (monarchinitiative.org/MONDO:…). Without
  // it the link would be a free-text search landing on a result list rather than the gene.
  pushLink(
    'Monarch',
    profile.hgnc_id
      ? `https://monarchinitiative.org/${profile.hgnc_id}`
      : `https://monarchinitiative.org/search?q=${symbolQuery}`,
  );
  pushLink('DECIPHER', byLabel.get('decipher'));
  pushLink('UniProt', byLabel.get('uniprot'));
  pushLink('Geno2MP', 'https://geno2mp.gs.washington.edu/Geno2MP/');
  pushLink('gnomAD', gnomadHref);
  // MGI catalogues the mouse, so the useful destination is the ortholog's marker page,
  // which HGNC's mgd_id addresses directly. MGI's searchtool endpoint answers every query
  // with the MGI homepage, so the fallback is quicksearch, which runs the search for the
  // genes that have no mouse ortholog.
  const mgdId = profile.extra.hgnc_identifiers?.mgd_id?.trim();
  pushLink(
    'MGI',
    mgdId
      ? `https://www.informatics.jax.org/marker/${mgdId}`
      : `https://www.informatics.jax.org/quicksearch/summary?query=${symbolQuery}`,
  );
  pushLink('IMPC', `https://www.mousephenotype.org/data/search?term=${symbolQuery}`);
  pushLink('KEGG', keggHref);
  pushLink('ClinGen', byLabel.get('clingen'));
  pushLink('ClinVar', byLabel.get('clinvar'));
  return links;
};
