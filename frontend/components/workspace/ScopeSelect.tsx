'use client';

import { Folder, Layers, ShieldCheck } from 'lucide-react';
import { Group, Text } from '@/components/ui/AppLayout';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { ThemeIcon } from '@/components/ui/AppSurface';
import { useUiText } from '@/lib/ui-text';

const scopes = {
  all: { label: '全部资源', description: '当前账号可访问的全部资源', icon: Layers },
  personal: { label: '我的资源', description: '由你维护的个人资源', icon: Folder },
  enterprise: { label: '企业授权', description: '组织已授权给你的企业资源', icon: ShieldCheck },
};

/** Shadcn custom-option select, retaining the existing scope values and keyboard behavior. */
export function ScopeSelect({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const t = useUiText();
  return (
    <Select
      aria-label={t('资源范围')}
      w={{ base: 122, sm: 140 }}
      value={value}
      onChange={(next) => onChange(next ?? 'all')}
      allowDeselect={false}
      checkIconPosition="right"
      data={Object.entries(scopes).map(([key, scope]) => ({ value: key, label: t(scope.label) }))}
      comboboxProps={{
        width: 280,
        position: 'bottom-end',
        transitionProps: { transition: 'fade', duration: 160, exitDuration: 100 },
      }}
      renderOption={({ option }) => {
        const scope = scopes[option.value as keyof typeof scopes];
        const Icon = scope.icon;
        return (
          <Group gap={12} wrap="nowrap">
            <ThemeIcon variant="light" color="gray" size={34} radius={9}>
              <Icon size={17} strokeWidth={1.6} />
            </ThemeIcon>
            <div>
              <Text size="sm" fw={500}>
                {t(scope.label)}
              </Text>
              <Text size="xs" c="dimmed" mt={3}>
                {t(scope.description)}
              </Text>
            </div>
          </Group>
        );
      }}
    />
  );
}
