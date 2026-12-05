'use client';

import type { ReactNode } from 'react';
import { ArrowUpRight, BookOpen, FileText, ShieldCheck } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Box, Group, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { Card, ThemeIcon } from '@/components/ui/AppSurface';
import { dateLabel, type Resource } from '@/lib/platform';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import classes from '../platform/platform.module.css';
import styles from './knowledgeCard.module.css';

/** Cover, body and actions share the product card composition; content and permissions remain local. */
export function KnowledgeCard({
  resource,
  editable,
  menu,
  onOpen,
}: {
  resource: Resource;
  editable: boolean;
  menu: ReactNode;
  onOpen: () => void;
}) {
  const t = useUiText();
  const language = useUiLanguage();
  return (
    <Card className={styles.card} radius={16} padding={20} withBorder>
      <Card.Section className={styles.cover} data-enterprise={resource.scope === 'enterprise'}>
        <div className={styles.coverLight} aria-hidden />
        <ThemeIcon size={46} radius={13} variant="white" color="indigo">
          <BookOpen size={24} strokeWidth={1.5} />
        </ThemeIcon>
        <div className={styles.documentStack} aria-hidden>
          {resource.files.slice(0, 3).map((file) => (
            <span key={file.id}>
              <FileText size={18} strokeWidth={1.5} />
              <small>{file.name.split('.').at(-1)?.toUpperCase()}</small>
            </span>
          ))}
        </div>
        <Badge
          color={resource.scope === 'enterprise' ? 'gray' : 'indigo'}
          variant="white"
          radius={6}
          fw={500}
          size="xs"
          leftSection={resource.scope === 'enterprise' ? <ShieldCheck size={11} /> : undefined}
        >
          {resource.scope === 'enterprise'
            ? editable
              ? t('企业 · 可编辑')
              : t('企业 · 只读')
            : t('个人知识库')}
        </Badge>
      </Card.Section>
      <Group justify="space-between" wrap="nowrap" mt={18} gap={8}>
        <Box miw={0} flex={1}>
          <UnstyledButton className={classes.cardOpen} onClick={onOpen} w="100%">
            <Text fz={16} fw={600} truncate>
              {resource.name}
            </Text>
          </UnstyledButton>
        </Box>
        {menu}
      </Group>
      <Text size="sm" c="dimmed" lh={1.8} lineClamp={2} mih={47} mt={9}>
        {resource.description || t('添加描述，说明这份资源的用途。')}
      </Text>
      <Group gap={6} mt={14} mb={18}>
        {resource.tags.map((tag) => (
          <Badge key={tag} variant="light" color="gray" fw={400} size="xs" radius={5}>
            {tag}
          </Badge>
        ))}
      </Group>
      <Card.Section className={styles.footer} withBorder inheritPadding mt="auto" py={13}>
        <div>
          <Text size="xs" fw={500}>
            {resource.files.length}
            {t('个文件')}
          </Text>
          <Text fz={10} c="dimmed" mt={3}>
            {t('更新于')}
            {dateLabel(resource.updatedAt, language)}
          </Text>
        </div>
        <Button
          className={styles.openAction}
          variant="light"
          color="gray"
          size="compact-sm"
          radius={8}
          onClick={onOpen}
          rightSection={<ArrowUpRight size={14} />}
        >
          {t('打开')}
        </Button>
      </Card.Section>
    </Card>
  );
}
