import { useState } from 'react';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { AutoWriteConfirmModal } from '@/components/chat/ExecutionPermissionSelect';
import { AppSegments } from '@/components/ui/AppSegments';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

/** Model Radix restoring focus to the auto-write tab after a cancelled confirmation. */
function PermissionFixture() {
  const [opened, setOpened] = useState(false);
  return (
    <UiLanguageProvider language="en">
      <AppSegments
        value="confirm_write"
        activationMode="manual"
        onChange={(value) => setOpened(value === 'auto_write')}
        data={[
          { value: 'confirm_write', label: 'Confirm writes' },
          { value: 'auto_write', label: 'Automatic writes' },
        ]}
      />
      <AutoWriteConfirmModal
        opened={opened}
        onClose={() => setOpened(false)}
        onConfirm={() => {
          throw new Error('Cancel must not grant writes');
        }}
      />
    </UiLanguageProvider>
  );
}

it('closes the confirmation and keeps the original permission when focus returns to automatic writes', async () => {
  render(<PermissionFixture />);
  const trigger = screen.getByRole('tab', { name: 'Automatic writes' });
  trigger.focus();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  fireEvent.mouseDown(trigger, { button: 0 });
  expect(await screen.findByRole('dialog', { name: 'Enable automatic writes' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(trigger).toHaveFocus();
  expect(screen.getByRole('tab', { name: 'Confirm writes' })).toHaveAttribute(
    'aria-selected',
    'true'
  );
});
