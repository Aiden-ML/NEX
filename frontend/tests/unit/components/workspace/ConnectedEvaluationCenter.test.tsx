import { useState } from 'react';
import { fireEvent, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedEvaluationCenter } from '@/components/workspace/ConnectedEvaluationCenter';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/platform/SidebarSlot', () => ({
  SidebarSlot: ({ children }: { children: React.ReactNode }) => <aside>{children}</aside>,
}));
jest.mock('@/components/workspace/ConnectedEvaluation', () => ({
  ConnectedEvaluation: function MockEvaluation({ initialView }: { initialView: string }) {
    const [view, setView] = useState(initialView);
    return (
      <section>
        <h2>{view} panel</h2>
        <button type="button" onClick={() => setView('runs')}>
          模拟执行后查看结果
        </button>
      </section>
    );
  },
}));

it('reopens the selected sidebar destination after internal execution navigation', () => {
  jest
    .mocked(useBackend)
    .mockReturnValue({ session: { role: 'admin' } } as ReturnType<typeof useBackend>);
  render(<ConnectedEvaluationCenter />);
  fireEvent.click(screen.getByRole('button', { name: '数据集与用例' }));
  expect(screen.getByRole('heading', { name: 'datasets panel' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '模拟执行后查看结果' }));
  expect(screen.getByRole('heading', { name: 'runs panel' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '数据集与用例' }));
  expect(screen.getByRole('heading', { name: 'datasets panel' })).toBeVisible();
});
