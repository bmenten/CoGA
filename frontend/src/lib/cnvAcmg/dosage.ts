// Section 2 of the ClinGen CNV criteria from ClinGen's own dosage curation. The server reads which
// established regions and genes the SV covers or cuts, and which region of unlikely dosage
// sensitivity holds it (`VariantOut.cnv_dosage`, backend/app/services/cnv_dosage.py): the facts frozen
// with the classification. Which row each fact suggests, and in what words, is decided here.

import type {
  CnvBenignRegionsOut,
  CnvDosageGeneOut,
  CnvDosageOut,
  CnvDosageRegionOut,
} from '../apiSchema.generated';
import { formatNumberRuns, knownRegionCoverage } from '../format';
import type { CnvKind } from './types';

/** Marks the criterion `code`: what CoGA read, and what the criterion still asks of the evaluator. */
export type Suggest = (code: string, evidence: string, asks?: string) => void;

// ClinGen's score for sufficient evidence, the only one that establishes a region or gene.
const ESTABLISHED = 3;
// ClinGen's haploinsufficiency score reads for a loss, its triplosensitivity score for a gain.
const SCORE_NAME: Record<CnvKind, string> = { loss: 'HI', gain: 'TS' };

const CHECK_CALL = 'Check the call and its breakpoints before you tick it.';
const PVS1_STRENGTH = 'Set the points by the PVS1 strength.';

interface GeneRow {
  code: string;
  asks?: string;
}

const ONE_END_IN_HI_GENE: GeneRow = {
  code: '2J',
  asks: 'Phenotype highly specific for loss of this gene? Then 2K.',
};
const BOTH_ENDS_IN_HI_GENE: GeneRow = { code: '2I', asks: PVS1_STRENGTH };

// The row a gene suggests: by the SV's change, by what ClinGen scores the gene 3 for, and by the part
// of it the SV takes. A part without a row is stated beside section 2 (`cnvGenesWithoutRow`).
const GENE_ROWS: Record<CnvKind, Record<CnvKind, Partial<Record<CnvDosageGeneOut['part'], GeneRow>>>> = {
  loss: {
    loss: {
      whole: { code: '2A' },
      five_prime: { code: '2C-1', asks: "Only the 5' UTR? Then 2C-2." },
      three_prime: {
        code: '2D-4',
        asks: 'CoGA does not work out whether nonsense-mediated decay is expected.',
      },
      last_exon: {
        code: '2D-3',
        asks: "Pathogenic variants reported in this exon? Then 2D-2. Only the 3' UTR? Then 2D-1.",
      },
      inside: { code: '2E', asks: PVS1_STRENGTH },
    },
    gain: {},
  },
  gain: {
    loss: {
      whole: { code: '2H' },
      five_prime: ONE_END_IN_HI_GENE,
      three_prime: ONE_END_IN_HI_GENE,
      last_exon: ONE_END_IN_HI_GENE,
      inside: BOTH_ENDS_IN_HI_GENE,
      intron: BOTH_ENDS_IN_HI_GENE,
    },
    gain: { whole: { code: '2A' } },
  },
};

const PART_TEXT: Record<CnvDosageGeneOut['part'], (gene: string) => string> = {
  whole: (gene) => `Contains ${gene}`,
  five_prime: (gene) => `Covers the 5' end of ${gene}`,
  three_prime: (gene) => `Covers the 3' end of ${gene}`,
  last_exon: (gene) => `Covers the 3' end of ${gene}, its last exon alone`,
  inside: (gene) => `Both ends lie inside ${gene}`,
  intron: (gene) => `Both ends lie in one intron of ${gene}`,
};

/** "Covers the 5' end of TBX1 (ClinGen HI 3, exons 1–4 of 9)", for what ClinGen scores the gene 3 for
 * (`curation`). */
export const cnvGeneFact = (
  { gene, part, exons, exon_count: count }: CnvDosageGeneOut,
  curation: CnvKind,
): string =>
  PART_TEXT[part](
    `${gene} (ClinGen ${SCORE_NAME[curation]} ${ESTABLISHED}, ${
      exons.length ? `${exons.length === 1 ? 'exon' : 'exons'} ${formatNumberRuns(exons)} of ${count}` : 'no exon'
    })`,
  );

const cnvScoreText = ({ score, disputed }: CnvDosageRegionOut, change: CnvKind): string => {
  if (disputed) return `ClinGen ${SCORE_NAME[change]} scores that disagree`;
  return score === null ? `no ClinGen ${SCORE_NAME[change]} score` : `ClinGen ${SCORE_NAME[change]} ${score}`;
};

// "REGION_A (chr22:18900001-21500000, ClinGen HI 3)", its score for the SV's `change`.
const cnvRegionText = (region: CnvDosageRegionOut, change: CnvKind): string =>
  `${region.label} (chr${region.chr}:${region.start}-${region.end}, ${cnvScoreText(region, change)})`;

