import type { PackageDocument } from '../pages/dashboard/deliveryCorrectionModel';

// A synthetic PGT package as CoGA keeps it.
export const deliveryPackage: PackageDocument = {
  project: 'PGT',
  analysis_type: 'pgt',
  family: { family_id: 'FAM001', indications: [{ inheritance_model: 'AR' }] },
  members: [
    { sample_id: 'FATHER1', sex: 'male', role: 'father' },
    { sample_id: 'MOTHER', sex: 'female', role: 'mother' },
    {
      sample_id: 'EMB1',
      sex: 'female',
      father: 'FATHER1',
      mother: 'MOTHER',
      role: 'embryo',
      hpo: { present: ['HP:0001250'], absent: [] },
    },
  ],
  datasets: {
    apcad: { per_sample: { EMB1: { file: 'apcad/EMB1.csv' } } },
    qc: { enabled: false, report: 'qc.html' },
  },
  pipeline_used_pedigree: ['apcad'],
};
