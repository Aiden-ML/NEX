/** Authorized, revision-checked skill definitions from the workspace service. */
export type WorkspaceSkill = {
  id: string;
  name: string;
  description: string;
  manifest: string;
  scope: 'personal' | 'enterprise';
  enabled: boolean;
  recipients: string[];
  revision: number;
  updated_at: number;
  can_manage: boolean;
};
export const skillsPath = '/v1/workspace/skills';
