import { act, fireEvent, screen } from '@testing-library/react';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { StatusSettings } from '@/components/platform/StatusSettings';
import { AppDatePicker } from '@/components/ui/AppDatePicker';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));

it('renders English presence controls without translating stored presence values or user messages', async () => {
  const state = createPreviewState();
  state.profile.status = '在线';
  state.profile.statusMessage = '中文用户状态，保持原文';
  const update = jest.fn(async (mutator) => {
    Object.assign(state, mutator(state));
    return true;
  });
  jest.mocked(usePlatform).mockReturnValue({ state, update, storageError: false });
  render(
    <UiLanguageProvider language="en">
      <StatusSettings onClose={jest.fn()} />
    </UiLanguageProvider>
  );
  expect(screen.getByRole('dialog', { name: 'Set status' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Custom status' })).toHaveValue(
    '中文用户状态，保持原文'
  );
  fireEvent.click(screen.getByRole('radio', { name: 'Do not disturb' }));
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  });
  expect(state.profile.status).toBe('勿扰');
  expect(state.profile.statusMessage).toBe('中文用户状态，保持原文');
});

it('uses English calendar formatting without changing the stored local date', () => {
  render(
    <UiLanguageProvider language="en">
      <AppDatePicker label="Starts on" value="2026-12-01" onChange={jest.fn()} />
    </UiLanguageProvider>
  );
  expect(screen.getByRole('button', { name: 'Starts on' })).toHaveTextContent('Dec 1, 2026');
  fireEvent.click(screen.getByRole('button', { name: 'Starts on' }));
  expect(screen.getByText('December 2026')).toBeVisible();
});
