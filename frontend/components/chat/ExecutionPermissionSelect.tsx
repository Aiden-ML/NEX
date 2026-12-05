'use client';

import { useState } from 'react';
import { Check, ChevronDown, Eye, Lock, ShieldAlert } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { EXECUTION_PERMISSIONS, type ExecutionPermission } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { usePlatform } from '../platform/PlatformProvider';
import styles from './ExecutionPermissionSelect.module.css';

const permissionIcons: Record<ExecutionPermission, typeof Eye> = {
  read_only: Eye,
  confirm_write: Lock,
  auto_write: ShieldAlert,
};

/** Shared confirmation dialog shown before enabling auto_write in chat or settings. */
export function AutoWriteConfirmModal({
  opened,
  onClose,
  onConfirm,
}: {
  opened: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const t = useUiText();
  return (
    <Modal opened={opened} onClose={onClose} title={t('开启自动写入权限')} size="sm">
      <Stack gap="md">
        <Group gap="sm" align="flex-start" wrap="nowrap">
          <ShieldAlert
            size={18}
            strokeWidth={1.8}
            style={{ color: '#f59e0b', flexShrink: 0, marginTop: 2 }}
            aria-hidden
          />
          <Stack gap={6}>
            <Text size="sm">
              {t(
                '开启「自动写入」后，模型无需逐次询问即可创建或修改个人云端文件，并执行已授权 MCP 服务的写入工具。操作仍受当前账号权限限制。'
              )}
            </Text>
            <Text size="xs" c="dimmed">
              {t('企业知识库与企业数据库始终仅保留只读权限，不会受到影响。')}
            </Text>
            <Text size="xs" c="dimmed">
              {t('本地文件夹目前仍需在个人空间中手动操作。')}
            </Text>
          </Stack>
        </Group>
        <Group justify="flex-end" gap="xs">
          <Button variant="default" size="sm" onClick={onClose}>
            {t('取消')}
          </Button>
          <Button color="orange" size="sm" onClick={onConfirm}>
            {t('确认开启')}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Composer execution permission switcher (read_only / confirm_write / auto_write) placed next to +. */
export function ExecutionPermissionSelect({ disabled }: { disabled?: boolean }) {
  const t = useUiText();
  const { state, update } = usePlatform();
  const [open, setOpen] = useState(false);
  const [confirmAutoOpen, setConfirmAutoOpen] = useState(false);
  const current: ExecutionPermission = state.preferences.executionPermission ?? 'confirm_write';
  const activeMeta =
    EXECUTION_PERMISSIONS.find((item) => item.value === current) ?? EXECUTION_PERMISSIONS[1];
  const ActiveIcon = permissionIcons[current];

  const applyPermission = async (value: ExecutionPermission) => {
    await update((prev) => ({
      ...prev,
      preferences: { ...prev.preferences, executionPermission: value },
    }));
  };

  const select = async (value: ExecutionPermission) => {
    setOpen(false);
    if (value === current) {
      return;
    }
    if (value === 'auto_write') {
      setConfirmAutoOpen(true);
      return;
    }
    await applyPermission(value);
  };

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            className={styles.trigger}
            data-level={current}
            disabled={disabled}
            aria-label={t('模型执行权限，当前{permission}', { permission: t(activeMeta.label) })}
            aria-expanded={open}
          >
            <ActiveIcon size={14} strokeWidth={1.75} aria-hidden />
            <span>{t(activeMeta.shortLabel)}</span>
            <ChevronDown
              size={12}
              strokeWidth={1.75}
              className={styles.chevron}
              data-open={open}
              aria-hidden
            />
          </button>
        </PopoverTrigger>
        <PopoverContent
          side="top"
          align="start"
          sideOffset={8}
          className={styles.dropdown}
          style={{ width: 244, padding: 6 }}
        >
          <div className={styles.heading}>{t('模型执行权限')}</div>
          <div className={styles.list} role="listbox" aria-label={t('模型执行权限')}>
            {EXECUTION_PERMISSIONS.map((item) => {
              const Icon = permissionIcons[item.value];
              const checked = item.value === current;
              return (
                <button
                  key={item.value}
                  type="button"
                  role="option"
                  aria-selected={checked}
                  data-checked={checked || undefined}
                  className={styles.option}
                  onClick={() => void select(item.value)}
                >
                  <span className={styles.optionIcon}>
                    <Icon size={16} strokeWidth={1.7} aria-hidden />
                  </span>
                  <div className={styles.optionBody}>
                    <div className={styles.optionTitle}>{t(item.label)}</div>
                    <div className={styles.optionDesc}>{t(item.brief)}</div>
                  </div>
                  {checked && <Check size={14} strokeWidth={2.2} className={styles.check} />}
                </button>
              );
            })}
          </div>
        </PopoverContent>
      </Popover>

      <AutoWriteConfirmModal
        opened={confirmAutoOpen}
        onClose={() => setConfirmAutoOpen(false)}
        onConfirm={() => {
          setConfirmAutoOpen(false);
          void applyPermission('auto_write');
        }}
      />
    </>
  );
}
