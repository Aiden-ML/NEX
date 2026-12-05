import { Welcome } from '@/components/Welcome/Welcome';
import { render, screen } from '@/tests/helpers';

describe('Welcome component', () => {
  it('opens the fixed new-conversation entry', () => {
    render(<Welcome />);
    expect(screen.getByText('欢迎使用 NEX')).toBeVisible();
    expect(screen.getByRole('link', { name: '开始对话' })).toHaveAttribute('href', '/');
  });
});
