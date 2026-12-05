import type { Service } from './platform';

/** Suggest an available role key for a template instance or a legacy record. */
export function suggestSubagentRoleKey(services: Service[], source: string): string {
  const base =
    source
      .toLowerCase()
      .replace(/[^a-z0-9-]+/g, '-')
      .replace(/^[^a-z]+/, '')
      .slice(0, 42) || 'subagent';
  const used = new Set(
    services.filter((item) => item.kind === 'agent').map((item) => item.roleKey)
  );
  let candidate = base;
  for (let suffix = 2; used.has(candidate); suffix += 1) {
    candidate = `${base}-${suffix}`;
  }
  return candidate;
}

/** Check the role and single-run limits before saving the local configuration. */
export function validateSubagent(service: Service): string {
  if (!service.name.trim() || !service.description.trim() || !service.instructions.trim()) {
    return '请填写角色名称、调用说明和系统指令。';
  }
  if (!/^[a-z][a-z0-9-]{0,47}$/.test(service.roleKey ?? '')) {
    return '角色标识须以小写字母开头，最多 48 位，可使用小写字母、数字和连字符。';
  }
  const { steps, seconds, costUsd } = service.limits ?? {};
  if (steps !== undefined && (!Number.isInteger(steps) || steps < 1 || steps > 200)) {
    return '最大步数须为 1 到 200 之间的整数。';
  }
  if (seconds !== undefined && (!Number.isInteger(seconds) || seconds < 1 || seconds > 3600)) {
    return '最长运行时间须为 1 到 3600 秒之间的整数。';
  }
  if (costUsd !== undefined && (!Number.isFinite(costUsd) || costUsd <= 0)) {
    return '费用上限须大于 0 美元。';
  }
  return '';
}
