'use client';

import { Stack } from '@/components/ui/AppLayout';
import type { EnterpriseSource } from '@/lib/enterprise-access';
import { useUiText } from '@/lib/ui-text';

/** Share the same explicit resource selection between role rules and access applications. */
export function EnterpriseSourceChoices({
  sources,
  selected,
  onChange,
  disabled = false,
}: {
  sources: EnterpriseSource[];
  selected: string[];
  onChange: (value: string[]) => void;
  disabled?: boolean;
}) {
  const t = useUiText();
  return (
    <Stack gap="xs">
      {sources.map((source) => (
        <label key={source.id}>
          <input
            type="checkbox"
            disabled={disabled}
            checked={selected.includes(source.id)}
            onChange={(event) =>
              onChange(
                event.currentTarget.checked
                  ? [...selected, source.id]
                  : selected.filter((id) => id !== source.id)
              )
            }
          />{' '}
          {source.name}（{source.category === 'databases' ? t('数据库') : t('知识库')}）
        </label>
      ))}
    </Stack>
  );
}
