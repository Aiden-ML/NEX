/** In-memory Web Locks stand-in: queue callbacks by name and release even after failure. */
export function createTestLocks() {
  const queues = new Map<string, Promise<void>>();
  const request = jest.fn(
    <Result>(
      name: string,
      options: LockOptions,
      callback: (lock: Lock) => Result | Promise<Result>
    ): Promise<Result> => {
      const result = (queues.get(name) ?? Promise.resolve()).then(() =>
        callback({ name, mode: options.mode ?? 'exclusive' } as Lock)
      );
      queues.set(
        name,
        result.then(
          () => undefined,
          () => undefined
        )
      );
      return result;
    }
  );
  return { request };
}
