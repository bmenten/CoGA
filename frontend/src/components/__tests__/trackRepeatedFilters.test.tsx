import { render, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { InternalAxiosRequestConfig } from 'axios';
import { afterEach, beforeEach, expect, test } from 'vitest';
import api from '../../lib/api';
import { trackFilterPairs, trackFiltersFromParams } from '../../lib/trackQuery';
import SmallVariantTrack from '../visualizations/SmallVariantTrack';
import VariantTrack from '../visualizations/VariantTrack';

// A list URL with two values of each repeated kind: what the list endpoint reads as it stands.
const LIST_SEARCH =
  'review_tag=a&review_tag=b&classification=P&classification=LP&region_flag=x&region_flag=y&type=DEL';

const requested: string[] = [];
const originalAdapter = api.defaults.adapter;

beforeEach(() => {
  requested.length = 0;
  api.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    requested.push(api.getUri(config));
    return { data: { variants: [], total: 0 }, status: 200, statusText: 'OK', headers: {}, config };
  };
});
afterEach(() => {
  api.defaults.adapter = originalAdapter;
});

const filterPairs = (query: string, skip: string[]) =>
  [...new URLSearchParams(query).entries()]
    .filter(([key]) => !skip.includes(key))
    .map(([key, value]) => `${key}=${value}`)
    .sort();

const renderTrack = (track: React.ReactElement) =>
  render(<QueryClientProvider client={new QueryClient()}>{track}</QueryClientProvider>);

const filters = trackFiltersFromParams(new URLSearchParams(LIST_SEARCH));
const listPairs = filterPairs(LIST_SEARCH, []);

test('the filters keep every value of a repeated key', () => {
  expect(filters.review_tag).toEqual(['a', 'b']);
  expect(filters.type).toBe('DEL');
  expect(trackFilterPairs(filters).map(([k, v]) => `${k}=${v}`).sort()).toEqual(listPairs);
});

test('the SV track asks with every repeated value, as the list does', async () => {
  renderTrack(
    <VariantTrack familyId="F1" sampleId="S1" chrom="1" regionStart={0} regionEnd={100} width={100} height={80} filters={filters} />,
  );
  await waitFor(() => expect(requested).toHaveLength(1));
  const query = requested[0].split('?')[1];
  expect(filterPairs(query, ['chr', 'start', 'end', 'overlap', 'page_size', 'track_mode', 'sample'])).toEqual(listPairs);
});

test('the small-variant track asks with every repeated value, as the list does', async () => {
  renderTrack(
    <SmallVariantTrack familyId="F1" sampleId="S1" chrom="1" regionStart={0} regionEnd={100} width={100} height={20} filters={filters} />,
  );
  await waitFor(() => expect(requested.some((url) => url.includes('/small-variants'))).toBe(true));
  const query = requested.find((url) => url.includes('/small-variants'))!.split('?')[1];
  const own = ['chr', 'start', 'end', 'overlap', 'page_size', 'track_mode', 'track_result_limit', 'salient_only', 'sample_filter'];
  expect(filterPairs(query, own)).toEqual(listPairs);
});
