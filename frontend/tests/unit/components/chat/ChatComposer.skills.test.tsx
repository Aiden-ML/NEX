import { fireEvent, screen } from '@testing-library/react';
import { ChatComposer } from '@/components/chat/ChatComposer';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/PlatformProvider', () => ({
  usePlatform: () => ({ state: createPreviewState(), update: jest.fn() }),
}));
jest.mock('@/lib/local-space', () => ({ useLocalSpace: () => ({ entries: [] }) }));

it.each(['zh-CN', 'en'])(
  'preserves custom skill names and protocol values in %s',
  async (language) => {
    const change = jest.fn();
    render(
      <UiLanguageProvider language={language}>
        <ChatComposer
          input=""
          references={[]}
          onDraftChange={change}
          onSend={jest.fn()}
          models={[]}
          modelConnectionId={null}
          onModelChange={jest.fn()}
          connected={{
            model: 'configured',
            canSend: true,
            sending: false,
            attachments: [],
            skills: [
              { id: 'skill-test', name: '中文核对技能', description: 'Check expense evidence' },
            ],
            stageFiles: () => [],
            searchDocuments: async () => ({ items: [], next: null }),
          }}
        />
      </UiLanguageProvider>
    );
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: '/', selectionStart: 1, selectionEnd: 1 },
    });
    fireEvent.click(await screen.findByRole('option', { name: /中文核对技能/ }));
    expect(change).toHaveBeenLastCalledWith('', [
      expect.objectContaining({ id: 'skill-test', kind: 'Skill' }),
    ]);
    expect(screen.queryByText('行业研报深度撰写')).not.toBeInTheDocument();
  }
);
