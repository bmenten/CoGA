// Which parent each repeat allele of a child fits (backend/app/services/repeat_parental_alleles.py),
// worded once for the repeat page, the report and the signed record. "In neither parent" is never
// "de novo": a parent's allele that was not read looks the same.

import type {
  RepeatAlleleParentOut,
  RepeatExpansionAlleleOut,
  RepeatExpansionSampleCallOut,
} from './apiSchema.generated';
import { joinWithAnd } from './format';

type ComparedAllele = Pick<RepeatExpansionAlleleOut, 'repeat_count' | 'bp_length' | 'status' | 'parents'>;

/** A repeat call with its parental reading: the repeat page's, or the signed record's. */
export type ComparedCall = Pick<RepeatExpansionSampleCallOut, 'sample' | 'parental_fit'> & {
  alleles: ComparedAllele[];
};

const OTHER = { mother: 'father', father: 'mother' } as const;
const PRONOUN = { mother: 'her', father: 'him' } as const;

/** An allele by its count, or by its length where CoGA counts none of its motif: "82", "4,500 bp". */
const alleleSize = ({ repeat_count: count, bp_length: bases }: Pick<ComparedAllele, 'repeat_count' | 'bp_length'>) =>
  count || bases == null ? String(count ?? '?') : `${bases.toLocaleString('en-US')} bp`;

/** "9 and 12"; two equal alleles once. */
const alleleSizes = (alleles: ComparedAllele[]): string => joinWithAnd([...new Set(alleles.map(alleleSize))]);

const showsOneLength = (parent: RepeatAlleleParentOut) => `shows one length (${alleleSize(parent)})`;

/** The parent has the allele, at its own length or at another one an expanded allele can change to. */
const isFound = (parent: RepeatAlleleParentOut) => parent.match === 'fits' || parent.match === 'changed';

/** What a remark leaves open: its hover on a page, a line of its own on a report, which prints. */
const PARENT_NOTE = {
  does_not_fit:
    'Alleles that do not fit the parents: a parent’s long allele that was not read, a new change, a sample ' +
    'mix-up or a wrong pedigree. Check the reads.',
  not_told:
    'A call that shows one length may have missed a second allele, often a long one, so CoGA cannot tell ' +
    'whether the alleles fit the parents. Check the reads.',
  changed:
    'An expanded allele can change length when it is passed on. A difference of one repeat can also be the ' +
    'measurement.',
} as const;

/** What is said of a call's alleles and the parents, and what that leaves open. */
export interface RepeatParentRemark {
  words: string;
  note: string | null;
}

/** The parents an allele may be from, in words; none where it is in neither and both were compared. */
const alleleSources = (parents: RepeatAlleleParentOut[]): string[] => {
  const open = parents.find((parent) => parent.match === 'not_compared');
  const silent = parents.find((parent) => parent.match === 'one_length');
  const found = parents
    .filter(isFound)
    .map((parent) =>
      parent.match === 'fits'
        ? `from the ${parent.role} (${alleleSize(parent)} in ${PRONOUN[parent.role]})`
        : `changed from the ${parent.role}’s ${alleleSize(parent)}`,
    );
  if (found.length) {
    return [
      ...found,
      ...(open ? [`from the ${open.role}, who is not compared`] : []),
      ...(silent ? [`from the ${silent.role}, who ${showsOneLength(silent)}`] : []),
    ];
  }
  if (!open) return [];
  return [
    `not in the ${OTHER[open.role]}${silent ? `, who ${showsOneLength(silent)}` : ''}; the ${open.role} is not compared`,
  ];
};

/** Where each allele from the grey zone on, or changed in length, may be from; alleles from the same parent together. */
const allelesFromParents = (call: ComparedCall): RepeatParentRemark[] => {
  const bySources = new Map<string, { alleles: ComparedAllele[]; sources: string[]; note: string | null }>();
  call.alleles.forEach((allele) => {
    const changed = allele.parents?.some((parent) => parent.match === 'changed');
    const sources = changed || ABNORMAL.includes(allele.status) ? alleleSources(allele.parents ?? []) : [];
    if (sources.length) {
      const key = sources.join();
      const alleles = [...(bySources.get(key)?.alleles ?? []), allele];
      bySources.set(key, { alleles, sources, note: changed ? PARENT_NOTE.changed : null });
    }
  });
  return [...bySources.values()].map(({ alleles, sources, note }) => {
    // Both alleles of a call that fits, and both parents compared: one is from each.
    const oneFromEach =
      alleles.length === call.alleles.length &&
      call.parental_fit?.result === 'fits' &&
      call.parental_fit.compared_with.length === 2;
    return { words: `${alleleSizes(alleles)}: ${sources.join(oneFromEach ? ' and ' : ' or ')}`, note };
  });
};

