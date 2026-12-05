import { fireEvent, screen } from '@testing-library/react';
import { SignInPage } from '@/components/platform/SignInPage';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/SignInRobot', () => ({ SignInRobot: () => null }));

describe('pre-authentication interface language', () => {
  it('switches between English and Chinese while preserving the sign-in draft and payload', () => {
    const onSignIn = jest.fn().mockResolvedValue(undefined);
    render(
      <SignInPage
        canSignIn
        isSubmitting={false}
        error=""
        onClearError={jest.fn()}
        onSignIn={onSignIn}
        onRetry={jest.fn()}
      />
    );
    const organization = screen.getByRole('textbox', { name: '组织代码' });
    fireEvent.change(organization, { target: { value: 'nex-team' } });
    fireEvent.change(screen.getByRole('textbox', { name: '账号' }), {
      target: { value: 'employee' },
    });
    fireEvent.change(screen.getByLabelText(/^密码/), { target: { value: 'A-private-password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Language / 语言' }));
    expect(screen.getByRole('heading', { name: 'Sign in to workspace' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Organization code' })).toBe(organization);
    expect(organization).toHaveValue('nex-team');
    expect(screen.getByLabelText(/^Password/)).toHaveValue('A-private-password');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(onSignIn).toHaveBeenCalledWith({
      action: 'login',
      organization: 'nex-team',
      username: 'employee',
      password: 'A-private-password',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Language / 语言' }));
    expect(screen.getByRole('heading', { name: '登录工作台' })).toBeInTheDocument();
    expect(organization).toHaveValue('nex-team');
  });

  it('localizes registration and credential forms without changing the selected mode', () => {
    render(
      <SignInPage
        canSignIn
        isSubmitting={false}
        error=""
        onClearError={jest.fn()}
        onSignIn={jest.fn().mockResolvedValue(undefined)}
        onRetry={jest.fn()}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: '注册组织' }));
    const organizationName = screen.getByRole('textbox', { name: '组织名称' });
    fireEvent.change(organizationName, { target: { value: '中文组织名' } });
    fireEvent.click(screen.getByRole('button', { name: 'Language / 语言' }));
    expect(screen.getByRole('heading', { name: 'Create organization' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Organization name' })).toBe(organizationName);
    expect(organizationName).toHaveValue('中文组织名');
    fireEvent.click(screen.getByRole('button', { name: 'Return to account sign-in' }));
    fireEvent.click(screen.getByRole('button', { name: 'Use deployment credential' }));
    const token = screen.getByLabelText(/^Platform access credential/);
    fireEvent.change(token, { target: { value: 'test-credential' } });
    fireEvent.click(screen.getByRole('button', { name: 'Language / 语言' }));
    expect(screen.getByRole('heading', { name: '凭据登录' })).toBeInTheDocument();
    expect(screen.getByLabelText(/^平台访问凭据/)).toBe(token);
    expect(token).toHaveValue('test-credential');
  });
});
