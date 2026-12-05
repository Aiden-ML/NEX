'use client';

import { AppCheckbox } from '@/components/ui/AppCheckbox';
import { AppDatePicker } from '@/components/ui/AppDatePicker';
import { AppInput } from '@/components/ui/AppField';
import { Stack } from '@/components/ui/AppLayout';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { weekdayNames, type AutomationSchedule } from '@/lib/automation-schedule';
import { useUiText } from '@/lib/ui-text';
/** Scheduling fields use one shadcn overlay system; selecting dates never starts a scheduler. */
export function ScheduleEditor({
  schedule,
  time,
  timezone,
  onChange,
  onTimeChange,
}: {
  schedule: AutomationSchedule;
  time: string;
  timezone: string;
  onChange: (value: AutomationSchedule) => void;
  onTimeChange: (value: string) => void;
}) {
  const t = useUiText();
  return (
    <Stack gap="lg">
      <Select
        label={t('执行周期')}
        allowDeselect={false}
        data={[
          { value: 'once', label: t('仅执行一次') },
          { value: 'daily', label: t('每天') },
          {
            value: 'weekdays',
            label: t('工作日（周一至周五）'),
          },
          { value: 'weekends', label: t('周末（周六、周日）') },
          { value: 'weekly', label: t('每周 · 自选星期') },
          { value: 'monthly', label: t('每月 · 自选日期') },
          { value: 'interval', label: t('每隔几小时') },
        ]}
        value={schedule.frequency}
        onChange={(value) =>
          value && onChange({ ...schedule, frequency: value as AutomationSchedule['frequency'] })
        }
      />
      {schedule.frequency === 'weekly' && (
        <div>
          <AppCheckbox.Group
            label={t('选择星期（可多选）')}
            value={schedule.weekdays.map(String)}
            onChange={(values) => onChange({ ...schedule, weekdays: values.map(Number) })}
          >
            <div className="nex-weekday-options">
              {weekdayNames.map((name, index) => (
                <AppCheckbox key={name} value={String(index + 1)} label={t(name)} />
              ))}
            </div>
          </AppCheckbox.Group>
        </div>
      )}
      {schedule.frequency === 'monthly' && (
        <Select
          label={t('每月日期')}
          value={schedule.monthDay}
          allowDeselect={false}
          data={[
            ...Array.from({ length: 31 }, (_, index) => ({
              value: String(index + 1),
              label: t('{value0} 日', { value0: index + 1 }),
            })),
            { value: 'last', label: t('最后一天') },
          ]}
          onChange={(monthDay) => monthDay && onChange({ ...schedule, monthDay })}
          description={t('当月没有所选日期时跳过；选择“最后一天”可覆盖每个月。')}
        />
      )}
      {schedule.frequency === 'once' && (
        <AppDatePicker
          label={t('执行日期')}
          placeholder={t('选择日期')}
          value={schedule.date}
          onChange={(date) => onChange({ ...schedule, date })}
          required
        />
      )}
      {schedule.frequency === 'interval' && (
        <Select
          label={t('间隔小时数')}
          allowDeselect={false}
          value={String(schedule.everyHours)}
          data={[1, 2, 3, 4, 6, 8, 12, 24].map((value) => ({
            value: String(value),
            label: t('{value0} 小时', { value0: value }),
          }))}
          onChange={(value) => value && onChange({ ...schedule, everyHours: Number(value) })}
        />
      )}
      <AppInput
        type="time"
        label={schedule.frequency === 'interval' ? t('起始时间') : t('执行时间')}
        description={t('时区 {value0}', { value0: timezone })}
        value={time}
        onChange={(event) => onTimeChange(event.currentTarget.value)}
        required
      />
    </Stack>
  );
}
