import { fireEvent, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import FamilyNiptReportPage from '../FamilyNiptReportPage';
import FamilyReportPage from '../FamilyReportPage';
import { SIGN_OUT_ROLE_HINT } from '../../../lib/familyAccess';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { NO_REQUESTED_PANELS } from '../../../test/requestedPanel';

// What the live report and the live NIPT report request and print for a fixed synthetic record,
// and what their sign-out posts: the two pages share the sign-out wiring, and this pins the
// requests (in order), the posted bodies, the gating and the rendered text across a change to it.

const apiMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));

vi.mock('../../../lib/api', () => ({
  default: {
    get: (...args: unknown[]) =>
      args[0] === '/version'
        ? Promise.resolve({ data: { version: '0.2.0', git_sha: '0123456789abcdef' } })
        : apiMock.get(...args),
    post: (...args: unknown[]) => apiMock.post(...args),
  },
}));

vi.mock('../../../lib/reference', () => ({
  useProjectSummaries: () => ({ data: [] }),
  useFamilyReference: () => ({
    speciesName: 'Homo sapiens',
    assemblyName: 'GRCh38',
    assemblyVersion: 'p14',
    assemblyValidated: true,
    projectId: undefined,
    isLoading: false,
  }),
  formatResolvedReferenceLabel: ({ assemblyName }: { assemblyName?: string }) => assemblyName || 'Not linked',
}));

const LATEST = {
  version: 2,
  analysis_type: null,
  signed_out_by: 'lab-signer',
  signed_out_at: '2026-10-15T09:00:00Z',
  content_hash: 'hash-v2',
  report_code: '7KQM2X-2-4PHT',
};

const QC_409 = {
  response: {
    status: 409,
    data: {
      detail: {
        gate: 'sample_qc',
        message: 'Sample-integrity QC failed.',
        nipt_failed_checks: [],
        warning_checks: [],
        concerns_changed: false,
        failed_checks: ['Sample PROBAND: possible sample swap.'],
        unverifiable_checks: [],
        concerns_fingerprint: 'a'.repeat(64),
      },
    },
  },
};

const BLANK_SIGN_OUT_BODY = {
  acknowledge_drift: false,
  drift_acknowledgement_reason: undefined,
  acknowledge_qc: false,
  qc_acknowledgement_reason: undefined,
  acknowledge_import_incomplete: false,
  import_incomplete_acknowledgement_reason: undefined,
};

const nipt = (category: number) => ({
  category,
  category_label: 'Paternal',
  maternal_state: 'het',
  fetal_inheritance: 'transmitted',
  expected_vaf: 0.05,
  observed_vaf: 0.05,
  confidence: 0.95,
  flags: [],
  recurrence: {
    other_samples: 0,
    carriers: 0,
    maternal: 0,
    paternal_low_vaf: 0,
    unexplained_low_vaf: 0,
    unexplained_median_vaf: null,
    protection: null,
  },
});

interface Serve {
  family: Record<string, unknown>;
  latest?: typeof LATEST | null;
  changed?: string[];
}

const serve = (familyId: string, { family, latest = null, changed }: Serve, rest: Record<string, unknown>) => {
  apiMock.get.mockReset();
  apiMock.get.mockImplementation((url: string) => {
    if (url === `/families/${familyId}`) {
      return Promise.resolve({ data: { family_id: familyId, requests: [], requested_panels: [], projects: [], ...family } });
    }
    if (url === `/families/${familyId}/report/sign-outs`) {
      return Promise.resolve({
        data: { family_id: familyId, latest, submissions: [], latest_per_analysis: latest ? [latest] : [], signouts: latest ? [latest] : [] },
      });
    }
    if (url === `/families/${familyId}/report/sign-out-check`) {
      return Promise.resolve({
        data: {
          family_id: familyId,
          version: latest?.version ?? null,
          content_hash: latest?.content_hash ?? null,
          matches: !changed,
          changed_sections: changed ?? [],
          not_captured: [],
          checked_at: '2026-10-16T09:00:00Z',
        },
      });
    }
    return Promise.resolve({ data: rest[url.split('?')[0]] ?? {} });
  });
};

