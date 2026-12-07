import { screen } from '@testing-library/react';
import { expect } from 'vitest';
import type { ProjectSummaryOut } from '../lib/apiSchema.generated';

/**
 * A family's metadata after a package import that partly failed (`import_incomplete`), with
 * another import that began writing the family and has not finished (`import_unfinished`),
 * each as the server writes it (family_package_registration._flag_payload, ImportMark).
 * Every family page warns *Import incomplete* for either.
 */
export const INCOMPLETE_IMPORT_METADATA = {
  import_incomplete: {
    at: '2026-09-12T10:14:00+00:00',
    failed_datasets: ['sv'],
    imported_datasets: ['snv'],
    job_id: 'job-failed',
    failed_jobs: { sv: 'job-failed' },
    failed_analysis_types: { sv: ['unspecified'] },
    failed_scopes: {
      sv: [
        {
          scope: { source: null, samples: null },
          job_id: 'job-failed',
          analysis_type: 'unspecified',
          at: '2026-09-12T10:14:00+00:00',
          imported_datasets: ['snv'],
        },
      ],
    },
  },
  import_unfinished: {
    'job-stopped': {
      job_id: 'job-stopped',
      at: '2026-09-13T08:00:00+00:00',
      analysis_type: 'unspecified',
      datasets: ['coverage'],
      finished_datasets: [],
      scopes: { coverage: { source: null, samples: ['PROBAND'] } },
    },
  },
};

/** A project (from `GET /projects/summaries`) on an assembly outside the validated scope. */
export const offScopeProject = (id: string): ProjectSummaryOut => ({
  id,
  name: 'Research project',
  species_name: 'Homo sapiens',
  assembly_id: 'assembly-37',
  assembly_name: 'GRCh37',
  assembly_version: 'p13',
  assembly_validated: false,
  read_only: false,
});

/**
 * The *Import incomplete* banner, once it shows: it must name both the import that failed
 * and the one that has not finished.
 */
export const findImportIncompleteBanner = async (): Promise<HTMLElement> => {
  const banner = (await screen.findByText('Import incomplete.')).closest<HTMLElement>('[role="alert"]');
  expect(banner).not.toBeNull();
  expect(banner).toHaveTextContent(/A family-package import \(2026-09-12 10:14 UTC\) failed for sv; snv did import\./);
  expect(banner).toHaveTextContent(/import job job-stopped, began writing this family’s data and has not finished/);
  expect(banner).toHaveTextContent(/coverage may be partly written or missing/);
  return banner as HTMLElement;
};

/** The *Not validated for clinical use* banner of a family on {@link offScopeProject}. */
export const findAssemblyScopeBanner = async (): Promise<HTMLElement> => {
  const banner = (await screen.findByText('Not validated for clinical use.')).closest<HTMLElement>(
    '[role="alert"]',
  );
  expect(banner).not.toBeNull();
  expect(banner).toHaveTextContent(/GRCh37 is outside the reference assemblies CoGA is validated on/);
  return banner as HTMLElement;
};

/**
 * One of a family record's `package_source_changes`: the package folder its data came from (that of
 * a package naming no analysis type) changed after its import. Every family page warns *Package
 * folder changed after import*.
 */
export const PACKAGE_SOURCE_CHANGE = {
  analysis_type: 'unspecified',
  delivery_id: 'delivery-1',
  folder: 'F1',
  imported_fingerprint: 'a'.repeat(64),
  kind: 'changed' as const,
  fingerprint: 'b'.repeat(64),
  listed: true,
  added: ['notes/added.txt'],
  removed: [],
  changed: [],
  added_count: 1,
  removed_count: 0,
  changed_count: 0,
  detected_at: '2026-11-11T10:00:00+00:00',
  found_at_sign_out: false,
  archived: null,
};

/** The *Package folder changed after import* banner of a family with {@link PACKAGE_SOURCE_CHANGE}. */
export const findPackageSourceChangedBanner = async (): Promise<HTMLElement> => {
  const banner = (await screen.findByText('Package folder changed after import.')).closest<HTMLElement>(
    '[role="alert"]',
  );
  expect(banner).not.toBeNull();
  expect(banner).toHaveTextContent(/has changed: 1 file added since its import/);
  expect(banner).toHaveTextContent('notes/added.txt');
  return banner as HTMLElement;
};
