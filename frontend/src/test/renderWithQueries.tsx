import { QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import { useState, type ReactElement, type ReactNode } from 'react';

import { createTestQueryClient } from './createTestQueryClient';

function Queries({ children }: { children: ReactNode }) {
  const [client] = useState(createTestQueryClient);
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** Renders a component that reads the API through its own query cache, kept over a rerender. */
export const renderWithQueries = (ui: ReactElement) => render(ui, { wrapper: Queries });
