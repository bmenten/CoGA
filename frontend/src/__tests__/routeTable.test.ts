import { readFileSync } from 'node:fs';
import path from 'node:path';

import { describe, expect, it } from 'vitest';

// The route table is `src/index.tsx`, which boots the app and cannot be imported. A page answers
// on one route: a second path to the same element would be a second URL to bookmark, link and
// audit as a page view.
const text = readFileSync(path.resolve(process.cwd(), 'src/index.tsx'), 'utf8');
const ROUTE = /path="([^"]+)"\s+element=\{routeElement\(<(\w+)[\s/]/g;

describe('the route table', () => {
  const routes = [...text.matchAll(ROUTE)].map((m) => ({ path: m[1], page: m[2] }));

  it('reads the routes', () => {
    expect(routes.length).toBeGreaterThan(40);
  });

  it('answers each page on one route', () => {
    const byPage = new Map<string, string[]>();
    for (const { path: route, page } of routes) byPage.set(page, [...(byPage.get(page) ?? []), route]);
    // `/report-codes` and `/report-codes/:code` are one page with an optional code, and the
    // login page takes a prop for the emergency route.
    const allowed = new Set(['ReportCodeLookupPage', 'LoginPage']);
    const doubled = [...byPage].filter(([page, paths]) => paths.length > 1 && !allowed.has(page));
    expect(doubled).toEqual([]);
  });
});
