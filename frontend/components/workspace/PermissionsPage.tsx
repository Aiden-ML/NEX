'use client';

import { useState } from 'react';
import { ChevronRight, Plus } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppCheckbox as Checkbox } from '@/components/ui/AppCheckbox';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppMultiSelect as MultiSelect } from '@/components/ui/AppMultiSelect';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { notifications } from '@/lib/notifications';
import { capabilities, dateLabel, reviewRequest, type PermissionRequest } from '@/lib/platform';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { EmptyView, PageHeading, PreviewNotice } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import classes from '../platform/platform.module.css';

const statusLabels = {
  pending: '待审批',
  approved: '已授权',
  partial: '部分授权',
  rejected: '已驳回',
};

/** Request/review interaction shared by employee and administrator previews, with strict partial-approval validation. */
export function PermissionsPage() {
  const t = useUiText();
  const language = useUiLanguage();
  const { state, update } = usePlatform();
  const isAdmin = state.profile.role === 'admin';
  const [filter, setFilter] = useState('all');
  const [createOpen, setCreateOpen] = useState(false);
  const [requested, setRequested] = useState<string[]>([]);
  const [reason, setReason] = useState('');
  const [detailId, setDetailId] = useState<string | null>(null);
  const [reviewing, setReviewing] = useState<PermissionRequest | null>(null);
  const [decision, setDecision] = useState<PermissionRequest['status']>('approved');
  const [granted, setGranted] = useState<string[]>([]);
  const [note, setNote] = useState('');
  const records = state.requests
    .filter(
      (item) =>
        (isAdmin ? item.member !== state.profile.name : item.member === state.profile.name) &&
        (filter === 'all' || item.status === filter)
    )
    .sort((left, right) => right.createdAt.localeCompare(left.createdAt));
  const detail = detailId ? records.find((item) => item.id === detailId) : undefined;
  const statusBadge = (status: PermissionRequest['status']) => (
    <Badge
      size="xs"
      variant="light"
      color={{ pending: 'orange', approved: 'teal', partial: 'blue', rejected: 'red' }[status]}
    >
      {t(statusLabels[status])}
    </Badge>
  );
  const submit = async () => {
    if (!reason.trim() || !requested.length) {
      return;
    }
    const request: PermissionRequest = {
      id: crypto.randomUUID(),
      member: state.profile.name,
      capabilities: requested,
      granted: [],
      reason: reason.trim(),
      status: 'pending',
      note: '',
      createdAt: new Date().toISOString(),
    };
    if (await update((current) => ({ ...current, requests: [...current.requests, request] }))) {
      setCreateOpen(false);
      notifications.show({ message: t('申请已加入本机预览审批列表，尚未发送到服务器') });
    }
  };
  const approve = async () => {
    if (!reviewing) {
      return;
    }
    if (
      await update((current) => ({
        ...current,
        requests: current.requests.map((item) =>
          item.id === reviewing.id ? reviewRequest(item, decision, granted, note) : item
        ),
      }))
    ) {
      setReviewing(null);
      notifications.show({ message: t('审批结果已保存为本机预览，不会改变真实权限') });
    }
  };
  return (
    <div className={classes.page}>
      <PageHeading
        title={isAdmin ? t('权限审批') : t('权限申请')}
        description={
          isAdmin
            ? t('处理组织成员提交的资源与模型访问申请。管理员账号默认拥有全部权限，无需自我申请。')
            : t('说明工作需要，向管理员申请额外的资源与能力。')
        }
        action={
          !isAdmin ? (
            <Button
              leftSection={<Plus size={15} />}
              onClick={() => {
                setRequested([]);
                setReason('');
                setCreateOpen(true);
              }}
            >
              {t('提出申请')}
            </Button>
          ) : undefined
        }
      />
      <Group justify="space-between" mb="xl">
        <Select
          aria-label={t('申请状态')}
          value={filter}
          allowDeselect={false}
          onChange={(value) => setFilter(value ?? 'all')}
          data={[
            { value: 'all', label: t('全部状态') },
            ...Object.entries(statusLabels).map(([value, label]) => ({ value, label: t(label) })),
          ]}
          w={150}
        />
        <Text size="xs" c="dimmed">
          {records.length}
          {t('条申请')}
        </Text>
      </Group>
      {records.length > 0 && (
        <div className={classes.tableBox}>
          <DataTable
            records={records}
            highlightOnHover
            verticalSpacing="sm"
            onRowClick={({ record }) => setDetailId(record.id)}
            columns={[
              {
                accessor: 'capabilities',
                title: t('申请内容'),
                render: (item) => (
                  <UnstyledButton onClick={() => setDetailId(item.id)}>
                    <Text fw={550} size="sm">
                      {item.capabilities.map((value) => t(value)).join(', ')}
                    </Text>
                  </UnstyledButton>
                ),
              },
              { accessor: 'member', title: t('申请人'), visibleMediaQuery: '(min-width: 620px)' },
              { accessor: 'status', title: t('状态'), render: (item) => statusBadge(item.status) },
              {
                accessor: 'createdAt',
                title: t('提交时间'),
                visibleMediaQuery: '(min-width: 760px)',
                render: (item) => dateLabel(item.createdAt, language),
              },
              {
                accessor: 'details',
                title: '',
                width: 40,
                render: () => (
                  <ChevronRight size={15} color="var(--nex-muted)" aria-hidden="true" />
                ),
              },
            ]}
          />
        </div>
      )}
      <Modal
        opened={!!detail}
        onClose={() => setDetailId(null)}
        title={t('申请详情')}
        centered
        size="lg"
      >
        {detail && (
          <Stack gap="lg">
            <Group justify="space-between">
              <Text fw={550}>{detail.capabilities.map((value) => t(value)).join(', ')}</Text>
              {statusBadge(detail.status)}
            </Group>
            <Text size="sm" c="dimmed">
              {detail.member} · {dateLabel(detail.createdAt, language)}
            </Text>
            <div>
              <Text fw={500} size="sm" mb={6}>
                {t('申请理由与访问范围')}
              </Text>
              <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                {detail.reason}
              </Text>
            </div>
            {!!detail.granted.length && (
              <Text size="sm">
                {t('已授权')}
                {detail.granted.map((value) => t(value)).join(', ')}
              </Text>
            )}
            {detail.note && (
              <div>
                <Text fw={500} size="sm" mb={6}>
                  {t('审批说明')}
                </Text>
                <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                  {detail.note}
                </Text>
              </div>
            )}
            {isAdmin && detail.status === 'pending' && detail.member !== state.profile.name && (
              <Group justify="flex-end">
                <Button
                  onClick={() => {
                    setReviewing(detail);
                    setDetailId(null);
                    setDecision('approved');
                    setGranted([]);
                    setNote('');
                  }}
                >
                  {t('处理申请')}
                </Button>
              </Group>
            )}
          </Stack>
        )}
      </Modal>
      {!records.length && (
        <EmptyView
          title={isAdmin ? t('暂无待处理成员申请') : t('没有匹配的申请')}
          description={
            isAdmin
              ? t('当前没有其他成员提交的新权限申请。')
              : t('提交一条权限申请，说明需要访问的资源和工作用途。')
          }
        />
      )}
      <Modal
        opened={createOpen}
        onClose={() => setCreateOpen(false)}
        title={t('提出权限申请')}
        centered
        size="lg"
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <Stack gap="lg">
            <MultiSelect
              label={t('申请内容')}
              required
              placeholder={t('选择所需的资源或能力')}
              data={capabilities.map((value) => ({ value, label: t(value) }))}
              value={requested}
              onChange={setRequested}
            />
            <Textarea
              label={t('申请理由与访问范围')}
              required
              minRows={5}
              autosize
              placeholder={t('例如：需要访问月度业务汇总视图，用于完成产品调研。')}
              value={reason}
              onChange={(event) => setReason(event.currentTarget.value)}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setCreateOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit" disabled={!requested.length}>
                {t('提交申请')}
              </Button>
            </Group>
          </Stack>
        </form>
      </Modal>
      <Modal
        opened={reviewing !== null}
        onClose={() => setReviewing(null)}
        title={t('处理权限申请')}
        centered
        size="lg"
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            approve();
          }}
        >
          <Stack gap="lg">
            <Text size="sm" c="dimmed">
              {reviewing?.member}：{reviewing?.reason}
            </Text>
            <Select
              label={t('审批结果')}
              allowDeselect={false}
              data={[
                { value: 'approved', label: t('全部授权') },
                { value: 'partial', label: t('部分授权') },
                { value: 'rejected', label: t('驳回申请') },
              ]}
              value={decision}
              onChange={(value) => setDecision(value as PermissionRequest['status'])}
            />
            {decision === 'partial' && (
              <Checkbox.Group
                label={t('本次授权内容')}
                required
                value={granted}
                onChange={setGranted}
              >
                <Stack gap="sm" mt="sm">
                  {reviewing?.capabilities.map((item) => (
                    <Checkbox value={item} label={t(item)} key={item} />
                  ))}
                </Stack>
              </Checkbox.Group>
            )}
            <Textarea
              label={t('审批说明')}
              required={decision !== 'approved'}
              minRows={4}
              value={note}
              onChange={(event) => setNote(event.currentTarget.value)}
              placeholder={t('说明授权范围，或无法批准的原因')}
            />
            <PreviewNotice>{t('此操作只保存预览结果，不会向真实成员授予访问权限。')}</PreviewNotice>
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setReviewing(null)}>
                {t('取消')}
              </Button>
              <Button type="submit">{t('确认结果')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>
    </div>
  );
}
