import React from 'react';
import { useParams } from 'react-router';

import { useFamilyRecord } from '../../lib/useFamilyRecord';
import FamilyCopyNumberSegmentsPage from './FamilyCopyNumberSegmentsPage';
import FamilyStructuralVariantsPage from './FamilyStructuralVariantsPage';
import { isPgt } from './copyNumberSegments';

/**
 * A family's structural-variant page: a PGT's lists its samples' QDNAseq segments, as its pipeline
 * calls no SV (`FamilyCopyNumberSegmentsPage`); every other family's is the SV workbench. Until the
 * record is in, the workbench stands, with its own page state for the record's load or failure: a
 * state of this route's own would unmount the page whose mount reads the record again.
 */
const FamilyStructuralVariantsRoute: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const { data: family } = useFamilyRecord(familyId);
  return family && isPgt(family.metadata) ? <FamilyCopyNumberSegmentsPage /> : <FamilyStructuralVariantsPage />;
};

export default FamilyStructuralVariantsRoute;
