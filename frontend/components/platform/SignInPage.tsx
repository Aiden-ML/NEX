'use client';

import { useState, type CSSProperties, type FormEvent } from 'react';
import Image from 'next/image';
import { KeyRound, ShieldCheck, UserRound } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input } from '@/components/ui/AppField';
import { Alert, Loader } from '@/components/ui/AppSurface';
import { accountNamePattern, type SignInRequest } from '@/lib/backend';
import { PRODUCT_NAME } from '@/lib/brand';
import { UiLanguageProvider, useUiLanguage, useUiText } from '@/lib/ui-text';
import { SignInRobot } from './SignInRobot';
import styles from './SignInPage.module.css';

type Props = {
  canSignIn: boolean;
  previewMode?: boolean;
  isSubmitting: boolean;
  error: string;
  onClearError: () => void;
  onSignIn: (payload: SignInRequest) => Promise<void>;
  onEnterPreview?: (role: 'admin' | 'member') => void;
  onRetry: () => void;
};

type AccessMode = 'login' | 'register' | 'token';
const accessCopy = {
  login: {
    title: '登录工作台',
    description: '管理员和组织成员使用同一个登录入口。',
    submit: '登录',
  },
  register: {
    title: '创建组织',
    description: '注册组织，同时创建该组织的首位管理员。',
    submit: '注册并登录',
  },
  token: {
    title: '凭据登录',
    description: '输入部署方发放的平台访问凭据。',
    submit: '连接后端',
  },
};

/** Allow language selection before authentication without storing or changing account preferences. */
export function SignInPage(props: Props) {
  const inheritedLanguage = useUiLanguage();
  const [language, setLanguage] = useState(inheritedLanguage);
  return (
    <UiLanguageProvider language={language}>
      <SignInForm {...props} language={language} onChangeLanguage={setLanguage} />
    </UiLanguageProvider>
  );
}

