'use client';

import { useMemo, type HTMLAttributes, type MouseEvent, type ReactNode } from 'react';
import { getCoreRowModel, useReactTable, type ColumnDef } from '@tanstack/react-table';
import { useUiText } from '@/lib/ui-text';
import { cn } from '@/lib/utils';
import { Checkbox } from './checkbox';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './table';

type Column<T> = {
  accessor: string;
  title?: ReactNode;
  width?: number | string;
  render?: (record: T, index: number) => ReactNode;
  visibleMediaQuery?: string;
  textAlign?: 'left' | 'right' | 'center';
};
type RowAction<T> = { record: T; index: number; event: MouseEvent<HTMLTableRowElement> };
type Props<T> = {
  records: T[];
  columns: Column<T>[];
  minHeight?: number;
  noRecordsText?: string;
  highlightOnHover?: boolean;
  verticalSpacing?: string;
  rowClassName?: string;
  onRowClick?: (row: RowAction<T>) => void;
  onRowDoubleClick?: (row: RowAction<T>) => void;
  customRowAttributes?: (record: T, index: number) => HTMLAttributes<HTMLTableRowElement>;
  selectedRecords?: T[];
  onSelectedRecordsChange?: (records: T[]) => void;
  allRecordsSelectionCheckboxProps?: { 'aria-label': string };
  getRecordSelectionCheckboxProps?: (record: T) => { 'aria-label': string };
};

/** Shadcn table + TanStack row model retain selection, accessible row actions and file drag/drop. */
export function DataTable<T extends { id: string }>({
  records,
  columns,
  minHeight,
  noRecordsText = '暂无记录',
  highlightOnHover,
  verticalSpacing,
  rowClassName,
  onRowClick,
  onRowDoubleClick,
  customRowAttributes,
  selectedRecords,
  onSelectedRecordsChange,
  allRecordsSelectionCheckboxProps,
  getRecordSelectionCheckboxProps,
}: Props<T>) {
  const t = useUiText();
  const definitions = useMemo<ColumnDef<T>[]>(
    () =>
      columns.map((column) => ({
        id: column.accessor,
        accessorFn: (record) => (record as Record<string, unknown>)[column.accessor],
      })),
    [columns]
  );
  const table = useReactTable({
    data: records,
    columns: definitions,
    getCoreRowModel: getCoreRowModel(),
    getRowId: (record) => record.id,
  });
  const selected = new Set(selectedRecords?.map((record) => record.id));
  const allSelected = records.length > 0 && records.every((record) => selected.has(record.id));
  const someSelected = records.some((record) => selected.has(record.id));
  const cellStyle = (column: Column<T>) => ({ width: column.width, textAlign: column.textAlign });
  return (
    <div
      className="nex-data-table"
      style={{ minHeight }}
      data-spacing={verticalSpacing}
      data-interactive={!!onRowClick}
    >
      <Table>
        <TableHeader>
          {table.getHeaderGroups().map((group) => (
            <TableRow key={group.id}>
              {onSelectedRecordsChange && (
                <TableHead key="selection" className="nex-table-selection">
                  <Checkbox
                    {...allRecordsSelectionCheckboxProps}
                    aria-label={
                      allRecordsSelectionCheckboxProps?.['aria-label'] ?? t('选择全部记录')
                    }
                    checked={allSelected ? true : someSelected ? 'indeterminate' : false}
                    onCheckedChange={(checked) => {
                      const visible = new Set(records.map((record) => record.id));
                      onSelectedRecordsChange(
                        checked
                          ? [
                              ...(selectedRecords ?? []).filter(
                                (record) => !visible.has(record.id)
                              ),
                              ...records,
                            ]
                          : (selectedRecords ?? []).filter((record) => !visible.has(record.id))
                      );
                    }}
                  />
                </TableHead>
              )}
              {group.headers.map((header, index) => (
                <TableHead
                  key={header.id}
                  style={cellStyle(columns[index])}
                  data-min-width={columns[index].visibleMediaQuery?.match(/\d+/)?.[0]}
                >
                  {columns[index].title ?? columns[index].accessor}
                </TableHead>
              ))}
            </TableRow>
          ))}
        </TableHeader>
        <TableBody>
          {table.getRowModel().rows.length ? (
            table.getRowModel().rows.map((row) => {
              const attrs = customRowAttributes?.(row.original, row.index);
              return (
                <TableRow
                  {...attrs}
                  key={row.id}
                  data-hover={highlightOnHover}
                  data-state={selected.has(row.id) ? 'selected' : undefined}
                  className={cn(rowClassName, attrs?.className)}
                  onClick={(event) => {
                    attrs?.onClick?.(event);
                    if (
                      !(event.target as HTMLElement).closest('button,a,input,[role="checkbox"]')
                    ) {
                      onRowClick?.({ record: row.original, index: row.index, event });
                    }
                  }}
                  onDoubleClick={(event) => {
                    attrs?.onDoubleClick?.(event);
                    if (
                      !(event.target as HTMLElement).closest('button,a,input,[role="checkbox"]')
                    ) {
                      onRowDoubleClick?.({ record: row.original, index: row.index, event });
                    }
                  }}
                >
                  {onSelectedRecordsChange && (
                    <TableCell key="selection" className="nex-table-selection">
                      <Checkbox
                        aria-label={
                          getRecordSelectionCheckboxProps?.(row.original)['aria-label'] ??
                          t('选择记录 {id}', { id: row.id })
                        }
                        checked={selected.has(row.id)}
                        onCheckedChange={(checked) =>
                          onSelectedRecordsChange(
                            checked
                              ? [...(selectedRecords ?? []), row.original]
                              : (selectedRecords ?? []).filter((record) => record.id !== row.id)
                          )
                        }
                      />
                    </TableCell>
                  )}
                  {row.getVisibleCells().map((cell, index) => (
                    <TableCell
                      key={cell.id}
                      style={cellStyle(columns[index])}
                      data-min-width={columns[index].visibleMediaQuery?.match(/\d+/)?.[0]}
                    >
                      {columns[index].render
                        ? columns[index].render(row.original, row.index)
                        : String(cell.getValue() ?? '')}
                    </TableCell>
                  ))}
                </TableRow>
              );
            })
          ) : (
            <TableRow>
              <TableCell
                colSpan={columns.length + (onSelectedRecordsChange ? 1 : 0)}
                className="nex-table-empty"
              >
                {t(noRecordsText)}
              </TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
    </div>
  );
}
