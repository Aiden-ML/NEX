'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { CircleHelp, LogOut, Settings, Shield, SlidersHorizontal, UserRound } from 'lucide-react';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { describeBackendError } from '@/lib/backend';
import { notifications } from '@/lib/notifications';
import { useUiText } from '@/lib/ui-text';
import { useBackend } from './BackendProvider';
import { usePlatform } from './PlatformProvider';
import styles from './sidebar.module.css';

/** The avatar owns the account popup; identity stays inside it instead of consuming sidebar space. */
export function AccountMenu({
  onStatus,
  onNavigate,
}: {
  onStatus: () => void;
  onNavigate: () => void;
}) {
  const t = useUiText();
  const {
    state: { profile },
    update,
  } = usePlatform();
  const { session, setPreviewRole, signOut } = useBackend();
  const router = useRouter();
  const avatar = profile.avatar ? <img src={profile.avatar} alt="" /> : profile.name.slice(0, 1);
  return (
    <Menu position="right-end" width={288} offset={12}>
      <Menu.Target>
        <button
          type="button"
          className={styles.accountTrigger}
          aria-label={t('账号菜单')}
          title={[profile.name, t(profile.status), profile.statusMessage]
            .filter(Boolean)
            .join(' · ')}
        >
          <span className={styles.avatar}>{avatar}</span>
          <span className={styles.statusDot} data-status={t(profile.status)} />
        </button>
      </Menu.Target>
      <Menu.Dropdown className={styles.accountPopup}>
        <div className={styles.accountIdentity}>
          <span className={styles.avatar}>{avatar}</span>
          <div>
            <strong>{profile.name}</strong>
            <span>
              {profile.role === 'admin' ? t('管理员') : t('员工')}
              <span className={styles.identityStatus}>{t(profile.status)}</span>
            </span>
            {profile.statusMessage && (
              <p className={styles.statusMessage} title={profile.statusMessage}>
                {profile.statusMessage}
              </p>
            )}
          </div>
        </div>
        <Menu.Divider />
        <Menu.Item leftSection={<SlidersHorizontal size={16} />} onClick={onStatus}>
          {t('状态设置')}
        </Menu.Item>
        <Menu.Item
          leftSection={<UserRound size={16} />}
          component={Link}
          href="/settings/account"
          onClick={onNavigate}
        >
          {t('个人资料')}
        </Menu.Item>
        <Menu.Item
          leftSection={<Settings size={16} />}
          component={Link}
          href="/settings/general"
          onClick={onNavigate}
        >
          {t('设置')}
          <span className={styles.shortcut}>Ctrl ,</span>
        </Menu.Item>
        {session && (
          <Menu.Item component={Link} href="/todos" onClick={onNavigate}>
            {t('个人待办')}
          </Menu.Item>
        )}
        {profile.role === 'admin' && (
          <Menu.Item
            leftSection={<Shield size={16} />}
            component={Link}
            href="/settings/admin/users"
            onClick={onNavigate}
          >
            {t('管理员面板')}
          </Menu.Item>
        )}
        <Menu.Divider />
        {!session && (
          <Menu.Item
            leftSection={<CircleHelp size={16} />}
            onClick={async () => {
              const role = profile.role === 'admin' ? 'member' : 'admin';
              setPreviewRole?.(role);
              if (
                await update((current) => ({ ...current, profile: { ...current.profile, role } }))
              ) {
                onNavigate();
                router.push('/');
              }
            }}
          >
            {t('切换为')}
            {profile.role === 'admin' ? t('员工') : t('管理员')}
            {t('视图')}
          </Menu.Item>
        )}
        <Menu.Item
          leftSection={<LogOut size={16} />}
          onClick={async () => {
            try {
              await signOut();
              onNavigate();
              router.push('/');
            } catch (error) {
              notifications.show({ message: t(describeBackendError(error)), color: 'red' });
            }
          }}
        >
          {session ? t('退出登录') : t('返回登录页')}
        </Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}
