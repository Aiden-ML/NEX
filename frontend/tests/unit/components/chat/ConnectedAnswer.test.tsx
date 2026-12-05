import { fireEvent, screen } from '@testing-library/react';
import { ConnectedAnswer } from '@/components/chat/ConnectedAnswer';
import { UiLanguageProvider } from '@/lib/ui-text';
import type { WorkspaceRun } from '@/lib/workspace-api';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/MarkdownPreview', () => ({
  __esModule: true,
  default: ({
    value,
    onInternalLink,
  }: {
    value: string;
    onInternalLink: (href: string) => void;
  }) => (
    <div>
      {value}
      <button type="button" onClick={() => onInternalLink('#source-0')}>
        Inspect inline citation
      </button>
    </div>
  ),
}));

it('opens the actual returned evidence snapshot and never trusts unknown citation IDs or unsafe source URLs', async () => {
  const turn = {
    id: 'fixture',
    status: 'partial',
    result: {
      response: {
        answer: 'Evidence [证据:known] and [证据:invented]',
        evidence: [
          {
            id: 'known',
            title: 'Source snapshot',
            content: '<script>private fixture</script>',
            // URL parsing strips embedded tabs, so the obfuscated script scheme must also be rejected.
            source_url: 'java\tscript:alert(1)',
          },
        ],
      },
      warnings: [],
    },
  } as unknown as WorkspaceRun;
  render(<ConnectedAnswer turn={turn} />);
  expect(await screen.findByText(/invented.*未核验/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Inspect inline citation' }));
  expect(await screen.findByText('<script>private fixture</script>')).toBeVisible();
  expect(screen.queryByRole('link', { name: '打开原始来源' })).not.toBeInTheDocument();
  expect(document.querySelector('script')).toBeNull();
});

it('localizes withheld system output without rendering the unverified model draft', async () => {
  const turn = {
    status: 'partial',
    result: {
      response: {
        answer: '当前未取得可支持回答的资料，无法根据现有证据完成回答。',
        evidence: [],
        trace: [
          {
            tool_name: 'model_generation',
            status: 'partial',
            metadata: {
              publication_code: 'missing_evidence',
              unverified_answer: 'Unsourced claim 999',
            },
          },
        ],
      },
      warnings: [],
    },
  } as unknown as WorkspaceRun;
  render(
    <UiLanguageProvider language="en">
      <ConnectedAnswer turn={turn} />
    </UiLanguageProvider>
  );
  expect(await screen.findByText(/No supporting source material was retrieved/)).toBeVisible();
  expect(screen.queryByText(/Unsourced claim 999/)).not.toBeInTheDocument();
});
