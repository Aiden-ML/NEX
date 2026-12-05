'use client';

import { useState, type KeyboardEvent } from 'react';
import { useRouter } from 'next/navigation';
import {
  ArrowUpDown,
  BookOpen,
  ChevronRight,
  FileText,
  Hash,
  MessageSquare,
  MessageSquareText,
  Pin,
  Search,
  X,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Box, Group, Stack, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSegments as SegmentedControl } from '@/components/ui/AppSegments';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Kbd, ScrollArea } from '@/components/ui/AppSurface';
import {
  searchPlatform,
  type SearchKind,
  type SearchResult,
  type SearchScope,
  type SearchSort,
} from '@/lib/platform-search';
import { useUiText } from '@/lib/ui-text';
import { usePlatform } from './PlatformProvider';
import composerStyles from '../ui/ComposerControls.module.css';
import classes from './platform.module.css';

const resultIcons: Record<SearchKind, typeof MessageSquare> = {
  对话: MessageSquare,
  消息: MessageSquareText,
  知识库: BookOpen,
  文件: FileText,
  能力与频道: Hash,
};

/** Global search palette with immediate recent catalogue listing, sorting, and multi-dimensional filters. */
export function PlatformSearch({
  initialKind,
  onClose,
  onNavigate,
}: {
  initialKind: '全部' | '对话';
  onClose: () => void;
  onNavigate: () => void;
}) {
  const t = useUiText();
  const { state } = usePlatform();
  const router = useRouter();
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState<string>(initialKind);
  const [sort, setSort] = useState<SearchSort>('relevance');
  const [scope, setScope] = useState<SearchScope>('all');
  const [onlyPinned, setOnlyPinned] = useState(false);
  const [active, setActive] = useState(0);

  const allMatches = searchPlatform(state, query, { sort, scope, onlyPinned, translate: t }).filter(
    (item) => kind === '全部' || item.kind === kind
  );
  const results = allMatches.slice(0, 40);

  const openResult = (item: SearchResult) => {
    onClose();
    onNavigate();
    router.push(item.href);
  };
  const move = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing || !results.length) {
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      openResult(results[Math.min(active, results.length - 1)]);
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      const index = Math.max(0, Math.min(results.length - 1, active + step));
      setActive(index);
      document.getElementById(`nex-search-result-${index}`)?.scrollIntoView({ block: 'nearest' });
    }
  };

  return (
    <Modal opened onClose={onClose} title={t('搜索')} size="lg" yOffset="10dvh">
      <Stack gap="sm">
        <TextInput
          data-autofocus
          size="md"
          aria-label={t('搜索对话、消息、知识库和文件')}
          placeholder={t('搜索对话标题、历史消息内容、知识库、文件或频道…')}
          leftSection={<Search size={17} />}
          rightSection={
            query ? (
              <button
                type="button"
                className={composerStyles.composerIconBtn}
                aria-label={t('清空搜索词')}
                onClick={() => {
                  setQuery('');
                  setActive(0);
                }}
              >
                <X size={14} />
              </button>
            ) : undefined
          }
          value={query}
          onChange={(event) => {
            setQuery(event.currentTarget.value);
            setActive(0);
          }}
          onKeyDown={move}
        />

        <SegmentedControl
          aria-label={t('搜索类型')}
          value={kind}
          data={['全部', '对话', '消息', '知识库', '文件', '能力与频道'].map((value) => ({
            value,
            label: t(value),
          }))}
          onChange={(value) => {
            setKind(value);
            setActive(0);
          }}
        />

        <Group justify="space-between" gap="xs" wrap="wrap">
          <Group gap={6} wrap="wrap">
            {(
              [
                ['all', '全部范围'],
                ['enterprise', '仅企业'],
                ['personal', '仅个人'],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                className={composerStyles.composerPickerTab}
                aria-pressed={scope === value}
                onClick={() => {
                  setScope(value);
                  setActive(0);
                }}
              >
                {t(label)}
              </button>
            ))}
            <button
              type="button"
              className={composerStyles.composerPickerTab}
              aria-pressed={onlyPinned}
              onClick={() => {
                setOnlyPinned((prev) => !prev);
                setActive(0);
              }}
            >
              {t('仅看置顶')}
            </button>
          </Group>

          <Group gap={6} wrap="nowrap">
            <ArrowUpDown size={13} style={{ color: 'var(--nex-muted)' }} aria-hidden />
            <Select
              aria-label={t('结果排序')}
              w={128}
              value={sort}
              allowDeselect={false}
              data={[
                { value: 'relevance', label: t('按相关度') },
                { value: 'activity', label: t('按活跃度') },
                { value: 'name', label: t('按名称 A-Z') },
              ]}
              onChange={(value) => {
                if (value) {
                  setSort(value as SearchSort);
                  setActive(0);
                }
              }}
            />
          </Group>
        </Group>

        <Group justify="space-between">
          <Text size="xs" c="dimmed">
            {query.trim()
              ? t('匹配 {count} 条结果{limit}', {
                  count: allMatches.length,
                  limit: allMatches.length > 40 ? t('（展示前 40 条）') : '',
                })
              : t('最近与可访问内容（共 {count} 条）', { count: allMatches.length })}
          </Text>
          {onlyPinned && (
            <Badge size="xs" variant="light" color="blue">
              {t('仅看置顶')}
            </Badge>
          )}
        </Group>

        {!results.length ? (
          <Text c="dimmed" size="sm" py="xl" ta="center">
            {query.trim()
              ? t('没有匹配的内容，可以尝试切换筛选条件或关键词。')
              : t('当前筛选条件下暂无内容。')}
          </Text>
        ) : (
          <ScrollArea.Autosize
            mah="min(400px, 50dvh)"
            scrollbars="y"
            scrollbarSize={6}
            offsetScrollbars
          >
            {results.map((item, index) => {
              const Icon = resultIcons[item.kind];
              return (
                <UnstyledButton
                  key={item.id}
                  id={`nex-search-result-${index}`}
                  className={classes.globalSearchResult}
                  data-active={index === active}
                  onMouseEnter={() => setActive(index)}
                  onClick={() => openResult(item)}
                >
                  <Icon size={16} aria-hidden />
                  <Box flex={1} miw={0}>
                    <Group gap={6} wrap="nowrap">
                      <Text size="sm" fw={500} truncate>
                        {item.title}
                      </Text>
                      {item.pinned && (
                        <Pin size={11} className={classes.chatPinIcon} aria-label={t('已置顶')} />
                      )}
                    </Group>
                    {item.detail && (
                      <Text size="xs" c="dimmed" truncate>
                        {item.detail}
                      </Text>
                    )}
                  </Box>
                  <Group gap={6} wrap="nowrap">
                    {item.scope && (
                      <Badge
                        size="xs"
                        variant="light"
                        color={item.scope === 'enterprise' ? 'blue' : 'gray'}
                      >
                        {item.scope === 'enterprise' ? t('企业') : t('个人')}
                      </Badge>
                    )}
                    <Text size="xs" c="dimmed">
                      {t(item.kind)}
                    </Text>
                    <ChevronRight size={13} aria-hidden />
                  </Group>
                </UnstyledButton>
              );
            })}
          </ScrollArea.Autosize>
        )}

        <Group gap="md" pt="sm" style={{ borderTop: '1px solid var(--nex-border)' }}>
          <Group gap={5}>
            <Kbd size="xs">↑</Kbd>
            <Kbd size="xs">↓</Kbd>
            <Text size="xs" c="dimmed">
              {t('选择')}
            </Text>
          </Group>
          <Group gap={5}>
            <Kbd size="xs">Enter</Kbd>
            <Text size="xs" c="dimmed">
              {t('打开')}
            </Text>
          </Group>
          <Group gap={5} ml="auto">
            <Kbd size="xs">Esc</Kbd>
            <Text size="xs" c="dimmed">
              {t('关闭')}
            </Text>
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}