// The requests the page made, in the order it made them.
const requests = () =>
  apiMock.get.mock.calls.map(([url, config]) => `${String(url)} ${JSON.stringify((config as { params?: unknown })?.params ?? null)}`);

// The page's text, without the moment it was generated.
const pageText = () => (document.body.textContent ?? '').replace(/Report generated [\d- :]+ UTC/, 'Report generated <time>');

beforeEach(() => {
  apiMock.post.mockReset();
});

describe('live report', () => {
  const FAMILY = {
    members: [
      { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
      { sample_id: 'FATHER', role: 'father', affected: false, sex: 'male' },
    ],
    can_sign_out: true,
  };
  const VARIANT = {
    id: 'v1',
    chr: 'chr1',
    start: 100,
    end: 100,
    type: 'snv',
    ref: 'A',
    alt: 'G',
    gene: 'GENE1',
    gnomad_af_unread: [],
    genotypes: [{ sample: 'PROBAND', gt: '0/1' }],
    review: { variant_id: 'v1', tags: ['report'], tag_metadata: {}, note: 'Synthetic note.' },
  };
  const draw = (extra: Partial<Serve> = {}) =>
    serve('F1', { family: FAMILY, ...extra }, {
      '/families/F1/small-variants': { variants: [VARIANT], total: 1 },
      '/families/F1/hpo': [{ sample_id: 'PROBAND', hpo_id: 'HP:1', label: 'Synthetic term', status: 'present' }],
      '/families/F1/reviewed-variant-changes': [],
      '/families/F1/marked-searches': [],
      '/families/F1/requested-panels': NO_REQUESTED_PANELS,
    });
  const open = async () => {
    renderFamilyRoute('/families/:familyId/report', '/families/F1/report?view=live', <FamilyReportPage />);
    await screen.findByText(/Report generated/);
  };

  it('requests and prints the same for a draft', async () => {
    draw();
    await open();
    await screen.findByText(/Modules & versions/);
    expect(requests()).toMatchSnapshot('requests');
    expect(pageText()).toMatchSnapshot('text');
  });

  it('prints the same beside a signed version that changed', async () => {
    draw({ latest: LATEST, changed: ['reported_variants'] });
    await open();
    await screen.findByText(/Changed since sign-out|changed/i);
    expect(pageText()).toMatchSnapshot('text');
  });

  it('posts the same sign-out and the same acknowledgements', async () => {
    draw();
    const posts: unknown[] = [];
    apiMock.post.mockImplementation((_url: string, body: unknown) => {
      posts.push(body);
      return posts.length === 1 ? Promise.reject(QC_409) : Promise.resolve({ data: { version: 1 } });
    });
    await open();
    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    await screen.findByRole('dialog', { name: /acknowledgement required/i });
    fireEvent.change(screen.getByLabelText(/Reason for signing out/), { target: { value: 'Re-genotyped.' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(apiMock.post.mock.calls.map(([url]) => url)).toEqual([
      '/families/F1/report/sign-out',
      '/families/F1/report/sign-out',
    ]);
    expect(posts[0]).toMatchObject({ ...BLANK_SIGN_OUT_BODY });
    expect(posts[1]).toMatchObject({
      acknowledge_qc: true,
      qc_acknowledgement_reason: 'Re-genotyped.',
      qc_concerns_fingerprint: 'a'.repeat(64),
    });
  });

  it('does not let a user without the sign-out role sign', async () => {
    draw({ family: { ...FAMILY, can_sign_out: false } });
    await open();
    const button = await screen.findByRole('button', { name: /Sign out report/ });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('title', SIGN_OUT_ROLE_HINT);
    fireEvent.click(button);
    expect(apiMock.post).not.toHaveBeenCalled();
  });
});

describe('live NIPT report', () => {
  const FAMILY = {
    members: [{ sample_id: 'CFDNA', role: 'proband', active: true }],
    metadata: { analyses: ['monogenic_nipt'] },
    can_sign_out: true,
  };
  const draw = (extra: Partial<Serve> = {}) =>
    serve('NIPT001', { family: FAMILY, ...extra }, {
      '/families/NIPT001/reviewed-variant-changes?analysis=monogenic_nipt': [],
      '/families/NIPT001/nipt/summary': {
        family_id: 'NIPT001',
        fetal_fraction: {
          ff: 0.12,
          ff_computed: 0.12,
          ci_low: 0.1,
          ci_high: 0.14,
          n_sites: 42,
          method: 'category7_pooled',
          low_confidence: false,
        },
        category_counts: {},
        filter_counts: {},
      },
      '/families/NIPT001/nipt/diagnostic-candidates': {
        family_id: 'NIPT001',
        criteria: { reference: 'synthetic', rare_max_af_dominant: 0.001, rare_max_af_recessive: 0.01, effect_impacts: ['HIGH'], min_spliceai: 0.2, clinvar_max_af: 0.05, cohort_common_min_samples: 3, repeat_min_units: 3 },
        capped: false,
        de_novo: [],
        paternal: [],
        maternal: [],
        recessive_genes: [],
        recessive_variants: [],
      },
      '/families/NIPT001/nipt/variants': {
        variants: [
          { id: 'n1', chr: '1', start: 100, end: 100, type: 'SNV', ref: 'A', alt: 'G', gene: 'GENE1', gnomad_af_unread: [], genotypes: [], nipt: nipt(4) },
        ],
        total: 1,
      },
    });
  const open = async (search = '?panel_id=panel-1') => {
    renderFamilyRoute('/families/:familyId/nipt/report', `/families/NIPT001/nipt/report${search}`, <FamilyNiptReportPage />);
    await screen.findByText(/Report generated/);
  };

  it('requests and prints the same for a draft', async () => {
    draw();
    await open();
    expect(requests()).toMatchSnapshot('requests');
    expect(pageText()).toMatchSnapshot('text');
  });

  it('prints the same beside a signed version that changed', async () => {
    draw({ latest: { ...LATEST, analysis_type: 'monogenic_nipt' as never }, changed: ['nipt'] });
    await open();
    await screen.findByText(/Changed since sign-out/);
    expect(pageText()).toMatchSnapshot('text');
  });

  it('posts the same sign-out and the same acknowledgements', async () => {
    draw();
    const posts: unknown[] = [];
    apiMock.post.mockImplementation((_url: string, body: unknown) => {
      posts.push(body);
      return posts.length === 1 ? Promise.reject(QC_409) : Promise.resolve({ data: { version: 1 } });
    });
    await open();
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out NIPT analysis' }));
    await screen.findByRole('dialog', { name: /acknowledgement required/i });
    fireEvent.change(screen.getByLabelText(/Reason for signing out/), { target: { value: 'Re-genotyped.' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(apiMock.post.mock.calls.map(([url]) => url)).toEqual([
      '/families/NIPT001/report/sign-out',
      '/families/NIPT001/report/sign-out',
    ]);
    expect(posts[0]).toMatchObject({ ...BLANK_SIGN_OUT_BODY, analysis_type: undefined });
    expect(posts[1]).toMatchObject({
      acknowledge_qc: true,
      qc_acknowledgement_reason: 'Re-genotyped.',
      qc_concerns_fingerprint: 'a'.repeat(64),
    });
  });

  it('does not let a user without the sign-out role sign', async () => {
    draw({ family: { ...FAMILY, can_sign_out: false } });
    await open();
    const button = await screen.findByRole('button', { name: 'Sign out NIPT analysis' });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('title', SIGN_OUT_ROLE_HINT);
    fireEvent.click(button);
    expect(apiMock.post).not.toHaveBeenCalled();
  });
});
