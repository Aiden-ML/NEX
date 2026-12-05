import type { PlatformState } from './platform';

type Automation = PlatformState['automations'][number];
export type AutomationSchedule = NonNullable<Automation['schedule']>;
export const weekdayNames = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

/** Existing preview plans retain their meaning when opened in the richer schedule editor. */
export function automationSchedule(item: Automation): AutomationSchedule {
  if (item.schedule) {
    return structuredClone(item.schedule);
  }
  const weekday = weekdayNames.findIndex((name) => item.cycle === `每${name}`);
  return {
    frequency: weekday >= 0 ? 'weekly' : item.cycle === '每个工作日' ? 'weekdays' : 'daily',
    weekdays: [weekday >= 0 ? weekday + 1 : 1],
    monthDay: '1',
    everyHours: 1,
    date: null,
  };
}

export function scheduleLabel(schedule: AutomationSchedule, language = 'zh-CN'): string {
  if (language === 'en') {
    const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
    switch (schedule.frequency) {
      case 'once':
        return `${schedule.date ?? 'Choose a date'} · Once`;
      case 'weekdays':
        return 'Weekdays';
      case 'weekends':
        return 'Weekends';
      case 'weekly':
        return `Weekly ${[...schedule.weekdays]
          .sort((left, right) => left - right)
          .map((day) => days[day - 1])
          .join(', ')}`;
      case 'monthly':
        return schedule.monthDay === 'last'
          ? 'Last day of every month'
          : `Monthly on day ${schedule.monthDay}`;
      case 'interval':
        return `Every ${schedule.everyHours} hours`;
      default:
        return 'Daily';
    }
  }
  switch (schedule.frequency) {
    case 'once':
      return `${schedule.date ?? '请选择日期'} · 仅一次`;
    case 'weekdays':
      return '工作日';
    case 'weekends':
      return '周末';
    case 'weekly':
      return `每周 ${[...schedule.weekdays]
        .sort((left, right) => left - right)
        .map((day) => weekdayNames[day - 1])
        .join('、')}`;
    case 'monthly':
      return schedule.monthDay === 'last' ? '每月最后一天' : `每月 ${schedule.monthDay} 日`;
    case 'interval':
      return `每 ${schedule.everyHours} 小时`;
    default:
      return '每天';
  }
}

/** Validate selectable scheduling inputs before persisting a plan; this does not start a scheduler. */
export function validateSchedule(schedule: AutomationSchedule): void {
  if (schedule.frequency === 'weekly' && !schedule.weekdays.length) {
    throw new Error('至少选择一个星期');
  }
  if (schedule.frequency === 'once' && !schedule.date) {
    throw new Error('请选择执行日期');
  }
}
