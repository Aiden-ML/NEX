'use client';

import { useState } from 'react';
import { useUiText } from '@/lib/ui-text';
import { AppButton } from './AppButton';
import { Group, Stack, Text } from './AppLayout';
import { AppModal } from './AppModal';

/** Confirm an irreversible action using the workbench's keyboard-accessible dialog. */
export function useConfirmation() {
  const t = useUiText();
  const [pending, setPending] = useState<{ message: string; action: () => void } | null>(null);
  const close = () => setPending(null);
  return {
    confirm: (message: string, action: () => void) => setPending({ message, action }),
    dialog: (
      <AppModal opened={pending !== null} onClose={close} title={t('确认操作')} size="sm">
        <Stack gap="md">
          <Text>{pending?.message}</Text>
          <Group justify="flex-end">
            <AppButton variant="default" onClick={close}>
              {t('取消')}
            </AppButton>
            <AppButton
              color="red"
              onClick={() => {
                close();
                pending?.action();
              }}
            >
              {t('确认')}
            </AppButton>
          </Group>
        </Stack>
      </AppModal>
    ),
  };
}
