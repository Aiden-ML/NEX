import { fireEvent, screen } from '@testing-library/react';
import { CalendarSchedule } from '@/components/tasks/CalendarSchedule';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

const labels = {
  switchToDayView: '切换日视图',
  switchToWeekView: '切换周视图',
  switchToMonthView: '切换月视图',
  switchToYearView: '切换年视图',
};

describe('calendar view integration', () => {
  it('switches calendar controls and month headings to the persisted English locale', async () => {
    render(
      <UiLanguageProvider language="en">
        <CalendarSchedule defaultDate="2026-12-01" events={[]} withAgenda />
      </UiLanguageProvider>
    );
    expect(await screen.findByRole('heading', { name: 'December 2026' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Today' })).toBeVisible();
    expect(screen.getByRole('tab', { name: 'Month view' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'December 1, 2026' })).toBeVisible();
  });
  it('switches through every view without forwarding unsupported handlers to the DOM', () => {
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
    try {
      render(
        <CalendarSchedule
          defaultDate="2026-11-26"
          defaultView="month"
          locale="en"
          labels={labels}
          events={[]}
          withAgenda
          withEventsDragAndDrop
          onDayClick={jest.fn()}
          onEventClick={jest.fn()}
          onEventDrop={jest.fn()}
        />
      );
      for (const label of ['切换日视图', '切换周视图', '切换年视图', '切换月视图']) {
        fireEvent.keyDown(screen.getByRole('tab', { name: label }), { key: 'Enter' });
        expect(screen.getByRole('tab', { name: label })).toHaveAttribute('aria-selected', 'true');
      }
      expect(consoleError).not.toHaveBeenCalled();
    } finally {
      consoleError.mockRestore();
    }
  });

  it('retains day creation and event editing after returning from year view', () => {
    const onDayClick = jest.fn();
    const onEventClick = jest.fn();
    const event = {
      id: 'review',
      title: '计划评审',
      start: '2026-11-26 09:00:00',
      end: '2026-11-26 10:00:00',
      color: 'indigo',
    };
    render(
      <CalendarSchedule
        defaultDate="2026-11-26"
        defaultView="month"
        locale="en"
        labels={labels}
        events={[event]}
        onDayClick={onDayClick}
        onEventClick={onEventClick}
      />
    );
    fireEvent.click(screen.getByText('计划评审'));
    expect(onEventClick.mock.calls[0][0]).toMatchObject(event);
    fireEvent.keyDown(screen.getByRole('tab', { name: '切换年视图' }), { key: 'Enter' });
    fireEvent.keyDown(screen.getByRole('tab', { name: '切换月视图' }), { key: 'Enter' });
    fireEvent.click(screen.getByRole('button', { name: 'November 26, 2026' }));
    expect(onDayClick.mock.calls[0][0]).toBe('2026-11-26');
  });
});