/** Keep the mounted form and its credential draft while the interface language changes. */
function SignInForm({
  canSignIn,
  previewMode = false,
  isSubmitting,
  error,
  onClearError,
  onSignIn,
  onEnterPreview,
  onRetry,
  language,
  onChangeLanguage,
}: Props & { language: string; onChangeLanguage: (language: string) => void }) {
  const t = useUiText();
  const [cursorLayer, setCursorLayer] = useState<HTMLDivElement | null>(null);
  const [mode, setMode] = useState<AccessMode>('login');
  const copy = accessCopy[mode];

  function changeMode(next: AccessMode) {
    onClearError();
    setMode(next);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const field = (name: string) => String(fields.get(name) ?? '');
    if (mode === 'token') {
      void onSignIn({ token: field('token') });
    } else {
      const account = {
        organization: field('organization'),
        username: field('username'),
        password: field('password'),
      };
      void onSignIn(
        mode === 'register'
          ? { action: mode, organization_name: field('organization_name'), ...account }
          : { action: mode, ...account }
      );
    }
    const credential = form.querySelector<HTMLInputElement>('input[type=password]');
    if (credential) {
      credential.value = '';
    }
  }

  return (
    <main className={`dark ${styles.page}`} lang={language}>
      <header className={styles.header}>
        <div className={styles.brand}>
          <Image src="/brand/nex-logo.svg" alt="" width={42} height={42} />
          <span className="sr-only">{PRODUCT_NAME}</span>
          <span className={styles.brandText} aria-hidden>
            {Array.from(PRODUCT_NAME, (letter, index) => (
              <span key={index} style={{ '--letter-delay': `${index * 44}ms` } as CSSProperties}>
                {letter}
              </span>
            ))}
          </span>
        </div>
        <span className={styles.headerLabel}>{t('企业知识工作台')}</span>
        <Button
          type="button"
          variant="subtle"
          aria-label="Language / 语言"
          onClick={() => onChangeLanguage(language === 'en' ? 'zh-CN' : 'en')}
        >
          {language === 'en' ? '中文' : 'English'}
        </Button>
      </header>
      <div className={styles.layout}>
        <SignInRobot cursorLayer={cursorLayer} />
        <section className={styles.accessPanel} aria-labelledby="nex-access-heading">
          <div className={styles.access}>
            <h1 id="nex-access-heading">{t(copy.title)}</h1>
            <p className={styles.description}>{t(copy.description)}</p>
            {error && (
              <Alert className={styles.formError} color="red" title={t('操作未完成')}>
                {t(error)}
              </Alert>
            )}
            {canSignIn || previewMode ? (
              <>
                {previewMode && !canSignIn && onEnterPreview && (
                  <div className={styles.previewBox}>
                    <p className={styles.previewHint}>
                      {t(
                        '前端独立预览模式（未配置后端地址）。可直接选择角色进入工作台，或填写表单体验登录。'
                      )}
                    </p>
                    <div className={styles.previewButtons}>
                      <Button
                        type="button"
                        className={styles.submit}
                        leftSection={<ShieldCheck size={16} strokeWidth={1.75} aria-hidden />}
                        onClick={() => onEnterPreview('admin')}
                      >
                        {t('管理员预览进入')}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        className={styles.previewSecondary}
                        leftSection={<UserRound size={16} strokeWidth={1.75} aria-hidden />}
                        onClick={() => onEnterPreview('member')}
                      >
                        {t('员工预览进入')}
                      </Button>
                    </div>
                  </div>
                )}
                <form key={mode} onSubmit={submit} className={styles.form}>
                  {mode === 'token' ? (
                    <Input
                      name="token"
                      label={t('平台访问凭据')}
                      type="password"
                      autoComplete="off"
                      spellCheck={false}
                      maxLength={3500}
                      required
                      disabled={isSubmitting}
                      leftSection={<KeyRound size={16} strokeWidth={1.7} aria-hidden />}
                    />
                  ) : (
                    <>
                      {mode === 'register' && (
                        <Input
                          name="organization_name"
                          label={t('组织名称')}
                          maxLength={100}
                          required
                          disabled={isSubmitting}
                        />
                      )}
                      <Input
                        name="organization"
                        label={t('组织代码')}
                        placeholder={t('例如 nex-team')}
                        description={
                          mode === 'register'
                            ? t('3–48 个字母、数字或连字符，用于组织登录。')
                            : undefined
                        }
                        autoCapitalize="none"
                        spellCheck={false}
                        minLength={3}
                        maxLength={48}
                        pattern="[A-Za-z0-9]+(-[A-Za-z0-9]+)*"
                        required
                        disabled={isSubmitting}
                      />
                      <Input
                        name="username"
                        label={mode === 'register' ? t('管理员账号') : t('账号')}
                        autoComplete="username"
                        autoCapitalize="none"
                        spellCheck={false}
                        maxLength={100}
                        pattern={accountNamePattern}
                        required
                        disabled={isSubmitting}
                      />
                      <Input
                        name="password"
                        label={t('密码')}
                        type="password"
                        autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                        description={mode === 'register' ? t('至少 12 个字符。') : undefined}
                        minLength={mode === 'register' ? 12 : undefined}
                        maxLength={128}
                        required
                        disabled={isSubmitting}
                      />
                    </>
                  )}
                  <Button type="submit" loading={isSubmitting} className={styles.submit}>
                    {t(copy.submit)}
                  </Button>
                </form>
                <div className={styles.accessActions}>
                  <Button
                    variant="subtle"
                    disabled={isSubmitting}
                    onClick={() => changeMode(mode === 'login' ? 'register' : 'login')}
                  >
                    {mode === 'login' ? t('注册组织') : t('返回账号登录')}
                  </Button>
                  {mode === 'login' && (
                    <Button
                      variant="subtle"
                      disabled={isSubmitting}
                      onClick={() => changeMode('token')}
                    >
                      {t('使用部署凭据')}
                    </Button>
                  )}
                </div>
              </>
            ) : error ? (
              <Button onClick={onRetry}>{t('重试连接')}</Button>
            ) : (
              <div className={styles.loading} role="status">
                <Loader size="sm" />
                {t('正在检查登录状态')}
              </div>
            )}
          </div>
        </section>
      </div>
      <div ref={setCursorLayer} className={styles.cursorLayer} aria-hidden />
    </main>
  );
}
