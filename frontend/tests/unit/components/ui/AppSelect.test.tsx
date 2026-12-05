import { useState } from 'react';
import { fireEvent, screen } from '@testing-library/react';
import { AppSelect } from '@/components/ui/AppSelect';
import { render } from '@/tests/helpers';

describe('clearable selection', () => {
  it.each([false, true])('returns a grouped chat to ungrouped (searchable=%s)', (searchable) => {
    function Form() {
      const [value, setValue] = useState<string | null>('research');
      return (
        <AppSelect
          label="所属分组"
          placeholder="未分组"
          data={[{ value: 'research', label: '产品研发' }]}
          value={value}
          onChange={setValue}
          searchable={searchable}
          clearable
        />
      );
    }
    render(<Form />);
    fireEvent.click(screen.getByRole('button', { name: '清除所属分组' }));
    expect(screen.getByRole('combobox', { name: '所属分组' })).toHaveTextContent('未分组');
    expect(screen.queryByRole('button', { name: '清除所属分组' })).not.toBeInTheDocument();
  });

  it.each(['disabled', 'readOnly'] as const)('preserves %s selections', (restriction) => {
    const change = jest.fn();
    render(
      <AppSelect
        label="所属分组"
        data={[{ value: 'research', label: '产品研发' }]}
        value="research"
        onChange={change}
        clearable
        {...{ [restriction]: true }}
      />
    );
    const clear = screen.getByRole('button', { name: '清除所属分组' });
    expect(clear).toBeDisabled();
    fireEvent.click(clear);
    expect(change).not.toHaveBeenCalled();
  });
});
