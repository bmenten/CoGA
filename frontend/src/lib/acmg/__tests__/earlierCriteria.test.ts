import { describe, expect, it } from 'vitest';

import { earlierClassification } from '../../../test/earlierClassifications';
import { buildInitialSelections, earlierCriteriaOf, offerEarlierCriteria, type AcmgSelection } from '..';

const criterion = (code: string, strength: string, evidence: string | null = null) => ({
  code,
  strength,
  evidence,
  accepted: true,
  auto_suggested: false,
});

describe('earlierCriteriaOf', () => {
  it('takes the criteria about the variant that an analyst judges, as the newest review applied them', () => {
    const newest = earlierClassification({
      family_id: 'FAM2',
      criteria: [{ ...criterion('PS3', 'moderate', 'Assay.'), note: 'Reduced current.', pmids: ['12345678'] }],
    });
    const older = earlierClassification({
      family_id: 'FAM3',
      criteria: [
        criterion('PS3', 'strong', 'Older assay.'),
        criterion('PM1', 'moderate'),
        // The family's (de novo, in trans, segregation, phenotype) and those read from the data.
        ...['PS2', 'PM3', 'PM6', 'PP1', 'PP4', 'BS4', 'BP2', 'BP5'].map((code) => criterion(code, 'supporting')),
        ...['PVS1', 'PM2', 'PP3', 'BS1', 'BP4', 'BP7'].map((code) => criterion(code, 'supporting')),
      ],
    });

    expect(earlierCriteriaOf([newest, older])).toEqual({
      PS3: {
        review: newest,
        strength: 'moderate',
        evidence: 'Assay.',
        note: 'Reduced current.',
        pmids: ['12345678'],
      },
      PM1: { review: older, strength: 'moderate', evidence: undefined },
    });
  });
});

describe('offerEarlierCriteria', () => {
  const earlier = earlierCriteriaOf([
    earlierClassification({
      criteria: [
        { ...criterion('PS3', 'moderate', 'Assay.'), note: 'Reduced current.', pmids: ['12345678'] },
        criterion('PM1', 'strong'),
        criterion('PM5', 'supporting'),
      ],
    }),
  ]);
  const offered = (selections: AcmgSelection[], saved: AcmgSelection[] = []) =>
    Object.fromEntries(offerEarlierCriteria(selections, earlier, saved).map((s) => [s.code, s]));

  it('offers each unchecked, at the strength, with the evidence and on the sources it was applied', () => {
    const initial = buildInitialSelections([
      { code: 'PM2', strength: 'supporting', evidence: 'Rare.', disposition: 'applies' },
      { code: 'PM1', strength: 'moderate', evidence: 'In a domain.', disposition: 'consider' },
    ]);
    const selections = offered(initial);

    expect(selections.PM2.accepted).toBe(true);
    expect(selections.PS3).toEqual({
      code: 'PS3',
      accepted: false,
      strength: 'moderate',
      evidence: 'Assay.',
      note: 'Reduced current.',
      pmids: ['12345678'],
      autoSuggested: false,
    });
    // A criterion CoGA only suggests keeps its suggestion, and its evidence where theirs has none.
    expect(selections.PM1).toMatchObject({
      accepted: false,
      strength: 'strong',
      evidence: 'In a domain.',
      autoSuggested: true,
    });
  });

  it('leaves what the review decided, and what the data rule out, as it is', () => {
    const saved: AcmgSelection[] = [{ code: 'PS3', accepted: true, strength: 'strong', autoSuggested: false }];
    const initial = buildInitialSelections(
      [
        { code: 'PM1', strength: 'moderate', evidence: 'No missense.', disposition: 'not_applicable' },
        { code: 'PM5', strength: 'moderate', evidence: 'Benign there.', disposition: 'contraindicated' },
      ],
      saved,
    );
    const selections = offered(initial, saved);

    expect(selections.PS3).toMatchObject({ accepted: true, strength: 'strong' });
    expect(selections.PM1).toMatchObject({ notApplicable: true, evidence: 'No missense.' });
    expect(selections.PM5).toMatchObject({ contraindicated: true, evidence: 'Benign there.' });
  });
});
