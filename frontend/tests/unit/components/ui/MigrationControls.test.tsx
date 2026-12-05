import { useState } from 'react';
import { fireEvent, screen } from '@testing-library/react';
import { AppActionIcon } from '@/components/ui/AppButton';
import { AppTagsInput } from '@/components/ui/AppMultiSelect';
import { AppSwitch } from '@/components/ui/AppSwitch';
import { render } from '@/tests/helpers';

describe('migrated form behavior', () => {
  it('toolbar actions do not accidentally submit the surrounding editor form', () => {
    const submit = jest.fn((event) => event.preventDefault());
    const action = jest.fn();
    render(
      <form onSubmit={submit}>
        <AppActionIcon aria-label="打开编辑预览" onClick={action}>
          预览
        </AppActionIcon>
      </form>
    );
    fireEvent.click(screen.getByRole('button', { name: '打开编辑预览' }));
    expect(action).toHaveBeenCalledTimes(1);
    expect(submit).not.toHaveBeenCalled();
  });

  it('switches keep the checked boolean contract when toggled repeatedly', () => {
    function Form() {
      const [checked, setChecked] = useState(false);
      return <AppSwitch label="本机计划" checked={checked} onCheckedChange={setChecked} />;
    }
    render(<Form />);
    const toggle = screen.getByRole('switch', { name: '本机计划' });
    fireEvent.click(toggle);
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    expect(toggle).not.toBeChecked();
  });

  it('Chinese IME confirmation does not commit a tag or submit the form', () => {
    const change = jest.fn();
    render(<AppTagsInput label="标签" value={['已有标签']} onChange={change} />);
    const input = screen.getByRole('textbox', { name: '标签' });
    fireEvent.change(input, { target: { value: '调研' } });
    fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
    expect(change).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(change).toHaveBeenCalledWith(['已有标签', '调研']);
  });
});