/** What of a call does not fit the parents, or cannot be told; null where it fits. */
const misfit = (call: ComparedCall): RepeatParentRemark | null => {
  const fit = call.parental_fit;
  if (!fit || fit.result === 'fits') return null;
  const notTold = fit.result === 'not_told';
  const matches = call.alleles.flatMap((allele) => allele.parents ?? []);
  const inNeither = call.alleles.filter((allele) => allele.parents && !allele.parents.some(isFound));
  const without = fit.compared_with.find((role) => !matches.some((parent) => parent.role === role && isFound(parent)));
  const what =
    inNeither.length && fit.compared_with.length === 2
      ? `${alleleSizes(inNeither)}: ${notTold ? 'parent not told' : 'in neither parent'}`
      : notTold
        ? `Allele of the ${without} not told`
        : `No allele fits the ${without}`;
  const silent = fit.compared_with.flatMap((role) => {
    const parent = matches.find((match) => match.role === role && match.match === 'one_length');
    return parent ? [`the ${role} ${showsOneLength(parent)}`] : [];
  });
  // Not told, and no parent shows one length: the child does.
  const why = notTold && !silent.length ? ['one length was read here'] : silent;
  return { words: [what, ...why].join('; '), note: PARENT_NOTE[fit.result] };
};

const ABNORMAL: ComparedAllele['status'][] = ['intermediate', 'premutation', 'pathogenic'];

/**
 * What is said of a call beside its status: where its expanded alleles may be from, and what does
 * not fit the parents. Nothing where all alleles are normal and fit, nor for a call not compared.
 */
export const repeatParentRemarks = (call: ComparedCall): RepeatParentRemark[] => {
  const rest = misfit(call);
  // With one parent to compare, a misfit is of every allele.
  if (rest && call.parental_fit?.compared_with.length === 1) return [rest];
  return [...allelesFromParents(call), ...(rest ? [rest] : [])];
};

/** The notes of some calls' remarks, each once: the report's, which prints. */
export const repeatParentNotes = (remarks: RepeatParentRemark[]): string[] =>
  Object.values(PARENT_NOTE).filter((note) => remarks.some((remark) => remark.note === note));

/** An allele's parent in a word: the column of the allele evidence, and the signed record's. */
export const repeatParentWord = (allele: Pick<ComparedAllele, 'parents'>, fit: ComparedCall['parental_fit']): string => {
  if (!allele.parents || !fit) return '—';
  if (allele.parents.some((parent) => parent.match === 'one_length')) return 'not told';
  if (allele.parents.length === 2) return 'either';
  const [parent] = allele.parents;
  if (!parent) return fit.compared_with.length === 2 ? 'neither' : `not the ${fit.compared_with[0]}`;
  return parent.match === 'not_compared' ? 'not compared' : parent.role;
};

/** A child's repeat file beside the parents' over the loci of the catalogue. */
export interface RepeatParentalFit {
  sample: string;
  /** "76 of 78 loci": where the alleles fit, of those compared; "(mother only)" when the father was compared at none. */
  fits: string;
  /** The loci that do not fit, and those that cannot be told, by name. */
  exceptions: string;
}

/** The fit of each child compared with a parent at any locus, in the order of ``samples``. */
export const repeatParentalFits = (
  loci: { name: string; calls: ComparedCall[] }[],
  samples: string[],
): RepeatParentalFit[] =>
  samples.flatMap((sample) => {
    const compared = loci.flatMap(({ name, calls }) =>
      calls.flatMap((call) => (call.sample === sample && call.parental_fit ? [{ name, ...call.parental_fit }] : [])),
    );
    if (!compared.length) return [];
    const named = (result: 'does_not_fit' | 'not_told') =>
      joinWithAnd(compared.flatMap((locus) => (locus.result === result ? [locus.name] : [])));
    const misfits = named('does_not_fit');
    const untold = named('not_told');
    const parents = new Set(compared.flatMap((locus) => locus.compared_with));
    return [
      {
        sample,
        fits: [
          `${compared.filter((locus) => locus.result === 'fits').length} of ${compared.length} loci`,
          ...(parents.size === 1 ? [`(${[...parents][0]} only)`] : []),
        ].join(' '),
        exceptions:
          [misfits && `No fit: ${misfits}.`, untold && `Not told, as a call shows one length: ${untold}.`]
            .filter(Boolean)
            .join(' ') || 'All fit.',
      },
    ];
  });

/** What the fit is, said beside it. */
export const REPEAT_PARENTAL_FIT_NOTE =
  'A check on the repeat file, not a verdict: short, common alleles often fit unrelated people by chance.';
