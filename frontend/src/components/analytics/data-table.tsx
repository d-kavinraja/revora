'use client';

import { type ReactNode } from 'react';

export interface DataTableColumn<T> {
  key: string;
  label: string;
  numeric?: boolean;
  headerClassName?: string;
  cellClassName?: string;
  render: (row: T) => ReactNode;
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  caption,
  empty = 'No rows for this window.',
  minWidth = 560,
  stickyHeader = true,
  maxHeightClass,
}: {
  columns: ReadonlyArray<DataTableColumn<T>>;
  rows: ReadonlyArray<T>;
  rowKey: (row: T) => string;
  caption: string;
  empty?: string;
  minWidth?: number;
  stickyHeader?: boolean;
  maxHeightClass?: string;
}) {
  return (
    <div className={`overflow-x-auto ${maxHeightClass ?? ''}`}>
      <table className="w-full border-collapse text-sm" style={{ minWidth }}>
        <caption className="sr-only">{caption}</caption>
        <thead className={stickyHeader ? 'sticky top-0 z-10 bg-surface-1' : undefined}>
          <tr>
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={`whitespace-nowrap border-b border-border px-3 py-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground ${
                  column.numeric ? 'text-right' : 'text-left'
                } ${column.headerClassName ?? ''}`}
              >
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td
                colSpan={columns.length}
                className="px-3 py-6 text-center text-sm text-muted-foreground"
              >
                {empty}
              </td>
            </tr>
          ) : (
            rows.map((row) => (
              <tr key={rowKey(row)} className="border-b border-border/50 last:border-0 hover:bg-surface-2/40">
                {columns.map((column) => (
                  <td
                    key={column.key}
                    className={`px-3 py-2 align-middle ${
                      column.numeric ? 'text-right tabular-nums' : 'text-left'
                    } ${column.cellClassName ?? ''}`}
                  >
                    {column.render(row)}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}