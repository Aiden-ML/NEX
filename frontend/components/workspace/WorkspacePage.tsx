'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { BookOpen, Braces, Database, ShieldCheck, Wrench } from 'lucide-react';
import { Text } from '@/components/ui/AppLayout';
import { canViewResource, type WorkspaceSection } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { usePlatform } from '../platform/PlatformProvider';
import { SidebarSlot } from '../platform/SidebarSlot';
import { ConnectedAccess } from './ConnectedAccess';
import { ConnectedData } from './ConnectedData';
import { ConnectedSkills } from './ConnectedSkills';
import { ConnectedTools } from './ConnectedTools';
import { PermissionsPage } from './PermissionsPage';
import { ResourcePage } from './ResourcePage';
import { ToolsPage } from './ToolsPage';
import classes from '../platform/platform.module.css';

const navigation = [
  { id: 'knowledge', name: '知识库与个人空间', icon: BookOpen },
  { id: 'databases', name: '数据库', icon: Database },
  { id: 'skills', name: '技能 (Skills)', icon: Braces },
  { id: 'tools', name: '工具 (MCP / Agent)', icon: Wrench },
  { id: 'permissions', name: '权限与审批', icon: ShieldCheck },
];

export function WorkspacePage({ section }: { section: string }) {
  const t = useUiText();
  const { state } = usePlatform();
  const { session } = useBackend();
  const router = useRouter();
  const params = useSearchParams();
  const focusResource = section === 'knowledge' ? params.get('resource') : null;
  const focusFile = section === 'knowledge' ? params.get('file') : null;
  const focusPersonalFile = section === 'knowledge' ? params.get('personalFile') : null;

  const sectionCount = (id: string) => {
    if (session || !['knowledge', 'databases', 'skills', 'tools'].includes(id)) {
      return null;
    }
    return (
      state.resources.filter(
        (item) =>
          item.section === id &&
          canViewResource(state, item) &&
          (id !== 'tools' || item.kind === 'MCP')
      ).length +
      (id === 'tools' ? state.services.filter((item) => item.kind === 'agent').length : 0)
    );
  };

  return (
    <>
      <SidebarSlot title={t('工作空间')}>
        <div className={classes.settingsGroup}>{t('资源与能力')}</div>
        {navigation.map(({ id, name, icon: Icon }) => {
          const count = sectionCount(id);
          return (
            <Link
              key={id}
              href={`/workspace/${id}`}
              className={classes.settingsLink}
              data-active={section === id}
              aria-current={section === id ? 'page' : undefined}
            >
              <Icon size={15} strokeWidth={1.65} />
              <span
                style={{
                  flex: 1,
                  minWidth: 0,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {t(name)}
              </span>
              {count !== null && (
                <Text size="xs" c="dimmed">
                  {count}
                </Text>
              )}
            </Link>
          );
        })}
      </SidebarSlot>
      {session && section === 'permissions' ? (
        <ConnectedAccess />
      ) : session && (section === 'knowledge' || section === 'databases') ? (
        <ConnectedData
          key={section}
          mode={section}
          focusPersonalFile={focusPersonalFile}
          onClosePersonalFile={() => router.replace('/workspace/knowledge', { scroll: false })}
        />
      ) : session && section === 'skills' ? (
        <ConnectedSkills />
      ) : session && section === 'tools' ? (
        <ConnectedTools />
      ) : section === 'tools' ? (
        <ToolsPage />
      ) : ['knowledge', 'databases', 'skills'].includes(section) ? (
        <ResourcePage
          key={JSON.stringify([section, focusResource, focusFile, focusPersonalFile])}
          section={section as WorkspaceSection}
          focusResource={focusResource}
          focusFile={focusFile}
          focusPersonalFile={focusPersonalFile}
          onCloseFocus={() => router.replace('/workspace/knowledge', { scroll: false })}
        />
      ) : (
        <PermissionsPage />
      )}
    </>
  );
}
