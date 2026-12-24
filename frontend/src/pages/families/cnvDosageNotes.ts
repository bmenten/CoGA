// What the CNV classification dialog states beside section 2: what ClinGen's dosage curation holds of
// the SV without marking a row, and what CoGA could not read. Silence there would read as nothing
// known. The signed view states the same beside what marked a row (`cnvDosageStatements`).

import type { CnvDosageOut } from '../../lib/apiSchema.generated';
import {
  cnvBenignFact,
  cnvGenesWithoutRow,
  cnvRegionEstablished,
  cnvRegionFact,
  suggestDosage,
  type CnvKind,
} from '../../lib/cnvAcmg';
import { plural } from '../../lib/countOf';
import { joinWithAnd } from '../../lib/format';
import { describeCnvKnowledgebase } from './signedReferenceWording';

/** What the regions and the genes were read from, by release and load date. */
const dosageSources = ({ knowledgebase, dosage_releases: releases }: CnvDosageOut): string[] => [
  ...(knowledgebase ? [`clinical CNV knowledgebase ${describeCnvKnowledgebase(knowledgebase)}`] : []),
  ...(releases.length
    ? [`ClinGen dosage file ${joinWithAnd(releases.map(({ release }) => release ?? 'of no stated release'))}`]
    : []),
];

const hitsEstablished = ({ change, regions, genes }: CnvDosageOut): boolean =>
  Boolean(regions?.some(cnvRegionEstablished) || genes?.some(({ established }) => established.includes(change)));

/** "No region or gene ClinGen scores 3 for a loss overlaps this SV (…).", with what was read; null
 * where one does, and where neither could be read. Where part of it could not be read — a gene
 * ClinGen's file was not read for, a region whose records disagree — the sentence claims no more
 * than CoGA read, and the statements below it say what that was. */
const nothingEstablished = (dosage: CnvDosageOut): string | null => {
  const { change, regions, genes, genes_not_read: notRead } = dosage;
  const read = [regions ? 'region' : null, genes ? 'gene' : null].filter((what) => what !== null);
  if (hitsEstablished(dosage) || !read.length) return null;
  const partly = notRead > 0 || Boolean(regions?.some(({ disputed }) => disputed));
  const sources = dosageSources(dosage).join('; ');
  return `${partly ? 'Of what CoGA could read, no' : 'No'} ${read.join(' or ')} ClinGen scores 3 for a ${change} overlaps this SV${
    sources ? ` (${sources})` : ''
  }.`;
};

/** The statements for the SV scored as `kind`, in the order they are read. */
export const cnvDosageNotes = (dosage: CnvDosageOut | null, kind: CnvKind): string[] => {
  if (!dosage) return ['CoGA reads neither a loss nor a gain of copies from this SV: it suggests nothing in this section.'];
  const { change, regions, genes, genes_not_read: notRead, benign } = dosage;
  if (kind !== change) {
    return [`CoGA reads this SV as a ${change}: it suggests nothing in this section for a ${kind}.`];
  }
  return [
    nothingEstablished(dosage),
    regions ? null : 'No clinical CNV knowledgebase for this assembly: no region could be matched.',
    genes ? null : 'The genes this SV overlaps could not be read: no gene could be matched.',
    notRead ? `ClinGen's dosage curation was not read for ${plural(notRead, 'gene')} this SV overlaps.` : null,
    ...(regions ?? [])
      .filter((region) => !cnvRegionEstablished(region))
      .map((region) => `${cnvRegionFact(region, change)}. Without score 3 the region suggests no criterion.`),
    ...cnvGenesWithoutRow(dosage).map((fact) => `${fact}. No criterion reads that.`),
    benign?.withheld.length ? `${cnvBenignFact(benign, change)}.` : null,
  ].filter((note): note is string => note !== null);
};

/** Everything the frozen dosage facts say, as the dialog worded them, and what they were read from,
 * which the statement that nothing was found names itself. */
export const cnvDosageStatements = (dosage: CnvDosageOut): string[] => {
  const facts: string[] = [];
  suggestDosage(dosage, (_code, fact) => facts.push(fact));
  const sources = hitsEstablished(dosage) ? dosageSources(dosage) : [];
  return [
    ...facts,
    ...cnvDosageNotes(dosage, dosage.change),
    ...(sources.length ? [`Read from ${sources.join('; ')}.`] : []),
  ];
};
