import { PaneLayoutProvider, usePaneWidth } from '@/components/platform/PaneLayout';
import { ResizeHandle } from '@/components/platform/ResizeHandle';
import { act, fireEvent, render, screen, waitFor } from '@/tests/helpers';

const storageKey = 'nex-platform.layout.v1';

function TestPane({ edge = 'right' }: { edge?: 'left' | 'right' }) {
  const pane = usePaneWidth('test', 280, 220, 400);
  return <ResizeHandle {...pane} edge={edge} label="调整测试面板" />;
}

function renderPane(edge: 'left' | 'right' = 'right') {
  return render(
    <PaneLayoutProvider>
      <TestPane edge={edge} />
    </PaneLayoutProvider>
  );
}

describe('Resizable panes', () => {
  beforeEach(() => localStorage.clear());

  it('uses physical arrow direction on either edge, bounds widths, resets and restores a committed preference', async () => {
    const view = renderPane('left');
    const handle = screen.getByRole('separator', { name: '调整测试面板' });
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(handle).toHaveAttribute('aria-valuenow', '290');
    fireEvent.keyDown(handle, { key: 'ArrowRight', shiftKey: true });
    expect(handle).toHaveAttribute('aria-valuenow', '250');
    fireEvent.keyDown(handle, { key: 'Home' });
    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    expect(handle).toHaveAttribute('aria-valuenow', '220');
    fireEvent.keyDown(handle, { key: 'End' });
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(handle).toHaveAttribute('aria-valuenow', '400');
    await waitFor(() =>
      expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({ test: 400 })
    );
    view.unmount();
    renderPane();
    const restored = await screen.findByRole('separator');
    await waitFor(() => expect(restored).toHaveAttribute('aria-valuenow', '400'));
    await act(async () => fireEvent.doubleClick(restored));
    expect(restored).toHaveAttribute('aria-valuenow', '280');
  });

  it.each(['{"test":"wide"}', 'null', '{broken'])(
    'ignores invalid saved preferences: %s',
    async (stored) => {
      localStorage.setItem(storageKey, stored);
      renderPane();
      await waitFor(() =>
        expect(screen.getByRole('separator')).toHaveAttribute('aria-valuenow', '280')
      );
    }
  );

  it('previews pointer movement without saving each move and restores the starting width on cancellation', async () => {
    renderPane();
    const handle = screen.getByRole('separator');
    handle.setPointerCapture = jest.fn();
    const pointer = (type: string, clientX: number) => {
      const event = new Event(type, { bubbles: true, cancelable: true });
      Object.assign(event, { pointerId: 1, isPrimary: true, button: 0, clientX, clientY: 300 });
      fireEvent(handle, event);
    };
    pointer('pointerdown', 280);
    pointer('pointermove', 350);
    await waitFor(() => expect(handle).toHaveAttribute('aria-valuenow', '350'));
    expect(localStorage.getItem(storageKey)).toBeNull();
    pointer('pointercancel', 350);
    expect(handle).toHaveAttribute('aria-valuenow', '280');
    await waitFor(() => expect(localStorage.getItem(storageKey)).toBeNull());
    expect(document.body).not.toHaveAttribute('data-pane-resizing');
  });

  it('previews threshold closure, closes only on release, and snaps near the default width', async () => {
    const close = jest.fn();
    const commit = jest.fn();
    render(
      <ResizeHandle
        label="测试收缩"
        edge="right"
        width={300}
        min={220}
        max={400}
        onChange={jest.fn()}
        onCommit={commit}
        onReset={jest.fn()}
        collapseAt={176}
        onCollapse={close}
        snapWidth={244}
      />
    );
    const handle = screen.getByRole('separator');
    handle.setPointerCapture = jest.fn();
    const pointer = (type: string, clientX: number) => {
      const event = new Event(type, { bubbles: true, cancelable: true });
      Object.assign(event, { pointerId: 1, isPrimary: true, button: 0, clientX, clientY: 300 });
      fireEvent(handle, event);
    };
    pointer('pointerdown', 300);
    pointer('pointermove', 170);
    expect(await screen.findByRole('status')).toHaveTextContent('松开关闭面板');
    expect(close).not.toHaveBeenCalled();
    pointer('pointerup', 170);
    expect(close).toHaveBeenCalledTimes(1);
    expect(commit).not.toHaveBeenCalled();
    pointer('pointerdown', 300);
    pointer('pointermove', 240);
    expect(await screen.findByRole('status')).toHaveTextContent('244 px · 默认宽度');
    pointer('pointerup', 240);
    expect(commit).toHaveBeenCalledWith(244);
  });

  it('coalesces pointer events and cancels a pending frame before committing the latest position', () => {
    const frames = new Map<number, FrameRequestCallback>();
    let frameId = 0;
    const request = jest.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
      frames.set(++frameId, callback);
      return frameId;
    });
    const cancel = jest.spyOn(window, 'cancelAnimationFrame').mockImplementation((id) => {
      frames.delete(id);
    });
    const change = jest.fn();
    const commit = jest.fn();
    const view = render(
      <ResizeHandle
        label="逐帧拖动"
        edge="right"
        width={280}
        min={220}
        max={500}
        onChange={change}
        onCommit={commit}
        onReset={jest.fn()}
      />
    );
    const handle = screen.getByRole('separator');
    handle.setPointerCapture = jest.fn();
    const pointer = (type: string, clientX: number) => {
      const event = new Event(type, { bubbles: true });
      Object.assign(event, { pointerId: 1, isPrimary: true, button: 0, clientX, clientY: 300 });
      fireEvent(handle, event);
    };
    pointer('pointerdown', 280);
    change.mockClear();
    pointer('pointermove', 300);
    pointer('pointermove', 320);
    expect(change).not.toHaveBeenCalled();
    expect(frames.size).toBe(1);
    act(() => {
      const callbacks = [...frames.values()];
      frames.clear();
      callbacks.forEach((callback) => callback(16));
    });
    expect(change).toHaveBeenCalledTimes(1);
    expect(change).toHaveBeenLastCalledWith(320);
    pointer('pointermove', 360);
    pointer('pointerup', 360);
    expect(commit).toHaveBeenCalledWith(360);
    expect(frames.size).toBe(0);
    view.unmount();
    request.mockRestore();
    cancel.mockRestore();
  });
});
