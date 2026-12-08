import type { ReactNode } from 'react';
import type { ColumnSort } from './variantListSort';

/** A results table's header cell: with a sort control when the column has one (`sort`), plain
 * otherwise. */
export default function SortableHeader({
  sort,
  title,
  className,
  children,
}: {
  sort: ColumnSort | null;
  title?: string;
  className?: string;
  children: ReactNode;
}) {
  const hint = [title, sort?.note].filter(Boolean).join(' ') || undefined;
  if (!sort) {
    return (
      <th className={className} title={hint}>
        {children}
      </th>
    );
  }
  return (
    <th className={['table-sortable', className].filter(Boolean).join(' ')} title={hint} onClick={sort.onSort}>
      {children} {sort.indicator}
    </th>
  );
}
