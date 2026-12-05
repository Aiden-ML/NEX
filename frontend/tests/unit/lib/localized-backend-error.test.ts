import { translateKnownBackendError } from '@/lib/localized-backend-error';

describe('localized backend errors', () => {
  const translations = { '当前账号没有执行此操作的权限。': 'Permission denied.' };

  it('translates known errors and retains the exact request identifier', () => {
    expect(
      translateKnownBackendError(
        '当前账号没有执行此操作的权限。（请求编号 req-123_Ab）',
        translations
      )
    ).toBe('Permission denied. (Request ID: req-123_Ab)');
  });

  it('does not translate unknown content, malformed suffixes or inherited property names', () => {
    expect(
      translateKnownBackendError('我的文件（请求编号 req-123）', translations)
    ).toBeUndefined();
    expect(
      translateKnownBackendError('toString（请求编号 req-123）', translations)
    ).toBeUndefined();
    expect(
      translateKnownBackendError('当前账号没有执行此操作的权限。（请求编号 ）', translations)
    ).toBeUndefined();
  });
});
