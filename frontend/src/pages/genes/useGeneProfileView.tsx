import { useMemo } from 'react';
import { Link } from 'react-router';
import { humanAssemblyOf } from '../../lib/reference';
import type { GeneMonarchAssociationOut, GeneTranscriptOut } from '../../lib/apiSchema.generated';
import { routePath } from '../../lib/routePath';
import { AcmgSecondaryFindingValue, webUrl } from './GeneInfoParts';
import {
  buildAdvancedConstraintRows,
  buildGeneLinks,
  compactStrings,
  extractDbnsfpAssociations,
  extractOmimDiseases,
  formatAssemblyCoordinate,
  formatInteger,
  formatNumber,
  formatPercent,
  pickAssemblyLocation,
  transcriptBadgesFor,
  uniqueStrings,
} from './geneInfoFormat';
import {
  DetailRow,
  GeneClingenDosageAssertion,
  GeneGenccAssertion,
  GeneHpoTerm,
  GeneOrphanetAssertion,
  GeneProfile,
  NamedStringGroup,
  TranscriptAnnotationContext,
} from './geneInfoTypes';

export const useGeneProfileView = (profile: GeneProfile | undefined) => {
  const clingenFacts = profile?.extra.clingen_gene_facts;
  const curationCounts = profile?.extra.clingen_curation_counts;
  const aliasSymbols = uniqueStrings(profile?.aliases, clingenFacts?.alias_symbols);
  const previousSymbols = uniqueStrings(
    profile?.previous_symbols,
    clingenFacts?.previous_symbols,
  );
  // Each by the assembly's name, else its version, read whole as the backend reads it.
  const hg38Location = profile
    ? formatAssemblyCoordinate(
        pickAssemblyLocation(
          profile.assembly_locations,
          (location) => humanAssemblyOf(location.assembly_name, location.assembly_version) === 'GRCh38',
        ),
      )
    : '—';
  const t2tLocation = profile
    ? formatAssemblyCoordinate(
        pickAssemblyLocation(
          profile.assembly_locations,
          (location) => humanAssemblyOf(location.assembly_name, location.assembly_version) === 'T2T-CHM13',
        ),
      )
    : '—';
  const omimDiseases = useMemo(
    () => (profile ? extractOmimDiseases(profile) : []),
    [profile],
  );
  const dbnsfpAssociations = useMemo(
    () => (profile ? extractDbnsfpAssociations(profile) : []),
    [profile],
  );
  const monarchAssociations = useMemo<GeneMonarchAssociationOut[]>(
    () => profile?.monarch_associations || [],
    [profile],
  );
  const compactLinks = useMemo(() => (profile ? buildGeneLinks(profile) : []), [profile]);
  const sourceEntries = useMemo(
    () => (profile ? Object.entries(profile.source_status) : []),
    [profile],
  );
  const constraintMetrics = profile?.extra.constraint_metrics;
  const hpoTerms = useMemo<GeneHpoTerm[]>(() => {
    const seen = new Set<string>();
    return (profile?.extra.hpo_terms || []).filter((term) => {
      const label = term.label?.trim() || '';
      const hpoId = term.hpo_id?.trim() || '';
      if (!label && !hpoId) return false;
      const key = `${hpoId}-${label}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [profile]);
  const orphanetAssertions = useMemo<GeneOrphanetAssertion[]>(
    () =>
      (profile?.extra.dbnsfp_orphanet_assertions || []).filter(
        (entry) =>
          Boolean(entry.disease_title?.trim()) ||
          Boolean(entry.orphanet_id?.trim()) ||
          Boolean(entry.association_type?.trim()),
      ),
    [profile],
  );
  const genccAssertions = useMemo<GeneGenccAssertion[]>(
    () =>
      (profile?.extra.gencc_assertions || []).filter(
        (entry) =>
          Boolean(entry.disease_title?.trim()) ||
          Boolean(entry.classification_title?.trim()) ||
          Boolean(entry.moi_title?.trim()),
      ),
    [profile],
  );
  const clingenDosageAssertions = useMemo<GeneClingenDosageAssertion[]>(
    () =>
      (profile?.extra.clingen_dosage_assertions || []).filter(
        (entry) =>
          Boolean(entry.haploinsufficiency?.trim()) ||
          Boolean(entry.triplosensitivity?.trim()) ||
          Boolean(entry.description?.trim()) ||
          Boolean(entry.disease?.trim()) ||
          Boolean(entry.pmids?.length) ||
          Boolean(webUrl(entry.online_report)),
      ),
    [profile],
  );
  const traitAssociations = useMemo(
    () => compactStrings(profile?.extra.dbnsfp_trait_associations),
    [profile],
  );
  const advancedConstraintRows = useMemo(
    () => buildAdvancedConstraintRows(constraintMetrics),
    [constraintMetrics],
  );
  const ontologyGroups = useMemo<NamedStringGroup[]>(() => {
    const ontology = profile?.extra.gene_ontology;
    return [
      { label: 'Biological process', items: compactStrings(ontology?.biological_process) },
      { label: 'Cellular component', items: compactStrings(ontology?.cellular_component) },
      { label: 'Molecular function', items: compactStrings(ontology?.molecular_function) },
    ].filter((group) => group.items.length);
  }, [profile]);
  const pathwayGroups = useMemo<NamedStringGroup[]>(() => {
    const pathways = profile?.extra.dbnsfp_pathways;
    return [
      { label: 'UniProt pathways', items: compactStrings(pathways?.uniprot) },
      { label: 'BioCarta pathways', items: compactStrings(pathways?.biocarta_full) },
      { label: 'ConsensusPathDB', items: compactStrings(pathways?.consensus_path_db) },
      { label: 'KEGG pathways', items: compactStrings(pathways?.kegg) },
      { label: 'KEGG IDs', items: compactStrings(pathways?.kegg_ids) },
    ].filter((group) => group.items.length);
  }, [profile]);
  const tissueExpression = profile?.extra.dbnsfp_tissue_expression;
  const highlightedTissues = useMemo(
    () => compactStrings(tissueExpression?.hpa_highly_expressed),
    [tissueExpression],
  );
  const topTissueExpression = useMemo(
    () =>
      Object.entries(tissueExpression?.hpa_consensus_tpm || {})
        .filter((entry): entry is [string, number] => Number.isFinite(entry[1]))
        .sort(([leftName, leftValue], [rightName, rightValue]) =>
          rightValue === leftValue ? leftName.localeCompare(rightName) : rightValue - leftValue,
        )
        .slice(0, 5),
    [tissueExpression],
  );
  const modelOrganismRows = useMemo<
    Array<{ label: string; symbol?: string | null; details: string[] }>
  >(() => {
    const modelOrganisms = profile?.extra.dbnsfp_model_organisms;
    const mouse = modelOrganisms?.mouse;
    const zebrafish = modelOrganisms?.zebrafish;
    return [
      {
        label: 'Mouse',
        symbol: mouse?.symbol,
        details: compactStrings(mouse?.phenotypes),
      },
      {
        label: 'Zebrafish',
        symbol: zebrafish?.symbol,
        details: compactStrings([
          ...(zebrafish?.structures || []),
          ...(zebrafish?.phenotype_quality || []),
          ...(zebrafish?.phenotype_tags || []),
        ]),
      },
    ].filter((row) => Boolean(row.symbol?.trim()) || row.details.length);
  }, [profile]);
  const clingenHaploIndex =
    clingenFacts?.haploinsufficiency_index ??
    (typeof constraintMetrics?.p_hi === 'number' ? constraintMetrics.p_hi * 100 : undefined);
  const gnomadPli = clingenFacts?.pli ?? constraintMetrics?.gnomad_pli ?? constraintMetrics?.exac_pli;
  const gnomadLoeuf = clingenFacts?.loeuf ?? constraintMetrics?.gnomad_loeuf;
  const diseaseEvidenceCanExpand =
    hpoTerms.length > 8 ||
    orphanetAssertions.length > 3 ||
    genccAssertions.length > 0 ||
    traitAssociations.length > 0;
  const functionContextCanExpand =
    pathwayGroups.some((group) => group.items.length > 4) ||
    ontologyGroups.some((group) => group.items.length > 4) ||
    highlightedTissues.length > 6 ||
    modelOrganismRows.some((row) => row.details.length > 4);
  const maxTissueTpm = Math.max(...topTissueExpression.map(([, value]) => value), 0);

  const overviewRows = useMemo<DetailRow[]>(
    () =>
      profile
        ? [
            { label: 'hg38 locus', value: hg38Location },
            { label: 'T2T locus', value: t2tLocation },
            { label: 'Cytoband', value: profile.location || '—' },
            {
              label: 'OMIM gene',
              value: profile.omim_gene_id ? (
                <a
                  href={`https://www.omim.org/entry/${encodeURIComponent(profile.omim_gene_id)}`}
                  target="_blank"
                  rel="noreferrer"
                  className="gene-compact-link"
                >
                  {profile.omim_gene_id}
                </a>
              ) : (
                '—'
              ),
            },
            {
              label: 'Local panels',
              value: profile.panels.length ? (
                <span className="gene-compact-inline-links">
                  {profile.panels.map((panel) => (
                    <Link
                      key={panel.panel_id}
                      to={routePath`/panels/${panel.panel_id}`}
                      className="gene-compact-link"
                    >
                      {panel.name}
                    </Link>
                  ))}
                </span>
              ) : (
                '—'
              ),
            },
            {
              label: 'Vega',
              value: profile.extra.hgnc_identifiers?.vega_id || '—',
            },
            {
              label: 'Canonical transcript',
              value:
                profile.transcripts.find((transcript) => transcript.ensembl_canonical)
                  ?.transcript_id || '—',
            },
            {
              label: 'MANE transcript',
              value:
                profile.transcripts.find((transcript) => transcript.mane_select)?.transcript_id ||
                '—',
            },
            // Rare — 74 transcripts genome-wide — but when a gene has one it is the
            // clinically important alternative, so it belongs beside MANE Select rather
            // than only as a badge further down the page.
            {
              label: 'MANE Plus Clinical',
              value:
                profile.transcripts.find((transcript) => transcript.mane_plus_clinical)
                  ?.transcript_id || '—',
            },
          ]
        : [],
    [hg38Location, profile, t2tLocation],
  );

  const clingenAndAcmgRows = useMemo<DetailRow[]>(
    () =>
      profile
        ? [
            {
              label: 'Gene-disease validity',
              value: formatInteger(curationCounts?.gene_disease_validity),
            },
            {
              label: 'Dosage sensitivity',
              value: formatInteger(curationCounts?.dosage_sensitivity),
            },
            {
              label: 'ACMG secondary finding',
              value: (
                <AcmgSecondaryFindingValue
                  entry={profile.extra.acmg_secondary_finding}
                  status={profile.source_status.acmg_sf}
                />
              ),
            },
          ]
        : [],
    [curationCounts, profile],
  );

  const constraintRows = useMemo<DetailRow[]>(
    () =>
      profile
        ? [
            {
              label: 'DECIPHER %HI',
              value: formatPercent(clingenHaploIndex),
            },
            {
              label: 'gnomAD pLI',
              value: formatNumber(gnomadPli),
            },
            {
              label: 'gnomAD LOEUF',
              value: formatNumber(gnomadLoeuf),
            },
            {
              label: 'Missense z-score',
              value: formatNumber(constraintMetrics?.missense_z),
            },
            { label: 'sHet', value: formatNumber(constraintMetrics?.shet, 3) },
            { label: 'pHaplo', value: formatNumber(constraintMetrics?.phaplo, 3) },
            { label: 'pTriplo', value: formatNumber(constraintMetrics?.ptriplo, 3) },
          ]
        : [],
    [clingenHaploIndex, constraintMetrics, gnomadLoeuf, gnomadPli, profile],
  );

  const transcriptBadgeContext = useMemo<TranscriptAnnotationContext>(
    () => ({ refseqSelect: profile?.extra.refseq_accessions }),
    [profile?.extra.refseq_accessions],
  );

  const orderedTranscripts = useMemo(() => {
    if (!profile) return [];

    return [...profile.transcripts].sort((left, right) => {
      const score = (transcript: GeneTranscriptOut) => {
        // Surface clinically annotated transcripts first (MANE Select, MANE
        // Plus Clinical, RefSeq Select, Ensembl Canonical), then by source.
        const annotated =
          transcriptBadgesFor(transcript, transcriptBadgeContext).length > 0 ? 0 : 1;
        const mane = transcript.mane_select ? 0 : 1;
        const sourceRank = /^ENS/i.test(transcript.transcript_id)
          ? 0
          : /^(NM_|NR_|XM_|XR_)/i.test(transcript.transcript_id)
            ? 1
            : 2;
        return { annotated, mane, sourceRank, transcriptId: transcript.transcript_id };
      };

      const leftScore = score(left);
      const rightScore = score(right);
      return (
        leftScore.annotated - rightScore.annotated ||
        leftScore.mane - rightScore.mane ||
        leftScore.sourceRank - rightScore.sourceRank ||
        leftScore.transcriptId.localeCompare(rightScore.transcriptId)
      );
    });
  }, [profile, transcriptBadgeContext]);

  return {
    clingenFacts,
    aliasSymbols,
    previousSymbols,
    hg38Location,
    t2tLocation,
    omimDiseases,
    dbnsfpAssociations,
    monarchAssociations,
    compactLinks,
    sourceEntries,
    hpoTerms,
    orphanetAssertions,
    genccAssertions,
    clingenDosageAssertions,
    traitAssociations,
    advancedConstraintRows,
    ontologyGroups,
    pathwayGroups,
    tissueExpression,
    highlightedTissues,
    topTissueExpression,
    modelOrganismRows,
    diseaseEvidenceCanExpand,
    functionContextCanExpand,
    maxTissueTpm,
    overviewRows,
    clingenAndAcmgRows,
    constraintRows,
    transcriptBadgeContext,
    orderedTranscripts,
  };
};
