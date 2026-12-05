import {
  automationSchedule,
  scheduleLabel,
  type AutomationSchedule,
} from '@/lib/automation-schedule';

/** Localized descriptions must retain the saved recurrence and legacy Chinese cycle semantics. */
describe('localized schedule summaries', () => {
  const schedule: AutomationSchedule = {
    frequency: 'weekly',
    weekdays: [5, 1],
    monthDay: '1',
    everyHours: 2,
    date: '2026-12-03',
  };

  it('uses English display text without changing the recurrence', () => {
    expect(scheduleLabel(schedule, 'en')).toBe('Weekly Mon, Fri');
    expect(schedule.weekdays).toEqual([5, 1]);
    expect(scheduleLabel({ ...schedule, frequency: 'monthly', monthDay: 'last' }, 'en')).toBe(
      'Last day of every month'
    );
    expect(scheduleLabel({ ...schedule, frequency: 'interval' }, 'en')).toBe('Every 2 hours');
    expect(scheduleLabel({ ...schedule, frequency: 'once' }, 'en')).toBe('2026-12-03 · Once');
    expect(scheduleLabel(schedule)).toBe('每周 周一、周五');
  });

  it('recognizes stored Chinese legacy cycles and displays their English meaning', () => {
    const stored = {
      id: 'plan',
      name: '中文任务',
      prompt: '保持输入',
      cycle: '每周三',
      time: '09:00',
      enabled: false,
    };
    expect(scheduleLabel(automationSchedule(stored), 'en')).toBe('Weekly Wed');
    expect(stored.cycle).toBe('每周三');
  });
});
