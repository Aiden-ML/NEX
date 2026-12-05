/** Enterprise source/service rules and explicit per-member exceptions; service keys retain kind and ID. */
export type EnterpriseSource = { id: string; name: string; category: 'knowledge' | 'databases' };
export type EnterpriseServiceKind = 'model' | 'mcp' | 'subagent' | 'search_engine';
export type EnterpriseServiceRef = { kind: EnterpriseServiceKind; id: string };
export type EnterpriseService = EnterpriseServiceRef & { name: string; enabled: boolean };
export type EnterpriseRole = {
  id: string;
  name: string;
  source_ids: string[];
  service_refs?: EnterpriseServiceRef[];
};
export type MemberAssignment = { id: string; user_id: string; role_id: string | null };
export type OverrideMode = 'inherit' | 'allow' | 'deny';
export type MemberSourceOverride = { source_id: string; mode: OverrideMode };
export type MemberServiceOverride = EnterpriseServiceRef & { mode: OverrideMode };
export const enterpriseServiceKinds: EnterpriseServiceKind[] = [
  'model',
  'mcp',
  'subagent',
  'search_engine',
];

/** Composite keys prevent a model and another service with the same ID from sharing a UI selection. */
export function enterpriseServiceKey(service: EnterpriseServiceRef): string {
  return `${service.kind}:${service.id}`;
}
export const enterpriseAccessPath = '/v1/workspace/access';