/** "Covers 93 % of the region REGION_A (…)": the share is always written, and a region counted as whole
 * though the SV misses an end of it says so. */
export const cnvRegionFact = (region: CnvDosageRegionOut, change: CnvKind): string =>
  `Covers ${region.covered >= 1 ? 'the whole region' : knownRegionCoverage(region.covered)} ${cnvRegionText(region, change)}${
    region.complete && region.covered < 1 ? ', which CoGA counts as the whole region' : ''
  }`;

/** Whether ClinGen establishes the region for the SV's change; the others are only named. */
export const cnvRegionEstablished = ({ score }: CnvDosageRegionOut): boolean => score === ESTABLISHED;

/** The established genes the SV touches in a way no row of section 2 reads, each with what it takes. */
export const cnvGenesWithoutRow = ({ change, genes }: CnvDosageOut): string[] =>
  (genes ?? []).flatMap((gene) =>
    gene.established
      .filter((curation) => !GENE_ROWS[change][curation][gene.part])
      .map((curation) => cnvGeneFact(gene, curation)),
  );

const WITHHELD_TEXT: Record<CnvBenignRegionsOut['withheld'][number], string> = {
  sex_chromosome: 'it lies on a sex chromosome',
  no_copy_left: 'a carrier has no copy left',
  copies_not_known: "a carrier's call does not say whether a copy is left",
  established: 'it hits a gene or region ClinGen scores 3',
  not_read: 'CoGA could not read whether it hits a gene or region ClinGen scores 3',
};

/** The regions of unlikely dosage sensitivity that hold the SV, where its ends lie, and why CoGA
 * suggests no benign criterion all the same. */
export const cnvBenignFact = ({ regions, cuts_gene: cutsGene, withheld }: CnvBenignRegionsOut, change: CnvKind): string =>
  [
    `Lies wholly inside ${regions.map((region) => cnvRegionText(region, change)).join(' and ')}: dosage sensitivity unlikely`,
    `${cutsGene ? 'An' : 'No'} end lies in a protein-coding gene`,
    ...(withheld.length
      ? [`CoGA suggests no benign criterion: ${withheld.map((reason) => WITHHELD_TEXT[reason]).join('; ')}`]
      : []),
  ].join('. ');

/** The row a region ClinGen scores 3 suggests: 2A where the SV covers it whole, or covers enough of it
 * to count as whole, which the evaluator confirms the critical region is inside of; 2B below that. */
const regionRow = ({ complete, covered }: CnvDosageRegionOut): GeneRow => {
  if (!complete) return { code: '2B', asks: 'If the causative gene or critical region is inside, score 2A.' };
  if (covered >= 1) return { code: '2A' };
  return { code: '2A', asks: 'Part of the region is not covered: is the causative gene or critical region inside?' };
};

/**
 * The rows of section 2 for the SV's own change, each once: a row that several regions or genes
 * support names them all in its note, and asks only what each of them asks. Benign only where the
 * server withholds it for no reason (`withheld`). The pLI (2H of a loss) is read only where no
 * established gene or region is hit, which the server decides too (`constrained_genes`).
 */
export const suggestDosage = (dosage: CnvDosageOut, suggest: Suggest): void => {
  const { change, benign, constrained_genes: constrained } = dosage;
  const rows = new Map<string, { facts: string[]; asks?: string }>();
  const add = ({ code, asks }: GeneRow, fact: string) => {
    const row = rows.get(code);
    if (!row) {
      rows.set(code, { facts: [fact], asks });
      return;
    }
    row.facts.push(fact);
    if (row.asks !== asks) row.asks = undefined;
  };
  (dosage.regions ?? [])
    .filter(cnvRegionEstablished)
    .forEach((region) => add(regionRow(region), `${cnvRegionFact(region, change)}.`));
  (dosage.genes ?? []).forEach((gene) => {
    gene.established.forEach((curation) => {
      const row = GENE_ROWS[change][curation][gene.part];
      if (row) add(row, `${cnvGeneFact(gene, curation)}.`);
    });
  });
  rows.forEach(({ facts, asks }, code) => {
    suggest(code, facts.join(' '), asks ? `${asks} ${CHECK_CALL}` : CHECK_CALL);
  });
  if (constrained.length) {
    suggest(
      '2H',
      `Hits an exon of ${constrained.map(({ gene, pli }) => `${gene} (pLI ${pli.toFixed(3)})`).join(', ')}.`,
      'The pLI is one haploinsufficiency predictor: 2H asks for two or more.',
    );
  }
  if (benign && !benign.withheld.length) {
    const fact = `${cnvBenignFact(benign, change)}.`;
    if (change === 'loss') {
      suggest('2F', fact, `${CHECK_CALL} The loss can still uncover a recessive variant on the other copy.`);
    } else {
      suggest(benign.cuts_gene ? '2E' : '2D', fact, CHECK_CALL);
    }
  }
};
