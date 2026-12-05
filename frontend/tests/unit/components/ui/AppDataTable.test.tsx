import { useState } from 'react';
import { fireEvent, screen } from '@testing-library/react';
import { DataTable } from '@/components/ui/AppDataTable';
import { render } from '@/tests/helpers';

const records = [
  { id: 'one', name: '方案.md' },
  { id: 'two', name: '资料' },
];

describe('Shadcn data table behavior', () => {
  it('keeps file cells mounted after selection so a second click can open the same file', () => {
    const open = jest.fn();
    function FileTable() {
      const [selected, setSelected] = useState('');
      return (
        <DataTable
          records={records}
          columns={[
            { accessor: 'name', title: '名称', render: (record) => <span>{record.name}</span> },
          ]}
          customRowAttributes={(record) => ({ 'aria-selected': selected === record.id })}
          onRowClick={({ record }) => setSelected(record.id)}
          onRowDoubleClick={open}
        />
      );
    }
    render(<FileTable />);
    const name = screen.getByText('方案.md');
    fireEvent.click(name);
    expect(screen.getByText('方案.md')).toBe(name);
    fireEvent.doubleClick(name);
    expect(open).toHaveBeenCalledTimes(1);
  });

  it('selects and deselects visible records through the shared checkbox without opening rows', () => {
    const open = jest.fn();
    function Table() {
      const [selected, setSelected] = useState<typeof records>([]);
      return (
        <DataTable
          records={records}
          columns={[{ accessor: 'name', title: '名称' }]}
          selectedRecords={selected}
          onSelectedRecordsChange={setSelected}
          onRowClick={open}
        />
      );
    }
    render(<Table />);
    fireEvent.click(screen.getByRole('checkbox', { name: '选择全部记录' }));
    expect(screen.getAllByRole('checkbox')).toHaveLength(3);
    for (const checkbox of screen.getAllByRole('checkbox')) {
      expect(checkbox).toBeChecked();
    }
    expect(open).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('checkbox', { name: '选择记录 one' }));
    expect(screen.getByRole('checkbox', { name: '选择全部记录' })).toHaveAttribute(
      'aria-checked',
      'mixed'
    );
    fireEvent.click(screen.getByRole('cell', { name: '资料' }));
    expect(open.mock.calls[0][0].record.id).toBe('two');
  });

  it('retains file row drag and keyboard handlers while keeping embedded controls separate', () => {
    const drag = jest.fn();
    const key = jest.fn();
    const open = jest.fn();
    const action = jest.fn();
    render(
      <DataTable
        records={records}
        columns={[
          { accessor: 'name', title: '名称' },
          {
            accessor: 'actions',
            title: '操作',
            render: () => (
              <button type="button" onClick={action}>
                编辑
              </button>
            ),
          },
        ]}
        onRowClick={open}
        customRowAttributes={() => ({
          draggable: true,
          tabIndex: 0,
          onDragStart: drag,
          onKeyDown: key,
        })}
      />
    );
    const row = screen.getByRole('cell', { name: '方案.md' }).closest('tr')!;
    fireEvent.dragStart(row);
    fireEvent.keyDown(row, { key: 'Enter' });
    expect(drag).toHaveBeenCalledTimes(1);
    expect(key).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getAllByRole('button', { name: '编辑' })[0]);
    expect(action).toHaveBeenCalledTimes(1);
    expect(open).not.toHaveBeenCalled();
  });
});
