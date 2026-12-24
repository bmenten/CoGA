// The versions and releases a report was made with, worded for the live and the signed report: the
// annotation and pipeline modules, the gene panels applied, the repeat and Paraphase catalogues, and
// the gene, CNV and ClinVar reference data.

import type {
  SnapshotAppliedGenePanel,
  SnapshotClinicalCnvRelease,
  SnapshotClinvarRelease,
  SnapshotGenePanel,
  SnapshotGeneReference,
  SnapshotParaphaseCatalogue,
  SnapshotRepeatCatalogue,
} from '../../lib/apiSchema.generated';
import { analysisLabel } from '../../lib/familyAnalyses';
import { formatUtcMinute, joinWithAnd } from '../../lib/format';
import { panelDocumentWords } from '../../lib/panels';

/**
 * One module and its version, as the report footer lists it. A database cited at
 * different releases by different pipelines lists each: "GENCODE 49 (snv),
 * 45 (sv)".
 */
export const describeModuleVersion = (module: {
  key?: string | null;
  label?: string | null;
  version?: string | null;
  detail?: string | null;
  by_modality?: Record<string, string> | null;
}): string => {
  const label = module.label || module.key || 'module';
  if (module.by_modality && new Set(Object.values(module.by_modality)).size > 1) {
    return `${label} ${Object.entries(module.by_modality)
      .map(([modality, version]) => `${version} (${modality})`)
      .join(', ')}`;
  }
  return `${label} ${module.version}${module.detail ? ` (${module.detail})` : ''}`;
};

/** The modules that carry a version, joined as the footer lists them; null when none do. */
export const describeModuleVersions = (
  modules: Parameters<typeof describeModuleVersion>[0][],
): string | null => {
  const versioned = modules.filter((module) => module.version);
  return versioned.length ? versioned.map(describeModuleVersion).join(' · ') : null;
};

/** A panel version, the release or the document it comes from and, of one the analysis applied, when it
 * first did. */
export const describeGenePanel = (
  panel: SnapshotGenePanel & Partial<Pick<SnapshotAppliedGenePanel, 'first_applied_at' | 'first_applied_by'>>,
): string => {
  const head = `${panel.name ?? panel.panel_id}, version ${panel.version}, ${panel.gene_count} gene${
    panel.gene_count === 1 ? '' : 's'
  }`;
  let source = '';
  if (panel.source === 'panelapp') {
    source = `; PanelApp panel ${panel.external_id ?? '?'}, version ${panel.external_version ?? 'not stated'}${
      panel.confidence_levels?.length ? ` (confidence levels ${panel.confidence_levels.join(', ')})` : ''
    }${panel.source_updated_at ? `, imported ${formatUtcMinute(panel.source_updated_at)}` : ''}`;
  } else if (panel.source === 'local') {
    const document = panelDocumentWords(panel);
    source = document ? `; ${document}` : '';
  } else if (panel.external_version) {
    source = `; ${panel.source ?? 'source'} release ${panel.external_version}`;
  }
  const first = panel.first_applied_at
    ? `; first applied ${formatUtcMinute(panel.first_applied_at)}${panel.first_applied_by ? ` by ${panel.first_applied_by}` : ''}`
    : '';
  return `${head}${source}${first}`;
};

/**
 * A panel version as the record of `analysis` (its key, null for a family that holds none) lists it:
 * a first use in a search that was not that analysis's says whose it was.
 */
export const describeAppliedGenePanel = (panel: SnapshotAppliedGenePanel, analysis: string | null): string => {
  const described = describeGenePanel(panel);
  if (panel.analysis === analysis) return described;
  if (panel.analysis === null) return `${described} (in a search not tied to one analysis)`;
  return `${described} (in a search of the ${analysisLabel(panel.analysis) ?? panel.analysis})`;
};

const catalogueWords = (count: number, noun: string, sources: string[], digest: string): string =>
  `${count} ${noun}${sources.length ? ` (${sources.join(', ')})` : ''}, digest ${digest.slice(0, 12)}`;

/** The TRGT catalogue as the record names it: "82 loci (STRchive, CoGA built-in), digest 1a2b3c4d…". */
export const describeRepeatCatalogue = (catalogue: SnapshotRepeatCatalogue): string =>
  catalogueWords(catalogue.loci, 'loci', catalogue.sources, catalogue.digest);

/** The Paraphase catalogue as the record names it: "14 regions, digest 0123456789ab". */
export const describeParaphaseCatalogue = (catalogue: SnapshotParaphaseCatalogue): string =>
  catalogueWords(catalogue.regions, 'regions', [], catalogue.digest);

const GENE_REFERENCE_SOURCES: Record<string, string> = {
  hgnc_complete_set: 'HGNC',
  dbnsfp_gene: 'dbNSFP',
  clingen_gene_validity: 'ClinGen validity',
  clingen_dosage: 'ClinGen dosage',
  gencc: 'GenCC',
  clinvar_gene_condition: 'ClinVar gene-condition',
  ncbi: 'NCBI Gene',
};

export const geneReferenceSourceLabel = (source: string): string =>
  GENE_REFERENCE_SOURCES[source] ?? source;

/** Each gene-reference source and the releases that answered: "HGNC 2026-09-01 · dbNSFP 5.4". */
export const describeGeneReferenceReleases = (reference: SnapshotGeneReference): string | null => {
  const releases = new Map<string, Set<string>>();
  reference.sources.forEach((source) => {
    if (!source.release) return;
    const label = geneReferenceSourceLabel(source.source);
    releases.set(label, (releases.get(label) ?? new Set()).add(source.release));
  });
  return releases.size
    ? Array.from(releases.entries())
        .map(([label, values]) => `${label} ${joinWithAnd(Array.from(values))}`)
        .join(' · ')
    : null;
};

/** The clinical CNV knowledgebase as signed: "loaded 2026-10-01 09:00 UTC (release not stated)". */
export const describeCnvKnowledgebase = (knowledgebase: SnapshotClinicalCnvRelease | null): string =>
  knowledgebase
    ? `${knowledgebase.source ?? 'source not named'}${
        knowledgebase.loaded_at ? `, loaded ${formatUtcMinute(knowledgebase.loaded_at)}` : ''
      } (release ${knowledgebase.release ?? 'not stated'}${
        knowledgebase.release_date ? `, ${knowledgebase.release_date}` : ''
      })`
    : 'none loaded';

/** The ClinVar release CoGA loaded, as the record names it. */
export const describeClinvarRelease = (release: SnapshotClinvarRelease | null): string =>
  release
    ? `${release.source_version ?? release.release}${
        release.loaded_at ? `, loaded ${formatUtcMinute(release.loaded_at)}` : ''
      }${release.records !== null ? `, ${release.records.toLocaleString()} alleles` : ''}`
    : 'none loaded for this assembly';
